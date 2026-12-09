import Foundation

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif
import Observation

/// The server side a download needs: the API and a current access token.
/// `AuthenticatedClient` is one.
public protocol DownloadServer: Sendable {
    func send<Response>(_ endpoint: Endpoint<Response>) async throws(FramehallError) -> Response
    func accessToken() async throws(FramehallError) -> String
}

extension AuthenticatedClient: DownloadServer {}

/// Who is signed in where. Downloads belong to the account and profile that made them
/// (the server answers `404` for the file to any other profile).
public struct DownloadContext: Sendable {
    public var server: ServerRecord
    public var userID: String
    public var profileID: String?
    public var deviceName: String
    public var clientVersion: String
    public var api: any DownloadServer
    /// Shown when the server can't be reached and the downloads open from this device.
    public var username: String
    public var profileName: String
    /// The profile has a PIN: a shared device doesn't open its downloads offline.
    public var profileNeedsPin: Bool

    public init(
        server: ServerRecord, userID: String, profileID: String?, deviceName: String, clientVersion: String,
        api: any DownloadServer, username: String = "", profileName: String = "", profileNeedsPin: Bool = false
    ) {
        self.server = server
        self.userID = userID
        self.profileID = profileID
        self.deviceName = deviceName
        self.clientVersion = clientVersion
        self.api = api
        self.username = username
        self.profileName = profileName
        self.profileNeedsPin = profileNeedsPin
    }

    var owner: OfflineOwner {
        OfflineOwner(
            serverID: server.id, serverName: server.name, userID: userID, username: username, profileID: profileID,
            profileName: profileName, needsPin: profileNeedsPin)
    }

    func owns(_ item: OfflineItem) -> Bool {
        item.serverID == server.id && item.userID == userID && item.profileID == profileID
    }
}

/// A profile that downloaded something on this device, remembered so its downloads can be
/// opened while the server is out of reach.
public struct OfflineOwner: Codable, Sendable, Equatable, Hashable, Identifiable {
    public var serverID: String
    public var serverName: String
    public var userID: String
    public var username: String
    public var profileID: String?
    public var profileName: String
    public var needsPin: Bool

    public var id: String { "\(serverID)|\(userID)|\(profileID ?? "-")" }

    public func owns(_ item: OfflineItem) -> Bool {
        item.serverID == serverID && item.userID == userID && item.profileID == profileID
    }
}

/// Runs downloads one after another: asks the server for a download, waits while it
/// prepares a copy, fetches the file in ranges (each with a fresh token, resumable with
/// `If-Range`), then the subtitles, and keeps everything in the `OfflineStore`.
@MainActor
@Observable
public final class DownloadCenter {
    /// Every download on this device, newest first.
    public private(set) var items: [OfflineItem] = []
    /// Downloads over mobile data. Off by default: films are large.
    public var allowsCellular: Bool {
        didSet { defaults.set(allowsCellular, forKey: Self.cellularKey) }
    }
    public private(set) var lastError: String?
    /// Counts stored posters, so lists showing them load again.
    public private(set) var artworkRevision = 0
    /// Profiles that used downloads on this device, the most recent first.
    public private(set) var owners: [OfflineOwner] = []
    /// The profile whose downloads are in use now, if any.
    public var currentOwner: OfflineOwner? { context?.owner }
    /// Called when the server no longer chains to its pinned certificate (TR-3). The app
    /// passes it to `AppModel.stopIfCertificateChanged`; the download waits for pairing.
    public var onUntrustedCertificate: (@MainActor (FramehallError) -> Void)?

    public let store: OfflineStore
    private let transfer: any ChunkTransfer
    private let availableCapacity: @Sendable () -> Int64?
    private let chunkSize: Int64
    private let defaults: UserDefaults
    private let sleep: @Sendable (Duration) async -> Void
    private var context: DownloadContext?
    private var listener: Task<Void, Never>?
    private var poller: Task<Void, Never>?
    private var retries: [String: Int] = [:]
    private var started = false

    /// Keeps this much space free on the device.
    public static let reserveBytes: Int64 = 1 << 30
    static let cellularKey = "framehall.downloads.cellular"
    static let ownersKey = "framehall.downloads.owners"

