import Foundation

/// A download kept on this device, with what is needed to play it without the server.
public struct OfflineItem: Codable, Sendable, Equatable, Identifiable {
    public enum State: Codable, Sendable, Equatable {
        /// The server prepares the copy; `progress` 0…1 when known.
        case preparing(progress: Double?)
        case queued
        case downloading
        /// Stopped by the user, or waiting for the network or the server.
        case paused(reason: PauseReason)
        case failed(code: String)
        case completed
        /// The file was complete but is gone: tvOS cleared its cache.
        case removedBySystem
    }

    public enum PauseReason: String, Codable, Sendable, Equatable {
        case user, network, storage, signedOut
    }

    /// The server's download id.
    public var id: String
    public var serverID: String
    public var userID: String
    public var profileID: String?
    public var itemID: String
    public var versionID: String?
    public var title: String
    /// Episode or year line under the title.
    public var detail: String?
    public var quality: DownloadQuality
    public var sizeBytes: Int64
    public var etag: String?
    public var contentType: String?
    public var fileExtension: String
    /// Path of the file below the server address.
    public var remotePath: String
    public var subtitles: [OfflineSubtitle]
    public var bytesReceived: Int64
    public var state: State
    public var createdAt: Date
    public var completedAt: Date?
    /// When the server drops its prepared copy (transcoded qualities only).
    public var serverExpiresAt: Date?
    /// Playback position watched offline, synced with `PUT /items/{id}/progress`.
    public var positionSeconds: Double?
    public var playedAt: Date?
    public var progressNeedsSync: Bool

    public init(
        server: ServerDownload, serverID: String, userID: String, profileID: String?, title: String,
        detail: String? = nil, now: Date = Date()
    ) {
        id = server.id
        self.serverID = serverID
        self.userID = userID
        self.profileID = profileID
        itemID = server.itemId
        versionID = server.versionId
        self.title = title
        self.detail = detail
        quality = server.quality
        sizeBytes = server.sizeBytes ?? 0
        etag = server.etag
        contentType = server.contentType
        fileExtension = OfflineItem.fileExtension(fileName: server.fileName, contentType: server.contentType)
        remotePath = server.url
        subtitles = server.subtitles.map {
            OfflineSubtitle(index: $0.index, language: $0.language, forced: $0.forced ?? false, remotePath: $0.url)
        }
        bytesReceived = 0
        state = server.state == .preparing ? .preparing(progress: server.progress) : .queued
        createdAt = now
        progressNeedsSync = false
    }

    public var fraction: Double {
        guard sizeBytes > 0 else { return 0 }
        return min(1, Double(bytesReceived) / Double(sizeBytes))
    }

    public var isPlayable: Bool { state == .completed }

    /// A safe extension for the local file, from the server's file name or content type.
    static func fileExtension(fileName: String?, contentType: String?) -> String {
        let allowed = Set(["mp4", "m4v", "mov", "mkv", "webm", "avi", "ts", "m2ts"])
        if let ext = fileName.map({ ($0 as NSString).pathExtension.lowercased() }), allowed.contains(ext) {
            return ext
        }
        switch contentType?.lowercased() {
        case "video/quicktime": return "mov"
        case "video/x-matroska": return "mkv"
        case "video/x-m4v": return "m4v"
        default: return "mp4"
        }
    }
}

public struct OfflineSubtitle: Codable, Sendable, Equatable, Hashable {
    public var index: Int
    public var language: String?
    public var forced: Bool
    public var remotePath: String
    public var downloaded: Bool

    public init(index: Int, language: String?, forced: Bool, remotePath: String, downloaded: Bool = false) {
        self.index = index
        self.language = language
        self.forced = forced
        self.remotePath = remotePath
        self.downloaded = downloaded
    }
}

public enum OfflineStoreError: Error, Equatable, Sendable {
    case unexpectedOffset(expected: Int64, actual: Int64)
    case sizeMismatch(expected: Int64, actual: Int64)
    case unknownDownload
    case io(String)
}

