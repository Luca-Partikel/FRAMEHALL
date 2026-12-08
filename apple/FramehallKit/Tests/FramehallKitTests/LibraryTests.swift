import Foundation
import Testing
@testable import FramehallKit

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif

/// Library, progress and playback calls against `core/openapi.json`, and the demo server.
struct LibraryContractTests {
    typealias Contract = ContractTests

    @Test func libraryAndPlaybackEndpointsExist() throws {
        let endpoints: [(HTTPMethod, String, String)] = [
            (API.libraries().method, API.libraries().path, ""),
            (API.home().method, API.home().path, "HomeOut"),
            (API.items().method, API.items().path, "ItemPage"),
            (API.item(id: "x").method, "/api/v1/items/{item_id}", "ItemDetail"),
            (API.children(of: "x").method, "/api/v1/items/{item_id}/children", ""),
            (API.setProgress(itemID: "x", ProgressUpdate(positionSeconds: 1)).method, "/api/v1/items/{item_id}/progress", "ProgressOut"),
            (API.clearProgress(itemID: "x").method, "/api/v1/items/{item_id}/progress", ""),
            (API.markWatched(itemID: "x").method, "/api/v1/items/{item_id}/watched", ""),
            (API.startPlayback(Self.request).method, "/api/v1/playback/sessions", "PlaybackSessionOut"),
            (API.reportPlayback(sessionID: "x", PlaybackReport(positionSeconds: 1, state: .playing)).method,
             "/api/v1/playback/sessions/{session_id}/progress", ""),
            (API.stopPlayback(sessionID: "x").method, "/api/v1/playback/sessions/{session_id}", ""),
        ]
        for (method, path, schema) in endpoints {
            let operation = try #require(
                Contract.paths[path]?[method.rawValue.lowercased()] as? [String: Any], "\(method.rawValue) \(path)")
            guard !schema.isEmpty else { continue }
            let responses = try #require(operation["responses"] as? [String: Any])
            let success = try #require(responses.first { $0.key.hasPrefix("2") }?.value as? [String: Any])
            let ref = ((success["content"] as? [String: Any])?["application/json"] as? [String: Any])?["schema"]
                as? [String: Any]
            #expect(ref?["$ref"] as? String == "#/components/schemas/\(schema)", "\(path)")
        }
        // Query parameters the app sends exist on GET /items.
        let parameters = try #require((Contract.paths["/api/v1/items"]?["get"] as? [String: Any])?["parameters"] as? [[String: Any]])
        let names = Set(parameters.compactMap { $0["name"] as? String })
        let query = API.items(libraryID: "l", kinds: [.movie], parentID: "p", unwatched: true, search: "q", cursor: "c").query
        for item in query { #expect(names.contains(item.name), "\(item.name)") }
        let sorts = try #require(
            (parameters.first { $0["name"] as? String == "sort" }?["schema"] as? [String: Any])?["description"] as? String
                ?? Optional(""))
        _ = sorts
    }

    static let request = PlaybackSessionRequest(
        itemId: "0193a1b2-f11e-7000-8000-000000000001", versionId: "0193a1b2-5e55-7000-8000-000000000001",
        startSeconds: 12, capabilities: .apple(dynamicRanges: [.hdr10, .hlg, .dolbyVision], av1: true, maxBitrate: 8_000_000),
        request: PlaybackChoices(audioStreamIndex: 1, subtitleStreamIndex: 3, audioLanguages: ["deu"], maxBitrate: 8_000_000, maxHeight: 1080),
        replaces: "0193a1b2-b1a7-7000-8000-000000000001")

    /// Every key the app sends, also in nested objects, exists in the schema: the server
    /// refuses unknown fields in playback requests (422).
    @Test func requestBodiesUseOnlyKnownFieldsAllTheWayDown() throws {
        func resolve(_ schema: [String: Any]) -> [String: Any]? {
            if let ref = schema["$ref"] as? String { return Contract.schemas[String(ref.split(separator: "/").last!)] }
            if let options = schema["anyOf"] as? [[String: Any]] {
                return options.lazy.compactMap { $0["type"] as? String == "null" ? nil : resolve($0) }.first
            }
            return schema
        }
        func check(_ value: Any, against schema: [String: Any], path: String) {
            guard let schema = resolve(schema) else { return }
            if let object = value as? [String: Any] {
                let properties = schema["properties"] as? [String: [String: Any]] ?? [:]
                for (key, child) in object {
                    guard let property = properties[key] else {
                        Issue.record("\(path).\(key) is not in the schema")
                        continue
                    }
                    check(child, against: property, path: "\(path).\(key)")
                }
                for required in schema["required"] as? [String] ?? [] {
                    #expect(object[required] != nil, "\(path) misses \(required)")
                }
            } else if let array = value as? [Any], let items = schema["items"] as? [String: Any] {
                for (index, element) in array.enumerated() { check(element, against: items, path: "\(path)[\(index)]") }
            } else if let allowed = schema["enum"] as? [String], let string = value as? String {
                #expect(allowed.contains(string), "\(path) = \(string)")
            }
        }
        let bodies: [(any Encodable, String)] = [
            (Self.request, "PlaybackSessionCreate"),
            (PlaybackReport(positionSeconds: 10, state: .buffering), "PlaybackProgress"),
            (ProgressUpdate(positionSeconds: 10, completed: true, playedAt: Date()), "ProgressUpdate"),
        ]
        for (body, schema) in bodies {
            let data = try JSONCoding.encoder().encode(body)
            let object = try JSONSerialization.jsonObject(with: data)
            check(object, against: try #require(Contract.schemas[schema]), path: schema)
        }
    }

    @Test func enumsMatchTheContract() throws {
        func values(_ name: String) throws -> Set<String> {
            Set(try #require(Contract.schemas[name]?["enum"] as? [String], "\(name)"))
        }
        #expect(try values("ItemKind") == Set(ItemKind.allCases.filter { $0 != .unknown }.map(\.rawValue)))
        #expect(try values("LibraryKind") == ["movies", "shows", "music", "videos"])
        #expect(try values("PlaybackMode") == ["direct_play", "remux", "direct_stream", "transcode"])
        #expect(try values("Delivery") == ["file", "hls"])
        #expect(try values("HdrFormat") == Set(DynamicRange.allCases.map(\.rawValue)))
        #expect(try values("PlayerState") == ["playing", "paused", "buffering"])
        for sort in ItemSort.allCases {
            #expect(["title", "-added_at", "-year", "-last_played_at", "release_date"].contains(sort.rawValue))
        }
    }

    @Test func responsesDecode() throws {
        // A summary as the contract shows it: no artwork yet, progress without play count.
        let summary = """
            {"id":"01a2","library_id":"01a1","kind":"episode","title":"Pilot","sort_title":"pilot","year":2024,
             "parent_id":"01a3","show_id":"01a4","season_number":1,"episode_number":1,"age_rating":12,
             "duration_seconds":2712.4,"artwork":null,
             "progress":{"position_seconds":1210.0,"completed":false,"last_played_at":"2026-12-08T06:00:00Z"},
             "child_count":null,"unwatched_count":null,"added_at":"2026-12-08T05:00:00Z","kind_of_new_field":1}
            """
        let item = try JSONCoding.decoder().decode(MediaItem.self, from: Data(summary.utf8))
        #expect(item.artwork == .none)
        #expect(item.resumeSeconds == 1210)
        #expect(abs((item.progressFraction ?? 0) - 1210 / 2712.4) < 0.0001)

        let session = """
            {"id":"s1","item_id":"i1","version_id":"v1","mode":"remux","delivery":"hls",
             "url":"/api/v1/stream/s1/fhp_secret/master.m3u8",
             "subtitles":[{"index":3,"language":"deu","name":"Deutsch","forced":false,"format":"webvtt",
                           "url":"/api/v1/stream/s1/fhp_secret/subtitles/3.vtt"}],
             "duration_seconds":7321.5,"start_seconds":0,"reasons":[],"decision":{"mode":"remux"},
             "expires_at":"2026-12-08T10:00:00Z"}
            """
        let playback = try JSONCoding.decoder().decode(PlaybackSession.self, from: Data(session.utf8))
        #expect(playback.delivery == .hls && playback.mode == .remux)
        #expect(!String(describing: playback).contains("fhp_secret"), "the stream token never ends up in logs")
        #expect(!String(reflecting: playback).contains("fhp_secret"))
    }

    @Test func streamPathsStayOnTheServerAndUnderStream() throws {
        let server = try #require(URL(string: "https://media.example.com:8443"))
        let good = StreamPath("/api/v1/stream/s1/fhp_x/file.mp4").url(on: server)
        #expect(good?.absoluteString == "https://media.example.com:8443/api/v1/stream/s1/fhp_x/file.mp4")
        #expect(StreamPath("https://elsewhere.example/api/v1/stream/s1/x/file.mp4").url(on: server) == nil)
        #expect(StreamPath("/api/v1/auth/me").url(on: server) == nil)
        #expect(StreamPath("//elsewhere.example/api/v1/stream/a").url(on: server) == nil)
        #expect(StreamPath("http://media.example.com:8443/api/v1/stream/a").url(on: server) == nil)
    }

    @Test func appleCapabilitiesFollowTheDevice() {
        let plain = ClientCapabilities.apple()
        #expect(plain.containers == ["mp4", "m4v", "mov"])
        #expect(!plain.videoCodecs.contains { $0.codec == "av1" })
        #expect(plain.videoCodecs.allSatisfy { $0.dynamicRanges == [.sdr] })
        #expect(plain.subtitleFormats == ["webvtt"] && plain.embeddedSubtitleCodecs.isEmpty)
        let hdr = ClientCapabilities.apple(dynamicRanges: [.hdr10, .dolbyVision], av1: true, maxHeight: 1080)
        let hevc = hdr.videoCodecs.first { $0.codec == "hevc" }
        #expect(hevc?.dynamicRanges == [.sdr, .hdr10, .dolbyVision])
        #expect(hevc?.maxWidth == 1920 && hevc?.maxHeight == 1080)
        #expect(hdr.videoCodecs.first { $0.codec == "av1" }?.dynamicRanges == [.sdr, .hdr10])
    }
}

@MainActor
struct DemoLibraryTests {
    func signedIn(_ profileName: String, pin: String? = nil) async throws -> AppModel {
        let model = AppModel(environment: AppEnvironment(
            client: ClientInfo(deviceName: "iPad", platform: .ipados, version: "1.0"),
            credentials: InMemoryCredentialStore(), servers: InMemoryServerStore(),
            makeTransport: { _ in DemoTransport(core: DemoCore(), latency: .zero) }))
        await model.start()
        try await model.connect(to: "demo.framehall.test")
        try await model.signIn(username: "anna", password: "amethyst-hall-2026")
        try await model.select(#require(model.profiles.first { $0.displayName == profileName }), pin: pin)
        return model
    }

    @Test func homeContinuesWhereTheProfileStopped() async throws {
        let model = try await signedIn("Anna")
        let home = try await model.loadHome()
        #expect(home.continueWatching.map(\.title).contains("The Quiet Archive"))
        #expect(home.continueWatching.contains { $0.kind == .episode && $0.episodeNumber == 3 })
        #expect(!(home.recentlyAdded[DemoLibrary.filmsID] ?? []).isEmpty)
        let libraries = try await model.loadLibraries()
        #expect(libraries.map(\.name) == ["Films", "Series"])
    }

    @Test func aChildProfileSeesOnlyWhatItsRatingAllows() async throws {
        let model = try await signedIn("Kids", pin: "2468")
        let films = try await model.loadItems(libraryID: DemoLibrary.filmsID)
        #expect(!films.items.isEmpty)
        #expect(films.items.allSatisfy { ($0.ageRating ?? 99) <= 6 })
        #expect(!films.items.contains { $0.title == "Low Tide Hotel" })
    }

    @Test func showsOpenIntoSeasonsAndEpisodes() async throws {
        let model = try await signedIn("Anna")
        let series = try await model.loadItems(libraryID: DemoLibrary.seriesID)
        let show = try #require(series.items.first { $0.title == "Signal Hill" })
        let seasons = try await model.loadChildren(of: show.id)
        #expect(seasons.map(\.title) == ["Season 1", "Season 2"])
        let episodes = try await model.loadChildren(of: seasons[0].id)
        #expect(episodes.count == 6 && episodes.first?.isWatched == true)
        let detail = try await model.loadItem(episodes[2].id)
        #expect(detail.versions.count == 1 && detail.item.resumeSeconds == 1205)
    }

    @Test func playbackStartsReportsAndStops() async throws {
        let model = try await signedIn("Anna")
        let film = try #require(try await model.loadItems(libraryID: DemoLibrary.filmsID).items.first { $0.title == "Paper Harbour" })
        let session = try await model.startPlayback(PlaybackSessionRequest(itemId: film.id, capabilities: .apple()))
        #expect(session.delivery == .file)
        #expect(model.streamURL(session.url)?.path.hasPrefix("/api/v1/stream/\(session.id)/") == true)
        try await model.reportPlayback(sessionID: session.id, PlaybackReport(positionSeconds: 600, state: .playing))
        #expect(try await model.loadItem(film.id).item.resumeSeconds == 600)
        await model.stopPlayback(sessionID: session.id)
        let ended = await #expect(throws: FramehallError.self) {
            try await model.reportPlayback(sessionID: session.id, PlaybackReport(positionSeconds: 700, state: .playing))
        }
        #expect(ended?.code == "playback_session_ended")
    }

    @Test func myListAddsRemovesAndMarksItems() async throws {
        let model = try await signedIn("Anna")
        let list = try await model.loadWatchlist()
        #expect(list.map(\.title) == ["Low Tide Hotel", "Small Engines", "The Long Corridor"], "newest first")
        #expect(list.allSatisfy { $0.onWatchlist == true })
        let film = try #require(try await model.loadItems(libraryID: DemoLibrary.filmsID).items.first { $0.title == "Paper Harbour" })
        #expect(film.onWatchlist == false)
        try await model.setOnWatchlist(film.id, true)
        try await model.setOnWatchlist(film.id, true)
        #expect(try await model.loadWatchlist().first?.title == "Paper Harbour")
        #expect(try await model.loadItem(film.id).item.onWatchlist == true)
        try await model.setOnWatchlist(film.id, false)
        #expect(try await model.loadWatchlist().count == 3)
        let episode = try #require(try await model.loadItems(kinds: [.episode]).items.first)
        let refused = await #expect(throws: FramehallError.self) { try await model.setOnWatchlist(episode.id, true) }
        #expect(refused?.code == "item_not_listable")
    }

    @Test func theHeroSuggestsFilmsAndSeriesWithTheirDescriptions() async throws {
        let model = try await signedIn("Anna")
        let home = try await model.loadHome()
        let featured = await model.loadFeatured(home: home, watchlist: try await model.loadWatchlist())
        #expect((1...5).contains(featured.count))
        #expect(featured.allSatisfy { [.movie, .show].contains($0.item.kind) && $0.overview?.isEmpty == false })
        #expect(Set(featured.map(\.id)).count == featured.count)
        #expect(featured.contains { $0.reason == .watchlist })
        // A child profile is only offered what its rating allows.
        let kids = try await signedIn("Kids", pin: "2468")
        let theirs = await kids.loadFeatured(home: try await kids.loadHome(), watchlist: try await kids.loadWatchlist())
        #expect(!theirs.isEmpty && theirs.allSatisfy { ($0.item.ageRating ?? 99) <= 6 })
    }

    @Test func playOnASeriesStartsWhereTheProfileIs() async throws {
        let anna = try await signedIn("Anna")
        let shows = try await anna.loadItems(kinds: [.show]).items
        let signal = try #require(shows.first { $0.title == "Signal Hill" })
        let resumed = try #require(try await anna.episodeToPlay(in: signal.id))
        #expect(resumed.seasonNumber == 1 && resumed.episodeNumber == 3 && resumed.resumeSeconds == 1205)
        let engines = try #require(shows.first { $0.title == "Small Engines" })
        #expect(try await anna.episodeToPlay(in: engines.id)?.episodeNumber == 1, "nothing watched yet")
    }

    @Test func choosingAProfileFromTheMenuOpensThePickerWithIt() async throws {
        let model = try await signedIn("Anna")
        let max = try #require(model.profiles.first { $0.displayName == "Max" })
        await model.switchProfile(to: max)
        #expect(model.phase == .chooseProfile)
        #expect(model.takeProfileRequest() == max.id)
        #expect(model.takeProfileRequest() == nil, "taken once")
    }

    @Test func artworkPathsAreCheckedBeforeTheTokenIsSent() async throws {
        let model = try await signedIn("Anna")
        for path in ["https://evil.example/api/v1/items/x/artwork/poster", "/api/v1/auth/me", "/api/v1/items/../auth/artwork/x"] {
            await #expect(throws: FramehallError.self, "\(path)") { _ = try await model.artwork(path, width: 300) }
        }
    }
}

struct ProxyRequestTests {
    static let secret = "5ec2e7"
    static let prefix = "/api/v1/stream/s1/"

    func head(_ lines: String...) -> Data { Data(lines.joined(separator: "\r\n").utf8) }

    @Test func forwardsPlayerRequestsWithTheirRange() throws {
        let request = try #require(ProxyRequest.parse(
            head: head("GET /5ec2e7/api/v1/stream/s1/fhp_t/file.mp4 HTTP/1.1", "Host: 127.0.0.1:5000",
                       "Range: bytes=0-1", "Cookie: a=b", "Authorization: Bearer x", "X-Playback-Session-Id: 9"),
            secret: Self.secret, allowedPrefix: Self.prefix))
        #expect(request.method == "GET")
        #expect(request.target == "/api/v1/stream/s1/fhp_t/file.mp4")
        #expect(request.headers == ["range": "bytes=0-1"], "cookies and tokens never go upstream")
        let playlist = ProxyRequest.parse(
            head: head("HEAD /5ec2e7/api/v1/stream/s1/fhp_t/video.m3u8?x=1 HTTP/1.1"), secret: Self.secret,
            allowedPrefix: Self.prefix)
        #expect(playlist?.target == "/api/v1/stream/s1/fhp_t/video.m3u8", "the query is dropped")
    }

    @Test func comparesTheSecretByEveryByte() {
        #expect(ProxyRequest.constantTimeEquals(Array("5ec2e7".utf8), Array("5ec2e7".utf8)))
        #expect(!ProxyRequest.constantTimeEquals(Array("5ec2e8".utf8), Array("5ec2e7".utf8)))
        #expect(!ProxyRequest.constantTimeEquals(Array("5ec2e".utf8), Array("5ec2e7".utf8)))
        #expect(!ProxyRequest.constantTimeEquals([], Array("5ec2e7".utf8)))
    }

    @Test(arguments: [
        "GET /wrong/api/v1/stream/s1/fhp_t/file.mp4 HTTP/1.1",
        "GET /api/v1/stream/s1/fhp_t/file.mp4 HTTP/1.1",
        "POST /5ec2e7/api/v1/stream/s1/fhp_t/file.mp4 HTTP/1.1",
        "GET /5ec2e7/api/v1/stream/s2/fhp_t/file.mp4 HTTP/1.1",
        "GET /5ec2e7/api/v1/stream/s1/../../auth/me HTTP/1.1",
        "GET /5ec2e7/api/v1/stream/s1/%2e%2e/x HTTP/1.1",
        "GET /5ec2e7/api/v1/stream/s1/a%2Fb HTTP/1.1",
        "GET /5ec2e7/api/v1/stream/s1//x HTTP/1.1",
        "GET /5ec2e7/api/v1/stream/s1/ HTTP/1.1",
        "GET /5ec2e7/api/v1/auth/me HTTP/1.1",
        "GET http://evil.example/5ec2e7/api/v1/stream/s1/x HTTP/1.1",
        "GET /5ec2e7/api/v1/stream/s1/x HTTP/2",
        "GET /5ec2e7x/api/v1/stream/s1/x HTTP/1.1",
        "GET /5ec2e/api/v1/stream/s1/x HTTP/1.1",
        "GET /5ec2e7 HTTP/1.1",
        "GET /5ec2e7/api/v1/stream/s1/?x=1 HTTP/1.1",
    ])
    func refusesEverythingElse(line: String) {
        #expect(ProxyRequest.parse(head: head(line), secret: Self.secret, allowedPrefix: Self.prefix) == nil)
    }

    @Test func refusesOversizedOrBrokenHeads() {
        let big = Data(("GET /5ec2e7/api/v1/stream/s1/x HTTP/1.1\r\nRange: " + String(repeating: "1", count: 17_000)).utf8)
        #expect(ProxyRequest.parse(head: big, secret: Self.secret, allowedPrefix: Self.prefix) == nil)
        #expect(ProxyRequest.parse(head: head("GET /5ec2e7/api/v1/stream/s1/x HTTP/1.1", "Broken header"),
                                   secret: Self.secret, allowedPrefix: Self.prefix) == nil)
        #expect(ProxyRequest.parse(head: head("GET /x HTTP/1.1"), secret: "", allowedPrefix: Self.prefix) == nil)
    }

    @Test func passesOnlyMediaHeadersBack() throws {
        let head = ProxyRequest.responseHead(status: 206, headers: [
            "Content-Type": "video/mp4", "content-length": "2", "Content-Range": "bytes 0-1/100", "Set-Cookie": "a=b",
            "Accept-Ranges": "bytes", "X-Evil": "1\r\nInjected: yes",
        ])
        let text = try #require(String(data: head, encoding: .utf8))
        #expect(text.hasPrefix("HTTP/1.1 206 Partial Content\r\n"))
        #expect(text.contains("Content-Type: video/mp4\r\n") && text.contains("Content-Length: 2\r\n"))
        #expect(text.contains("Content-Range: bytes 0-1/100\r\n") && text.contains("Accept-Ranges: bytes\r\n"))
        #expect(!text.contains("Set-Cookie") && !text.contains("Injected"))
        #expect(text.hasSuffix("Connection: close\r\n\r\n"))
    }
}