    public init(
        store: OfflineStore, transfer: any ChunkTransfer, chunkSize: Int64 = ChunkPlan.defaultChunkSize,
        defaults: UserDefaults = .standard,
        availableCapacity: @escaping @Sendable () -> Int64? = DownloadCenter.deviceCapacity,
        sleep: @escaping @Sendable (Duration) async -> Void = { try? await Task.sleep(for: $0) }
    ) {
        self.store = store
        self.transfer = transfer
        self.chunkSize = chunkSize
        self.defaults = defaults
        self.availableCapacity = availableCapacity
        self.sleep = sleep
        allowsCellular = defaults.bool(forKey: Self.cellularKey)
        if let data = defaults.data(forKey: Self.ownersKey),
            let saved = try? JSONDecoder().decode([OfflineOwner].self, from: data)
        {
            owners = saved
        }
    }

    /// Downloads that open without the server: profiles with finished downloads. On a
    /// shared device (Apple TV) a profile with a PIN stays closed, because the PIN can only
    /// be checked by the server.
    public func offlineOwners(sharedDevice: Bool) -> [(owner: OfflineOwner, opens: Bool)] {
        owners.compactMap { owner in
            guard items.contains(where: { owner.owns($0) && $0.isPlayable }) else { return nil }
            return (owner, !(sharedDevice && owner.needsPin))
        }
    }

    private func remember(_ owner: OfflineOwner) {
        owners.removeAll { $0.id == owner.id }
        owners.insert(owner, at: 0)
        saveOwners()
    }

    private func saveOwners() {
        if let data = try? JSONEncoder().encode(owners) { defaults.set(data, forKey: Self.ownersKey) }
    }

    /// Bytes the downloads take on this device.
    public func bytesOnDevice() async -> Int64 {
        (try? await store.totalBytesOnDisk()) ?? 0
    }

    /// True where the system may delete downloads to free space (tvOS).
    public var downloadsArePurgeable: Bool { OfflineStore.isPurgeable }

    /// Loads the index and starts listening to the transfer. Safe to call more than once.
    public func start() async {
        guard !started else { return }
        started = true
        let events = transfer.events
        listener = Task { [weak self] in
            for await event in events {
                await self?.handle(event)
            }
        }
        let active = await transfer.activeDownloads()
        if let reconciled = try? await store.reconcile() {
            for var item in reconciled where item.state == .downloading && !active.contains(item.id) {
                item.state = .queued
                try? await store.save(item)
            }
        }
        await reload()
    }

    /// The downloads of the account and profile in use, or of the last one when offline.
    public func items(serverID: String?, userID: String?, profileID: String?) -> [OfflineItem] {
        items.filter { $0.serverID == serverID && $0.userID == userID && $0.profileID == profileID }
    }

    public func item(forItemID itemID: String) -> OfflineItem? {
        guard let context else { return nil }
        return items.first { $0.itemID == itemID && context.owns($0) }
    }

    /// Signed in with a profile: continue its downloads.
    public func attach(_ context: DownloadContext) async {
        await start()
        self.context = context
        remember(context.owner)
        for item in items where context.owns(item) {
            if case .paused(let reason) = item.state, reason != .user {
                await update(item.id) { $0.state = .queued }
            }
        }
        startPolling()
        await pump()
    }

    /// Signed out or switching profiles: stop transfers, keep the files.
    public func detach() async {
        poller?.cancel()
        poller = nil
        guard let context else { return }
        self.context = nil
        for item in items where context.owns(item) {
            switch item.state {
            case .queued, .downloading, .paused(reason: .network), .paused(reason: .storage):
                transfer.cancel(downloadID: item.id)
                await update(item.id) { $0.state = .paused(reason: .signedOut) }
            default:
                break
            }
        }
    }

    /// Signed out on purpose, or the server was removed from this device: deletes the
    /// account's downloads (every account's when `userID` is nil), so nobody opens them
    /// offline afterwards.
    public func removeAll(serverID: String, userID: String?) async {
        for item in items where item.serverID == serverID && (userID == nil || item.userID == userID) {
            transfer.cancel(downloadID: item.id)
        }
        if let context, context.server.id == serverID, userID == nil || context.userID == userID {
            poller?.cancel()
            poller = nil
            self.context = nil
        }
        try? await store.removeAll(serverID: serverID, userID: userID)
        owners.removeAll { $0.serverID == serverID && (userID == nil || $0.userID == userID) }
        saveOwners()
        await reload()
    }

    // MARK: Actions

