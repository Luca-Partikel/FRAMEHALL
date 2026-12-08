import FramehallKit
import FramehallUI
import SwiftUI

/// One library at a time as a grid of posters; the libraries sit as buttons above it.
struct TVLibraryView: View {
    let model: AppModel
    @Environment(HomeFeed.self) private var feed
    @State private var library: String?
    @State private var items: [MediaItem] = []
    @State private var cursor: String?
    @State private var loading = false
    @State private var failure: String?
    /// True once the newest load finished, so the empty text never shows before the first answer.
    @State private var loaded = false

    private var libraries: [Library] { feed.libraries.filter { $0.kind == .movies || $0.kind == .shows || $0.kind == .videos } }

    var body: some View {
        TVPosterGrid(model: model, items: items, onEnd: loadMore) {
            VStack(alignment: .leading, spacing: Space.s6) {
                if libraries.count > 1 {
                    HStack(spacing: Space.s4) {
                        ForEach(libraries) { entry in
                            Button(entry.name) { library = entry.id }
                                .fhButton(entry.id == library ? .primary : .ghost, size: .small)
                        }
                    }
                    .focusSection()
                }
                if let failure { Text(failure).textStyle(.body).foregroundStyle(Color.fh.danger) }
                if loaded, !loading, items.isEmpty, failure == nil {
                    Text("Nothing in this library for this profile yet.").textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                }
            }
        }
        .task {
            if feed.libraries.isEmpty { await feed.refresh() }
            if library == nil { library = libraries.first?.id }
        }
        .task(id: library) { await reload() }
    }

    private func reload() async {
        guard let library else { return }
        loaded = false
        loading = true
        defer { loading = false }
        do throws(FramehallError) {
            let page = try await model.loadItems(libraryID: library, sort: .recentlyAdded)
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
            guard let page = try? await model.loadItems(libraryID: library, sort: .recentlyAdded, cursor: cursor) else { return }
            items += page.items.filter { new in !items.contains { $0.id == new.id } }
            self.cursor = page.nextCursor
        }
    }
}

struct TVMyListView: View {
    let model: AppModel
    @Environment(HomeFeed.self) private var feed

    var body: some View {
        TVPosterGrid(model: model, items: feed.watchlist, onEnd: {}) {
            VStack(alignment: .leading, spacing: Space.s4) {
                Text("My List").textStyle(.title1, weight: 600).foregroundStyle(Color.fh.fg)
                if feed.watchlist.isEmpty {
                    Text("Add films and series with \u{201C}My List\u{201D} on their page, and they wait here for you.")
                        .textStyle(.body)
                        .foregroundStyle(Color.fh.fgMuted)
                }
            }
        }
        .task { await feed.refresh() }
    }
}

/// Search on the TV: the system keyboard on top, films and series as covers before anything
/// is typed, then titles, people, a year or genre, and similar titles when the searched one
/// isn't on the server.
struct TVSearchView: View {
    let model: AppModel
    @State private var search: SearchController
    @State private var query = ""
    @State private var opened: MediaItem?
    @State private var person: PersonMatch?

    init(model: AppModel) {
        self.model = model
        _search = State(initialValue: SearchController(model: model))
    }

    private var trimmed: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: Space.s12) {
                if trimmed.isEmpty {
                    TVCoverSection(model: model, title: String(localized: "Films and series"), items: search.browse, onOpen: { opened = $0 }) {
                        Task { await search.loadMoreBrowse() }
                    }
                } else if let failure = search.failure {
                    Notice(.danger, message: Messages.text(for: failure))
                } else if let results = search.results, results.q == trimmed || !search.isSearching {
                    if results.isEmpty {
                        Text("Nothing for \u{201C}\(results.q)\u{201D} on this server. Try a person's name, a year like 1999 or a decade like 90s.")
                            .textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                    }
                    if !results.people.isEmpty {
                        TVPeopleRow(people: results.people) { person = $0 }
                    }
                    ForEach(results.sections) { section in
                        TVCoverSection(
                            model: model, title: section.title, detail: section.detail, items: section.items,
                            captions: section.captions, onOpen: { opened = $0 })
                    }
                } else {
                    LoadingLabel(String(localized: "Searching"))
                }
            }
            // Six covers a row fill the screen inside the TV's safe area, centred.
            .frame(width: TVPosterLayout.width, alignment: .leading)
            .padding(.vertical, Space.s8)
        }
        .scrollClipDisabled()
        .background(Color.fh.canvas.ignoresSafeArea())
        .searchable(text: $query, prompt: Text("Films, series, people, years"))
        .onSubmit(of: .search) { Task { await search.submit(query) } }
        .task { await search.loadBrowse() }
        .task(id: query) { await search.run(query, pause: .milliseconds(300)) }
        .navigationDestination(item: $opened) { item in
            TVItemDetailView(model: model, item: item)
        }
        .navigationDestination(item: $person) { person in
            TVPersonView(model: model, person: person)
        }
    }
}

/// The poster grid of the TV's library, search and person pages: six covers of 250 a row.
enum TVPosterLayout {
    static let count = 6
    static let cover: CGFloat = 250
    static let spacing = Space.s10
    static let columns = Array(repeating: GridItem(.fixed(cover), spacing: spacing, alignment: .top), count: count)
    /// 1700: within the 1760 between the TV's safe-area insets, so both sides keep the same margin.
    static let width = CGFloat(count) * cover + CGFloat(count - 1) * spacing
}

