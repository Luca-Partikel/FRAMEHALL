import FramehallKit
import FramehallUI
import SwiftUI
import UIKit

/// The signed-in app: home, the libraries, "My List", downloads and search. Settings and
/// profiles live behind the profile picture in the top bar, as on streaming services.
///
/// The tabs sit at the bottom on every size: the system's bar on iPhone, our own on iPad
/// (whose system bar sits at the top). An iPhone keeps its bar when turned sideways: a large
/// iPhone is "regular" wide then, and swapping the tabs would rebuild every screen and close
/// the player.
struct MainView: View {
    let model: AppModel
    @State private var tab: AppTab = .home
    @State private var feed: HomeFeed
    @State private var showsSettings = false
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass

    enum AppTab: Hashable, CaseIterable {
        case home, library, list, downloads, search

        var title: String {
            switch self {
            case .home: String(localized: "Home")
            case .library: String(localized: "Library")
            case .list: String(localized: "My List")
            case .downloads: String(localized: "Downloads")
            case .search: String(localized: "Search")
            }
        }

        var systemImage: String {
            switch self {
            case .home: "house"
            case .library: "film.stack"
            case .list: "bookmark"
            case .downloads: "arrow.down.circle"
            case .search: "magnifyingglass"
            }
        }
    }

    init(model: AppModel) {
        self.model = model
        _feed = State(initialValue: HomeFeed(model: model))
    }

    var body: some View {
        Group {
            if horizontalSizeClass == .regular && UIDevice.current.userInterfaceIdiom != .phone {
                PadTabs(selection: $tab) { content(for: $0) }
            } else {
                phoneTabs
            }
        }
        .environment(feed)
        .sheet(isPresented: $showsSettings) {
            NavigationStack {
                SettingsView(model: model)
                    .toolbar {
                        ToolbarItem(placement: .confirmationAction) {
                            Button("Done") { showsSettings = false }
                        }
                    }
            }
            .presentationSizing(.page)
        }
    }

    @ViewBuilder
    private func content(for tab: AppTab) -> some View {
        switch tab {
        case .home: NavigationStack { HomeView(model: model, tab: $tab) { showsSettings = true } }
        case .library: NavigationStack { LibraryView(model: model) }
        case .list: NavigationStack { MyListView(model: model) }
        case .downloads: DownloadsView(model: model)
        case .search: NavigationStack { SearchView(model: model) }
        }
    }

    private var phoneTabs: some View {
        TabView(selection: $tab) {
            Tab("Home", systemImage: "house", value: AppTab.home) {
                NavigationStack {
                    HomeView(model: model, tab: $tab) { showsSettings = true }
                }
            }
            Tab("Library", systemImage: "film.stack", value: AppTab.library) {
                NavigationStack { LibraryView(model: model) }
            }
            Tab("My List", systemImage: "bookmark", value: AppTab.list) {
                NavigationStack { MyListView(model: model) }
            }
            Tab("Downloads", systemImage: "arrow.down.circle", value: AppTab.downloads) {
                DownloadsView(model: model)
            }
            Tab(value: AppTab.search, role: .search) {
                NavigationStack { SearchView(model: model) }
            }
        }
    }
}

/// iPad: the tabs in a bar at the bottom. Every tab keeps its place and navigation while
/// another one shows; a tab is built the first time it opens.
struct PadTabs<Content: View>: View {
    @Binding var selection: MainView.AppTab
    @ViewBuilder let content: (MainView.AppTab) -> Content
    @State private var opened: Set<MainView.AppTab> = [.home]

    var body: some View {
        ZStack {
            ForEach(MainView.AppTab.allCases, id: \.self) { tab in
                if opened.contains(tab) {
                    content(tab)
                        .opacity(selection == tab ? 1 : 0)
                        .allowsHitTesting(selection == tab)
                        .accessibilityHidden(selection != tab)
                }
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            PadTabBar(selection: $selection)
                .padding(.bottom, Space.s2)
        }
        .onChange(of: selection, initial: true) { _, tab in opened.insert(tab) }
    }
}

/// One row of tabs on a solid surface: icon over label, the current one in the accent.
struct PadTabBar: View {
    @Binding var selection: MainView.AppTab

