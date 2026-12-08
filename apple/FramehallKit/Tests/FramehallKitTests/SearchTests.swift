import Foundation
import Testing

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif

@testable import FramehallKit

struct SearchQueryTests {
    let now = Date(timeIntervalSince1970: 1_796_688_000)  // 2026-12-08

    @Test(arguments: [
        ("1999", 1999...1999), ("1990s", 1990...1999), ("90s", 1990...1999), ("'90s", 1990...1999),
        ("\u{2019}90s", 1990...1999), ("90er", 1990...1999), ("1990er", 1990...1999), ("2000s", 2000...2009),
        ("20s", 2020...2029), (" 2024 ", 2024...2024),
    ])
    func readsYearsAndDecades(text: String, years: ClosedRange<Int>) {
        #expect(SearchQuery.years(in: text, now: now) == years)
    }

    @Test(arguments: ["1234", "2100", "95s", "abcs", "Signal Hill", "", "19999", "3000s"])
    func leavesOtherTextAlone(text: String) {
        #expect(SearchQuery.years(in: text, now: now) == nil)
    }

    @Test func explainsSuggestions() {
        #expect(Suggestion.Because(kind: .person, role: .director, name: "Ilse Marten").text == "Same director: Ilse Marten")
        #expect(Suggestion.Because(kind: .person, role: .cast, name: "Ben Asari").text == "With Ben Asari")
        #expect(Suggestion.Because(kind: .genre, name: "Drama").text == "Also Drama")
        #expect(Suggestion.Because(kind: .spelling).text == nil)
        #expect(Suggestion.Because(kind: .keyword, name: "time travel").text == "Also about time travel")
        #expect(Suggestion.Because(kind: .year).text(year: 2019) == "Also from 2019")
        #expect(Suggestion.Because(kind: .sameTitle).text == nil)
    }

