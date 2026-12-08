import Foundation

/// A transfer that never finishes: the demo server serves no files, so demo downloads
/// keep the state they were given.
public final class IdleChunkTransfer: ChunkTransfer {
    public let events: AsyncStream<ChunkEvent>

    public init() {
        events = AsyncStream { _ in }
    }

    public func start(_ chunk: ChunkRequest) {}
    public func cancel(downloadID: String) {}
    public func activeDownloads() async -> Set<String> { [] }
}

extension DownloadCenter {
    /// Fills the current profile's downloads with examples in every state, for the demo
    /// server's screenshots and UI tests. The finished file is sparse: it lists, but
    /// doesn't play.
    public func seedDemoDownloads(now: Date = Date()) async {
        guard let owner = currentOwner, !items.contains(where: { owner.owns($0) }) else { return }
        let examples: [(String, String, String, DownloadQuality, Int64, OfflineItem.State, Double)] = [
            ("Nosferatu", "1922 · 1 h 34 min", "nosferatu", .original, 1_310_000_000, .completed, 1),
            ("Metropolis", "1927 · 2 h 33 min", "metropolis", .high, 2_870_000_000, .downloading, 0.42),
            ("The General", "1926 · 1 h 18 min", "general", .medium, 960_000_000, .paused(reason: .network), 0.18),
            ("Sherlock Jr.", "1924 · 45 min", "sherlock", .high, 540_000_000, .preparing(progress: 0.3), 0),
        ]
        for (offset, example) in examples.enumerated() {
            let (title, detail, slug, quality, size, state, fraction) = example
            let id = "01JDEMODOWNLOAD\(String(format: "%011d", offset + 1))"
            let server = ServerDownload(
                id: id, itemId: "demo-\(slug)", quality: quality, state: .ready, sizeBytes: size,
                fileName: "\(title).mp4", contentType: "video/mp4", url: "/api/v1/downloads/\(id)/file",
                subtitles: [DownloadSubtitle(index: 2, language: "deu", url: "/api/v1/downloads/\(id)/subtitles/2.vtt")],
                etag: "\"demo\"")
            var item = OfflineItem(
                server: server, serverID: owner.serverID, userID: owner.userID, profileID: owner.profileID,
                title: title, detail: detail, now: now.addingTimeInterval(-Double(offset) * 3600))
            item.state = state
            item.bytesReceived = Int64(Double(size) * fraction)
            if state == .completed {
                item.completedAt = now
                item.positionSeconds = 1250
                let media = await store.mediaURL(for: item)
                try? FileManager.default.createDirectory(
                    at: media.deletingLastPathComponent(), withIntermediateDirectories: true)
                if FileManager.default.createFile(atPath: media.path, contents: nil),
                    let handle = try? FileHandle(forWritingTo: media)
                {
                    try? handle.truncate(atOffset: UInt64(size))
                    try? handle.close()
                }
            }
            try? await store.save(item)
        }
        if let all = try? await store.items() { replaceItems(all) }
    }
}
