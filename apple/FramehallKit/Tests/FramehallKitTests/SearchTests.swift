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

/// Person pages (`GET /people/{id}`) and their sections.
struct PersonPageTests {
    typealias Contract = ContractTests

    static let page = #"""
        {"id": "p1", "name": "Ilse Marten", "image": "/api/v1/people/p1/image?v=1", "known_for": "director",
         "items": [
            {"item": {"id": "a", "library_id": "l", "kind": "movie", "title": "Paper Harbour", "year": 2024},
             "roles": ["director", "writer"], "character": null},
            {"item": {"id": "b", "library_id": "l", "kind": "show", "title": "Night Ferry", "year": 2022},
             "roles": ["writer"], "character": null},
            {"item": {"id": "c", "library_id": "l", "kind": "movie", "title": "Cameo", "year": 2020},
             "roles": ["cast"], "character": "Herself"},
            {"item": {"id": "d", "library_id": "l", "kind": "movie", "title": "Odd", "year": 2019},
             "roles": ["producer"], "character": null}]}
        """#

    @Test func readsAPageAndGroupsItByRole() throws {
        let page = try JSONCoding.decoder().decode(PersonPage.self, from: Data(Self.page.utf8))
        let person = PersonMatch(page: page)
        #expect(person.knownFor == .director && person.itemCount == 4)
        #expect(person.image == "/api/v1/people/p1/image?v=1")
        let sections = person.roleSections
        #expect(sections.map(\.role) == [.director, .writer, .cast, nil])
        #expect(sections.map { $0.items.map(\.id) } == [["a"], ["b"], ["c"], ["d"]], "written leaves out what was directed")
        #expect(person.character(on: "c") == "Herself" && person.character(on: "a") == nil)
    }

    @Test func theRoleThePersonIsKnownForComesFirst() {
        let item = { (id: String) in MediaItem(id: id, libraryId: "l", kind: .movie, title: id) }
        let person = PersonMatch(
            id: "p", name: "N", knownFor: .cast, items: [item("x"), item("y")],
            credits: [PersonCredit(item: item("x"), roles: [.director]), PersonCredit(item: item("y"), roles: [.cast])])
        #expect(person.roleSections.map(\.role) == [.cast, .director])
        #expect(PersonMatch(id: "p", name: "N").roleSections.isEmpty)
    }

    /// The fields the apps read exist in core/openapi.json once the server has search.
    @Test func searchMatchesTheContract() throws {
        func properties(_ name: String) throws -> Set<String> {
            Set((try #require(Contract.schemas[name], "\(name)")["properties"] as? [String: Any] ?? [:]).keys)
        }
        #expect(try properties("SearchResults") == ["q", "items", "people", "year", "genre", "suggestions"])
        #expect(try properties("PersonResult").isSuperset(of: ["id", "name", "image", "known_for", "item_count", "items"]))
        #expect(try properties("YearResult") == ["from", "to", "items"])
        #expect(try properties("GenreResult") == ["name", "items"])
        #expect(try properties("Suggestions") == ["looked_up", "items"])
        #expect(try properties("LookedUp").isSuperset(of: ["title", "year", "kind"]))
        #expect(try properties("Suggestion") == ["item", "because"])
        #expect(try properties("SuggestionReason") == ["kind", "role", "name"])
        #expect(try properties("PersonPage") == ["id", "name", "image", "known_for", "items"])
        #expect(try properties("PersonItem") == ["item", "roles", "character"])
        for (path, schema) in [("/api/v1/search", "SearchResults"), ("/api/v1/people/{person_id}", "PersonPage")] {
            let get = try #require(Contract.paths[path]?["get"] as? [String: Any], "\(path)")
            let answer = (get["responses"] as? [String: Any])?["200"] as? [String: Any]
            let ref = ((answer?["content"] as? [String: Any])?["application/json"] as? [String: Any])?["schema"] as? [String: Any]
            #expect(ref?["$ref"] as? String == "#/components/schemas/\(schema)", "\(path)")
        }
        let parameters = try #require(Contract.paths["/api/v1/search"]?["get"] as? [String: Any])["parameters"] as? [[String: Any]]
        let names = Set((parameters ?? []).compactMap { $0["name"] as? String })
        let sent = Set(API.search("x", suggest: true).query.map(\.name))
        #expect(sent.isSubset(of: names), "\(sent.subtracting(names))")
        #expect(API.person(id: "p1").path == "/api/v1/people/p1")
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

    /// Cast and crew open the person's page, with every title and what they did on it.
    @Test func aCastMemberOpensTheirPage() async throws {
        let model = try await signedIn()
        let films = try await model.loadItems(libraryID: DemoLibrary.filmsID)
        let archive = try #require(films.items.first { $0.title == "The Quiet Archive" })
        let detail = try await model.loadItem(archive.id)
        let actor = try #require(detail.cast.first { $0.name == "Jonah Reyes" })
        let person = try #require(try await model.person(for: actor))
        #expect(person.id == actor.id && person.knownFor == .cast && person.credits != nil)
        #expect(person.roleSections.map(\.role) == [.cast])
        #expect(person.character(on: archive.id) == "Elias Brandt")
        let years = person.items.map { $0.year ?? 0 }
        #expect(years == years.sorted(by: >), "newest first")

        let director = try #require(detail.directors.first)
        let page = try #require(try await model.loadPerson(director.id))
        #expect(page.roleSections.map(\.role) == [.director] && page.items.count == 3)
        #expect(try await model.loadPerson("demo-person-nobody") == nil)
        #expect(try await model.loadPerson(director.id) != nil, "an unknown person doesn't turn the pages off")
    }

    @Test func serversWithoutPersonPagesFindPeopleBySearch() async throws {
        let demo = DemoTransport(core: DemoCore(), latency: .zero)
        let model = try await signedIn(transport: WithoutSearch(inner: demo, missing: ["/api/v1/people/"]))
        let films = try await model.loadItems(libraryID: DemoLibrary.filmsID)
        let archive = try #require(films.items.first { $0.title == "The Quiet Archive" })
        let director = try #require(try await model.loadItem(archive.id).directors.first)
        let person = try #require(try await model.person(for: director))
        #expect(person.credits == nil && person.items.count == 3)
        #expect(person.roleSections.map(\.role) == [nil])

        let old = try await signedIn(transport: WithoutSearch(inner: demo))
        #expect(try await old.person(for: director) == nil)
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

/// A server from before `GET /search` and `GET /people/{id}`, or with search but no person
/// pages.
struct WithoutSearch: HTTPTransport {
    let inner: DemoTransport
    var missing = ["/api/v1/search", "/api/v1/people/"]

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        guard let url = request.url, missing.contains(where: { url.path.hasPrefix($0) }) else {
            return try await inner.send(request)
        }
        let body = Data(#"{"type":"about:blank","title":"Not Found","status":404,"code":"not_found"}"#.utf8)
        let response = HTTPURLResponse(
            url: url, statusCode: 404, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/problem+json"])!
        return (body, response)
    }
}