    @Test func showsALookedUpTitleThatIsHereUnderAnotherName() throws {
        let json = #"""
            {"q": "the godfather", "items": [],
             "suggestions": {"looked_up": {"title": "The Godfather", "year": 1972, "kind": "movie"},
              "items": [{"item": {"id": "m1", "library_id": "l", "kind": "movie", "title": "Der Pate"},
                         "because": [{"kind": "same_title"}]},
                        {"item": {"id": "m2", "library_id": "l", "kind": "movie", "title": "Heat", "year": 1995},
                         "because": [{"kind": "year"}, {"kind": "genre", "name": "Krimi"}]}]}}
            """#
        let results = try JSONCoding.decoder().decode(SearchResults.self, from: Data(json.utf8))
        let sections = results.sections
        #expect(sections.map(\.id) == [.sameTitle, .suggestions])
        #expect(sections[0].title == "On this server as Der Pate")
        #expect(sections[0].items.map(\.id) == ["m1"])
        #expect(sections[1].title == "Like The Godfather" && sections[1].detail == nil)
        #expect(sections[1].captions["m2"] == "Also from 1995")
    }

    @Test func decodesTheServersAnswerLeniently() throws {
        let json = #"""
            {"q": "inception", "items": [], "people": [], "year": null, "genre": null,
             "suggestions": {"looked_up": {"title": "Inception", "year": 2010, "kind": "movie", "provider": "tmdb"},
              "items": [{"item": {"id": "m1", "library_id": "l", "kind": "movie", "title": "Low Tide Hotel"},
                         "because": [{"kind": "person", "role": "director", "name": "Tomas Lind"}, {"kind": "mood"}]}]}}
            """#
        let results = try JSONCoding.decoder().decode(SearchResults.self, from: Data(json.utf8))
        #expect(results.suggestions?.lookedUp?.title == "Inception")
        #expect(results.suggestions?.items.first?.because.last?.kind == .unknown)
        let section = try #require(results.sections.first)
        #expect(section.id == .suggestions && section.title == "Like Inception")
        #expect(section.captions["m1"] == "Same director: Tomas Lind")
        #expect(try JSONCoding.decoder().decode(SearchResults.self, from: Data(#"{"q":"x"}"#.utf8)).isEmpty)
    }
}

@MainActor
struct SearchTests {
    func signedIn(transport: (any HTTPTransport)? = nil) async throws -> AppModel {
        let demo = DemoTransport(core: DemoCore(), latency: .zero)
        let model = AppModel(environment: AppEnvironment(
            client: ClientInfo(deviceName: "iPad", platform: .ipados, version: "1.0"),
            credentials: InMemoryCredentialStore(), servers: InMemoryServerStore(),
            makeTransport: { _ in transport ?? demo }))
        await model.start()
        try await model.connect(to: "demo.framehall.test")
        try await model.signIn(username: "anna", password: "amethyst-hall-2026")
        try await model.select(#require(model.profiles.first { $0.displayName == "Anna" }))
        return model
    }

    @Test func findsTitlesPeopleYearsAndGenres() async throws {
        let model = try await signedIn()
        #expect(try await model.search("signal").items.map(\.title) == ["Signal Hill"])

        let director = try await model.search("ilse")
        let person = try #require(director.people.first)
        #expect(person.name == "Ilse Marten" && person.knownFor == .director)
        #expect(Set(person.items.map(\.title)) == ["The Quiet Archive", "Paper Harbour", "The Long Corridor"])

        let decade = try #require(try await model.search("2020er").year)
        #expect(decade.from == 2020 && decade.items.allSatisfy { (2020...2029).contains($0.year ?? 0) })
        #expect(try await model.search("1999").year?.items.isEmpty == true)

        let genre = try #require(try await model.search("mystery").genre)
        #expect(Set(genre.items.map(\.title)) == ["The Quiet Archive", "The Long Corridor"])
    }

    @Test func suggestsSimilarTitlesWhenTheSearchedOneIsMissing() async throws {
        let model = try await signedIn()
        let quick = try await model.search("Inception")
        #expect(quick.items.isEmpty && quick.suggestions?.lookedUp == nil, "no provider lookup per keystroke")

        let looked = try await model.search("Inception", suggest: true)
        let suggestions = try #require(looked.suggestions)
        #expect(suggestions.lookedUp?.title == "Inception")
        #expect(suggestions.items.first?.because.first?.kind == .genre)
        #expect(suggestions.items.contains { $0.item.title == "The Long Corridor" })

        let typo = try await model.search("Sigal Hill", suggest: true)
        #expect(typo.sections.first?.title == "Did you mean")
        #expect(typo.suggestions?.items.map(\.item.title) == ["Signal Hill"])
        let renamed = try await model.search("Der lange Flur", suggest: true)
        #expect(renamed.sections.first?.title == "On this server as The Long Corridor")
    }

    @Test func theScreenShowsCoversFirstThenResultsThenSuggestions() async throws {
        let model = try await signedIn()
        let search = SearchController(model: model)
        await search.loadBrowse()
        #expect(search.browse.count == 8, "six films and two series, newest first")
        #expect(search.browse.allSatisfy { [.movie, .show].contains($0.kind) })
        #expect(search.browse.first?.title == "Paper Harbour")

        await search.run("signal", pause: .zero, suggestAfter: .zero)
        #expect(search.results?.items.map(\.title) == ["Signal Hill"])
        #expect(search.results?.suggestions?.items.contains { $0.item.title == "Signal Hill" } != true,
                "suggestions never repeat what was found")

        await search.run("inception", pause: .zero, suggestAfter: .zero)
        #expect(search.results?.suggestions?.lookedUp?.title == "Inception")

        await search.run("  ", pause: .zero)
        #expect(search.results == nil)
    }

    @Test func serversWithoutSearchAnswerFromTheItemList() async throws {
        let demo = DemoTransport(core: DemoCore(), latency: .zero)
        let model = try await signedIn(transport: WithoutSearch(inner: demo))
        #expect(model.searchSuggests)
        let found = try await model.search("hill")
        #expect(found.items.map(\.title) == ["Signal Hill"])
        #expect(found.people.isEmpty && found.suggestions == nil)
        #expect(!model.searchSuggests)
        let year = try await model.search("2021")
        #expect(Set(year.year?.items.map(\.title) ?? []) == ["Northern Lines", "Small Engines"])
    }
}

/// A server from before `GET /search`.
struct WithoutSearch: HTTPTransport {
    let inner: DemoTransport

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        guard let url = request.url, url.path == "/api/v1/search" else { return try await inner.send(request) }
        let body = Data(#"{"type":"about:blank","title":"Not Found","status":404,"code":"not_found"}"#.utf8)
        let response = HTTPURLResponse(
            url: url, statusCode: 404, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/problem+json"])!
        return (body, response)
    }
}
