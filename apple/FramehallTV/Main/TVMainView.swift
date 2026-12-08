import FramehallKit
import FramehallUI
import SwiftUI

/// The signed-in Apple TV app. The last tab carries the profile's name: it switches
/// profiles and holds the settings, as streaming apps on the TV do.
struct TVMainView: View {
    let model: AppModel
    @State private var feed: HomeFeed
    @State private var tab = TVTab.home
    /// Changed for each Top Shelf link: Home starts over at its root with the link, so its
    /// page or player opens in front of everything (not under a page that was open).
    @State private var homeStack = 0
    @State private var homeLink: FramehallLink?
    @Environment(LinkInbox.self) private var links

    enum TVTab: Hashable {
        case home, library, myList, search, profile
    }

    init(model: AppModel) {
        self.model = model
        _feed = State(initialValue: HomeFeed(model: model))
    }

    var body: some View {
        TabView(selection: $tab) {
            Tab("Home", systemImage: "house", value: TVTab.home) {
                NavigationStack { TVHomeView(model: model, link: homeLink) }
                    .id(homeStack)
            }
            Tab("Library", systemImage: "film.stack", value: TVTab.library) {
                NavigationStack { TVLibraryView(model: model) }
            }
            Tab("My List", systemImage: "bookmark", value: TVTab.myList) {
                NavigationStack { TVMyListView(model: model) }
            }
            Tab(value: TVTab.search, role: .search) {
                NavigationStack { TVSearchView(model: model) }
            }
            Tab(model.activeProfile?.displayName ?? String(localized: "Profile"), systemImage: "person.crop.circle", value: TVTab.profile) {
                NavigationStack { TVSettingsView(model: model) }
            }
        }
        .environment(feed)
        .task(id: model.activeProfile?.id) { await feed.refresh() }
        // A Top Shelf link opens on Home, which shows the item or plays it.
        .onChange(of: links.pending, initial: true) { _, link in
            guard let link else { return }
            homeLink = link
            homeStack += 1
            tab = .home
            links.pending = nil
        }
        .task(id: shelf) {
            guard let shelf else { return }
            // Let a burst of changes (home, then the hero's descriptions) settle first.
            try? await Task.sleep(for: .seconds(2))
            guard !Task.isCancelled, let profile = model.activeProfile else { return }
            await TopShelfPublisher.shared.update(shelf, profile: profile, model: model)
        }
    }

    /// What the Top Shelf should show, once home has loaded.
    private var shelf: TopShelfSnapshot? {
        guard feed.load == .loaded else { return nil }
        let shows = feed.shows
        return TopShelfSnapshot.make(home: feed.home, watchlist: feed.watchlist, featured: feed.featured) { item in
            item.showId.flatMap { shows[$0]?.title }
        }
    }
}

