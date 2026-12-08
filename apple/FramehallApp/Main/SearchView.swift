import FramehallKit
import FramehallUI
import SwiftUI

/// Search: a wide field at the top, films and series as covers before anything is typed,
/// then titles, people, a year or genre, and similar titles when the searched one isn't on
/// the server.
struct SearchView: View {
    let model: AppModel
    @State private var search: SearchController
    @State private var query = ""
    @State private var opened: MediaItem?
    @State private var person: PersonMatch?
    @FocusState private var fieldFocused: Bool
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass

    init(model: AppModel) {
        self.model = model
        _search = State(initialValue: SearchController(model: model))
    }

    private var trimmed: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        GeometryReader { proxy in
            let regular = horizontalSizeClass == .regular && proxy.size.width >= 700
            let gutter = regular ? max(Space.s10, proxy.size.width * 0.05) : Space.s4 + Space.s1
            let width = proxy.size.width - 2 * gutter
            ScrollView {
                LazyVStack(alignment: .leading, spacing: regular ? Space.s10 : Space.s8) {
                    if trimmed.isEmpty {
                        browse(width: width, regular: regular)
                    } else {
                        results(width: width, regular: regular)
                    }
                }
                .padding(.horizontal, gutter)
                .padding(.top, Space.s4)
                .padding(.bottom, Space.s12)
            }
            .scrollDismissesKeyboard(.immediately)
            .safeAreaInset(edge: .top, spacing: 0) {
                SearchField(text: $query, focused: $fieldFocused, large: regular) {
                    Task { await search.submit(query) }
                }
                .frame(maxWidth: regular ? 720 : .infinity, alignment: .leading)
                .padding(.horizontal, gutter)
                .padding(.top, Space.s2)
                .padding(.bottom, Space.s3)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.fh.canvas)
            }
        }
        .background(Color.fh.canvas)
        .toolbar(.hidden, for: .navigationBar)
        .task { await search.loadBrowse() }
        .task(id: query) { await search.run(query) }
        .navigationDestination(item: $opened) { item in
            ItemDetailView(model: model, item: item)
        }
        .navigationDestination(item: $person) { person in
            PersonView(model: model, person: person)
        }
    }

    // MARK: Before typing

    @ViewBuilder
    private func browse(width: CGFloat, regular: Bool) -> some View {
        VStack(alignment: .leading, spacing: Space.s4) {
            Text("Films and series").textStyle(.title3, weight: 600).foregroundStyle(Color.fh.fg)
                .accessibilityAddTraits(.isHeader)
            if let failure = search.browseFailure, search.browse.isEmpty {
                Notice(.danger, message: Messages.text(for: failure))
            } else if search.browse.isEmpty {
                LoadingLabel(String(localized: "Loading films and series"))
            }
            CoverGrid(model: model, items: search.browse, width: width, regular: regular, onOpen: { opened = $0 }) {
                Task { await search.loadMoreBrowse() }
            }
        }
    }

    // MARK: While typing

    @ViewBuilder
    private func results(width: CGFloat, regular: Bool) -> some View {
        if let failure = search.failure {
            Notice(.danger, message: Messages.text(for: failure))
        } else if let results = search.results, results.q == trimmed || !search.isSearching {
            if results.isEmpty {
                VStack(alignment: .leading, spacing: Space.s2) {
                    Text("Nothing for \u{201C}\(results.q)\u{201D} on this server.")
                        .textStyle(.body, weight: 600).foregroundStyle(Color.fh.fg)
                    Text("Try a person's name, a year like 1999 or a decade like 90s.")
                        .textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                }
            }
            if !results.people.isEmpty {
                PeopleRow(people: results.people) { person = $0 }
            }
            ForEach(results.sections) { section in
                VStack(alignment: .leading, spacing: Space.s4) {
                    VStack(alignment: .leading, spacing: Space.s1) {
                        Text(section.title).textStyle(.title3, weight: 600).foregroundStyle(Color.fh.fg)
                            .accessibilityAddTraits(.isHeader)
                        if let detail = section.detail {
                            Text(detail).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                        }
                    }
                    CoverGrid(
                        model: model, items: section.items, width: width, regular: regular, captions: section.captions,
                        onOpen: { opened = $0 })
                }
            }
        } else {
            LoadingLabel(String(localized: "Searching"))
        }
    }
}

/// The field: one line, wide, with a clear button. Return asks the server to look further.
struct SearchField: View {
    @Binding var text: String
    var focused: FocusState<Bool>.Binding
    let large: Bool
    let onSubmit: () -> Void

    var body: some View {
        HStack(spacing: Space.s3) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: large ? 19 : 17, weight: .semibold))
                .foregroundStyle(Color.fh.fgMuted)
                .accessibilityHidden(true)
            TextField(
                "Search", text: $text,
                prompt: Text("Films, series, people, years").foregroundStyle(Color.fh.fgSubtle)
            )
            .textStyle(large ? .bodyLarge : .body)
            .foregroundStyle(Color.fh.fg)
            .focused(focused)
            .submitLabel(.search)
            .autocorrectionDisabled()
            .textInputAutocapitalization(.never)
            .onSubmit(onSubmit)
            if !text.isEmpty {
                Button {
                    text = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 17))
                        .foregroundStyle(Color.fh.fgSubtle)
                        .frame(width: 32, height: 32)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(Text("Clear search"))
            }
        }
        .padding(.horizontal, Space.s4)
        .frame(height: large ? 52 : 46)
        .background(
            RoundedRectangle(cornerRadius: DesignTokens.Radius.md.value, style: .continuous).fill(Color.fh.surfaceRaised)
        )
        .overlay(
            RoundedRectangle(cornerRadius: DesignTokens.Radius.md.value, style: .continuous)
                .strokeBorder(focused.wrappedValue ? Color.fh.focus : Color.fh.line, lineWidth: focused.wrappedValue ? 2 : 1)
        )
        .contentShape(Rectangle())
        .onTapGesture { focused.wrappedValue = true }
    }
}