@MainActor
struct StreamSessionTests {
    @Test func waitsWhileTheServerPreparesThenPlaysAndStops() async throws {
        let model = try await DemoLibraryTests().signedIn("Anna")
        let series = try await model.loadItems(libraryID: DemoLibrary.seriesID)
        let show = try #require(series.items.first { $0.title == "Signal Hill" })
        let season = try #require(try await model.loadChildren(of: show.id).first)
        let episode = try #require(try await model.loadChildren(of: season.id).last)

        let waits = WaitLog()
        let stream = StreamSession(model: model, sleep: { seconds in await waits.add(seconds) })
        await stream.start(itemID: episode.id, from: 30, capabilities: .apple())
        #expect(stream.state == .ready)
        #expect(await waits.all == [1], "the demo answers playback_preparing with Retry-After 1 once")
        #expect(stream.playback?.delivery == .hls)
        #expect(stream.playerURL?.path.hasSuffix("/master.m3u8") == true)
        #expect(!stream.isProxied, "no pinned certificate: the player goes to the server directly")

        await stream.report(seconds: 300, state: .playing)
        #expect(try await model.loadItem(episode.id).item.resumeSeconds == 300)
        await stream.stop(at: 320)
        #expect(stream.playerURL == nil)
        #expect(try await model.loadItem(episode.id).item.resumeSeconds == 320)
    }