/// Home on the TV: the featured hero fills the top of the screen and changes every few
/// seconds until the remote is on it; left and right at the edge of its buttons page by
/// hand. The rows follow below.
struct TVHomeView: View {
    let model: AppModel
    /// The Top Shelf link this Home was started for.
    let link: FramehallLink?
    @Environment(HomeFeed.self) private var feed
    @State private var linkOpened = false
    @State private var opened: MediaItem?
    @State private var playing: PlayRequest?
    @State private var failure: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.s12) {
                TVFeaturedHero(
                    model: model, items: feed.featured, placeholderTitle: model.server?.name ?? "FRAMEHALL",
                    onPlay: { play($0.item) }, onOpen: { opened = $0 })
                    .frame(height: 840)
                if let failure {
                    Text(failure).textStyle(.body).foregroundStyle(Color.fh.danger).padding(.horizontal, Space.s24)
                }
                rows
            }
            .padding(.bottom, Space.s16)
        }
        .scrollClipDisabled()
        .background(Color.fh.canvas)
        .ignoresSafeArea(edges: [.top, .horizontal])
        .navigationDestination(item: $opened) { item in
            TVItemDetailView(model: model, item: item)
        }
        .fullScreenCover(item: $playing, onDismiss: { Task { await feed.refresh() } }) { request in
            StreamPlayback(model: model, item: request.item, title: request.title, startAt: request.startAt) {
                playing = nil
            }
        }
        .task { await openLink() }
    }

    /// Opens or plays the item a Top Shelf link names. An item this profile can't see
    /// fails to load like any other.
    private func openLink() async {
        // Once: Home appears again each time a page is closed.
        guard let link, !linkOpened else { return }
        linkOpened = true
        failure = nil
        do throws(FramehallError) {
            let item = try await model.loadItem(link.itemID).item
            switch link {
            case .item:
                guard !Task.isCancelled else { return }
                opened = item
            case .play:
                let request = try await PlayRequest.make(model: model, for: item, showTitle: feed.showTitle(for: item))
                guard !Task.isCancelled else { return }
                playing = request
            }
        } catch {
            // A newer link started Home over, and that one opens.
            guard !Task.isCancelled else { return }
            failure = error.problem?.code == "item_not_found"
                ? String(localized: "That title isn't on this server any more, or this profile can't see it.")
                : Messages.text(for: error)
        }
    }

    @ViewBuilder private var rows: some View {
        switch feed.load {
        case .loading:
            LoadingLabel(String(localized: "Loading your home")).padding(.horizontal, Space.s24)
        case .failed(let message):
            StatePanel(systemImage: "wifi.exclamationmark", tone: .warning, title: String(localized: "Home didn't load"), message: message) {
                Button("Try again") { Task { await feed.refresh() } }.fhButton(.secondary)
            }
            .frame(maxWidth: 1100)
            .padding(.horizontal, Space.s24)
        case .loaded where feed.rows.isEmpty:
            StatePanel(
                systemImage: "film.stack", title: String(localized: "Nothing to watch yet"),
                message: model.server.map {
                    String(localized: "\($0.name) has no films or series for this profile yet. Once a library is added and scanned in Studio, they appear here.")
                } ?? String(localized: "This server has no films or series for this profile yet. Once a library is added and scanned in Studio, they appear here.")
            )
            .frame(maxWidth: 1100)
            .padding(.horizontal, Space.s24)
        case .loaded:
            ForEach(feed.rows) { row in
                MediaRow(
                    row.title, items: row.items, model: model, shape: row.content == .posters ? .poster : .wide,
                    cardWidth: row.content == .posters ? 250 : 460, leading: Space.s24,
                    showTitle: { feed.showTitle(for: $0) }, onOpen: { opened = $0 },
                    onPlay: row.id == "continue" || row.id == "next" ? { play($0) } : nil)
            }
        }
    }

    private func play(_ item: MediaItem) {
        failure = nil
        Task {
            do throws(FramehallError) {
                playing = try await PlayRequest.make(model: model, for: item, showTitle: feed.showTitle(for: item))
            } catch {
                failure = Messages.text(for: error)
            }
        }
    }
}

/// The hero on the TV: one suggestion at a time over its picture (the hall until the server
/// has artwork), with Play, "My List" and Details.
struct TVFeaturedHero: View {
    let model: AppModel
    let items: [FeaturedItem]
    let placeholderTitle: String
    let onPlay: (FeaturedItem) -> Void
    let onOpen: (MediaItem) -> Void
    @Environment(HomeFeed.self) private var feed
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var index = 0
    @State private var listFailure: String?
    @FocusState private var focused: Action?
    /// When the focus last moved between the buttons: a press that moved it (My List to
    /// Details) arrives as a move command too, and must not also turn the page.
    @State private var focusMovedAt = Date.distantPast

    enum Action: Hashable { case play, list, details }

    private var current: FeaturedItem? { items.isEmpty ? nil : items[min(index, items.count - 1)] }

    var body: some View {
        ZStack(alignment: .bottomLeading) {
            Group {
                if let current {
                    ArtworkBackdrop(model: model, item: current.item, pixelWidth: 3840) { hall }
                        .id(current.id)
                        .transition(.opacity)
                } else {
                    hall
                }
            }
            LinearGradient(
                stops: [
                    .init(color: Color.fh.canvas, location: 0),
                    .init(color: Color.fh.canvas.opacity(0.6), location: 0.3),
                    .init(color: Color.fh.canvas.opacity(0), location: 0.6),
                ], startPoint: .bottom, endPoint: .top)
            LinearGradient(
                stops: [
                    .init(color: Color.fh.canvas.opacity(0.85), location: 0),
                    .init(color: Color.fh.canvas.opacity(0.35), location: 0.45),
                    .init(color: Color.fh.canvas.opacity(0), location: 0.7),
                ], startPoint: .leading, endPoint: .trailing)
            if let current {
                content(current)
                    .id(current.id)
                    .transition(.opacity)
            } else {
                VStack(alignment: .leading, spacing: Space.s4) {
                    Text(placeholderTitle)
                        .font(Self.titleFont)
                        .foregroundStyle(Color.fh.fg)
                        .lineLimit(2)
                        .minimumScaleFactor(0.7)
                    Text("Your Personal Cinema.").textStyle(.bodyLarge).foregroundStyle(Color.fh.fgMuted)
                }
                .padding(.horizontal, Space.s24)
                .padding(.bottom, Space.s16)
            }
            if items.count > 1 {
                indicator
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    .padding(.horizontal, Space.s24)
                    .padding(.bottom, Space.s16)
            }
        }
        .animation(reduceMotion ? nil : .fh(.slow), value: index)
        // Coming back from a page keeps the suggestion that was shown; new ones start over.
        .onChange(of: items.map(\.id)) { index = 0 }
        .task(id: items.map(\.id)) { await rotate() }
    }

