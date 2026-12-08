import Foundation
import Observation

/// The search screen of both apps: films and series as covers before anything is typed,
/// then titles, people, a year or genre, and suggestions while typing.
///
/// Quick results come after a short pause in typing; the lookup at the server's metadata
/// provider (`suggest`) only after a longer pause or on submit, never per keystroke.
@MainActor
@Observable
public final class SearchController {
    public private(set) var browse: [MediaItem] = []
    public private(set) var browseFailure: FramehallError?
    public private(set) var results: SearchResults?
    public private(set) var isSearching = false
    public private(set) var failure: FramehallError?

    @ObservationIgnored private var browseCursor: String?
    @ObservationIgnored private var browseComplete = false
    @ObservationIgnored private var loadingBrowse = false
    private let model: AppModel

    public init(model: AppModel) {
        self.model = model
    }

    /// The first page of covers, once.
    public func loadBrowse() async {
        guard browse.isEmpty, !browseComplete else { return }
        await loadMoreBrowse()
    }

    /// The next page of covers, when the last one scrolls in.
    public func loadMoreBrowse() async {
        guard !loadingBrowse, !browseComplete else { return }
        loadingBrowse = true
        defer { loadingBrowse = false }
        do throws(FramehallError) {
            let page = try await model.loadBrowse(cursor: browseCursor)
            let known = Set(browse.map(\.id))
            let fresh = page.items.filter { !known.contains($0.id) }
            browse += fresh
            browseCursor = page.nextCursor
            browseComplete = page.nextCursor == nil
            browseFailure = nil
        } catch {
            browseFailure = error
        }
    }

    /// One search for the typed text. Call it from `.task(id: text)`: typing again cancels it.
    public func run(
        _ text: String, pause: Duration = .milliseconds(250), suggestAfter: Duration = .milliseconds(600)
    ) async {
        let query = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty else {
            results = nil
            failure = nil
            isSearching = false
            return
        }
        try? await Task.sleep(for: pause)
        guard !Task.isCancelled else { return }
        isSearching = true
        do throws(FramehallError) {
            let found = try await model.search(query)
            guard !Task.isCancelled else { return }
            results = found
            failure = nil
            isSearching = false
        } catch {
            if !Task.isCancelled {
                failure = error
                isSearching = false
            }
            return
        }
        guard wantsSuggestions else { return }
        try? await Task.sleep(for: suggestAfter)
        guard !Task.isCancelled else { return }
        await suggest(query)
    }

    /// Return on the keyboard: suggestions now.
    public func submit(_ text: String) async {
        let query = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty, wantsSuggestions else { return }
        await suggest(query)
    }

    /// Few titles found, and the server can look further.
    private var wantsSuggestions: Bool {
        guard model.searchSuggests, let results else { return false }
        return results.items.count < 3 && results.suggestions?.lookedUp == nil
    }

    private func suggest(_ query: String) async {
        guard let found = try? await model.search(query, suggest: true), !Task.isCancelled,
            results?.q == query || results == nil
        else { return }
        results = found
    }
}
