import Foundation
import Testing

@testable import FramehallKit

struct FramehallLinkTests {
    @Test func readsItemAndPlayLinks() throws {
        #expect(FramehallLink(url: try #require(URL(string: "framehall://item/m-0001"))) == .item("m-0001"))
        #expect(FramehallLink(url: try #require(URL(string: "FRAMEHALL://PLAY/Abc_9"))) == .play("Abc_9"))
        #expect(FramehallLink.play("x1").url.absoluteString == "framehall://play/x1")
        #expect(FramehallLink(url: FramehallLink.item("e-2").url) == .item("e-2"))
    }

    @Test(arguments: [
        "framehall://item/", "framehall://item/a/b", "framehall://item/../x", "framehall://item/a%2Fb",
        "framehall://item/a?b=1", "framehall://item/a#b", "framehall://user@item/a", "framehall://item:80/a",
        "framehall://delete/a", "https://item/a", "framehall:item/a", "framehall://item/a b",
        "framehall://item/" + String(repeating: "a", count: 129),
    ])
    func refusesAnythingElse(text: String) {
        #expect(URL(string: text).flatMap(FramehallLink.init(url:)) == nil)
    }
}

struct TopShelfTests {
    func item(_ id: String, _ kind: ItemKind = .movie, title: String? = nil, backdrop: String? = nil) -> MediaItem {
        MediaItem(
            id: id, libraryId: "l", kind: kind, title: title ?? id, year: 2020, showId: kind == .episode ? "show" : nil,
            seasonNumber: kind == .episode ? 1 : nil, episodeNumber: kind == .episode ? 3 : nil,
            durationSeconds: 3000, artwork: Artwork(backdrop: backdrop))
    }

    @Test func startedFirstThenNextThenMyListEachOnce() {
        let home = Home(
            continueWatching: [item("a"), item("e1", .episode, title: "The Call")],
            nextUp: [item("e2", .episode, title: "Static"), item("a")])
        let watchlist = [item("b", backdrop: "/api/v1/items/b/artwork/backdrop?v=2"), item("e2", .episode), item("c")]
        let featured = [FeaturedItem(item: item("b"), overview: "  A lighthouse keeper. ", genres: ["Drama", "Mystery"], reason: .watchlist)]
        let snapshot = TopShelfSnapshot.make(home: home, watchlist: watchlist, featured: featured) { _ in "Signal Hill" }

        #expect(snapshot.items.map(\.id) == ["a", "e1", "e2", "b", "c"])
        #expect(snapshot.items.map(\.reason) == [.resume, .resume, .nextUp, .watchlist, .watchlist])
        #expect(snapshot.items[1].title == "Signal Hill")
        #expect(snapshot.items[1].summary == "S1 · E3 · The Call")
        #expect(snapshot.items[1].context == "Continue watching")
        #expect(snapshot.items[3].summary == "A lighthouse keeper.")
        #expect(snapshot.items[3].genre == "Drama")
        #expect(snapshot.items[3].artwork == "/api/v1/items/b/artwork/backdrop?v=2")
        #expect(snapshot.items[3].playLink == .play("b") && snapshot.items[3].openLink == .item("b"))
    }

    @Test func keepsTheShelfShort() {
        let many = (0..<30).map { item("m\($0)") }
        let snapshot = TopShelfSnapshot.make(home: Home(continueWatching: Array(many[0..<8])), watchlist: Array(many[8...]))
        #expect(snapshot.items.count == TopShelfSnapshot.maximumItems)
        #expect(snapshot.items.filter { $0.reason == .resume }.count == 4)
    }

    @Test func leavesOutIdsThatCannotBeLinks() {
        let snapshot = TopShelfSnapshot.make(home: Home(continueWatching: [item("a/b"), item("ok")]), watchlist: [])
        #expect(snapshot.items.map(\.id) == ["ok"])
    }

    func store() throws -> TopShelfStore {
        let directory = FileManager.default.temporaryDirectory.appending(path: "topshelf-\(UUID().uuidString)")
        return TopShelfStore(directory: directory)
    }

    @Test func namesPicturesByTheirBytes() {
        #expect(TopShelfStore.imageName(for: "a", data: Data([0xFF, 0xD8, 0xFF, 0xE0])) == "item-a.jpg")
        #expect(TopShelfStore.imageName(for: "a", data: Data([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])) == "item-a.png")
        #expect(TopShelfStore.imageName(for: "a", data: Data("<svg/>".utf8)) == nil)
        #expect(TopShelfStore.imageName(for: "../a", data: Data([0xFF, 0xD8, 0xFF])) == nil)
    }

    @Test func writesReadsAndTidiesUp() throws {
        let store = try store()
        defer { store.clear() }
        let jpeg = Data([0xFF, 0xD8, 0xFF, 0xE0, 1, 2, 3])
        let first = TopShelfSnapshot.make(home: Home(continueWatching: [item("a"), item("b")]), watchlist: [])
        try store.write(
            first, images: ["item-a.jpg": jpeg, "item-b.jpg": jpeg, "../evil.jpg": jpeg, "notes.txt": jpeg],
            hall: (Data([1]), Data([2])))
        #expect(store.read() == first)
        #expect(store.image(for: "a") != nil && store.hall(double: true) != nil)
        #expect(!FileManager.default.fileExists(atPath: store.directory.appending(path: "notes.txt").path))

        let second = TopShelfSnapshot.make(home: Home(continueWatching: [item("b")]), watchlist: [])
        try store.write(second)
        #expect(store.read() == second)
        #expect(store.image(for: "a") == nil, "pictures of items no longer on the shelf go")
        #expect(store.image(for: "b") != nil && store.hall(double: false) != nil)

        store.clear()
        #expect(store.read() == nil)
    }

    @Test func ignoresASnapshotItCannotTrust() throws {
        let store = try store()
        defer { store.clear() }
        try FileManager.default.createDirectory(at: store.directory, withIntermediateDirectories: true)
        let url = store.directory.appending(path: TopShelfStore.snapshotName)
        try Data(#"{"version": 99, "items": []}"#.utf8).write(to: url)
        #expect(store.read() == nil)
        try Data(#"{"version": 1, "items": [{"id": "../x", "reason": "resume", "title": "X"}, {"id": "y", "reason": "watchlist", "title": "Y"}]}"#.utf8).write(to: url)
        #expect(store.read()?.items.map(\.id) == ["y"])
        try Data(repeating: 0x20, count: 300 * 1024).write(to: url)
        #expect(store.read() == nil)
    }
}
