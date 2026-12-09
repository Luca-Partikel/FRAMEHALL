import Foundation

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif
import Synchronization
import Testing

@testable import FramehallKit

/// A file server with `Range` and `If-Range`, standing in for `GET /downloads/{id}/file`.
final class FakeTransfer: ChunkTransfer, Sendable {
    struct State {
        var file = Data()
        var etag = "\"v1\""
        var subtitles: [Int: Data] = [:]
        var failNext: [FramehallError] = []
        var ignoresRange = false
        var requests: [URLRequest] = []
        var changeAfterRequests: (count: Int, file: Data, etag: String)?
    }

    let root: URL
    let state = Mutex(State())
    let events: AsyncStream<ChunkEvent>
    private let continuation: AsyncStream<ChunkEvent>.Continuation

    init(root: URL) {
        self.root = root
        (events, continuation) = AsyncStream.makeStream(of: ChunkEvent.self)
    }

    func start(_ chunk: ChunkRequest) {
        let answer = state.withLock { state -> ChunkEvent.Outcome in
            state.requests.append(chunk.request)
            if let change = state.changeAfterRequests, state.requests.count > change.count {
                state.file = change.file
                state.etag = change.etag
                state.changeAfterRequests = nil
            }
            if !state.failNext.isEmpty { return .failed(state.failNext.removeFirst()) }
            guard let target = OfflineStore.stagingURL(root: root, id: chunk.downloadID, part: chunk.part) else {
                return .failed(.invalidResponse("bad id"))
            }
            switch chunk.part {
            case .subtitle(let index):
                guard let data = state.subtitles[index] else {
                    _ = FileManager.default.createFile(atPath: target.path, contents: Data())
                    return .received(status: 404, headers: [:], file: target)
                }
                _ = FileManager.default.createFile(atPath: target.path, contents: data)
                return .received(status: 200, headers: ["Content-Type": "text/vtt"], file: target)
            case .media:
                let file = state.file
                let range = chunk.request.value(forHTTPHeaderField: "Range")
                let ifRange = chunk.request.value(forHTTPHeaderField: "If-Range")
                if state.ignoresRange || range == nil || (ifRange != nil && ifRange != state.etag) {
                    _ = FileManager.default.createFile(atPath: target.path, contents: file)
                    return .received(status: 200, headers: ["ETag": state.etag], file: target)
                }
                let spec = range!.dropFirst("bytes=".count).split(separator: "-")
                let first = Int(spec[0])!
                let last = min(Int(spec[1])!, file.count - 1)
                _ = FileManager.default.createFile(atPath: target.path, contents: file.subdata(in: first..<(last + 1)))
                return .received(
                    status: 206, headers: ["ETag": state.etag, "Content-Range": "bytes \(first)-\(last)/\(file.count)"],
                    file: target)
            }
        }
        let event = ChunkEvent(downloadID: chunk.downloadID, part: chunk.part, outcome: answer)
        let continuation = continuation
        Task { continuation.yield(event) }
    }

    func cancel(downloadID: String) {}
    func activeDownloads() async -> Set<String> { [] }
}

