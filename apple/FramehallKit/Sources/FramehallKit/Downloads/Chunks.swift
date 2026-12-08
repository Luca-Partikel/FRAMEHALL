import Foundation

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif

/// Files are fetched in byte ranges, each one its own request with a fresh access token.
/// Access tokens live 15 minutes, a film can take hours, and a background transfer that the
/// system resumes later would otherwise replay an expired token and lose its progress.
public enum ChunkPlan {
    /// 64 MiB: a few minutes even on slow links, few requests on fast ones.
    public static let defaultChunkSize: Int64 = 64 << 20

    /// The next range to fetch, or nil when the file is complete.
    public static func nextRange(received: Int64, total: Int64, chunkSize: Int64 = defaultChunkSize)
        -> ClosedRange<Int64>?
    {
        guard total > 0, received < total, chunkSize > 0 else { return nil }
        return received...min(total - 1, received + chunkSize - 1)
    }

    public static func rangeHeader(_ range: ClosedRange<Int64>) -> String {
        "bytes=\(range.lowerBound)-\(range.upperBound)"
    }

    public enum Verdict: Equatable, Sendable {
        /// The bytes asked for (a `206` with a matching `Content-Range`, or a `200` for the
        /// whole file when the request started at 0).
        case accepted
        /// The server's file is no longer the one being resumed: start over.
        case changed
        /// The answer can't be used; retry later.
        case invalid(String)
    }

    /// Checks a file response against the range that was asked for.
    public static func verdict(
        status: Int, headers: [String: String], requested: ClosedRange<Int64>, total: Int64, etag: String?,
        receivedBytes: Int64
    ) -> Verdict {
        let header = { (name: String) in
            headers.first { $0.key.caseInsensitiveCompare(name) == .orderedSame }?.value
        }
        if let etag, let answered = header("ETag"), answered != etag {
            return .changed
        }
        switch status {
        case 206:
            guard let contentRange = header("Content-Range"), let parsed = parseContentRange(contentRange) else {
                return .invalid("missing Content-Range")
            }
            if let size = parsed.total, size != total { return .changed }
            guard parsed.range == requested else { return .invalid("unexpected range \(contentRange)") }
            guard receivedBytes == Int64(requested.count) else { return .invalid("short body") }
            return .accepted
        case 200:
            // If-Range did not match, or the server ignored the range.
            if requested.lowerBound == 0, receivedBytes == total {
                return .accepted
            }
            return .changed
        case 416:
            return .changed
        default:
            return .invalid("status \(status)")
        }
    }

    /// `bytes 0-99/1000` or `bytes 0-99/*`.
    static func parseContentRange(_ value: String) -> (range: ClosedRange<Int64>, total: Int64?)? {
        let trimmed = value.trimmingCharacters(in: .whitespaces)
        guard trimmed.lowercased().hasPrefix("bytes ") else { return nil }
        let spec = trimmed.dropFirst(6)
        let parts = spec.split(separator: "/", maxSplits: 1)
        guard parts.count == 2 else { return nil }
        let bounds = parts[0].split(separator: "-", maxSplits: 1)
        guard bounds.count == 2, let first = Int64(bounds[0]), let last = Int64(bounds[1]), first <= last else {
            return nil
        }
        let total = parts[1] == "*" ? nil : Int64(parts[1])
        if parts[1] != "*", total == nil { return nil }
        return (first...last, total)
    }
}

/// What a transfer fetches for a download: a range of the media file, or a subtitle file.
public enum DownloadPart: Sendable, Equatable, Hashable {
    case media(offset: Int64)
    case subtitle(index: Int)
}

/// One request of one download, as handed to a `ChunkTransfer`.
public struct ChunkRequest: Sendable, Equatable {
    public var downloadID: String
    public var part: DownloadPart
    public var request: URLRequest

    public init(downloadID: String, part: DownloadPart, request: URLRequest) {
        self.downloadID = downloadID
        self.part = part
        self.request = request
    }
}

/// What came back for a request. `file` was moved into the download's folder and belongs to
/// the receiver.
public struct ChunkEvent: Sendable {
    public enum Outcome: Sendable {
        case received(status: Int, headers: [String: String], file: URL)
        case failed(FramehallError)
    }

    public var downloadID: String
    public var part: DownloadPart
    public var outcome: Outcome

    public init(downloadID: String, part: DownloadPart, outcome: Outcome) {
        self.downloadID = downloadID
        self.part = part
        self.outcome = outcome
    }
}

/// Moves bytes. On iPhone, iPad and Apple TV a background `URLSession` that keeps going when
/// the app is suspended; in tests a fake. Results arrive as events, also after the system
/// relaunched the app for a transfer that finished while it was not running.
public protocol ChunkTransfer: AnyObject, Sendable {
    var events: AsyncStream<ChunkEvent> { get }
    func start(_ chunk: ChunkRequest)
    func cancel(downloadID: String)
    /// Download ids with a transfer still in flight.
    func activeDownloads() async -> Set<String>
}
