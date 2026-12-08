import Foundation

// Playback sessions (contract v0.3.1 section 4; Media Engine's ClientCapabilities and
// PlaybackRequest). The server decides Direct Play, remux or transcode from what the
// player says it can play.

/// A media path with the stream token in it. It opens one playback session's files, so it
/// is never logged, stored or shown (Security ST-8): printing it gives a placeholder.
public struct StreamPath: Codable, Sendable, Equatable, Hashable, CustomStringConvertible,
    CustomDebugStringConvertible, CustomReflectable
{
    /// The path (or URL) exactly as the server sent it. Use only to build the player's URL.
    public let rawValue: String

    public init(_ rawValue: String) { self.rawValue = rawValue }

    public init(from decoder: any Decoder) throws {
        rawValue = try decoder.singleValueContainer().decode(String.self)
    }

    public func encode(to encoder: any Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(rawValue)
    }

    public var description: String { "<stream path>" }
    public var debugDescription: String { "<stream path>" }
    public var customMirror: Mirror { Mirror(self, children: []) }

    /// The absolute URL on `server`. Only paths under `/api/v1/stream/` are accepted, so a
    /// changed answer cannot point the player anywhere else.
    public func url(on server: URL) -> URL? {
        guard let url = URL(string: rawValue, relativeTo: server)?.absoluteURL,
            url.scheme == server.scheme, url.host == server.host, url.port == server.port,
            url.path.hasPrefix("/api/v1/stream/")
        else { return nil }
        return url
    }
}

public enum PlaybackMode: String, Codable, Sendable {
    case directPlay = "direct_play"
    case remux
    case directStream = "direct_stream"
    case transcode
    case unknown

    public init(from decoder: any Decoder) throws {
        let value = try decoder.singleValueContainer().decode(String.self)
        self = PlaybackMode(rawValue: value) ?? .unknown
    }
}

public enum PlaybackDelivery: String, Codable, Sendable {
    case file
    case hls
    case unknown

    public init(from decoder: any Decoder) throws {
        let value = try decoder.singleValueContainer().decode(String.self)
        self = PlaybackDelivery(rawValue: value) ?? .unknown
    }
}

/// Why the server didn't play the file as it is.
public struct PlaybackReason: Codable, Sendable, Equatable {
    public var code: String
    public var streamIndex: Int?
    public var message: String
}

/// A text subtitle of the session, as WebVTT.
public struct PlaybackSubtitle: Codable, Sendable, Equatable, Identifiable {
    public var index: Int
    public var language: String?
    public var name: String?
    public var forced: Bool
    public var format: String
    public var url: StreamPath

    public var id: Int { index }
}

/// What the server decided for a session's audio and subtitle (`PlaybackDecision`). The
/// apps read only which streams it chose.
public struct PlaybackDecisionInfo: Codable, Sendable, Equatable {
    public struct Audio: Codable, Sendable, Equatable {
        public var streamIndex: Int

        public init(streamIndex: Int) { self.streamIndex = streamIndex }
    }

    public struct Subtitle: Codable, Sendable, Equatable {
        public var streamIndex: Int
        /// `external` (a separate file the app draws), `embedded` or `burn_in` (in the picture).
        public var delivery: String

        public init(streamIndex: Int, delivery: String) {
            self.streamIndex = streamIndex
            self.delivery = delivery
        }
    }

    public var audio: Audio?
    public var subtitle: Subtitle?

    public init(audio: Audio? = nil, subtitle: Subtitle? = nil) {
        self.audio = audio
        self.subtitle = subtitle
    }
}

/// `POST /playback/sessions` answer.
public struct PlaybackSession: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var itemId: String
    public var versionId: String
    public var mode: PlaybackMode
    public var delivery: PlaybackDelivery
    public var url: StreamPath
    public var subtitles: [PlaybackSubtitle]
    public var durationSeconds: Double?
    public var startSeconds: Double
    public var reasons: [PlaybackReason]
    public var expiresAt: Date?
    /// The audio track the session plays and the subtitle in its picture, if any.
    public var decision: PlaybackDecisionInfo? = nil
}

/// `POST /playback/sessions/{id}/progress`.
public struct PlaybackReport: Codable, Sendable, Equatable {
    public enum State: String, Codable, Sendable {
        case playing
        case paused
        case buffering
    }

    public var positionSeconds: Double
    public var state: State

    public init(positionSeconds: Double, state: State) {
        self.positionSeconds = positionSeconds
        self.state = state
    }
}

/// HDR formats a screen shows natively.
public enum DynamicRange: String, Codable, Sendable, CaseIterable {
    case sdr
    case hdr10
    case hdr10Plus = "hdr10_plus"
    case hlg
    case dolbyVision = "dolby_vision"
}

/// What the player can play (Media Engine `ClientCapabilities`). Unknown fields are refused
/// by the server, so this sends exactly the documented ones.
public struct ClientCapabilities: Codable, Sendable, Equatable {
    public struct Video: Codable, Sendable, Equatable {
        public var codec: String
        public var profiles: [String]?
        public var maxLevel: Int?
        public var maxWidth: Int?
        public var maxHeight: Int?
        public var maxBitDepth: Int
        public var maxFrameRate: Double?
        public var dynamicRanges: [DynamicRange]
        public var interlaced: Bool
        public var codecTags: [String]?
    }

