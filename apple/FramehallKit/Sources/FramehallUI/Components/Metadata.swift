#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import Observation
    import SwiftUI
    import UIKit

    // What the server's metadata providers add to an item: its logo, the people in it, the
    // ratings and the providers' credits. Every text is the provider's plain text, never
    // Markdown or HTML (MN-3).

    /// Words for credits and ratings: "Directed by …", "TMDB 7.4 · IMDb 8.1".
    public enum MetadataText {
        /// "Directed by Greta Gerwig", "Created by …" for a series; nil without either.
        public static func credits(_ detail: MediaItemDetail) -> String? {
            let directors = detail.people.filter { $0.role == .director }.prefix(2).map(\.name)
            if !directors.isEmpty { return String(localized: "Directed by \(list(directors))") }
            let creators = detail.people.filter { $0.role == .creator }.prefix(2).map(\.name)
            if !creators.isEmpty { return String(localized: "Created by \(list(creators))") }
            return nil
        }

        /// "TMDB 7.4 · IMDb 8.1", nil without ratings.
        public static func ratings(_ ratings: [Rating]) -> String? {
            guard !ratings.isEmpty else { return nil }
            return ratings.prefix(3).map { "\($0.sourceName) \(value($0))" }.joined(separator: " · ")
        }

        /// The same for VoiceOver: "Rated 7.4 out of 10 on TMDB".
        public static func ratingsLabel(_ ratings: [Rating]) -> String {
            ratings.prefix(3).map { String(localized: "Rated \(value($0)) out of 10 on \($0.sourceName)") }.formatted(.list(type: .and))
        }

        /// The provider's certification ("FSK 12", "PG-13") where there is one, else the age.
        public static func age(_ item: MediaItem, certification: String?) -> String? {
            if let certification = certification?.trimmingCharacters(in: .whitespacesAndNewlines),
                !certification.isEmpty, certification.count <= 16
            {
                return certification
            }
            return MediaText.rating(item.ageRating)
        }

        /// "Inspector Hale" under a name in the cast, or the job for the crew.
        public static func part(_ credit: Credit) -> String? {
            switch credit.role {
            case .cast: credit.character.flatMap { $0.isEmpty ? nil : $0 }
            case .director: String(localized: "Director")
            case .writer: String(localized: "Writer")
            case .creator: String(localized: "Creator")
            case .unknown: nil
            }
        }

        /// The cast first, then directors and creators, without anyone twice; at most `limit`.
        public static func people(_ detail: MediaItemDetail, limit: Int = 20) -> [Credit] {
            var seen = Set<String>()
            let ordered = detail.cast + detail.directors
            return Array(ordered.filter { seen.insert($0.id).inserted }.prefix(limit))
        }

        static func list(_ names: [String]) -> String {
            names.formatted(.list(type: .and))
        }

        /// "7.4", or "7,4" where the region writes a decimal comma.
        static func value(_ rating: Rating) -> String {
            min(10, max(0, rating.value)).formatted(.number.precision(.fractionLength(1)))
        }
    }

    /// The item's logo where the server has one that reads on a dark picture; otherwise the
    /// title set in type (`fallback`). VoiceOver reads the title either way.
    public struct ItemLogo<Fallback: View>: View {
        let model: AppModel
        let item: MediaItem
        let pixelWidth: Int
        let maxWidth: CGFloat
        let maxHeight: CGFloat
        let fallback: Fallback
        @State private var image: UIImage?

        public init(
            model: AppModel, item: MediaItem, pixelWidth: Int, maxWidth: CGFloat, maxHeight: CGFloat,
            @ViewBuilder fallback: () -> Fallback
        ) {
            self.model = model
            self.item = item
            self.pixelWidth = pixelWidth
            self.maxWidth = maxWidth
            self.maxHeight = maxHeight
            self.fallback = fallback()
        }

        public var body: some View {
            Group {
                if let image {
                    Image(uiImage: image)
                        .resizable()
                        .scaledToFit()
                        .frame(maxWidth: maxWidth, maxHeight: maxHeight, alignment: .leading)
                        .accessibilityElement()
                        .accessibilityLabel(Text(item.title))
                        .accessibilityAddTraits(.isHeader)
                        .transition(.opacity)
                } else {
                    fallback
                }
            }
            .task(id: item.artwork.logo) {
                let loaded = await ArtworkCache.load(model: model, path: item.artwork.logo, width: pixelWidth)
                image = loaded.flatMap { LogoCheck.readsOnDark($0) ? $0 : nil }
            }
        }
    }

    /// Whether a logo can stand on the dark scrim: many providers' logos are black type for
    /// light pages, and those would vanish.
    enum LogoCheck {
        static func readsOnDark(_ image: UIImage) -> Bool {
            guard let cgImage = image.cgImage else { return true }
            let side = 24
            var pixels = [UInt8](repeating: 0, count: side * side * 4)
            let drawn = pixels.withUnsafeMutableBytes { buffer -> Bool in
                guard
                    let context = CGContext(
                        data: buffer.baseAddress, width: side, height: side, bitsPerComponent: 8, bytesPerRow: side * 4,
                        space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
                else { return false }
                context.draw(cgImage, in: CGRect(x: 0, y: 0, width: side, height: side))
                return true
            }
            guard drawn else { return true }
            var lightness = 0.0
            var coverage = 0.0
            for index in stride(from: 0, to: pixels.count, by: 4) {
                let alpha = Double(pixels[index + 3]) / 255
                guard alpha > 0.2 else { continue }
                // Premultiplied: divide the alpha out again.
                let red = Double(pixels[index]) / 255 / alpha
                let green = Double(pixels[index + 1]) / 255 / alpha
                let blue = Double(pixels[index + 2]) / 255 / alpha
                lightness += (0.2126 * red + 0.7152 * green + 0.0722 * blue) * alpha
                coverage += alpha
            }
            guard coverage > 0 else { return false }
            return lightness / coverage >= 0.45
        }
    }

    /// A person's photo in a circle, their initials until it loads or without one.
    public struct PersonPortrait: View {
        let model: AppModel
        let name: String
        let path: String?
        let size: CGFloat
        @State private var image: UIImage?

        public init(model: AppModel, name: String, path: String?, size: CGFloat) {
            self.model = model
            self.name = name
            self.path = path
            self.size = size
        }

        public var body: some View {
            ZStack {
                Circle().fill(Color.fh.surfaceOverlay)
                if let image {
                    Image(uiImage: image)
                        .resizable()
                        .scaledToFill()
                        .transition(.opacity)
                } else {
                    Text(PersonText.initials(name))
                        .font(Font(MonaSans.uiFont(size: size * 0.3, weight: 600, width: 100) as CTFont))
                        .foregroundStyle(Color.fh.fgMuted)
                }
            }
            .frame(width: size, height: size)
            .clipShape(Circle())
            .task(id: path) {
                let loaded = await ArtworkCache.load(model: model, path: path, width: Int(size * 3))
                withAnimation(.fh(.base)) { image = loaded }
            }
            .accessibilityHidden(true)
        }
    }

    /// One person in an item's cast row: photo, name and part.
    public struct CreditCard: View {
        let model: AppModel
        let credit: Credit
        let size: CGFloat

        public init(model: AppModel, credit: Credit, size: CGFloat) {
            self.model = model
            self.credit = credit
            self.size = size
        }

        public var body: some View {
            VStack(spacing: Space.s2) {
                PersonPortrait(model: model, name: credit.name, path: credit.image, size: size)
                VStack(spacing: Space.s1) {
                    Text(credit.name)
                        .textStyle(.bodySmall, weight: 600)
                        .foregroundStyle(Color.fh.fg)
                        .lineLimit(2)
                    if let part = MetadataText.part(credit) {
                        Text(part)
                            .textStyle(.caption)
                            .foregroundStyle(Color.fh.fgMuted)
                            .lineLimit(2)
                    }
                }
                .multilineTextAlignment(.center)
            }
            .frame(width: size + Space.s6)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(Text([credit.name, MetadataText.part(credit)].compactMap { $0 }.joined(separator: ", ")))
        }
    }

    /// Credits the metadata providers' terms ask for, as the server lists them; loaded when
    /// shown. Nothing while the server uses no provider.
    @MainActor @Observable
    public final class Attributions {
        public private(set) var items: [Attribution] = []
        public private(set) var failure: String?

        public init() {}

        public func load(model: AppModel) async {
            do throws(FramehallError) {
                items = try await model.loadAttributions()
                failure = nil
            } catch {
                // Servers before metadata providers don't have the list.
                if error.problem?.status == 404 || error == .unexpectedStatus(404) {
                    items = []
                } else {
                    failure = Messages.text(for: error)
                }
            }
        }

        /// "TMDB", "TVmaze": the heading for one credit.
        public static func name(_ attribution: Attribution) -> String {
            ExternalLink(source: attribution.provider, url: "").name
        }

        /// The link to show with a credit: https only.
        public static func link(_ attribution: Attribution) -> URL? {
            guard let text = attribution.url, let components = URLComponents(string: text),
                components.scheme?.lowercased() == "https", components.user == nil, components.host != nil
            else { return nil }
            return components.url
        }
    }
#endif