/// Downloaded files and their index. One folder per download, named by the server's
/// download id (never by a title or file name from the server):
///
///     <root>/index.json
///     <root>/<id>/media.<ext>        complete file
///     <root>/<id>/media.<ext>.part   while downloading
///     <root>/<id>/subtitle-<n>.vtt
///     <root>/<id>/artwork            the poster, for the list and the lock screen
///
/// On iOS and iPadOS the root is in Application Support and excluded from backups. tvOS
/// gives apps no lasting storage, so there the root is in Caches and the system may clear
/// it; `reconcile()` notices.
public actor OfflineStore {
    public let root: URL
    private var index: [String: OfflineItem] = [:]
    private var loaded = false
    private let fileManager = FileManager.default

    public init(root: URL) {
        self.root = root
    }

    /// `Application Support/Offline` (excluded from backup), or `Caches/Offline` on tvOS.
    public static func defaultRoot() -> URL {
        #if os(tvOS)
            let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        #else
            let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        #endif
        return base.appendingPathComponent("Offline", isDirectory: true)
    }

    /// True where the system may delete downloads to free space (tvOS).
    public static var isPurgeable: Bool {
        #if os(tvOS)
            true
        #else
            false
        #endif
    }

    // MARK: Index

    public func items() throws(OfflineStoreError) -> [OfflineItem] {
        try load()
        return index.values.sorted { $0.createdAt > $1.createdAt }
    }

    public func item(id: String) throws(OfflineStoreError) -> OfflineItem? {
        try load()
        return index[id]
    }

    public func save(_ item: OfflineItem) throws(OfflineStoreError) {
        try load()
        try validate(id: item.id)
        index[item.id] = item
        try persist()
    }

    /// Deletes the item's files and forgets it.
    public func remove(id: String) throws(OfflineStoreError) {
        try load()
        index[id] = nil
        if (try? validate(id: id)) != nil {
            try? fileManager.removeItem(at: folder(for: id))
        }
        try persist()
    }

    /// Removes every download of a server account, for example after signing out for good.
    public func removeAll(serverID: String, userID: String? = nil) throws(OfflineStoreError) {
        for item in try items() where item.serverID == serverID && (userID == nil || item.userID == userID) {
            try remove(id: item.id)
        }
    }

    /// Brings the index in line with the files: partial downloads continue from what is
    /// on disk, and complete files that disappeared are marked `removedBySystem`.
    @discardableResult
    public func reconcile() throws(OfflineStoreError) -> [OfflineItem] {
        try load()
        var changed = false
        for (id, var item) in index {
            switch item.state {
            case .completed:
                let size = fileSize(mediaURL(for: item))
                if size != item.sizeBytes {
                    item.state = .removedBySystem
                    item.bytesReceived = 0
                    try? fileManager.removeItem(at: partURL(for: item))
                    for i in item.subtitles.indices { item.subtitles[i].downloaded = false }
                    index[id] = item
                    changed = true
                }
            case .queued, .downloading, .paused, .failed:
                let size = fileSize(partURL(for: item)) ?? 0
                if size != item.bytesReceived {
                    item.bytesReceived = min(size, item.sizeBytes)
                    index[id] = item
                    changed = true
                }
            case .preparing, .removedBySystem:
                break
            }
        }
        if changed { try persist() }
        return index.values.sorted { $0.createdAt > $1.createdAt }
    }

    public func totalBytesOnDisk() throws(OfflineStoreError) -> Int64 {
        try load()
        return index.values.reduce(0) { total, item in
            total + (item.state == .completed ? item.sizeBytes : item.bytesReceived)
        }
    }

    // MARK: Files

    public func mediaURL(for item: OfflineItem) -> URL {
        folder(for: item.id).appendingPathComponent("media.\(item.fileExtension)")
    }

    public func subtitleURL(for item: OfflineItem, index: Int) -> URL {
        folder(for: item.id).appendingPathComponent("subtitle-\(index).vtt")
    }

    /// The download's poster as the server sent it; absent until stored.
    public func artworkURL(for item: OfflineItem) -> URL {
        folder(for: item.id).appendingPathComponent("artwork")
    }

    /// The largest poster kept for a download.
    public static let artworkLimit = 2 << 20

    /// Keeps the poster of a download, so the list and the lock screen show it without the
    /// server. Removing the download removes it too.
    public func storeArtwork(id: String, data: Data) throws(OfflineStoreError) {
        try load()
        guard let item = index[id] else { throw .unknownDownload }
        guard !data.isEmpty, data.count <= Self.artworkLimit else { throw .io("artwork of \(data.count) bytes") }
        try ensureFolder(for: item)
        do {
            try data.write(to: artworkURL(for: item), options: [.atomic])
        } catch {
            throw .io(String(describing: error))
        }
    }

    public func hasArtwork(id: String) -> Bool {
        guard Self.isValid(id: id) else { return false }
        return fileManager.fileExists(atPath: folder(for: id).appendingPathComponent("artwork").path)
    }

    func partURL(for item: OfflineItem) -> URL {
        folder(for: item.id).appendingPathComponent("media.\(item.fileExtension).part")
    }

    /// Appends a received chunk that starts at `offset` to the partial file and records
    /// the progress. When the file is complete it is checked against `sizeBytes` and moved
    /// into place. The chunk file is consumed.
    @discardableResult
    public func appendChunk(id: String, offset: Int64, from chunk: URL) throws(OfflineStoreError) -> OfflineItem {
        try load()
        guard var item = index[id] else {
            try? fileManager.removeItem(at: chunk)
            throw .unknownDownload
        }
        defer { try? fileManager.removeItem(at: chunk) }
        let part = partURL(for: item)
        try ensureFolder(for: item)
        let current = fileSize(part) ?? 0
        guard current == offset else { throw .unexpectedOffset(expected: current, actual: offset) }
        do {
            if !fileManager.fileExists(atPath: part.path) {
                _ = fileManager.createFile(atPath: part.path, contents: nil)
            }
            let output = try FileHandle(forWritingTo: part)
            defer { try? output.close() }
            try output.seekToEnd()
            let input = try FileHandle(forReadingFrom: chunk)
            defer { try? input.close() }
            while let data = try input.read(upToCount: 1 << 20), !data.isEmpty {
                try output.write(contentsOf: data)
            }
        } catch {
            throw .io(String(describing: error))
        }
        item.bytesReceived = fileSize(part) ?? 0
        if item.bytesReceived > item.sizeBytes, item.sizeBytes > 0 {
            try? fileManager.removeItem(at: part)
            item.bytesReceived = 0
            index[id] = item
            try persist()
            throw .sizeMismatch(expected: item.sizeBytes, actual: item.bytesReceived)
        }
        if item.bytesReceived == item.sizeBytes {
            let media = mediaURL(for: item)
            try? fileManager.removeItem(at: media)
            do {
                try fileManager.moveItem(at: part, to: media)
            } catch {
                throw .io(String(describing: error))
            }
        }
        index[id] = item
        try persist()
        return item
    }

    /// Starts the file over, for example when the server's copy changed.
    public func discardPartialFile(id: String) throws(OfflineStoreError) {
        try load()
        guard var item = index[id] else { throw .unknownDownload }
        try? fileManager.removeItem(at: partURL(for: item))
        item.bytesReceived = 0
        index[id] = item
        try persist()
    }

    /// Stores a downloaded subtitle file.
    public func storeSubtitle(id: String, index subtitleIndex: Int, from file: URL) throws(OfflineStoreError) {
        try load()
        guard var item = index[id] else {
            try? fileManager.removeItem(at: file)
            throw .unknownDownload
        }
        try ensureFolder(for: item)
        let target = subtitleURL(for: item, index: subtitleIndex)
        try? fileManager.removeItem(at: target)
        do {
            try fileManager.moveItem(at: file, to: target)
        } catch {
            throw .io(String(describing: error))
        }
        if let position = item.subtitles.firstIndex(where: { $0.index == subtitleIndex }) {
            item.subtitles[position].downloaded = true
        }
        index[id] = item
        try persist()
    }

    /// Where a transfer puts what it received, inside the download's folder so moving it
    /// never crosses volumes. Synchronous and free of the index, because a background
    /// session must move its file before its delegate call returns.
    public static func stagingURL(root: URL, id: String, part: DownloadPart) -> URL? {
        guard isValid(id: id) else { return nil }
        let folder = root.appendingPathComponent(id, isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        switch part {
        case .media(let offset): return folder.appendingPathComponent("chunk-\(offset).tmp")
        case .subtitle(let index): return folder.appendingPathComponent("subtitle-\(index).tmp")
        }
    }

    // MARK: Private

    private func folder(for id: String) -> URL {
        root.appendingPathComponent(id, isDirectory: true)
    }

    /// Download ids are ULIDs from the server; anything that could leave the root is refused.
    static func isValid(id: String) -> Bool {
        let allowed = CharacterSet(charactersIn: "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_")
        return !id.isEmpty && id.count <= 64 && id.unicodeScalars.allSatisfy(allowed.contains)
    }

    private func validate(id: String) throws(OfflineStoreError) {
        guard Self.isValid(id: id) else { throw .unknownDownload }
    }

    private func ensureFolder(for item: OfflineItem) throws(OfflineStoreError) {
        do {
            try fileManager.createDirectory(at: folder(for: item.id), withIntermediateDirectories: true)
        } catch {
            throw .io(String(describing: error))
        }
    }

    private func fileSize(_ url: URL) -> Int64? {
        guard let attributes = try? fileManager.attributesOfItem(atPath: url.path) else { return nil }
        return (attributes[.size] as? NSNumber)?.int64Value
    }

    private var indexURL: URL { root.appendingPathComponent("index.json") }

    private func load() throws(OfflineStoreError) {
        guard !loaded else { return }
        do {
            try fileManager.createDirectory(at: root, withIntermediateDirectories: true)
            #if !os(tvOS) && !os(Linux)
                var values = URLResourceValues()
                values.isExcludedFromBackup = true
                var url = root
                try? url.setResourceValues(values)
            #endif
            if let data = try? Data(contentsOf: indexURL) {
                let items = try JSONDecoder.offline.decode([OfflineItem].self, from: data)
                index = Dictionary(uniqueKeysWithValues: items.map { ($0.id, $0) })
            }
            loaded = true
        } catch {
            throw .io(String(describing: error))
        }
    }

    private func persist() throws(OfflineStoreError) {
        do {
            let data = try JSONEncoder.offline.encode(index.values.sorted { $0.createdAt < $1.createdAt })
            try data.write(to: indexURL, options: [.atomic])
        } catch {
            throw .io(String(describing: error))
        }
    }
}

extension JSONEncoder {
    fileprivate static var offline: JSONEncoder {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .millisecondsSince1970
        return encoder
    }
}

extension JSONDecoder {
    fileprivate static var offline: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .millisecondsSince1970
        return decoder
    }
}