/// Covers in as many columns as fit `width`; an optional line under a cover says why it's
/// there ("Same director: …").
struct CoverGrid: View {
    let model: AppModel
    let items: [MediaItem]
    let width: CGFloat
    let regular: Bool
    var captions: [String: String] = [:]
    let onOpen: (MediaItem) -> Void
    var onEnd: (() -> Void)?

    var body: some View {
        let minimum: CGFloat = regular ? 160 : 104
        let columns = max(2, Int((width + Space.s4) / (minimum + Space.s4)))
        let cover = (width - CGFloat(columns - 1) * Space.s4) / CGFloat(columns)
        LazyVGrid(
            columns: Array(repeating: GridItem(.fixed(cover), spacing: Space.s4, alignment: .top), count: columns),
            alignment: .leading, spacing: Space.s4
        ) {
            ForEach(items) { item in
                Button {
                    onOpen(item)
                } label: {
                    VStack(alignment: .leading, spacing: Space.s2) {
                        MediaCard(model: model, item: item, shape: .poster, width: cover, captioned: false)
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
}

/// People whose name matches, as round portraits with their role.
struct PeopleRow: View {
    let people: [PersonMatch]
    let onOpen: (PersonMatch) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s4) {
            Text("People").textStyle(.title3, weight: 600).foregroundStyle(Color.fh.fg)
                .accessibilityAddTraits(.isHeader)
            ScrollView(.horizontal) {
                HStack(alignment: .top, spacing: Space.s4) {
                    ForEach(people) { person in
                        Button {
                            onOpen(person)
                        } label: {
                            VStack(spacing: Space.s2) {
                                Text(PersonText.initials(person.name))
                                    .font(.system(size: 26, weight: .semibold))
                                    .foregroundStyle(Color.fh.fg)
                                    .frame(width: 84, height: 84)
                                    .background(Circle().fill(Color.fh.surfaceOverlay))
                                    .overlay(Circle().strokeBorder(Color.fh.line, lineWidth: 1))
                                Text(person.name).textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg)
                                    .lineLimit(2).multilineTextAlignment(.center)
                                Text(PersonText.role(person)).textStyle(.caption).foregroundStyle(Color.fh.fgMuted)
                            }
                            .frame(width: 112)
                        }
                        .buttonStyle(.plain)
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel(Text("\(person.name), \(PersonText.role(person))"))
                        .accessibilityAddTraits(.isButton)
                    }
                }
            }
            .scrollIndicators(.hidden)
        }
    }
}

/// One person's films and series on this server, by what they did; the full page loads
/// from the server when the person came from search.
struct PersonView: View {
    let model: AppModel
    let person: PersonMatch
    @State private var page: PersonMatch?
    @State private var opened: MediaItem?
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass

    private var shown: PersonMatch { page ?? person }

    var body: some View {
        GeometryReader { proxy in
            let regular = horizontalSizeClass == .regular && proxy.size.width >= 700
            let gutter = regular ? max(Space.s10, proxy.size.width * 0.05) : Space.s4 + Space.s1
            ScrollView {
                VStack(alignment: .leading, spacing: Space.s8) {
                    HStack(spacing: Space.s4) {
                        PersonPortrait(model: model, name: shown.name, path: shown.image, size: regular ? 96 : 72)
                        VStack(alignment: .leading, spacing: Space.s1) {
                            Text(shown.name).textStyle(.title1, weight: 650).foregroundStyle(Color.fh.fg)
                                .accessibilityAddTraits(.isHeader)
                            Text(PersonText.summary(shown)).textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                        }
                    }
                    ForEach(shown.roleSections) { section in
                        VStack(alignment: .leading, spacing: Space.s3) {
                            Text(PersonText.sectionTitle(section.role)).textStyle(.title3, weight: 600)
                                .foregroundStyle(Color.fh.fg)
                                .accessibilityAddTraits(.isHeader)
                            CoverGrid(
                                model: model, items: section.items, width: proxy.size.width - 2 * gutter, regular: regular,
                                captions: section.role == .cast ? PersonText.characters(shown, section.items) : [:],
                                onOpen: { opened = $0 })
                        }
                    }
                }
                .padding(.horizontal, gutter)
                .padding(.vertical, Space.s6)
            }
        }
        .background(Color.fh.canvas)
        .navigationTitle(shown.name)
        .navigationBarTitleDisplayMode(.inline)
        .navigationDestination(item: $opened) { item in
            ItemDetailView(model: model, item: item)
        }
        .task(id: person.id) {
            guard person.credits == nil, let loaded = try? await model.loadPerson(person.id) else { return }
            withAnimation(.fh(.base)) { page = loaded }
        }
    }
}
