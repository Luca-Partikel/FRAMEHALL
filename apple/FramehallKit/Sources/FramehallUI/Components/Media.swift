#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI
    import UIKit

    // Cards and rows for films, series and episodes. Servers without metadata providers have
    // no artwork yet (contract: `artwork` is null until B12), so every card has a typographic
    // face of its own instead of a stock image.

    /// Words for items: "2023 · 1 h 54 min · 12+", "S1 · E3", "45 min left".
    public enum MediaText {
        public static func duration(_ seconds: Double?) -> String? {
            guard let seconds, seconds > 0 else { return nil }
            let minutes = Int((seconds / 60).rounded())
            if minutes < 60 { return String(localized: "\(minutes) min") }
            return minutes % 60 == 0
                ? String(localized: "\(minutes / 60) h") : String(localized: "\(minutes / 60) h \(minutes % 60) min")
        }

        public static func episodeCode(_ item: MediaItem) -> String? {
            guard let season = item.seasonNumber, let episode = item.episodeNumber else { return nil }
            if let end = item.episodeNumberEnd, end > episode { return String(localized: "S\(season) · E\(episode)–\(end)") }
            return String(localized: "S\(season) · E\(episode)")
        }

        public static func rating(_ age: Int?) -> String? {
            age.map { $0 == 0 ? String(localized: "All ages") : String(localized: "\($0)+") }
        }

        /// "May 12, 2023" or "12. Mai 2023" for a provider's release date ("2023-05-12");
        /// anything else as it came.
        public static func date(_ text: String) -> String {
            let utc = TimeZone(identifier: "UTC") ?? .gmt
            guard let date = try? Date.ISO8601FormatStyle(timeZone: utc).year().month().day().parse(text) else { return text }
            return date.formatted(Date.FormatStyle(date: .abbreviated, time: .omitted, timeZone: utc))
        }

        /// "1 season", "3 seasons".
        public static func seasons(_ count: Int) -> String {
            String(localized: "\(count) seasons")
        }

        /// The line under a title in lists.
        public static func facts(_ item: MediaItem) -> String {
            var parts: [String] = []
            switch item.kind {
            case .episode:
                if let code = episodeCode(item) { parts.append(code) }
                if let left = remaining(item) { parts.append(left) } else if let length = duration(item.durationSeconds) { parts.append(length) }
            case .show:
                if let year = item.year { parts.append(String(year)) }
                if let seasons = item.childCount { parts.append(Self.seasons(seasons)) }
            case .season:
                if let episodes = item.childCount { parts.append(String(localized: "\(episodes) episodes")) }
            default:
                if let year = item.year { parts.append(String(year)) }
                if let left = remaining(item) { parts.append(left) } else if let length = duration(item.durationSeconds) { parts.append(length) }
            }
            if item.isWatched { parts.append(String(localized: "Watched")) }
            return parts.joined(separator: " · ")
        }

        /// "4K · HDR10" from the first file, as a fact rather than a badge.
        public static func quality(_ detail: MediaItemDetail) -> String? {
            guard let video = detail.versions.first?.video else { return nil }
            let height = video.height ?? 0
            let resolution = height >= 1600 ? "4K" : height >= 1000 ? "HD" : nil
            let range: String? =
                switch video.hdr {
                case "hdr10": "HDR10"
                case "hdr10plus": "HDR10+"
                case "hlg": "HLG"
                case "dolby_vision": "Dolby Vision"
                default: nil
                }
            let parts = [resolution, range].compactMap { $0 }
            return parts.isEmpty ? nil : parts.joined(separator: " · ")
        }

        public static func remaining(_ item: MediaItem) -> String? {
            guard let resume = item.resumeSeconds, let duration = item.durationSeconds, duration > resume else { return nil }
            return MediaText.duration(duration - resume).map { String(localized: "\($0) left") }
        }
    }

    /// Decoded artwork kept in memory, by path and width. Artwork URLs carry a version, so a
    /// path never changes its picture.
    @MainActor
    final class ArtworkCache {
        static let shared = ArtworkCache()
        private let images = NSCache<NSString, UIImage>()

        init() { images.countLimit = 400 }

        func image(_ key: String) -> UIImage? { images.object(forKey: key as NSString) }
        func store(_ image: UIImage, _ key: String) { images.setObject(image, forKey: key as NSString) }

        /// The decoded picture for an artwork path, from memory or the server; nil without a
        /// path or when it can't be loaded.
        static func load(model: AppModel, path: String?, width: Int) async -> UIImage? {
            guard let path else { return nil }
            let key = "\(path)#\(width)"
            if let cached = shared.image(key) { return cached }
            // Posters are 2:3, so their longer side is half again the width asked for.
            guard let data = try? await model.artwork(path, width: width),
                let decoded = await ImageDecoding.decode(data, maxPixelSize: width * 3 / 2)
            else { return nil }
            shared.store(decoded, key)
            return decoded
        }
    }

    public enum ArtworkShape: Sendable {
        /// 2:3, films and series.
        case poster
        /// 16:9, episodes and "continue watching".
        case wide

        var aspect: CGFloat { self == .poster ? 2.0 / 3.0 : 16.0 / 9.0 }
    }

    /// The item's artwork, loaded with the access token over the pinned connection; until
    /// then, and for items without artwork, its title set in type.
    public struct ArtworkImage: View {
        let model: AppModel
        let item: MediaItem
        let shape: ArtworkShape
        let pixelWidth: Int
        @State private var image: UIImage?

        public init(model: AppModel, item: MediaItem, shape: ArtworkShape, pixelWidth: Int) {
            self.model = model
            self.item = item
            self.shape = shape
            self.pixelWidth = pixelWidth
        }

        private var path: String? {
            switch shape {
            case .poster: item.artwork.poster
            case .wide: item.artwork.thumb ?? item.artwork.backdrop
            }
        }

        public var body: some View {
            ZStack {
                if let image {
                    Image(uiImage: image)
                        .resizable()
                        .scaledToFill()
                        .transition(.opacity)
                } else {
                    TypographicFace(item: item, shape: shape)
                }
            }
            .aspectRatio(shape.aspect, contentMode: .fit)
            .clipShape(RoundedRectangle(cornerRadius: DesignTokens.Radius.md.value, style: .continuous))
            .task(id: path) { await load() }
            .accessibilityHidden(true)
        }

        private func load() async {
            let loaded = await ArtworkCache.load(model: model, path: path, width: pixelWidth)
            withAnimation(.fh(.base)) { image = loaded }
        }
    }

    /// The face of an item without artwork: its title large on a quiet surface, the year
    /// or episode under it. No stock imagery, no gradient.
    struct TypographicFace: View {
        let title: String
        let detail: String?
        let shape: ArtworkShape

        init(item: MediaItem, shape: ArtworkShape) {
            title = item.title
            detail = item.kind == .episode ? MediaText.episodeCode(item) : item.year.map(String.init)
            self.shape = shape
        }

        init(title: String, detail: String?, shape: ArtworkShape) {
            self.title = title
            self.detail = detail
            self.shape = shape
        }

        var body: some View {
            GeometryReader { geometry in
                let width = geometry.size.width
                let titleSize = max(13, width * (shape == .poster ? 0.12 : 0.075))
                VStack(alignment: .leading, spacing: titleSize * 0.35) {
                    Spacer(minLength: 0)
                    Text(title)
                        .font(Font(MonaSans.uiFont(size: titleSize, weight: 650, width: 112) as CTFont))
                        .foregroundStyle(Color.fh.fg)
                        .lineLimit(shape == .poster ? 4 : 2)
                        .minimumScaleFactor(0.7)
                        .multilineTextAlignment(.leading)
                    if let line = detail {
                        Text(line)
                            .font(Font(MonaSans.uiFont(size: titleSize * 0.55, weight: 500) as CTFont))
                            .foregroundStyle(Color.fh.fgMuted)
                            .lineLimit(1)
                    }
                }
                .padding(width * 0.08)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomLeading)
            }
            .background(Color.fh.surfaceRaised)
            .overlay(
                RoundedRectangle(cornerRadius: DesignTokens.Radius.md.value, style: .continuous)
                    .strokeBorder(Color.fh.line, lineWidth: 1))
        }
    }

    extension EnvironmentValues {
        /// True inside a focused `MediaCardButtonStyle` (tvOS).
        @Entry var fhCardFocused = false
    }

    /// Cards on every platform: pressed dims a little; on Apple TV the focused card grows and
    /// its artwork gets the focus outline, never the system platter.
    public struct MediaCardButtonStyle: ButtonStyle {
        public init() {}

        public func makeBody(configuration: Configuration) -> some View {
            CardBody(configuration: configuration)
        }

        // Not named `Body`: that name would stand for the style's own associated type.
        struct CardBody: View {
            let configuration: ButtonStyleConfiguration
            @Environment(\.isFocused) private var isFocused
            @Environment(\.accessibilityReduceMotion) private var reduceMotion

            var body: some View {
                configuration.label
                    .environment(\.fhCardFocused, isFocused)
                    .opacity(configuration.isPressed ? 0.85 : 1)
                    #if os(tvOS)
                        .scaleEffect(isFocused ? (configuration.isPressed ? 1.04 : 1.08) : 1, anchor: .center)
                        .animation(reduceMotion ? nil : .fh(.base, .enter), value: isFocused)
                    #endif
            }
        }
    }

    /// A film, series, season or episode: artwork, a progress line when started, then the
    /// title and one line of facts under it.
    public struct MediaCard: View {
        let model: AppModel
        let item: MediaItem
        let shape: ArtworkShape
        let width: CGFloat
        let showsShowTitle: String?
        let captioned: Bool
        @Environment(\.fhCardFocused) private var focused

        /// - Parameter captioned: false for cover lists, where the cover carries the title.
        public init(
            model: AppModel, item: MediaItem, shape: ArtworkShape, width: CGFloat, showTitle: String? = nil,
            captioned: Bool = true
        ) {
            self.model = model
            self.item = item
            self.shape = shape
            self.width = width
            self.showsShowTitle = showTitle
            self.captioned = captioned
        }

        public var body: some View {
            VStack(alignment: .leading, spacing: Space.s2) {
                ArtworkImage(model: model, item: item, shape: shape, pixelWidth: Int(width * 3))
                    .overlay(alignment: .bottom) {
                        if let fraction = item.progressFraction {
                            ProgressLine(fraction: fraction).padding(width * 0.05)
                        }
                    }
                    .overlay {
                        RoundedRectangle(cornerRadius: DesignTokens.Radius.md.value, style: .continuous)
                            .strokeBorder(Color.fh.focus, lineWidth: focused ? 4 : 0)
                    }
                if captioned {
                    VStack(alignment: .leading, spacing: 2) {
                        if let showsShowTitle {
                            Text(showsShowTitle).textStyle(.caption, weight: 500).foregroundStyle(Color.fh.fgMuted).lineLimit(1)
                        }
                        Text(item.title).textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg).lineLimit(1)
                        Text(MediaText.facts(item)).textStyle(.caption).foregroundStyle(Color.fh.fgMuted).lineLimit(1)
                    }
                    .padding(.horizontal, 2)
                }
            }
            .frame(width: width, alignment: .leading)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(Text([showsShowTitle, item.title, MediaText.facts(item)].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: ", ")))
        }
    }

    /// How far a profile got, as a thin line on the artwork.
    public struct ProgressLine: View {
        let fraction: Double

        public init(fraction: Double) { self.fraction = fraction }

        public var body: some View {
            GeometryReader { geometry in
                ZStack(alignment: .leading) {
                    // Light enough to read as the rest of the film over a dark picture.
                    Capsule().fill(Color.fh.fg.opacity(0.28))
                    Capsule().fill(Color.fh.accent).frame(width: geometry.size.width * fraction)
                }
            }
            .frame(height: 4)
            .accessibilityHidden(true)
        }
    }

    /// A titled row of cards that scrolls sideways. A card opens its page, or plays at once
    /// where the row plays (continue watching); the page is then one long press away.
    public struct MediaRow: View {
        let title: String
        let items: [MediaItem]
        let model: AppModel
        let shape: ArtworkShape
        let cardWidth: CGFloat
        let leading: CGFloat
        let showTitle: (MediaItem) -> String?
        let onOpen: (MediaItem) -> Void
        let onPlay: ((MediaItem) -> Void)?

        public init(
            _ title: String, items: [MediaItem], model: AppModel, shape: ArtworkShape, cardWidth: CGFloat, leading: CGFloat,
            showTitle: @escaping (MediaItem) -> String? = { _ in nil }, onOpen: @escaping (MediaItem) -> Void,
            onPlay: ((MediaItem) -> Void)? = nil
        ) {
            self.title = title
            self.items = items
            self.model = model
            self.shape = shape
            self.cardWidth = cardWidth
            self.leading = leading
            self.showTitle = showTitle
            self.onOpen = onOpen
            self.onPlay = onPlay
        }

        public var body: some View {
            VStack(alignment: .leading, spacing: Space.s3) {
                Text(title)
                    .textStyle(.title3, weight: 600)
                    .foregroundStyle(Color.fh.fg)
                    .accessibilityAddTraits(.isHeader)
                    .padding(.horizontal, leading)
                ScrollView(.horizontal) {
                    LazyHStack(alignment: .top, spacing: shape == .poster ? Space.s3 : Space.s4) {
                        ForEach(items) { item in
                            Button {
                                if let onPlay { onPlay(item) } else { onOpen(item) }
                            } label: {
                                // Posters carry their title; wide stills need it underneath.
                                MediaCard(
                                    model: model, item: item, shape: shape, width: cardWidth, showTitle: showTitle(item),
                                    captioned: shape != .poster)
                            }
                            .buttonStyle(MediaCardButtonStyle())
                            .contextMenu {
                                if onPlay != nil {
                                    Button { onOpen(item) } label: { Label("Details", systemImage: "info.circle") }
                                }
                            }
                            .accessibilityHint(Text(onPlay == nil ? "Opens the details" : "Plays from where you stopped"))
                        }
                    }
                    .padding(.horizontal, leading)
                    #if os(tvOS)
                        .padding(.vertical, Space.s8)
                    #endif
                }
                .scrollIndicators(.hidden)
                .scrollClipDisabled()
            }
            #if os(tvOS)
                .focusSection()
            #endif
        }
    }
#endif