    /// Asks the server for a download of `itemID` and queues it.
    @discardableResult
    public func download(
        itemID: String, versionID: String? = nil, title: String, detail: String? = nil,
        quality: DownloadQuality = .original
    ) async throws(FramehallError) -> OfflineItem {
        guard let context else { throw .signedOut(.sessionEnded) }
        if let existing = item(forItemID: itemID) { return existing }
        let server = try await context.api.send(
            API.createDownload(
                NewDownloadRequest(itemId: itemID, versionId: versionID, quality: quality, deviceName: context.deviceName)))
        let item = OfflineItem(
            server: server, serverID: context.server.id, userID: context.userID, profileID: context.profileID,
            title: title, detail: detail)
        do {
            try await store.save(item)
        } catch {
            throw .invalidResponse("the download couldn't be stored: \(error)")
        }
        await reload()
        await pump()
        return self.items.first { $0.id == item.id } ?? item
    }

    public func pause(_ id: String) async {
        transfer.cancel(downloadID: id)
        await update(id) { item in
            switch item.state {
            case .queued, .downloading, .preparing, .paused: item.state = .paused(reason: .user)
            default: break
            }
        }
        await pump()
    }

    public func resume(_ id: String) async {
        retries[id] = nil
        await update(id) { item in
            switch item.state {
            case .paused, .failed, .removedBySystem: item.state = .queued
            default: break
            }
        }
        await pump()
    }

    /// Deletes the files and, best effort, the server's download.
    public func remove(_ id: String) async {
        transfer.cancel(downloadID: id)
        let item = items.first { $0.id == id }
        try? await store.remove(id: id)
        await reload()
        if let item, let context, context.owns(item) {
            _ = try? await context.api.send(API.deleteDownload(id: id))
        }
        await pump()
    }

    public func mediaURL(for item: OfflineItem) async -> URL {
        await store.mediaURL(for: item)
    }

    public func subtitleURL(for item: OfflineItem, index: Int) async -> URL {
        await store.subtitleURL(for: item, index: index)
    }

    public func artworkURL(for item: OfflineItem) async -> URL {
        await store.artworkURL(for: item)
    }

    public func hasArtwork(_ id: String) async -> Bool {
        await store.hasArtwork(id: id)
    }

    /// Keeps a download's poster on the device (`AppModel.artwork` bytes).
    public func storeArtwork(_ data: Data, for id: String) async {
        guard (try? await store.storeArtwork(id: id, data: data)) != nil else { return }
        artworkRevision += 1
    }

    /// Records where offline playback stopped, for syncing with the server later.
    public func recordPosition(_ id: String, seconds: Double, at date: Date = Date()) async {
        await update(id) { item in
            item.positionSeconds = seconds
            item.playedAt = date
            item.progressNeedsSync = true
        }
    }

    // MARK: Engine

    /// Starts the oldest queued download of the current profile when none is running.
    func pump() async {
        guard let context else { return }
        let mine = items.filter { context.owns($0) }
        if mine.contains(where: { $0.state == .downloading }) { return }
        guard let next = mine.filter({ $0.state == .queued }).min(by: { $0.createdAt < $1.createdAt }) else { return }
        await advance(next.id)
    }

    func advance(_ id: String) async {
        guard let context, let item = items.first(where: { $0.id == id }), context.owns(item) else { return }
        switch item.state {
        case .queued, .downloading: break
        default: return
        }
        if item.sizeBytes > 0, item.bytesReceived >= item.sizeBytes {
            await fetchSubtitles(of: item, context: context)
            return
        }
        if let free = availableCapacity(), free - (item.sizeBytes - item.bytesReceived) < Self.reserveBytes {
            await update(id) { $0.state = .paused(reason: .storage) }
            return
        }
        guard let range = ChunkPlan.nextRange(received: item.bytesReceived, total: item.sizeBytes, chunkSize: chunkSize)
        else {
            await update(id) { $0.state = .failed(code: "download_size_unknown") }
            return
        }
        guard let request = await request(path: item.remotePath, context: context, id: id, range: range, etag: item.etag)
        else { return }
        await update(id) { $0.state = .downloading }
        transfer.start(ChunkRequest(downloadID: id, part: .media(offset: range.lowerBound), request: request))
    }