    public struct Audio: Codable, Sendable, Equatable {
        public var codec: String
        public var maxChannels: Int
    }

    public var containers: [String]
    public var videoCodecs: [Video]
    public var audioCodecs: [Audio]
    public var subtitleFormats: [String]
    public var embeddedSubtitleCodecs: [String]
    public var hls: Bool
    public var audioTrackSelection: Bool
    public var maxBitrate: Int?

    /// AVPlayer on iPhone, iPad and Apple TV. `dynamicRanges` and `av1` come from the
    /// device at run time (screen and hardware decoder). Subtitles always arrive as separate
    /// WebVTT, because the app draws them itself at the profile's position (top or bottom).
    /// The system player switches between the audio tracks of a file it plays directly, so
    /// such a file keeps all its tracks. A stream the server remuxes or transcodes carries one
    /// track; the apps change it with a new session (`replaces`).
    public static func apple(
        dynamicRanges: Set<DynamicRange> = [.sdr], av1: Bool = false, maxHeight: Int = 2160, maxBitrate: Int? = nil
    ) -> ClientCapabilities {
        let maxWidth = maxHeight >= 2160 ? 3840 : maxHeight * 16 / 9
        let ranges = DynamicRange.allCases.filter { $0 == .sdr || dynamicRanges.contains($0) }
        var video: [Video] = [
            Video(
                codec: "h264", profiles: ["Constrained Baseline", "Baseline", "Main", "High"], maxLevel: 52,
                maxWidth: min(maxWidth, 3840), maxHeight: min(maxHeight, 2160), maxBitDepth: 8, maxFrameRate: 60,
                dynamicRanges: [.sdr], interlaced: false, codecTags: nil),
            Video(
                codec: "hevc", profiles: ["Main", "Main 10"], maxLevel: 153, maxWidth: maxWidth, maxHeight: maxHeight,
                maxBitDepth: 10, maxFrameRate: 60, dynamicRanges: ranges, interlaced: false,
                codecTags: ["hvc1", "dvh1"]),
        ]
        if av1 {
            video.append(Video(
                codec: "av1", profiles: ["Main"], maxLevel: nil, maxWidth: maxWidth, maxHeight: maxHeight,
                maxBitDepth: 10, maxFrameRate: 60, dynamicRanges: ranges.filter { $0 != .dolbyVision }, interlaced: false,
                codecTags: ["av01"]))
        }
        return ClientCapabilities(
            containers: ["mp4", "m4v", "mov"],
            videoCodecs: video,
            audioCodecs: [
                Audio(codec: "aac", maxChannels: 8),
                Audio(codec: "ac3", maxChannels: 6),
                Audio(codec: "eac3", maxChannels: 8),
                Audio(codec: "alac", maxChannels: 8),
                Audio(codec: "flac", maxChannels: 8),
                Audio(codec: "mp3", maxChannels: 2),
            ],
            subtitleFormats: ["webvtt"],
            embeddedSubtitleCodecs: [],
            hls: true,
            audioTrackSelection: true,
            maxBitrate: maxBitrate)
    }
}

/// The viewer's choices for one playback (Media Engine `PlaybackRequest`).
public struct PlaybackChoices: Codable, Sendable, Equatable {
    public var audioStreamIndex: Int?
    /// Nil means no subtitles.
    public var subtitleStreamIndex: Int?
    public var audioLanguages: [String]
    public var maxBitrate: Int?
    public var maxHeight: Int?
    public var allowDirectPlay: Bool
    /// Text tracks as renditions in `master.m3u8`. The apps draw subtitles themselves from
    /// `subtitles[].url` (at the profile's position), so they leave them out: otherwise the
    /// system player adds a subtitle menu of its own.
    public var subtitleRenditions: Bool

    public init(
        audioStreamIndex: Int? = nil, subtitleStreamIndex: Int? = nil, audioLanguages: [String] = [],
        maxBitrate: Int? = nil, maxHeight: Int? = nil, allowDirectPlay: Bool = true, subtitleRenditions: Bool = false
    ) {
        self.audioStreamIndex = audioStreamIndex
        self.subtitleStreamIndex = subtitleStreamIndex
        self.audioLanguages = audioLanguages
        self.maxBitrate = maxBitrate
        self.maxHeight = maxHeight
        self.allowDirectPlay = allowDirectPlay
        self.subtitleRenditions = subtitleRenditions
    }
}

/// `POST /playback/sessions` body.
public struct PlaybackSessionRequest: Codable, Sendable, Equatable {
    public var itemId: String
    public var versionId: String?
    public var startSeconds: Double
    public var capabilities: ClientCapabilities
    public var request: PlaybackChoices
    /// A session of this account to end first (audio track change).
    public var replaces: String?

    public init(
        itemId: String, versionId: String? = nil, startSeconds: Double = 0, capabilities: ClientCapabilities,
        request: PlaybackChoices = PlaybackChoices(), replaces: String? = nil
    ) {
        self.itemId = itemId
        self.versionId = versionId
        self.startSeconds = startSeconds
        self.capabilities = capabilities
        self.request = request
        self.replaces = replaces
    }
}
