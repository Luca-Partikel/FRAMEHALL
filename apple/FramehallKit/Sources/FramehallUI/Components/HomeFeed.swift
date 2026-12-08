#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import Observation
    import SwiftUI

    /// What the home screen shows for the active profile: the featured films and series for
    /// the hero, "My List", and the rows Core's home answer has. Shared by the iPhone, iPad
    /// and Apple TV apps, and by item pages, which change "My List" through it.
    @MainActor
    @Observable
    public final class HomeFeed {
        public enum Load: Equatable {
            case loading
            case loaded
            case failed(String)
        }

        public struct Row: Identifiable {
            public enum Content {
                /// Films and series as posters.
                case posters
                /// Episodes and started items, wide, with their progress.
                case wide
            }

            public var id: String
            public var title: String
            public var items: [MediaItem]
            public var content: Content
        }

        public private(set) var load: Load = .loading
        public private(set) var featured: [FeaturedItem] = []
        public private(set) var watchlist: [MediaItem] = []
        public private(set) var home = Home()
        public private(set) var libraries: [Library] = []
        /// Series by id, for the series title on episode cards.
        public private(set) var shows: [String: MediaItem] = [:]
        /// Items on "My List", also those changed on an item page since the last load.
        public private(set) var listed: Set<String> = []

        private let model: AppModel
        private var profileID: String?

        public init(model: AppModel) {
            self.model = model
        }

        /// Loads everything for the active profile. A failed refresh keeps what is on screen.
        public func refresh() async {
            guard let profile = model.activeProfile else { return }
            if profileID != profile.id {
                profileID = profile.id
                featured = []
                watchlist = []
                home = Home()
                shows = [:]
                listed = []
                load = .loading
            }
            do throws(FramehallError) {
                let libraries = try await model.loadLibraries()
                let home = try await model.loadHome()
                // Servers before the watchlist answer 404: the row stays away.
                let watchlist = (try? await model.loadWatchlist()) ?? []
                let shows = (try? await model.loadItems(kinds: [.show], sort: .title).items) ?? []
                guard profileID == model.activeProfile?.id else { return }
                self.libraries = libraries
                self.home = home
                self.watchlist = watchlist
                self.shows = Dictionary(shows.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
                listed = Set(watchlist.map(\.id))
                load = .loaded
                let featured = await model.loadFeatured(home: home, watchlist: watchlist)
                guard profileID == model.activeProfile?.id else { return }
                self.featured = featured
            } catch {
                if load != .loaded { load = .failed(Messages.text(for: error)) }
            }
        }

        public func isListed(_ item: MediaItem) -> Bool {
            listed.contains(item.id) || (item.onWatchlist == true && !removed.contains(item.id))
        }

        private var removed: Set<String> = []

        /// Adds to or removes from "My List" at once; undone when the server refuses.
        public func toggleListed(_ item: MediaItem) async throws(FramehallError) {
            let adding = !isListed(item)
            apply(item, listed: adding)
            do {
                try await model.setOnWatchlist(item.id, adding)
            } catch {
                apply(item, listed: !adding)
                throw error
            }
        }

        private func apply(_ item: MediaItem, listed adding: Bool) {
            if adding {
                listed.insert(item.id)
                removed.remove(item.id)
                if !watchlist.contains(where: { $0.id == item.id }) {
                    var entry = item
                    entry.onWatchlist = true
                    watchlist.insert(entry, at: 0)
                }
            } else {
                listed.remove(item.id)
                removed.insert(item.id)
                watchlist.removeAll { $0.id == item.id }
            }
        }

        public func showTitle(for item: MediaItem) -> String? {
            item.showId.flatMap { shows[$0]?.title }
        }

        /// The rows under the hero, in the order of a streaming service's home.
        public var rows: [Row] {
            var rows: [Row] = []
            if !watchlist.isEmpty { rows.append(Row(id: "list", title: String(localized: "My List"), items: watchlist, content: .posters)) }
            if !home.continueWatching.isEmpty {
                rows.append(Row(id: "continue", title: String(localized: "Continue watching"), items: home.continueWatching, content: .wide))
            }
            if !home.nextUp.isEmpty { rows.append(Row(id: "next", title: String(localized: "Next up"), items: home.nextUp, content: .wide)) }
            for library in libraries {
                let recent = home.recentlyAdded[library.id] ?? []
                // New episodes appear as their series, once.
                var seen = Set<String>()
                let items = recent.compactMap { item -> MediaItem? in
                    let shown = item.kind == .episode || item.kind == .season ? item.showId.flatMap { shows[$0] } : item
                    guard let shown, seen.insert(shown.id).inserted else { return nil }
                    return shown
                }
                if !items.isEmpty {
                    rows.append(Row(id: "new-\(library.id)", title: String(localized: "New in \(library.name)"), items: items, content: .posters))
                }
            }
            return rows
        }
    }
#endif
