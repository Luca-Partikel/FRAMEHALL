#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI
    import UIKit

    /// An item's backdrop filling its frame; the given fallback (the hall) until the server
    /// has artwork for it.
    public struct ArtworkBackdrop<Fallback: View>: View {
        let model: AppModel
        let item: MediaItem
        let pixelWidth: Int
        let fallback: Fallback
        @State private var image: UIImage?

        public init(model: AppModel, item: MediaItem, pixelWidth: Int, @ViewBuilder fallback: () -> Fallback) {
            self.model = model
            self.item = item
            self.pixelWidth = pixelWidth
            self.fallback = fallback()
        }

        public var body: some View {
            GeometryReader { proxy in
                ZStack {
                    if let image {
                        Image(uiImage: image)
                            .resizable()
                            .scaledToFill()
                            .frame(width: proxy.size.width, height: proxy.size.height, alignment: .top)
                            .clipped()
                            .transition(.opacity)
                    } else {
                        fallback
                    }
                }
            }
            .task(id: item.artwork.backdrop) {
                image = await ArtworkCache.load(model: model, path: item.artwork.backdrop, width: pixelWidth)
            }
            .accessibilityHidden(true)
        }
    }

    /// The facts under a featured title: "2024 · 1 h 45 min · 6+ · Family, Comedy".
    public enum FeaturedText {
        public static func facts(_ featured: FeaturedItem) -> String {
            let item = featured.item
            var parts: [String] = []
            if let year = item.year { parts.append(String(year)) }
            switch item.kind {
            case .show:
                if let seasons = item.childCount { parts.append(MediaText.seasons(seasons)) }
            default:
                if let left = MediaText.remaining(item) {
                    parts.append(left)
                } else if let length = MediaText.duration(item.durationSeconds) {
                    parts.append(length)
                }
            }
            if let rating = MediaText.rating(item.ageRating) { parts.append(rating) }
            if !featured.genres.isEmpty { parts.append(featured.genres.prefix(3).joined(separator: ", ")) }
            return parts.joined(separator: " · ")
        }

        /// "Resume" for a started film, "Continue" for a series the profile is in, else "Play".
        public static func playLabel(_ featured: FeaturedItem) -> String {
            if featured.item.resumeSeconds != nil { return String(localized: "Resume") }
            if featured.reason == .resume || featured.reason == .nextUp { return String(localized: "Continue") }
            return String(localized: "Play")
        }
    }

    #if os(iOS)
        /// The top of the home screen on iPhone and iPad: suggested films and series, one per
        /// page, swiped sideways. Title, facts, the start of the description, and the actions.
        public struct FeaturedHero<Fallback: View>: View {
            let model: AppModel
            let items: [FeaturedItem]
            let regular: Bool
            let gutter: CGFloat
            let placeholderTitle: String
            let onPlay: (FeaturedItem) -> Void
            let onOpen: (MediaItem) -> Void
            let fallback: Fallback
            @Environment(HomeFeed.self) private var feed
            @State private var page: String?
            @State private var listFailure: String?

            public init(
                model: AppModel, items: [FeaturedItem], regular: Bool, gutter: CGFloat, placeholderTitle: String,
                onPlay: @escaping (FeaturedItem) -> Void, onOpen: @escaping (MediaItem) -> Void,
                @ViewBuilder fallback: () -> Fallback
            ) {
                self.model = model
                self.items = items
                self.regular = regular
                self.gutter = gutter
                self.placeholderTitle = placeholderTitle
                self.onPlay = onPlay
                self.onOpen = onOpen
                self.fallback = fallback()
            }

            public var body: some View {
                // Page dots sit below the buttons, centred on phones and under the text on
                // iPad, never beside the buttons.
                ZStack(alignment: regular ? .bottomLeading : .bottom) {
                    if items.isEmpty {
                        placeholder
                    } else {
                        ScrollView(.horizontal) {
                            LazyHStack(spacing: 0) {
                                ForEach(items) { featured in
                                    pageView(featured)
                                        .containerRelativeFrame(.horizontal)
                                        .id(featured.id)
                                }
                            }
                            .scrollTargetLayout()
                        }
                        .scrollTargetBehavior(.paging)
                        .scrollPosition(id: $page)
                        .scrollIndicators(.hidden)
                        if items.count > 1 {
                            indicator
                                .padding(.leading, regular ? gutter : 0)
                                .padding(.bottom, regular ? Space.s6 : Space.s4)
                        }
                    }
                }
                .onChange(of: items.map(\.id)) { _, ids in
                    if let page, !ids.contains(page) { self.page = ids.first }
                }
            }

            /// While loading, and on a server without films yet: the hall and the server's name.
            private var placeholder: some View {
                ZStack(alignment: .bottomLeading) {
                    fallback
                    Scrims(regular: regular)
                    VStack(alignment: .leading, spacing: Space.s3) {
                        Text(placeholderTitle)
                            .font(Self.titleFont(regular: regular))
                            .foregroundStyle(Color.fh.fg)
                            .lineLimit(2)
                            .minimumScaleFactor(0.6)
                            .accessibilityAddTraits(.isHeader)
                        Text("Your Personal Cinema.")
                            .textStyle(regular ? .bodyLarge : .body)
                            .foregroundStyle(Color.fh.fgMuted)
                    }
                    .frame(maxWidth: regular ? 620 : .infinity, alignment: .leading)
                    .padding(.horizontal, gutter)
                    .padding(.bottom, regular ? Space.s12 : Space.s10)
                }
            }

            private func pageView(_ featured: FeaturedItem) -> some View {
                ZStack(alignment: .bottomLeading) {
                    ArtworkBackdrop(model: model, item: featured.item, pixelWidth: regular ? 2400 : 1200) { fallback }
                        .contentShape(Rectangle())
                        .onTapGesture { onOpen(featured.item) }
                    Scrims(regular: regular)
                        .allowsHitTesting(false)
                    content(featured)
                        .frame(maxWidth: regular ? 620 : .infinity, alignment: .leading)
                        .padding(.horizontal, gutter)
                        .padding(.bottom, regular ? Space.s12 : Space.s10)
                }
            }

            private func content(_ featured: FeaturedItem) -> some View {
                let item = featured.item
                let listed = feed.isListed(item)
                return VStack(alignment: .leading, spacing: regular ? Space.s4 : Space.s3) {
                    ItemLogo(
                        model: model, item: item, pixelWidth: regular ? 1500 : 900,
                        maxWidth: regular ? 460 : 260, maxHeight: regular ? 140 : 88
                    ) {
                        Text(item.title)
                            .font(Self.titleFont(regular: regular))
                            .foregroundStyle(Color.fh.fg)
                            .lineLimit(2)
                            .minimumScaleFactor(0.6)
                            .accessibilityAddTraits(.isHeader)
                    }
                    .accessibilityAction(named: Text("Details")) { onOpen(item) }
                    .onTapGesture { onOpen(item) }
                    HStack(spacing: Space.s3) {
                        if featured.reason == .new { Badge(String(localized: "New"), tone: .accent) }
                        Text(FeaturedText.facts(featured))
                            .textStyle(.bodySmall, weight: 500)
                            .foregroundStyle(Color.fh.fgMuted)
                            .lineLimit(1)
                    }
                    if let overview = featured.overview, !overview.isEmpty {
                        Text(overview)
                            .textStyle(regular ? .body : .bodySmall)
                            .foregroundStyle(Color.fh.fgMuted)
                            .lineLimit(regular ? 3 : 2)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    // Phones: two buttons of equal width (details open from the picture or the
                    // title). iPad: play, my list and a quiet "Details" in one row.
                    HStack(spacing: Space.s3) {
                        Button {
                            onPlay(featured)
                        } label: {
                            Label(FeaturedText.playLabel(featured), systemImage: "play.fill")
                        }
                        .fhButton(.primary, size: regular ? .large : .medium, fullWidth: !regular)
                        if item.isListable {
                            Button {
                                toggle(item)
                            } label: {
                                Label(listed ? "On My List" : "My List", systemImage: listed ? "checkmark" : "plus")
                            }
                            .fhButton(.secondary, size: regular ? .large : .medium, fullWidth: !regular)
                            .accessibilityValue(Text(listed ? "On My List" : "Not on My List"))
                        }
                        if regular || !item.isListable {
                            Button("Details") { onOpen(item) }
                                .fhButton(regular ? .ghost : .secondary, size: regular ? .large : .medium, fullWidth: !regular)
                        }
                    }
                    .padding(.top, Space.s1)
                    if let listFailure {
                        Text(listFailure).textStyle(.caption).foregroundStyle(Color.fh.danger)
                    }
                }
            }

            private var indicator: some View {
                let current = page ?? items.first?.id
                return HStack(spacing: Space.s2) {
                    ForEach(items) { featured in
                        Capsule()
                            .fill(featured.id == current ? Color.fh.fg : Color.fh.fgSubtle.opacity(0.6))
                            .frame(width: featured.id == current ? 20 : 6, height: 6)
                    }
                }
                .animation(.fh(.base), value: current)
                .accessibilityElement()
                .accessibilityLabel(Text("Suggestion \((items.firstIndex { $0.id == current } ?? 0) + 1) of \(items.count)"))
            }

            private func toggle(_ item: MediaItem) {
                listFailure = nil
                Task {
                    do throws(FramehallError) {
                        try await feed.toggleListed(item)
                    } catch {
                        listFailure = Messages.text(for: error)
                    }
                }
            }

            static func titleFont(regular: Bool) -> Font {
                Font(MonaSans.uiFont(size: regular ? 64 : 38, weight: 650, width: 125) as CTFont)
            }
        }

        /// The hero's scrims: the bottom always, the leading side where the text sits beside
        /// the picture (iPad).
        struct Scrims: View {
            let regular: Bool

            var body: some View {
                ZStack {
                    LinearGradient(
                        stops: [
                            .init(color: Color.fh.canvas, location: 0),
                            .init(color: Color.fh.canvas.opacity(0.75), location: 0.28),
                            .init(color: Color.fh.canvas.opacity(0), location: 0.62),
                        ], startPoint: .bottom, endPoint: .top)
                    if regular {
                        LinearGradient(
                            stops: [
                                .init(color: Color.fh.canvas.opacity(0.85), location: 0),
                                .init(color: Color.fh.canvas.opacity(0.4), location: 0.42),
                                .init(color: Color.fh.canvas.opacity(0), location: 0.7),
                            ], startPoint: .leading, endPoint: .trailing)
                    }
                    // The status bar and the top bar sit on the picture.
                    LinearGradient(
                        colors: [Color.fh.canvas.opacity(0.7), Color.fh.canvas.opacity(0)], startPoint: .top,
                        endPoint: UnitPoint(x: 0.5, y: 0.22))
                }
                .accessibilityHidden(true)
            }
        }

        /// The profile's picture in the top bar. The menu switches straight to another profile
        /// (its door, or its PIN, opens in the picker), manages profiles and opens settings.
        public struct ProfileMenu: View {
            let model: AppModel
            let showsName: Bool
            let onManage: () -> Void
            let onSettings: () -> Void

            public init(model: AppModel, showsName: Bool, onManage: @escaping () -> Void, onSettings: @escaping () -> Void) {
                self.model = model
                self.showsName = showsName
                self.onManage = onManage
                self.onSettings = onSettings
            }

            public var body: some View {
                if let profile = model.activeProfile {
                    Menu {
                        let others = model.profiles.filter { $0.id != profile.id }
                        if !others.isEmpty {
                            Section("Switch to") {
                                ForEach(others) { other in
                                    Button {
                                        Task { await model.switchProfile(to: other) }
                                    } label: {
                                        Label(
                                            other.displayName,
                                            systemImage: other.hasPin || other.pinLocked ? "lock" : "person.crop.circle")
                                    }
                                }
                            }
                        }
                        Section {
                            Button(action: onManage) { Label("Manage profiles", systemImage: "person.2") }
                            Button(action: onSettings) { Label("Settings", systemImage: "gearshape") }
                        }
                    } label: {
                        HStack(spacing: Space.s2) {
                            ProfileAvatar(model: model, profile: profile, size: .small)
                            if showsName {
                                Text(profile.displayName)
                                    .textStyle(.bodySmall, weight: 600)
                                    .foregroundStyle(Color.fh.fg)
                                    .lineLimit(1)
                            }
                            Image(systemName: "chevron.down")
                                .font(.system(size: 11, weight: .bold))
                                .foregroundStyle(Color.fh.fgMuted)
                        }
                        .padding(Space.s1)
                        .frame(minHeight: 44)
                        .contentShape(Rectangle())
                    }
                    .menuOrder(.fixed)
                    .accessibilityLabel(Text("Profile: \(profile.displayName)"))
                    .accessibilityHint(Text("Switch profile, manage profiles or open settings"))
                }
            }
        }
    #endif
#endif
