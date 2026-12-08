import Foundation
import Testing
@testable import FramehallKit

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif

/// Changing the audio track (or a burned-in subtitle) while a film plays: a new session
/// replaces the old one at the same position (contract section 4, `replaces`).
struct AudioTrackContractTests {
    typealias Contract = ContractTests

    @Test func theDecisionAndTheTracksAreInTheContract() throws {
        let schemas = Contract.schemas
        let session = try #require(schemas["PlaybackSessionOut"]?["properties"] as? [String: Any])
        #expect((session["decision"] as? [String: Any])?["$ref"] as? String == "#/components/schemas/PlaybackDecision")
        let decision = try #require(schemas["PlaybackDecision"]?["properties"] as? [String: Any])
        #expect(decision["audio"] != nil && decision["subtitle"] != nil)
        #expect(schemas["AudioPlan"]?["required"] as? [String] == ["stream_index", "action", "codec"])
        let subtitlePlan = try #require(schemas["SubtitlePlan"]?["required"] as? [String])
        #expect(subtitlePlan.contains("stream_index") && subtitlePlan.contains("delivery"))
        #expect(Set(try #require(schemas["SubtitleDelivery"]?["enum"] as? [String])) == ["embedded", "external", "burn_in"])
        let audio = try #require(schemas["AudioOut"]?["properties"] as? [String: Any])
        for key in ["index", "codec", "channels", "language", "title", "default"] { #expect(audio[key] != nil, "\(key)") }
        let subtitle = try #require(schemas["framehall__library__item_schemas__SubtitleOut"]?["properties"] as? [String: Any])
        for key in ["index", "language", "title", "forced", "hearing_impaired", "text"] { #expect(subtitle[key] != nil, "\(key)") }
        let create = try #require(schemas["PlaybackSessionCreate"]?["properties"] as? [String: Any])
        #expect(create["replaces"] != nil)
        let capabilities = try #require(schemas["ClientCapabilities"]?["properties"] as? [String: Any])
        #expect(capabilities["audio_track_selection"] != nil)
    }

    @Test func aDirectlyPlayedFileKeepsAllItsTracks() {
        // The system player's own audio menu then offers every track of the file.
        #expect(ClientCapabilities.apple().audioTrackSelection == true)
        let body = try? JSONCoding.encoder().encode(ClientCapabilities.apple())
        let text = body.flatMap { String(data: $0, encoding: .utf8) } ?? ""
        #expect(text.contains("\"audio_track_selection\":true"))
    }

    @Test func theDecisionDecodes() throws {
        let json = """
            {"id":"s2","item_id":"i1","version_id":"v1","mode":"remux","delivery":"hls",
             "url":"/api/v1/stream/s2/fhp_secret/master.m3u8","subtitles":[],"duration_seconds":7321.5,
             "start_seconds":1800.5,"reasons":[{"code":"audio_track_selection","stream_index":2,"message":"m"}],
             "decision":{"mode":"remux","delivery":"hls","container":"mpegts",
                         "video":{"stream_index":0,"action":"copy","codec":"h264"},
                         "audio":{"stream_index":2,"action":"copy","codec":"ac3","channels":6,"sample_rate":48000,"bitrate":null},
                         "subtitle":{"stream_index":5,"delivery":"burn_in","format":"hdmv_pgs_subtitle"},
                         "estimated_bitrate":null,"reasons":[]},
             "expires_at":"2026-12-08T10:00:00Z"}
            """
        let session = try JSONCoding.decoder().decode(PlaybackSession.self, from: Data(json.utf8))
        #expect(session.decision == PlaybackDecisionInfo(audio: .init(streamIndex: 2), subtitle: .init(streamIndex: 5, delivery: "burn_in")))
        #expect(PlaybackTracks.burnedIn(in: session) == 5)
    }
}

struct PlaybackTracksTests {
    static let version = MediaVersion(
        id: "v1", fileName: "Leben und sterben lassen (1973).mkv", sizeBytes: 1, container: "matroska", durationSeconds: 7321,
        video: .init(codec: "h264", width: 1920, height: 800),
        audio: [
            .init(index: 1, codec: "ac3", channels: 6, language: "deu", title: "Deutsch AC3", default: true),
            .init(index: 2, codec: "ac3", channels: 6, language: "eng", title: "English"),
            .init(index: 3, codec: "aac", channels: 2, language: "eng", title: "Commentary"),
            .init(index: 4, codec: "aac", channels: 2, language: "eng", title: "Isolated score"),
        ],
        subtitles: [
            .init(index: 5, codec: "hdmv_pgs_subtitle", language: "deu", title: "SDH", hearingImpaired: true, text: false),
            .init(index: 6, codec: "subrip", language: "deu", forced: true),
            .init(index: 7, codec: "subrip", language: "eng", hearingImpaired: true),
            .init(index: nil, codec: "subrip", language: "fra"),
        ])

    @Test func listsTheTracksOfTheVersion() {
        let tracks = PlaybackTracks(version: Self.version)
        #expect(tracks.audio.map(\.index) == [1, 2, 3, 4])
        #expect(tracks.audio.map(\.number) == [1, 2, 3, 4])
        #expect(tracks.audio.map(\.needsTitle) == [false, false, true, true], "two English stereo tracks need their titles")
        #expect(tracks.canChooseAudio)
        #expect(tracks.pictureSubtitles.map(\.index) == [5])
        #expect(tracks.pictureSubtitles.first?.hearingImpaired == true)
        #expect(tracks.hearingImpaired == [7])
        #expect(tracks.language(ofAudio: 2) == "eng")
        #expect(tracks.language(ofAudio: 99) == nil)
    }

    @Test func thePlayingTrackComesFromTheDecisionElseTheDefault() {
        let tracks = PlaybackTracks(version: Self.version)
        #expect(tracks.playingAudio(in: nil) == 1)
        var session = PlaybackSession(
            id: "s", itemId: "i", versionId: "v1", mode: .remux, delivery: .hls, url: StreamPath("/api/v1/stream/s/t/master.m3u8"),
            subtitles: [], durationSeconds: nil, startSeconds: 0, reasons: [], expiresAt: nil)
        #expect(tracks.playingAudio(in: session) == 1)
        session.decision = PlaybackDecisionInfo(audio: .init(streamIndex: 2), subtitle: .init(streamIndex: 7, delivery: "external"))
        #expect(tracks.playingAudio(in: session) == 2)
        #expect(PlaybackTracks.burnedIn(in: session) == nil, "a text subtitle is drawn by the app")
    }

    @Test func aSingleTrackOffersNoChoice() {
        var version = Self.version
        version.audio = [version.audio[0]]
        #expect(!PlaybackTracks(version: version).canChooseAudio)
        let detail = MediaItemDetail(item: FeaturedPickerTests.item("film", .movie), versions: [version])
        #expect(PlaybackTracks(detail: detail, versionID: "v1") != nil)
        #expect(PlaybackTracks(detail: detail, versionID: "other") == nil)
    }
}

struct AudioPreferenceTests {
    @Test func eachProfileKeepsItsOwnLanguage() {
        let defaults = UserDefaults(suiteName: "fh-audio-\(UUID().uuidString)")!
        let preferences = AudioPreferences(defaults: defaults)
        #expect(preferences.language(profileID: "p1") == nil)
        #expect(preferences.choices(profileID: "p1").audioLanguages.isEmpty)
        preferences.setLanguage("deu", profileID: "p1")
        #expect(preferences.language(profileID: "p1") == "deu")
        #expect(preferences.choices(profileID: "p1").audioLanguages == ["deu"])
        #expect(preferences.language(profileID: "p2") == nil)
        preferences.setLanguage(nil, profileID: "p1")
        #expect(preferences.language(profileID: "p1") == nil)
    }
}

@MainActor
struct AudioTrackChangeTests {
    func signedIn(_ transport: any HTTPTransport) async throws -> AppModel {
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

    @Test func aNewTrackReplacesTheSessionAtThePosition() async throws {
        let model = try await DemoLibraryTests().signedIn("Anna")
        let film = try #require(try await model.loadItems(libraryID: DemoLibrary.filmsID).items.first)
        let stream = StreamSession(model: model, sleep: { _ in })
        await stream.start(itemID: film.id, capabilities: .apple(), choices: PlaybackChoices(audioLanguages: ["deu"]))
        #expect(stream.state == .ready)
        let first = try #require(stream.playback)
        #expect(first.decision?.audio?.streamIndex == 2, "the remembered language picks the German track")

        let changed = await stream.change(to: PlaybackChoices(audioStreamIndex: 1), at: 1800.5)
        #expect(changed)
        let second = try #require(stream.playback)
        #expect(second.id != first.id)
        #expect(second.startSeconds == 1800.5)
        #expect(second.decision?.audio?.streamIndex == 1)
        #expect(stream.choices.audioStreamIndex == 1)
        #expect(stream.trackChange == .idle)
        #expect(stream.state == .ready)

        // The old session ended on the server; the new one takes the reports.
        do throws(FramehallError) {
            try await model.reportPlayback(sessionID: first.id, PlaybackReport(positionSeconds: 1801, state: .playing))
            Issue.record("the replaced session still takes reports")
        } catch {
            #expect(error.problem?.status == 410)
        }
        await stream.report(seconds: 1810, state: .playing)
        #expect(stream.state == .ready)
        #expect(try await model.loadItem(film.id).item.resumeSeconds == 1810)
        await stream.stop(at: 1820)
        #expect(try await model.loadItem(film.id).item.resumeSeconds == 1820)
    }

    @Test func aRefusedChangeKeepsTheOldSession() async throws {
        let transport = RefusingReplacement()
        let model = try await signedIn(transport)
        let film = try #require(try await model.loadItems(libraryID: DemoLibrary.filmsID).items.first)
        let stream = StreamSession(model: model, sleep: { _ in })
        await stream.start(itemID: film.id, capabilities: .apple())
        let first = try #require(stream.playback)
        let url = stream.playerURL

        #expect(await stream.change(to: PlaybackChoices(audioStreamIndex: 2), at: 60) == false)
        guard case .failed = stream.trackChange else {
            Issue.record("expected a failed change, got \(stream.trackChange)")
            return
        }
        #expect(stream.playback?.id == first.id)
        #expect(stream.playerURL == url)
        #expect(stream.state == .ready)
        await stream.report(seconds: 70, state: .playing)
        #expect(stream.state == .ready, "the old session plays on")
    }

    @Test func subtitlesLoadFromTheNewSession() async throws {
        let transport = ConvertingSubtitles(busy: 0)
        let model = try await signedIn(transport)
        let film = try #require(try await model.loadItems(libraryID: DemoLibrary.filmsID).items.first)
        let stream = StreamSession(model: model, sleep: { _ in })
        await stream.start(itemID: film.id, capabilities: .apple())
        let subtitle = try #require(stream.playback?.subtitles.first)
        #expect(await stream.change(to: PlaybackChoices(audioStreamIndex: 2), at: 30))
        let current = try #require(stream.playback)
        #expect(await stream.cues(for: subtitle).map(\.text) == ["Hello"])
        let path = try #require(await transport.paths.last)
        #expect(path.contains(current.id), "the old session's subtitle URL has ended")
    }

    @Test func closingWhileTheNewStreamIsPreparedEndsTheNewSession() async throws {
        let model = try await DemoLibraryTests().signedIn("Anna")
        let film = try #require(try await model.loadItems(libraryID: DemoLibrary.filmsID).items.first)
        let stream = StreamSession(model: model, sleep: { _ in })
        await stream.start(itemID: film.id, capabilities: .apple())
        let first = try #require(stream.playback)
        // The player closes after the new session started, before it plays (AT-1).
        stream.afterPrepare = { await stream.stop(at: 1234) }

        #expect(await stream.change(to: PlaybackChoices(audioStreamIndex: 2), at: 1200) == false)
        #expect(stream.playback?.id == first.id, "the new session never reaches the player")
        #expect(stream.playerURL == nil)
        #expect(stream.trackChange == .idle)
        // It took the last position (AT-2) and ended: the account has room for 5 new ones.
        #expect(try await model.loadItem(film.id).item.resumeSeconds == 1234)
        for _ in 0..<5 {
            _ = try await model.startPlayback(PlaybackSessionRequest(itemId: film.id, capabilities: .apple()))
        }
    }

    @Test func closingWhileTheFirstStreamIsPreparedKeepsNothing() async throws {
        let model = try await DemoLibraryTests().signedIn("Anna")
        let film = try #require(try await model.loadItems(libraryID: DemoLibrary.filmsID).items.first)
        let stream = StreamSession(model: model, sleep: { _ in })
        stream.afterPrepare = { await stream.stop(at: nil) }
        await stream.start(itemID: film.id, capabilities: .apple())
        #expect(stream.playerURL == nil)
        #expect(stream.state != .ready)
        for _ in 0..<5 {
            _ = try await model.startPlayback(PlaybackSessionRequest(itemId: film.id, capabilities: .apple()))
        }
    }

    @Test func aClosedPlayerChangesNothing() async throws {
        let model = try await DemoLibraryTests().signedIn("Anna")
        let film = try #require(try await model.loadItems(libraryID: DemoLibrary.filmsID).items.first)
        let stream = StreamSession(model: model, sleep: { _ in })
        await stream.start(itemID: film.id, capabilities: .apple())
        await stream.stop(at: 10)
        #expect(await stream.change(to: PlaybackChoices(audioStreamIndex: 2), at: 10) == false)
    }
}

/// The demo server, refusing every session that replaces another.
actor RefusingReplacement: HTTPTransport {
    let inner = DemoTransport(core: DemoCore(), latency: .zero)

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        if let url = request.url, url.path.hasSuffix("/playback/sessions"), request.httpMethod == "POST",
            let body = request.httpBody, String(decoding: body, as: UTF8.self).contains("\"replaces\"")
        {
            let problem = Data(#"{"type":"about:blank","title":"Conflict","status":409,"code":"playback_session_limit","detail":"x"}"#.utf8)
            return (problem, HTTPURLResponse(url: url, statusCode: 409, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/problem+json"])!)
        }
        return try await inner.send(request)
    }
}

struct AudioLanguageMatchingTests {
    @Test func theSystemPlayersTagsMatchTheServersCodes() {
        #expect(PlaybackTracks.sameLanguage("de", "deu"))
        #expect(PlaybackTracks.sameLanguage("de-DE", "deu"))
        #expect(PlaybackTracks.sameLanguage("en", "eng"))
        #expect(!PlaybackTracks.sameLanguage("en", "deu"))
        #expect(!PlaybackTracks.sameLanguage("und", "und"))
        #expect(!PlaybackTracks.sameLanguage(nil, "deu"))
    }

    @Test func aChoiceInTheSystemMenuIsRememberedInTheFilesLanguage() {
        let tracks = PlaybackTracks(version: PlaybackTracksTests.version)
        #expect(tracks.audioLanguage(matching: "en") == "eng")
        #expect(tracks.audioLanguage(matching: "de-DE") == "deu")
        #expect(tracks.audioLanguage(matching: "fr") == nil)
        #expect(tracks.audioLanguage(matching: nil) == nil)
    }

    @Test func aTagOutsideTheFileBecomesTheServersCode() {
        #expect(PlaybackTracks.serverLanguage("fr") == "fra")
        #expect(PlaybackTracks.serverLanguage("de-DE") == "deu")
        #expect(PlaybackTracks.serverLanguage("und") == nil)
    }
}
