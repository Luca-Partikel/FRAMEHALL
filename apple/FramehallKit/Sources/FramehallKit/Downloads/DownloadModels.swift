import Foundation

/// The qualities Core offers for a download (contract v0.3, section 5). `original` is the
/// file itself; the others are MP4 copies the server prepares (HEVC, or H.264 for
/// `compatible`).
public enum DownloadQuality: Codable, Sendable, Hashable {
    case original, high, medium, low, compatible
    case other(String)

    public var rawValue: String {
        switch self {
        case .original: "original"
        case .high: "high"
        case .medium: "medium"
        case .low: "low"
        case .compatible: "compatible"
        case .other(let value): value
        }
    }

    public init(rawValue: String) {
        switch rawValue {
        case "original": self = .original
        case "high": self = .high
        case "medium": self = .medium
        case "low": self = .low
        case "compatible": self = .compatible
        default: self = .other(rawValue)
        }
    }

    public init(from decoder: any Decoder) throws {
        self.init(rawValue: try decoder.singleValueContainer().decode(String.self))
    }

    public func encode(to encoder: any Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(rawValue)
    }
}

/// A download as the server describes it (`POST /downloads`, `GET /downloads/{id}`).
public struct ServerDownload: Codable, Sendable, Equatable, Identifiable {
    public enum State: Codable, Sendable, Equatable {
        case ready, preparing, failed, expired
        case other(String)

        public init(from decoder: any Decoder) throws {
            switch try decoder.singleValueContainer().decode(String.self) {
            case "ready": self = .ready
            case "preparing": self = .preparing
            case "failed": self = .failed
            case "expired": self = .expired
            case let value: self = .other(value)
            }
        }

        public func encode(to encoder: any Encoder) throws {
            var container = encoder.singleValueContainer()
            switch self {
            case .ready: try container.encode("ready")
            case .preparing: try container.encode("preparing")
            case .failed: try container.encode("failed")
            case .expired: try container.encode("expired")
            case .other(let value): try container.encode(value)
            }
        }
    }

    public var id: String
    public var itemId: String
    public var versionId: String?
    public var quality: DownloadQuality
    public var state: State
    /// Preparation progress 0…1 while `preparing`.
    public var progress: Double?
    public var sizeBytes: Int64?
    public var fileName: String?
    public var contentType: String?
    /// Path of the file below the server address, for example `/api/v1/downloads/{id}/file`.
    public var url: String
    public var subtitles: [DownloadSubtitle]
    /// Strong validator of the file, sent back in `If-Range` when resuming.
    public var etag: String?
    public var createdAt: Date?
    public var expiresAt: Date?

    public init(
        id: String, itemId: String, versionId: String? = nil, quality: DownloadQuality, state: State,
        progress: Double? = nil, sizeBytes: Int64?, fileName: String?, contentType: String?, url: String,
        subtitles: [DownloadSubtitle] = [], etag: String?, createdAt: Date? = nil, expiresAt: Date? = nil
    ) {
        self.id = id
        self.itemId = itemId
        self.versionId = versionId
        self.quality = quality
        self.state = state
        self.progress = progress
        self.sizeBytes = sizeBytes
        self.fileName = fileName
        self.contentType = contentType
        self.url = url
        self.subtitles = subtitles
        self.etag = etag
        self.createdAt = createdAt
        self.expiresAt = expiresAt
    }

    enum CodingKeys: String, CodingKey {
        case id, itemId, versionId, quality, state, progress, sizeBytes, fileName, contentType, url, subtitles
        case etag, createdAt, expiresAt
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(String.self, forKey: .id)
        itemId = try container.decode(String.self, forKey: .itemId)
        versionId = try container.decodeIfPresent(String.self, forKey: .versionId)
        quality = try container.decode(DownloadQuality.self, forKey: .quality)
        state = try container.decode(State.self, forKey: .state)
        progress = try container.decodeIfPresent(Double.self, forKey: .progress)
        sizeBytes = try container.decodeIfPresent(Int64.self, forKey: .sizeBytes)
        fileName = try container.decodeIfPresent(String.self, forKey: .fileName)
        contentType = try container.decodeIfPresent(String.self, forKey: .contentType)
        url = try container.decode(String.self, forKey: .url)
        subtitles = try container.decodeIfPresent([DownloadSubtitle].self, forKey: .subtitles) ?? []
        etag = try container.decodeIfPresent(String.self, forKey: .etag)
        createdAt = try container.decodeIfPresent(Date.self, forKey: .createdAt)
        expiresAt = try container.decodeIfPresent(Date.self, forKey: .expiresAt)
    }
}

public struct DownloadSubtitle: Codable, Sendable, Equatable, Hashable {
    public var index: Int
    public var language: String?
    public var forced: Bool?
    public var url: String

    public init(index: Int, language: String?, forced: Bool? = nil, url: String) {
        self.index = index
        self.language = language
        self.forced = forced
        self.url = url
    }
}

public struct NewDownloadRequest: Encodable, Sendable {
    public var itemId: String
    public var versionId: String?
    public var quality: DownloadQuality
    public var deviceName: String

    public init(itemId: String, versionId: String? = nil, quality: DownloadQuality, deviceName: String) {
        self.itemId = itemId
        self.versionId = versionId
        self.quality = quality
        self.deviceName = deviceName
    }
}

extension API {
    /// Asks the server for a download. `original` is ready at once; other qualities are
    /// prepared first (`state` `preparing`).
    public static func createDownload(_ request: NewDownloadRequest) -> Endpoint<ServerDownload> {
        Endpoint(.post, "/api/v1/downloads", body: request)
    }

    public static func downloads(cursor: String? = nil, limit: Int = 100) -> Endpoint<Page<ServerDownload>> {
        var query = [URLQueryItem(name: "limit", value: String(limit))]
        if let cursor { query.append(URLQueryItem(name: "cursor", value: cursor)) }
        return Endpoint(.get, "/api/v1/downloads", query: query)
    }

    public static func download(id: String) -> Endpoint<ServerDownload> {
        Endpoint(.get, "/api/v1/downloads/\(pathComponent(id))")
    }

    /// Also frees the server's prepared copy.
    public static func deleteDownload(id: String) -> Endpoint<NoContent> {
        Endpoint(.delete, "/api/v1/downloads/\(pathComponent(id))")
    }
}