    private func fetchSubtitles(of item: OfflineItem, context: DownloadContext) async {
        guard let subtitle = item.subtitles.first(where: { !$0.downloaded && !failedSubtitles.contains("\(item.id)/\($0.index)") })
        else {
            await update(item.id) { item in
                item.state = .completed
                item.completedAt = Date()
            }
            await pump()
            return
        }
        guard let request = await request(path: subtitle.remotePath, context: context, id: item.id, range: nil, etag: nil)
        else { return }
        await update(item.id) { $0.state = .downloading }
        transfer.start(ChunkRequest(downloadID: item.id, part: .subtitle(index: subtitle.index), request: request))
    }

    private var failedSubtitles: Set<String> = []

    private func request(
        path: String, context: DownloadContext, id: String, range: ClosedRange<Int64>?, etag: String?
    ) async -> URLRequest? {
        guard let url = Self.url(for: path, on: context.server.address) else {
            await update(id) { $0.state = .failed(code: "download_url_invalid") }
            return nil
        }
        let token: String
        do {
            token = try await context.api.accessToken()
        } catch {
            await pauseForFailure(id, error)
            return nil
        }
        var request = URLRequest(url: url)
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("FRAMEHALL-Apple/\(context.clientVersion)", forHTTPHeaderField: "User-Agent")
        if let range {
            request.setValue(ChunkPlan.rangeHeader(range), forHTTPHeaderField: "Range")
            if let etag { request.setValue(etag, forHTTPHeaderField: "If-Range") }
        }
        request.allowsCellularAccess = allowsCellular
        return request
    }

    /// Only paths below `/api/v1/downloads/` on the same server; the bearer token never
    /// goes anywhere else.
    nonisolated static func url(for path: String, on address: ServerAddress) -> URL? {
        guard path.hasPrefix("/api/v1/downloads/"), !path.contains(".."), !path.contains("//"),
            !path.contains("?"), !path.contains("#")
        else { return nil }
        let url = address.url(forPath: path)
        guard url.host == address.url.host, url.scheme == address.url.scheme, url.port == address.url.port else {
            return nil
        }
        return url
    }

    func handle(_ event: ChunkEvent) async {
        // Late answers for a download that was paused, removed or belongs to another profile.
        guard let item = items.first(where: { $0.id == event.downloadID }), item.state == .downloading,
            context?.owns(item) == true
        else {
            if case .received(_, _, let file) = event.outcome { try? FileManager.default.removeItem(at: file) }
            return
        }
        switch event.outcome {
        case .failed(let error):
            if case .cancelled = error { return }
            await pauseForFailure(item.id, error)
        case .received(let status, let headers, let file):
            switch event.part {
            case .media(let offset):
                await received(item, offset: offset, status: status, headers: headers, file: file)
            case .subtitle(let index):
                if status == 200 {
                    try? await store.storeSubtitle(id: item.id, index: index, from: file)
                } else {
                    try? FileManager.default.removeItem(at: file)
                    failedSubtitles.insert("\(item.id)/\(index)")
                }
                await reload()
                if let context, let current = items.first(where: { $0.id == item.id }) {
                    await fetchSubtitles(of: current, context: context)
                }
            }
        }
    }

    private func received(_ item: OfflineItem, offset: Int64, status: Int, headers: [String: String], file: URL) async {
        let size = (try? FileManager.default.attributesOfItem(atPath: file.path)[.size] as? NSNumber)?.int64Value ?? 0
        switch status {
        case 401:
            try? FileManager.default.removeItem(at: file)
            await retryLater(item.id, code: "not_authenticated")
            return
        case 404:
            try? FileManager.default.removeItem(at: file)
            await update(item.id) { $0.state = .failed(code: "download_not_found") }
            await pump()
            return
        case 403:
            try? FileManager.default.removeItem(at: file)
            await update(item.id) { $0.state = .failed(code: "download_forbidden") }
            await pump()
            return
        default:
            break
        }
        guard item.sizeBytes > offset else {
            try? FileManager.default.removeItem(at: file)
            await refreshFromServer(item.id)
            return
        }
        let requested = offset...min(item.sizeBytes - 1, offset + chunkSize - 1)
        switch ChunkPlan.verdict(
            status: status, headers: headers, requested: requested, total: item.sizeBytes, etag: item.etag,
            receivedBytes: size)
        {
        case .accepted:
            do {
                try await store.appendChunk(id: item.id, offset: offset, from: file)
                retries[item.id] = nil
            } catch {
                await reload()
                await retryLater(item.id, code: "download_write_failed")
                return
            }
            await reload()
            await advance(item.id)
        case .changed:
            try? FileManager.default.removeItem(at: file)
            try? await store.discardPartialFile(id: item.id)
            await refreshFromServer(item.id)
        case .invalid:
            try? FileManager.default.removeItem(at: file)
            await retryLater(item.id, code: "download_bad_response")
        }
    }