    private var hall: some View {
        HallBackdrop(Image("IntroLandscapeLast"), still: .landscape, door: UnitPoint(x: 0.74, y: 0.42), scrim: .none)
    }

    private func content(_ featured: FeaturedItem) -> some View {
        let item = featured.item
        let listed = feed.isListed(item)
        return VStack(alignment: .leading, spacing: Space.s4) {
            ItemLogo(model: model, item: item, pixelWidth: 1600, maxWidth: 760, maxHeight: 220) {
                Text(item.title)
                    .font(Self.titleFont)
                    .foregroundStyle(Color.fh.fg)
                    .lineLimit(2)
                    .minimumScaleFactor(0.6)
            }
            HStack(spacing: Space.s4) {
                if featured.reason == .new { Badge(String(localized: "New"), tone: .accent) }
                Text(FeaturedText.facts(featured)).textStyle(.body, weight: 500).foregroundStyle(Color.fh.fgMuted)
            }
            if let overview = featured.overview, !overview.isEmpty {
                Text(overview)
                    .textStyle(.body)
                    .foregroundStyle(Color.fh.fgMuted)
                    .lineLimit(3)
                    .frame(maxWidth: 1000, alignment: .leading)
            }
            HStack(spacing: Space.s6) {
                Button {
                    onPlay(featured)
                } label: {
                    Label(FeaturedText.playLabel(featured), systemImage: "play.fill")
                }
                .fhButton(.primary)
                .focused($focused, equals: .play)
                if item.isListable {
                    Button {
                        toggle(item)
                    } label: {
                        Label(listed ? "On My List" : "My List", systemImage: listed ? "checkmark" : "plus")
                    }
                    .fhButton(.secondary)
                    .focused($focused, equals: .list)
                }
                Button("Details") { onOpen(item) }
                    .fhButton(.ghost)
                    .focused($focused, equals: .details)
            }
            .padding(.top, Space.s4)
            .focusSection()
            // Down from the tab bar lands on Play.
            .defaultFocus($focused, .play, priority: .userInitiated)
            .onMoveCommand { direction in page(direction) }
            .onChange(of: focused) { focusMovedAt = .now }
            if let listFailure {
                Text(listFailure).textStyle(.caption).foregroundStyle(Color.fh.danger)
            }
        }
        .padding(.horizontal, Space.s24)
        .padding(.bottom, Space.s16)
    }

    private var indicator: some View {
        HStack(spacing: Space.s3) {
            ForEach(Array(items.enumerated()), id: \.element.id) { offset, _ in
                Capsule()
                    .fill(offset == index ? Color.fh.fg : Color.fh.fgSubtle.opacity(0.6))
                    .frame(width: offset == index ? 36 : 10, height: 10)
            }
        }
        .accessibilityElement()
        .accessibilityLabel(Text("Suggestion \(index + 1) of \(items.count)"))
    }

    /// Left on the first button and right on the last turn the page.
    private func page(_ direction: MoveCommandDirection) {
        guard items.count > 1, Date.now.timeIntervalSince(focusMovedAt) > 0.25 else { return }
        switch direction {
        case .left where focused == .play:
            index = (index - 1 + items.count) % items.count
            keepFocus(on: .play)
        case .right where focused == .details:
            index = (index + 1) % items.count
            keepFocus(on: .details)
        default:
            break
        }
    }

    /// The new page's buttons replace the old ones, and the focus engine puts the focus on
    /// the first; once they are on screen it goes back to the button the remote was on.
    private func keepFocus(on action: Action) {
        Task {
            try? await Task.sleep(for: .milliseconds(80))
            focused = action
        }
    }

    /// The next suggestion every 9 seconds while the remote is elsewhere.
    private func rotate() async {
        guard items.count > 1, !reduceMotion else { return }
        while !Task.isCancelled {
            // Opening a page cancels this: stop without turning the page.
            do { try await Task.sleep(for: .seconds(9)) } catch { return }
            if focused == nil { index = (index + 1) % items.count }
        }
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

    static let titleFont = Font(MonaSans.uiFont(size: 92, weight: 650, width: 125) as CTFont)
}