    var body: some View {
        HStack(spacing: Space.s1) {
            ForEach(MainView.AppTab.allCases, id: \.self) { tab in
                let selected = selection == tab
                Button {
                    selection = tab
                } label: {
                    VStack(spacing: 3) {
                        Image(systemName: selected && tab != .search ? "\(tab.systemImage).fill" : tab.systemImage)
                            .font(.system(size: 19, weight: .semibold))
                            .frame(height: 24)
                        Text(tab.title).textStyle(.caption, weight: 600)
                    }
                    .foregroundStyle(selected ? Color.fh.accent : Color.fh.fgMuted)
                    .frame(width: 96, height: 54)
                    .background(
                        Capsule().fill(selected ? Color.fh.surfaceOverlay : Color.clear)
                    )
                    .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selected ? [.isSelected] : [])
                .hoverEffect(.highlight)
            }
        }
        .padding(Space.s1)
        .background(Capsule().fill(Color.fh.surfaceRaised))
        .overlay(Capsule().strokeBorder(Color.fh.line, lineWidth: 1))
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Text("Tabs"))
    }
}

/// Home: the featured hero at the top, then "My List", continue watching, next up and
/// what's new in each library. The top bar fades in over the picture as the page scrolls.
struct HomeView: View {
    let model: AppModel
    @Binding var tab: MainView.AppTab
    let onSettings: () -> Void
    @Environment(HomeFeed.self) private var feed
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @State private var scrolled: CGFloat = 0
    @State private var opened: MediaItem?
    @State private var playing: PlayRequest?
    @State private var playFailure: String?
    @State private var showsManage = false

    var body: some View {
        // The reader keeps the safe area, so the top bar sits below the status bar while the
        // scroll view alone runs the hero up under it.
        GeometryReader { proxy in
            let regular = horizontalSizeClass == .regular && proxy.size.width >= 700
            let gutter = regular ? max(Space.s10, proxy.size.width * 0.05) : Space.s4 + Space.s1
            let screen = CGSize(width: proxy.size.width, height: proxy.size.height + proxy.safeAreaInsets.top)
            ZStack(alignment: .top) {
                ScrollView {
                    VStack(alignment: .leading, spacing: regular ? Space.s10 : Space.s8) {
                        FeaturedHero(
                            model: model, items: feed.featured, regular: regular, gutter: gutter,
                            placeholderTitle: model.server?.name ?? "FRAMEHALL",
                            onPlay: { play($0.item) }, onOpen: { opened = $0 }
                        ) {
                            HallBackdrop(
                                Image("IntroLandscapeLast"), still: .landscape,
                                door: UnitPoint(x: regular ? 0.72 : 0.62, y: 0.42), scrim: .none)
                        }
                        .frame(height: heroHeight(screen, regular: regular))
                        if let playFailure {
                            Notice(.danger, message: playFailure).padding(.horizontal, gutter)
                        }
                        content(width: proxy.size.width, regular: regular, gutter: gutter)
                    }
                    .padding(.bottom, Space.s12)
                }
                .scrollIndicators(.hidden)
                .onScrollGeometryChange(for: CGFloat.self) { geometry in
                    geometry.contentOffset.y + geometry.contentInsets.top
                } action: { _, offset in
                    scrolled = offset
                }
                .refreshable { await feed.refresh() }
                .ignoresSafeArea(edges: .top)
                topBar(regular: regular, gutter: gutter)
            }
        }
        .background(Color.fh.canvas.ignoresSafeArea())
        .toolbar(.hidden, for: .navigationBar)
        .task(id: model.activeProfile?.id) { await feed.refresh() }
        .navigationDestination(item: $opened) { item in
            ItemDetailView(model: model, item: item)
        }
        .fullScreenCover(item: $playing, onDismiss: { Task { await feed.refresh() } }) { request in
            StreamPlayback(model: model, item: request.item, title: request.title, startAt: request.startAt) {
                playing = nil
            }
        }
        .sheet(isPresented: $showsManage) {
            ManageProfilesSheet(model: model) { showsManage = false }
        }
    }

