import FramehallKit
import FramehallUI
import SwiftUI

/// The posters of one library at a time, sorted as the profile likes. Libraries switch with
/// a row of plain buttons at the top; more load as the grid scrolls.
struct LibraryView: View {
    let model: AppModel
    @Environment(HomeFeed.self) private var feed
    @State private var library: String?
    @State private var sort: ItemSort = .recentlyAdded
    @State private var items: [MediaItem] = []
    @State private var cursor: String?
    @State private var loading = false
    @State private var failure: String?
    /// True once the newest load finished, so the empty text never shows before the first answer.
    @State private var loaded = false

    private var libraries: [Library] { feed.libraries.filter { $0.kind == .movies || $0.kind == .shows || $0.kind == .videos } }

    var body: some View {
        PosterGrid(model: model, items: items, onEnd: loadMore) {
            VStack(alignment: .leading, spacing: Space.s4) {
                if libraries.count > 1 {
                    ScrollView(.horizontal) {
                        HStack(spacing: Space.s2) {
                            ForEach(libraries) { entry in
                                Button(entry.name) { library = entry.id }
                                    .fhButton(entry.id == library ? .primary : .secondary, size: .small)
                                    .accessibilityAddTraits(entry.id == library ? .isSelected : [])
                            }
                        }
                    }
                    .scrollIndicators(.hidden)
                }
                if let failure { Notice(.danger, message: failure) }
                if loaded, !loading, items.isEmpty, failure == nil {
                    Text("Nothing in this library for this profile yet.")
                        .textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                }
            }
        }
        .navigationTitle(libraries.first { $0.id == library }?.name ?? String(localized: "Library"))
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    Picker("Sort", selection: $sort) {
                        Text("Recently added").tag(ItemSort.recentlyAdded)
                        Text("Title").tag(ItemSort.title)
                        Text("Year").tag(ItemSort.year)
                        Text("Recently watched").tag(ItemSort.recentlyPlayed)
                    }
                } label: {
                    Label("Sort", systemImage: "arrow.up.arrow.down")
                }
            }
        }
        .task {
            if feed.libraries.isEmpty { await feed.refresh() }
            if library == nil { library = libraries.first?.id }
        }
        .task(id: "\(library ?? "")|\(sort.rawValue)") { await reload() }
        .refreshable { await reload() }
    }

    private func reload() async {
        guard let library else { return }
        loaded = false
        loading = true
        defer { loading = false }
        do throws(FramehallError) {
            let page = try await model.loadItems(libraryID: library, sort: sort)
            items = page.items
            cursor = page.nextCursor
            failure = nil
            loaded = true
        } catch {
            // A newer load took over (another library or order) and shows its own result.
            guard error != .cancelled else { return }
            failure = Messages.text(for: error)
            loaded = true
        }
    }

    private func loadMore() {
        guard let cursor, !loading, let library else { return }
        loading = true
        Task {
            defer { loading = false }
            guard let page = try? await model.loadItems(libraryID: library, sort: sort, cursor: cursor) else { return }
            items += page.items.filter { new in !items.contains { $0.id == new.id } }
            self.cursor = page.nextCursor
        }
    }
}

/// "My List": what the profile saved, newest first.
struct MyListView: View {
    let model: AppModel
    @Environment(HomeFeed.self) private var feed

    var body: some View {
        PosterGrid(model: model, items: feed.watchlist, onEnd: {}) {
            if feed.watchlist.isEmpty {
                Text("Add films and series with \u{201C}My List\u{201D} on their page, and they wait here for you.")
                    .textStyle(.body)
                    .foregroundStyle(Color.fh.fgMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .navigationTitle("My List")
        .task { await feed.refresh() }
        .refreshable { await feed.refresh() }
    }
}

/// Search across the profile's libraries by title.
/// Posters in as many columns as fit, with something above them; each opens its page.
struct PosterGrid<Header: View>: View {
    let model: AppModel
    let items: [MediaItem]
    let onEnd: () -> Void
    let header: Header
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @State private var opened: MediaItem?

    init(model: AppModel, items: [MediaItem], onEnd: @escaping () -> Void, @ViewBuilder header: () -> Header) {
        self.model = model
        self.items = items
        self.onEnd = onEnd
        self.header = header()
    }

    var body: some View {
        GeometryReader { proxy in
            let regular = horizontalSizeClass == .regular && proxy.size.width >= 700
            let gutter = regular ? max(Space.s10, proxy.size.width * 0.05) : Space.s4 + Space.s1
            let minimum: CGFloat = regular ? 160 : 104
            let columns = max(2, Int((proxy.size.width - 2 * gutter + Space.s4) / (minimum + Space.s4)))
            let width = (proxy.size.width - 2 * gutter - CGFloat(columns - 1) * Space.s4) / CGFloat(columns)
            ScrollView {
                VStack(alignment: .leading, spacing: Space.s6) {
                    header
                    LazyVGrid(
                        columns: Array(repeating: GridItem(.fixed(width), spacing: Space.s4, alignment: .top), count: columns),
                        alignment: .leading, spacing: Space.s6
                    ) {
                        ForEach(items) { item in
                            Button {
                                opened = item
                            } label: {
                                MediaCard(model: model, item: item, shape: .poster, width: width, captioned: false)
                            }
                            .buttonStyle(MediaCardButtonStyle())
                            .onAppear { if item.id == items.last?.id { onEnd() } }
                        }
                    }
                }
                .padding(.horizontal, gutter)
                .padding(.vertical, Space.s4)
            }
        }
        .background(Color.fh.canvas)
        .navigationDestination(item: $opened) { item in
            ItemDetailView(model: model, item: item)
        }
    }
}