    @Test func anEndedSessionStopsReporting() async throws {
        let model = try await DemoLibraryTests().signedIn("Anna")
        let film = try #require(try await model.loadItems(libraryID: DemoLibrary.filmsID).items.first)
        let stream = StreamSession(model: model, sleep: { _ in })
        await stream.start(itemID: film.id, capabilities: .apple())
        let id = try #require(stream.playback?.id)
        await model.stopPlayback(sessionID: id)
        await stream.report(seconds: 10, state: .playing)
        #expect(stream.state == .ended)
    }

    @Test func refusalsAreShownNotRetried() async throws {
        let model = try await DemoLibraryTests().signedIn("Kids", pin: "2468")
        let stream = StreamSession(model: model, sleep: { _ in })
        // An item the child profile may not see.
        await stream.start(itemID: "0193a1b2-f11e-7000-8000-000000000004", capabilities: .apple())
        guard case .failed(let error) = stream.state else {
            Issue.record("expected a failure, got \(stream.state)")
            return
        }
        #expect(error.code == "item_not_found")
    }
}

@MainActor
struct SubtitleFetchTests {
    func model(transport: ConvertingSubtitles) async throws -> AppModel {
        let model = AppModel(environment: AppEnvironment(
            client: ClientInfo(deviceName: "iPad", platform: .ipados, version: "1.0"),
            credentials: InMemoryCredentialStore(), servers: InMemoryServerStore(),
            makeTransport: { _ in transport }))
        await model.start()
        try await model.connect(to: "demo.framehall.test")
        try await model.signIn(username: "anna", password: "amethyst-hall-2026")
        try await model.select(#require(model.profiles.first { $0.displayName == "Anna" }))
        return model
    }

    let subtitle = PlaybackSubtitle(
        index: 2, language: "eng", name: nil, forced: false, format: "webvtt",
        url: StreamPath("/api/v1/stream/s1/fhp_token/subtitles/2.vtt"))

    @Test func waitsWhileTheServerConvertsTheTrack() async throws {
        let transport = ConvertingSubtitles(busy: 3)
        let model = try await model(transport: transport)
        let waits = WaitLog()
        let stream = StreamSession(model: model, sleep: { seconds in await waits.add(seconds) })
        let cues = await stream.cues(for: subtitle)
        #expect(cues.map(\.text) == ["Hello"])
        #expect(await waits.all == [2, 2, 2])
        #expect(await stream.cues(for: subtitle).count == 1, "kept once loaded")
        #expect(await transport.requests == 4)
    }

    @Test func givesUpAfterTheWaitAndOnOtherErrors() async throws {
        let stream = StreamSession(model: try await model(transport: ConvertingSubtitles(busy: 100)), sleep: { _ in })
        #expect(await stream.cues(for: subtitle).isEmpty)
        let missing = ConvertingSubtitles(busy: 0, status: 404)
        let other = StreamSession(model: try await model(transport: missing), sleep: { _ in })
        #expect(await other.cues(for: subtitle).isEmpty)
        #expect(await missing.requests == 1, "a 404 is not retried")
    }
}

/// The demo server, with a subtitle track that answers 503 while it is being converted.
actor ConvertingSubtitles: HTTPTransport {
    let inner = DemoTransport(core: DemoCore(), latency: .zero)
    var busy: Int
    let status: Int
    private(set) var requests = 0
    /// Paths of the subtitle requests, to see which session they went to.
    private(set) var paths: [String] = []

    init(busy: Int, status: Int = 200) {
        self.busy = busy
        self.status = status
    }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        guard let url = request.url, url.path.hasSuffix(".vtt") else { return try await inner.send(request) }
        requests += 1
        paths.append(url.path)
        if busy > 0 {
            busy -= 1
            let response = HTTPURLResponse(url: url, statusCode: 503, httpVersion: "HTTP/1.1", headerFields: ["Retry-After": "2"])!
            return (Data(), response)
        }
        if status != 200 {
            return (Data(), HTTPURLResponse(url: url, statusCode: status, httpVersion: "HTTP/1.1", headerFields: [:])!)
        }
        let body = Data("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello\n".utf8)
        return (body, HTTPURLResponse(url: url, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "text/vtt"])!)
    }
}