/// `POST /downloads`, `GET /downloads/{id}` and `DELETE /downloads/{id}`.
actor FakeDownloadServer: DownloadServer {
    var download: ServerDownload
    var deleted: [String] = []
    var tokens = 0

    init(download: ServerDownload) { self.download = download }

    func set(_ change: @Sendable (inout ServerDownload) -> Void) { change(&download) }

    func accessToken() async throws(FramehallError) -> String {
        tokens += 1
        return "fha_test_\(tokens)"
    }

    func send<Response>(_ endpoint: Endpoint<Response>) async throws(FramehallError) -> Response {
        let json: String
        switch (endpoint.method, endpoint.path) {
        case (.post, "/api/v1/downloads"), (.get, "/api/v1/downloads/\(download.id)"):
            json = Self.json(download)
        case (.delete, "/api/v1/downloads/\(download.id)"):
            deleted.append(download.id)
            json = "{}"
        default:
            throw .unexpectedStatus(404)
        }
        do {
            return try JSONCoding.decoder().decode(Response.self, from: Data(json.utf8))
        } catch {
            throw .invalidResponse("\(error)")
        }
    }

    static func json(_ download: ServerDownload) -> String {
        let state: String
        switch download.state {
        case .ready: state = "ready"
        case .preparing: state = "preparing"
        case .failed: state = "failed"
        case .expired: state = "expired"
        case .other(let value): state = value
        }
        let subtitles = download.subtitles.map {
            #"{"index": \#($0.index), "language": "\#($0.language ?? "und")", "url": "\#($0.url)"}"#
        }.joined(separator: ",")
        return #"""
            {"id": "\#(download.id)", "item_id": "\#(download.itemId)", "version_id": null,
             "quality": "\#(download.quality.rawValue)", "state": "\#(state)", "progress": \#(download.progress.map { "\($0)" } ?? "null"),
             "size_bytes": \#(download.sizeBytes ?? 0), "file_name": "Film (2024).mp4", "content_type": "video/mp4",
             "url": "\#(download.url)", "subtitles": [\#(subtitles)], "etag": \#(download.etag.map { "\"\\\"\($0.trimmingCharacters(in: CharacterSet(charactersIn: "\"")))\\\"\"" } ?? "null"),
             "created_at": "2026-12-08T06:00:00Z", "expires_at": null}
            """#
    }
}

@MainActor
struct DownloadTests {
    let root: URL
    let transfer: FakeTransfer
    let file = Data((0..<25).map { UInt8($0) })

    init() {
        root = FileManager.default.temporaryDirectory.appendingPathComponent("fh-offline-\(UUID().uuidString)")
        transfer = FakeTransfer(root: root)
        transfer.state.withLock {
            $0.file = Data((0..<25).map { UInt8($0) })
            $0.subtitles = [3: Data("WEBVTT\n\n00:00.000 --> 00:01.000\nHallo\n".utf8)]
        }
    }

    func makeCenter(capacity: Int64? = 50 << 30) -> DownloadCenter {
        let defaults = UserDefaults(suiteName: "fh-tests-\(UUID().uuidString)")!
        return DownloadCenter(
            store: OfflineStore(root: root), transfer: transfer, chunkSize: 10, defaults: defaults,
            availableCapacity: { capacity }, sleep: { _ in try? await Task.sleep(for: .milliseconds(2)) })
    }

    func serverDownload(size: Int64 = 25, state: ServerDownload.State = .ready) -> ServerDownload {
        ServerDownload(
            id: "01JDOWNLOAD0000000000000001", itemId: "item-1", quality: .original, state: state, sizeBytes: size,
            fileName: "Film (2024).mp4", contentType: "video/mp4", url: "/api/v1/downloads/01JDOWNLOAD0000000000000001/file",
            subtitles: [DownloadSubtitle(index: 3, language: "deu", url: "/api/v1/downloads/01JDOWNLOAD0000000000000001/subtitles/3.vtt")],
            etag: "\"v1\"")
    }

    func context(_ server: FakeDownloadServer, profile: String? = "p1") throws -> DownloadContext {
        DownloadContext(
            server: ServerRecord(id: "server-1", address: try ServerAddress.parse("media.example.com"), name: "Hall", version: "0.1"),
            userID: "u1", profileID: profile, deviceName: "Test iPhone", clientVersion: "0.1.0", api: server)
    }

    func waitFor(_ center: DownloadCenter, _ condition: (OfflineItem) -> Bool) async throws -> OfflineItem {
        for _ in 0..<500 {
            if let item = center.items.first, condition(item) { return item }
            try await Task.sleep(for: .milliseconds(5))
        }
        Issue.record("timed out, state \(String(describing: center.items.first?.state))")
        throw CancellationError()
    }

    @Test func downloadsInRangesThenTheSubtitles() async throws {
        let server = FakeDownloadServer(download: serverDownload())
        let center = makeCenter()
        await center.attach(try context(server))
        try await center.download(itemID: "item-1", title: "Film")
        let item = try await waitFor(center) { $0.state == .completed }

        #expect(try Data(contentsOf: await center.mediaURL(for: item)) == file)
        #expect(item.subtitles.first?.downloaded == true)
        let requests = transfer.state.withLock { $0.requests }
        #expect(requests.map { $0.value(forHTTPHeaderField: "Range") } == ["bytes=0-9", "bytes=10-19", "bytes=20-24", nil])
        #expect(requests.allSatisfy { $0.value(forHTTPHeaderField: "Authorization")?.hasPrefix("Bearer fha_test_") == true })
        #expect(requests.dropLast().allSatisfy { $0.value(forHTTPHeaderField: "If-Range") == "\"v1\"" })
        #expect(Set(requests.compactMap { $0.value(forHTTPHeaderField: "Authorization") }).count == 4, "a fresh token per request")
        #expect(requests.allSatisfy { $0.url?.host == "media.example.com" })
        #expect(requests.allSatisfy { !$0.allowsCellularAccess }, "Wi-Fi only unless the user allows mobile data")
    }

    @Test func continuesAfterTheNetworkDropped() async throws {
        transfer.state.withLock { $0.failNext = [] }
        let server = FakeDownloadServer(download: serverDownload())
        let center = makeCenter()
        await center.attach(try context(server))
        transfer.state.withLock { state in
            // The first range arrives, then the network fails once.
            state.changeAfterRequests = nil
        }
        try await center.download(itemID: "item-1", title: "Film")
        _ = try await waitFor(center) { $0.state == .completed }
        transfer.state.withLock { $0.requests = [] }

        // Second film: fail the second range with a network error.
        let other = FakeTransfer(root: root)
        other.state.withLock {
            $0.file = Data((0..<25).map { UInt8($0) })
            $0.failNext = []
        }
        let center2 = DownloadCenter(
            store: OfflineStore(root: root.appendingPathComponent("second")), transfer: other, chunkSize: 10,
            defaults: UserDefaults(suiteName: "fh-tests-\(UUID().uuidString)")!, availableCapacity: { 50 << 30 },
            sleep: { _ in try? await Task.sleep(for: .milliseconds(2)) })
        var download = serverDownload()
        download.subtitles = []
        await center2.attach(try context(FakeDownloadServer(download: download)))
        other.state.withLock { $0.failNext = [] }
        try await center2.download(itemID: "item-1", title: "Film")
        other.state.withLock { $0.failNext = [.unreachable(.offline)] }
        let item = try await waitFor(center2) { $0.state == .completed }
        #expect(try Data(contentsOf: await center2.mediaURL(for: item)) == file)
    }

    @Test func startsOverWhenTheServersFileChanged() async throws {
        let changed = Data((100..<125).map { UInt8($0) })
        transfer.state.withLock { $0.changeAfterRequests = (1, changed, "\"v2\"") }
        let server = FakeDownloadServer(download: serverDownload())
        let center = makeCenter()
        await center.attach(try context(server))
        try await center.download(itemID: "item-1", title: "Film")
        // After the first range the file changes; the server then reports the new validator.
        try await Task.sleep(for: .milliseconds(20))
        await server.set { $0.etag = "\"v2\"" }
        let item = try await waitFor(center) { $0.state == .completed }
        #expect(try Data(contentsOf: await center.mediaURL(for: item)) == changed)
        #expect(item.etag == "\"v2\"")
    }

    @Test func waitsWhenTheDeviceIsFull() async throws {
        let server = FakeDownloadServer(download: serverDownload(size: 2 << 30))
        let center = makeCenter(capacity: 2 << 30)
        await center.attach(try context(server))
        try await center.download(itemID: "item-1", title: "Film")
        let item = try await waitFor(center) { $0.state == .paused(reason: .storage) }
        #expect(item.bytesReceived == 0)
        #expect(transfer.state.withLock { $0.requests.isEmpty })
    }

    @Test func waitsWhileTheServerPreparesACopy() async throws {
        let server = FakeDownloadServer(download: serverDownload(state: .preparing))
        let center = makeCenter()
        await center.attach(try context(server))
        try await center.download(itemID: "item-1", title: "Film", quality: .high)
        _ = try await waitFor(center) { if case .preparing = $0.state { return true } else { return false } }
        await server.set { $0.state = .ready }
        await center.serverUpdated(downloadID: "01JDOWNLOAD0000000000000001")
        _ = try await waitFor(center) { $0.state == .completed }
    }

    @Test func anotherProfileDoesNotContinueTheDownload() async throws {
        let server = FakeDownloadServer(download: serverDownload())
        let center = makeCenter()
        await center.attach(try context(server))
        transfer.state.withLock { $0.failNext = [.unreachable(.offline)] }
        try await center.download(itemID: "item-1", title: "Film")
        await center.detach()
        await center.attach(try context(server, profile: "p2"))
        try await Task.sleep(for: .milliseconds(100))
        #expect(center.items.first?.state == .paused(reason: .signedOut))
        #expect(center.items(serverID: "server-1", userID: "u1", profileID: "p2").isEmpty)
    }

    @Test func aChangedCertificateHoldsTheDownloadWithoutRetrying() async throws {
        let server = FakeDownloadServer(download: serverDownload())
        let center = makeCenter()
        var reported: [FramehallError] = []
        center.onUntrustedCertificate = { reported.append($0) }
        await center.attach(try context(server))
        let presented = ServerCertificate(
            sha256: "AA", subject: "Other", der: Data([0x30]), serverSubject: "x", isSelfSigned: true,
            source: .handshake, presentedChain: [])
        transfer.state.withLock { $0.failNext = [.untrustedCertificate(presented, pinned: "E8:7D")] }
        try await center.download(itemID: "item-1", title: "Film")
        _ = try await waitFor(center) { $0.state == .paused(reason: .network) }
        try await Task.sleep(for: .milliseconds(100))
        #expect(center.items.first?.state == .paused(reason: .network))
        #expect(reported.count == 1)
        #expect(transfer.state.withLock { $0.requests.count } == 1)
    }

    @Test func finishedDownloadsOpenWithoutTheServer() async throws {
        let server = FakeDownloadServer(download: serverDownload())
        let center = makeCenter()
        var context = try context(server)
        context.profileName = "Anna"
        context.profileNeedsPin = true
        await center.attach(context)
        #expect(center.offlineOwners(sharedDevice: false).isEmpty, "nothing finished yet")
        try await center.download(itemID: "item-1", title: "Film")
        _ = try await waitFor(center) { $0.state == .completed }
        await center.detach()

        let phone = center.offlineOwners(sharedDevice: false)
        #expect(phone.map(\.owner.profileName) == ["Anna"])
        #expect(phone.first?.opens == true)
        #expect(center.offlineOwners(sharedDevice: true).first?.opens == false, "a TV can't check the PIN offline")

        await center.removeAll(serverID: "server-1", userID: "u1")
        #expect(center.owners.isEmpty)
    }

    @Test func demoDownloadsShowEveryState() async throws {
        let center = DownloadCenter(
            store: OfflineStore(root: root), transfer: IdleChunkTransfer(),
            defaults: UserDefaults(suiteName: "fh-demo-\(UUID().uuidString)")!, availableCapacity: { 50 << 30 })
        await center.attach(try context(FakeDownloadServer(download: serverDownload())))
        await center.seedDemoDownloads()
        #expect(center.items.count == 4)
        let reconciled = try await center.store.reconcile()
        #expect(reconciled.filter { $0.state == .completed }.count == 1, "the sparse file has the full size")
        await center.seedDemoDownloads()
        #expect(center.items.count == 4, "seeding twice adds nothing")
    }

    @Test func removingDeletesTheFilesAndTheServersDownload() async throws {
        let server = FakeDownloadServer(download: serverDownload())
        let center = makeCenter()
        await center.attach(try context(server))
        let created = try await center.download(itemID: "item-1", title: "Film")
        let completed = try await waitFor(center) { $0.state == .completed }
        let media = await center.mediaURL(for: completed)
        await center.remove(created.id)
        #expect(center.items.isEmpty)
        #expect(!FileManager.default.fileExists(atPath: media.path))
        #expect(await server.deleted == [created.id])
    }

    @Test func keepsThePosterUntilTheDownloadIsRemoved() async throws {
        let server = FakeDownloadServer(download: serverDownload())
        let center = makeCenter()
        await center.attach(try context(server))
        let created = try await center.download(itemID: "item-1", title: "Film")
        #expect(await !center.hasArtwork(created.id))
        let poster = Data([0xFF, 0xD8, 0xFF, 0xE0, 1, 2, 3])
        await center.storeArtwork(poster, for: created.id)
        #expect(await center.hasArtwork(created.id))
        #expect(center.artworkRevision == 1)
        let url = await center.artworkURL(for: created)
        #expect(try Data(contentsOf: url) == poster)

        // Nothing for unknown downloads, nothing too large, nothing outside the root.
        await center.storeArtwork(poster, for: "01JUNKNOWN0000000000000001")
        await center.storeArtwork(Data(count: OfflineStore.artworkLimit + 1), for: created.id)
        await center.storeArtwork(poster, for: "../escape")
        #expect(center.artworkRevision == 1)
        #expect(try Data(contentsOf: url) == poster)
        #expect(await !center.hasArtwork("../escape"))

        _ = try await waitFor(center) { $0.state == .completed }
        await center.remove(created.id)
        #expect(!FileManager.default.fileExists(atPath: url.path))
    }

    @Test func aFileTheSystemClearedIsNoticed() async throws {
        let server = FakeDownloadServer(download: serverDownload())
        let center = makeCenter()
        await center.attach(try context(server))
        try await center.download(itemID: "item-1", title: "Film")
        let item = try await waitFor(center) { $0.state == .completed }
        try FileManager.default.removeItem(at: await center.mediaURL(for: item))
        let reconciled = try await center.store.reconcile()
        #expect(reconciled.first?.state == .removedBySystem)
    }
}

struct ChunkPlanTests {
    @Test func plansRanges() {
        #expect(ChunkPlan.nextRange(received: 0, total: 25, chunkSize: 10) == 0...9)
        #expect(ChunkPlan.nextRange(received: 20, total: 25, chunkSize: 10) == 20...24)
        #expect(ChunkPlan.nextRange(received: 25, total: 25, chunkSize: 10) == nil)
        #expect(ChunkPlan.nextRange(received: 0, total: 0, chunkSize: 10) == nil)
        #expect(ChunkPlan.rangeHeader(10...19) == "bytes=10-19")
    }

    @Test func checksAnswers() {
        let partial = ["Content-Range": "bytes 10-19/25", "ETag": "\"v1\""]
        #expect(ChunkPlan.verdict(status: 206, headers: partial, requested: 10...19, total: 25, etag: "\"v1\"", receivedBytes: 10) == .accepted)
        #expect(ChunkPlan.verdict(status: 206, headers: partial, requested: 10...19, total: 25, etag: "\"v2\"", receivedBytes: 10) == .changed)
        #expect(ChunkPlan.verdict(status: 206, headers: ["content-range": "bytes 10-19/30"], requested: 10...19, total: 25, etag: nil, receivedBytes: 10) == .changed)
        #expect(ChunkPlan.verdict(status: 206, headers: partial, requested: 10...19, total: 25, etag: nil, receivedBytes: 9) == .invalid("short body"))
        #expect(ChunkPlan.verdict(status: 200, headers: [:], requested: 0...9, total: 25, etag: nil, receivedBytes: 25) == .accepted)
        #expect(ChunkPlan.verdict(status: 200, headers: [:], requested: 10...19, total: 25, etag: nil, receivedBytes: 25) == .changed)
        #expect(ChunkPlan.verdict(status: 206, headers: [:], requested: 10...19, total: 25, etag: nil, receivedBytes: 10) == .invalid("missing Content-Range"))
        #expect(ChunkPlan.parseContentRange("bytes 0-99/*")?.total == nil)
        #expect(ChunkPlan.parseContentRange("bytes 5-1/10") == nil)
    }

    @Test func sendsTheTokenOnlyToTheSameServer() throws {
        let address = try ServerAddress.parse("https://media.example.com:8443")
        #expect(DownloadCenter.url(for: "/api/v1/downloads/01J/file", on: address)?.absoluteString
            == "https://media.example.com:8443/api/v1/downloads/01J/file")
        #expect(DownloadCenter.url(for: "https://evil.example/api/v1/downloads/x", on: address) == nil)
        #expect(DownloadCenter.url(for: "//evil.example/api/v1/downloads/x", on: address) == nil)
        #expect(DownloadCenter.url(for: "/api/v1/auth/me", on: address) == nil)
        #expect(DownloadCenter.url(for: "/api/v1/downloads/../auth/me", on: address) == nil)
    }

    @Test func picksASafeFileExtension() {
        #expect(OfflineItem.fileExtension(fileName: "Film (2024).MKV", contentType: nil) == "mkv")
        #expect(OfflineItem.fileExtension(fileName: "../../evil.sh", contentType: "video/mp4") == "mp4")
        #expect(OfflineItem.fileExtension(fileName: nil, contentType: "video/quicktime") == "mov")
    }
}