/// A titled block of covers, six a row; an optional line under a cover says why it's there.
struct TVCoverSection: View {
    let model: AppModel
    let title: String
    var detail: String?
    let items: [MediaItem]
    var captions: [String: String] = [:]
    let onOpen: (MediaItem) -> Void
    var onEnd: (() -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s6) {
            VStack(alignment: .leading, spacing: Space.s2) {
                Text(title).textStyle(.title3, weight: 600).foregroundStyle(Color.fh.fg)
                if let detail {
                    Text(detail).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                }
            }
            LazyVGrid(
                columns: TVPosterLayout.columns,
                alignment: .leading, spacing: Space.s12
            ) {
                ForEach(items) { item in
                    Button {
                        onOpen(item)
                    } label: {
                        VStack(alignment: .leading, spacing: Space.s3) {
                            MediaCard(model: model, item: item, shape: .poster, width: 250, captioned: false)
                            if let caption = captions[item.id] {
                                Text(caption).textStyle(.caption).foregroundStyle(Color.fh.fgMuted).lineLimit(2)
                            }
                        }
                    }
                    .buttonStyle(MediaCardButtonStyle())
                    .onAppear { if item.id == items.last?.id { onEnd?() } }
                }
            }
        }
        .focusSection()
    }
}

/// People whose name matches, as round portraits with their role.
struct TVPeopleRow: View {
    let people: [PersonMatch]
    let onOpen: (PersonMatch) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s6) {
            Text("People").textStyle(.title3, weight: 600).foregroundStyle(Color.fh.fg)
            ScrollView(.horizontal) {
                HStack(alignment: .top, spacing: Space.s10) {
                    ForEach(people) { person in
                        Button {
                            onOpen(person)
                        } label: {
                            VStack(spacing: Space.s3) {
                                Text(PersonText.initials(person.name))
                                    .font(.system(size: 52, weight: .semibold))
                                    .foregroundStyle(Color.fh.fg)
                                    .frame(width: 180, height: 180)
                                    .background(Circle().fill(Color.fh.surfaceOverlay))
                                Text(person.name).textStyle(.body, weight: 600).foregroundStyle(Color.fh.fg).lineLimit(1)
                                Text(PersonText.role(person)).textStyle(.caption).foregroundStyle(Color.fh.fgMuted)
                            }
                            .frame(width: 240)
                        }
                        .buttonStyle(MediaCardButtonStyle())
                        .accessibilityLabel(Text("\(person.name), \(PersonText.role(person))"))
                    }
                }
                .padding(.vertical, Space.s4)
            }
            .scrollClipDisabled()
        }
        .focusSection()
    }
}

/// One person's films and series on this server, by what they did; the full page loads
/// from the server when the person came from search.
struct TVPersonView: View {
    let model: AppModel
    let person: PersonMatch
    @State private var page: PersonMatch?
    @State private var opened: MediaItem?

    private var shown: PersonMatch { page ?? person }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.s10) {
                HStack(spacing: Space.s6) {
                    PersonPortrait(model: model, name: shown.name, path: shown.image, size: 160)
                    VStack(alignment: .leading, spacing: Space.s2) {
                        Text(shown.name).textStyle(.display3).foregroundStyle(Color.fh.fg)
                        Text(PersonText.summary(shown)).textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                    }
                }
                ForEach(shown.roleSections) { section in
                    TVCoverSection(
                        model: model, title: PersonText.sectionTitle(section.role), items: section.items,
                        captions: section.role == .cast ? PersonText.characters(shown, section.items) : [:],
                        onOpen: { opened = $0 })
                }
            }
            // Six covers a row fill the screen inside the TV's safe area, centred.
            .frame(width: TVPosterLayout.width, alignment: .leading)
            .padding(.vertical, Space.s8)
        }
        .scrollClipDisabled()
        .background(Color.fh.canvas.ignoresSafeArea())
        .navigationDestination(item: $opened) { item in
            TVItemDetailView(model: model, item: item)
        }
        .task(id: person.id) {
            guard person.credits == nil, let loaded = try? await model.loadPerson(person.id) else { return }
            page = loaded
        }
    }
}

/// Six posters a row on the TV; each opens its page.
struct TVPosterGrid<Header: View>: View {
    let model: AppModel
    let items: [MediaItem]
    let onEnd: () -> Void
    let header: Header
    @State private var opened: MediaItem?

    init(model: AppModel, items: [MediaItem], onEnd: @escaping () -> Void, @ViewBuilder header: () -> Header) {
        self.model = model
        self.items = items
        self.onEnd = onEnd
        self.header = header()
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.s8) {
                header
                LazyVGrid(
                    columns: TVPosterLayout.columns,
                    alignment: .leading, spacing: Space.s12
                ) {
                    ForEach(items) { item in
                        Button {
                            opened = item
                        } label: {
                            MediaCard(model: model, item: item, shape: .poster, width: 250, captioned: false)
                        }
                        .buttonStyle(MediaCardButtonStyle())
                        .onAppear { if item.id == items.last?.id { onEnd() } }
                    }
                }
            }
            // Six covers a row fill the screen inside the TV's safe area, centred.
            .frame(width: TVPosterLayout.width, alignment: .leading)
            .padding(.vertical, Space.s8)
        }
        .scrollClipDisabled()
        .background(Color.fh.canvas.ignoresSafeArea())
        .navigationDestination(item: $opened) { item in
            TVItemDetailView(model: model, item: item)
        }
    }
}