actor WaitLog {
    var all: [Int] = []
    func add(_ seconds: Int) { all.append(seconds) }
}

struct FeaturedPickerTests {
    static func item(_ id: String, _ kind: ItemKind, show: String? = nil, added: Double = 0, progress: WatchProgress? = nil) -> MediaItem {
        MediaItem(
            id: id, libraryId: "l", kind: kind, title: id, showId: show, durationSeconds: 3600,
            progress: progress, addedAt: Date(timeIntervalSince1970: 1_800_000_000 - added * 86400))
    }

    static let home = Home(
        continueWatching: [item("film-started", .movie, progress: WatchProgress(positionSeconds: 600, completed: false))],
        nextUp: [item("ep-next", .episode, show: "show-going")],
        recentlyAdded: [
            "films": [item("film-new", .movie, added: 1), item("film-older", .movie, added: 9), item("film-seen", .movie, added: 2, progress: WatchProgress(positionSeconds: 3600, completed: true))],
            "series": [item("ep-new", .episode, show: "show-new", added: 3), item("ep-going", .episode, show: "show-going", added: 4)],
        ])

    @Test func takesTurnsBetweenNewListedAndStarted() {
        let picked = FeaturedPicker.candidates(
            home: Self.home, watchlist: [Self.item("film-listed", .movie), Self.item("ep-x", .episode, show: "s")], seed: "anna|2026-12-8")
        let ids = picked.map(\.itemID)
        #expect(Set(ids) == ["film-new", "film-listed", "show-going", "film-started", "show-new"])
        #expect(!ids.contains("film-seen"), "finished films aren't suggested")
        #expect(picked.first { $0.itemID == "show-going" }?.reason == .nextUp)
        #expect(picked.first { $0.itemID == "film-listed" }?.reason == .watchlist)
        #expect(!ids.contains("ep-x") && !ids.contains("s"), "only films, videos and series from the list")
    }