    /// The server's copy changed (or was prepared): take its new size and validator.
    private func refreshFromServer(_ id: String) async {
        guard let context else { return }
        do {
            let server = try await context.api.send(API.download(id: id))
            await update(id) { item in
                item.sizeBytes = server.sizeBytes ?? item.sizeBytes
                item.etag = server.etag
                item.remotePath = server.url
                item.serverExpiresAt = server.expiresAt
                switch server.state {
                case .ready: item.state = .queued
                case .preparing: item.state = .preparing(progress: server.progress)
                case .failed: item.state = .failed(code: "download_preparation_failed")
                case .expired: item.state = .failed(code: "download_expired")
                case .other(let value): item.state = .failed(code: value)
                }
            }
        } catch {
            if error.code == "download_not_found" || error.problem?.status == 404 {
                await update(id) { $0.state = .failed(code: "download_not_found") }
            } else {
                await pauseForFailure(id, error)
                return
            }
        }
        await pump()
    }

    private func pauseForFailure(_ id: String, _ error: FramehallError) async {
        switch error {
        case .signedOut:
            await update(id) { $0.state = .paused(reason: .signedOut) }
        case .unreachable:
            await update(id) { $0.state = .paused(reason: .network) }
            await retryLater(id, code: nil)
        case .untrustedCertificate:
            // No retries: nothing gets through until the user pairs again.
            await update(id) { $0.state = .paused(reason: .network) }
            onUntrustedCertificate?(error)
        default:
            await retryLater(id, code: error.code ?? "download_failed")
        }
    }

    /// Up to five tries with growing pauses, then the download fails with `code`.
    private func retryLater(_ id: String, code: String?) async {
        let attempt = (retries[id] ?? 0) + 1
        retries[id] = attempt
        if attempt > 5 {
            retries[id] = nil
            await update(id) { $0.state = .failed(code: code ?? "download_failed") }
            await pump()
            return
        }
        if let code { lastError = code }
        await update(id) { item in
            if item.state == .downloading { item.state = .queued }
        }
        let delay = Duration.seconds(min(300, 5 * (1 << attempt)))
        Task { [weak self, sleep] in
            await sleep(delay)
            guard let self, let item = self.items.first(where: { $0.id == id }), self.context?.owns(item) == true
            else { return }
            await self.update(id) { item in
                if item.state == .paused(reason: .network) { item.state = .queued }
            }
            await self.pump()
        }
    }

    private func startPolling() {
        poller?.cancel()
        poller = Task { [weak self, sleep] in
            while !Task.isCancelled {
                guard let self else { return }
                let preparing = self.items.filter {
                    if case .preparing = $0.state { return self.context?.owns($0) == true }
                    return false
                }
                for item in preparing { await self.refreshFromServer(item.id) }
                await sleep(.seconds(preparing.isEmpty ? 60 : 10))
            }
        }
    }

    /// The `download.updated` event: look at that download again now.
    public func serverUpdated(downloadID: String) async {
        guard items.contains(where: { $0.id == downloadID }) else { return }
        if case .preparing = items.first(where: { $0.id == downloadID })?.state {
            await refreshFromServer(downloadID)
        }
    }

    // MARK: Index

    private func update(_ id: String, _ change: (inout OfflineItem) -> Void) async {
        guard var item = try? await store.item(id: id) else { return }
        let before = item
        change(&item)
        guard item != before else { return }
        try? await store.save(item)
        await reload()
    }

    private func reload() async {
        if let all = try? await store.items() { items = all }
    }

    func replaceItems(_ all: [OfflineItem]) { items = all }

    /// Free space for large files on this device.
    public nonisolated static func deviceCapacity() -> Int64? {
        // tvOS has no "important usage" capacity; it reports the plain free space below.
        #if canImport(Darwin) && !os(tvOS)
            let url = URL(fileURLWithPath: NSHomeDirectory())
            if let values = try? url.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]),
                let capacity = values.volumeAvailableCapacityForImportantUsage
            {
                return capacity
            }
        #endif
        guard let attributes = try? FileManager.default.attributesOfFileSystem(forPath: NSHomeDirectory()) else {
            return nil
        }
        return (attributes[.systemFreeSize] as? NSNumber)?.int64Value
    }
}
