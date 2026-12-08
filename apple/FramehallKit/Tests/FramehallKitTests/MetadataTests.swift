import Foundation
import Testing

@testable import FramehallKit

/// Covers, cast, ratings and links from the server's metadata (WP-B11).
struct MetadataTests {
    typealias Contract = ContractTests

    static let detail = #"""
        {"id": "01a5", "library_id": "l1", "kind": "movie", "title": "Hook", "sort_title": "Hook", "year": 1991,
         "artwork": {"poster": "/api/v1/items/01a5/artwork/poster?v=1", "backdrop": "/api/v1/items/01a5/artwork/backdrop?v=2",
                     "logo": "/api/v1/items/01a5/artwork/logo?v=1", "thumb": null},
         "on_watchlist": false, "added_at": "2026-12-08T08:00:00Z",
         "overview": "A grown-up Peter Pan.", "tagline": "What if Peter Pan grew up?", "runtime_minutes": 142,
         "certification": "FSK 6", "genres": ["Adventure"], "studios": [], "release_date": "1991-12-11",
         "external_ids": {"tmdb": "879"}, "metadata_state": "matched",
         "people": [
            {"id": "01c0", "name": "Robin Williams", "role": "cast", "character": "Peter Banning", "image": "/api/v1/people/01c0/image?v=1"},
            {"id": "01c1", "name": "Steven Spielberg", "role": "director", "character": null, "image": null},
            {"id": "01c2", "name": "Someone", "role": "gaffer", "character": null, "image": null}],
         "ratings": [{"source": "tmdb", "value": 6.8, "votes": 4100}, {"source": "imdb", "value": 6.9, "votes": null}],
         "links": [{"source": "tmdb", "url": "https://www.themoviedb.org/movie/879"},
                   {"source": "imdb", "url": "javascript:alert(1)"},
                   {"source": "tvmaze", "url": "https://evil.example/tvmaze.com"}],
         "versions": []}
        """#

    @Test func readsTheMetadataOfADetail() throws {
        let detail = try JSONCoding.decoder().decode(MediaItemDetail.self, from: Data(Self.detail.utf8))
        #expect(detail.item.artwork.logo == "/api/v1/items/01a5/artwork/logo?v=1")
        #expect(detail.tagline == "What if Peter Pan grew up?" && detail.runtimeMinutes == 142)
        #expect(detail.certification == "FSK 6")
        #expect(detail.cast.map(\.name) == ["Robin Williams"] && detail.cast.first?.character == "Peter Banning")
        #expect(detail.directors.map(\.name) == ["Steven Spielberg"])
        #expect(detail.people.last?.role == .unknown, "a role the app doesn't know yet is kept, not fatal")
        #expect(detail.ratings.map(\.sourceName) == ["TMDB", "IMDb"])
        #expect(detail.ratings.map(\.valueText) == ["6.8", "6.9"])
        #expect(detail.ratings.last?.isIMDb == true)
        #expect(detail.links.map(\.name) == ["TMDB"], "only https pages on the provider's own site")
        #expect(detail.links.first?.openableURL?.host == "www.themoviedb.org")
    }

    @Test func onlyImagePathsOfThisServerAreFetched() {
        let allowed = [
            "/api/v1/items/01a5/artwork/poster?v=1", "/api/v1/items/01a5/artwork/logo?v=3", "/api/v1/people/01c0/image?v=1",
        ]
        let refused = [
            "https://evil.example/api/v1/items/x/artwork/poster", "//evil.example/api/v1/items/x/artwork/poster",
            "/api/v1/auth/me", "/api/v1/items/../auth/artwork/poster", "/api/v1/items/x/artwork/../../auth/me",
            "/api/v1/items/x/artwork/secret", "/api/v1/people/x/image/more", "/api/v1/people/../image",
            "/api/v1/stream/x/artwork/poster", "api/v1/items/x/artwork/poster",
            // Encoded dots and slashes are decoded before the check (AP-9).
            "/api/v1/items/%2E%2E/auth/artwork/poster", "/api/v1/items/a%2Fb/artwork/poster",
            "/api/v1/people/%2e%2e/image",
        ]
        for path in allowed { #expect(URLComponents(string: path).map(AppModel.isImagePath) == true, "\(path)") }
        for path in refused { #expect(URLComponents(string: path).map(AppModel.isImagePath) != true, "\(path)") }
    }

    @Test func ratingsStayOnTheirScale() {
        #expect(Rating(source: "tmdb", value: 11).valueText == "10.0")
        #expect(Rating(source: "tvmaze", value: 7.25).valueText == "7.2" || Rating(source: "tvmaze", value: 7.25).valueText == "7.3")
        #expect(Rating(source: "IMDB", value: 5).isIMDb)
    }

    /// The fields the apps read exist in the contract (core/openapi.json after WP-B11).
    @Test func metadataMatchesTheContract() throws {
        func properties(_ name: String) throws -> Set<String> {
            Set((try #require(Contract.schemas[name], "\(name)")["properties"] as? [String: Any] ?? [:]).keys)
        }
        #expect(try properties("ArtworkOut").isSuperset(of: ["poster", "backdrop", "logo", "thumb"]))
        #expect(try properties("ItemDetail").isSuperset(of: [
            "tagline", "runtime_minutes", "certification", "people", "ratings", "links",
        ]))
        #expect(try properties("PersonCredit") == ["id", "name", "role", "character", "image"])
        #expect(try properties("RatingOut") == ["source", "value", "votes"])
        #expect(try properties("LinkOut") == ["source", "url"])
        #expect(try properties("AttributionOut") == ["provider", "text", "url", "license"])
        let roles = Set(try #require(Contract.schemas["PersonRole"]?["enum"] as? [String]))
        #expect(roles.isSubset(of: ["cast", "director", "writer", "creator"]))
        for path in ["/api/v1/about/attributions", "/api/v1/people/{person_id}/image", "/api/v1/items/{item_id}/artwork/{kind}"] {
            #expect(Contract.paths[path]?["get"] != nil, "\(path)")
        }
        #expect(API.attributions().path == "/api/v1/about/attributions")
    }

    /// The demo server fills credits, ratings and the providers' credits like a real one.
    @Test func theDemoShowsCastRatingsAndCredits() async throws {
        let model = try await DemoLibraryTests().signedIn("Anna")
        let films = try await model.loadItems(libraryID: DemoLibrary.filmsID)
        let archive = try #require(films.items.first { $0.title == "The Quiet Archive" })
        let detail = try await model.loadItem(archive.id)
        #expect(detail.directors.map(\.name) == ["Ilse Marten"])
        #expect(detail.cast.map(\.character) == ["Elias Brandt", "Archivist Wren"])
        #expect(detail.ratings.contains { $0.isIMDb })
        #expect(detail.certification == "FSK 12")
        #expect(detail.people.allSatisfy { FramehallLink.isValidID($0.id) })

        let director = try #require(detail.directors.first)
        let person = try #require(try await model.person(for: director))
        #expect(person.items.map(\.title).contains("The Quiet Archive"))
        #expect(person.items.count == 3)

        let credits = try await model.loadAttributions()
        #expect(credits.map(\.provider) == ["tmdb", "tvmaze"])
    }
}