    @Test func staysTheSameAllDayAndChangesTheNext() {
        let anna = "0193a1b2-0000-7000-8000-0000000000a1"
        let morning = Date(timeIntervalSince1970: 1_796_688_000 + 3600)
        let evening = morning.addingTimeInterval(20 * 3600)
        #expect(FeaturedPicker.seed(profileID: anna, date: morning) == FeaturedPicker.seed(profileID: anna, date: evening))
        let today = FeaturedPicker.candidates(home: Self.home, seed: FeaturedPicker.seed(profileID: anna, date: morning))
        #expect(today == FeaturedPicker.candidates(home: Self.home, seed: FeaturedPicker.seed(profileID: anna, date: evening)))
        let firsts = Set((0..<8).map { day in
            FeaturedPicker.candidates(home: Self.home, seed: FeaturedPicker.seed(profileID: anna, date: morning.addingTimeInterval(Double(day) * 86400))).first?.itemID
        })
        #expect(firsts.count > 1, "the first suggestion changes over a week")
    }

    @Test func serverChoiceDecodes() throws {
        let json = """
            {"continue_watching": [], "next_up": [], "recently_added": {},
             "featured": [{"id": "f", "library_id": "l", "kind": "movie", "title": "The Quiet Archive", "artwork": null,
                           "overview": "A night archivist.", "genres": ["Drama"], "reason": "next_up"},
                          {"id": "g", "library_id": "l", "kind": "show", "title": "Signal Hill", "reason": "something_new"}]}
            """
        let home = try JSONCoding.decoder().decode(Home.self, from: Data(json.utf8))
        #expect(home.featured?.map(\.reason) == [.nextUp, .unknown])
        #expect(home.featured?.first?.overview == "A night archivist.")
        let old = try JSONCoding.decoder().decode(Home.self, from: Data(#"{"continue_watching": [], "next_up": [], "recently_added": {}}"#.utf8))
        #expect(old.featured == nil)
    }
}