    private func heroHeight(_ size: CGSize, regular: Bool) -> CGFloat {
        regular ? min(max(460, size.height * 0.62), 760) : max(480, size.height * 0.68)
    }

    // MARK: Top bar

    /// The mark, search and the profile picture; a solid bar once the hero has scrolled away.
    private func topBar(regular: Bool, gutter: CGFloat) -> some View {
        let solid = min(1, max(0, (scrolled - 80) / 160))
        return HStack(spacing: Space.s2) {
            Wordmark(size: .regular, markOnly: !regular)
            Spacer(minLength: Space.s4)
            Button {
                tab = .search
            } label: {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 19, weight: .semibold))
                    .foregroundStyle(Color.fh.fg)
                    .frame(width: 44, height: 44)
                    .contentShape(Rectangle())
            }
            .accessibilityLabel(Text("Search"))
            ProfileMenu(model: model, showsName: regular, onManage: { showsManage = true }, onSettings: onSettings)
        }
        .padding(.horizontal, gutter - Space.s1)
        .frame(height: 52)
        .background(alignment: .bottom) {
            Color.fh.canvas.opacity(solid)
                .ignoresSafeArea(edges: .top)
                .overlay(alignment: .bottom) { Color.fh.line.frame(height: 1).opacity(solid) }
        }
    }

    // MARK: Rows

    @ViewBuilder
    private func content(width: CGFloat, regular: Bool, gutter: CGFloat) -> some View {
        switch feed.load {
        case .loading:
            LoadingLabel(String(localized: "Loading your home")).padding(.horizontal, gutter)
        case .failed(let message):
            StatePanel(systemImage: "wifi.exclamationmark", tone: .warning, title: String(localized: "Home didn't load"), message: message) {
                Button("Try again") { Task { await feed.refresh() } }.fhButton(.secondary)
            }
            .frame(maxWidth: 720)
            .padding(.horizontal, gutter)
        case .loaded where feed.rows.isEmpty:
            StatePanel(
                systemImage: "film.stack", title: String(localized: "Nothing to watch yet"),
                message: model.server.map {
                    String(localized: "\($0.name) has no films or series for this profile yet. Once a library is added and scanned in Studio, they appear here.")
                } ?? String(localized: "This server has no films or series for this profile yet. Once a library is added and scanned in Studio, they appear here.")
            )
            .frame(maxWidth: 720)
            .padding(.horizontal, gutter)
        case .loaded:
            ForEach(feed.rows) { row in
                MediaRow(
                    row.title, items: row.items, model: model, shape: row.content == .posters ? .poster : .wide,
                    cardWidth: cardWidth(row.content, width: width, regular: regular), leading: gutter,
                    showTitle: { feed.showTitle(for: $0) }, onOpen: { opened = $0 },
                    onPlay: row.id == "continue" || row.id == "next" ? { play($0) } : nil)
            }
        }
    }

    private func cardWidth(_ content: HomeFeed.Row.Content, width: CGFloat, regular: Bool) -> CGFloat {
        switch content {
        case .posters: regular ? min(200, max(150, width / 8)) : 118
        case .wide: regular ? min(380, max(280, width / 4)) : 248
        }
    }

    private func play(_ item: MediaItem) {
        playFailure = nil
        Task {
            do throws(FramehallError) {
                playing = try await PlayRequest.make(model: model, for: item, showTitle: feed.showTitle(for: item))
            } catch {
                playFailure = Messages.text(for: error)
            }
        }
    }
}
