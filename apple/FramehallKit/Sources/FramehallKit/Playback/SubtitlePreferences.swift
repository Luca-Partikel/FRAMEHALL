import Foundation

/// Where subtitles sit in the picture.
public enum SubtitlePosition: String, Sendable, CaseIterable, Codable {
    case bottom
    case top

    /// Line position for text subtitles, in percent of the picture height from the top
    /// (`kCMTextMarkupAttribute_OrthogonalLinePositionPercentageRelativeToWritingDirection`
    /// for horizontal text). Both keep clear of the title-safe edge.
    public var linePositionPercent: Double {
        switch self {
        case .bottom: 88
        case .top: 8
        }
    }
}

/// Subtitle choices per profile, kept on this device. A TV shared by several people keeps
/// each profile's choice apart.
public struct SubtitlePreferences {
    private let defaults: UserDefaults
    static let positionKey = "framehall.subtitles.position"

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func position(profileID: String?) -> SubtitlePosition {
        defaults.string(forKey: key(profileID)).flatMap(SubtitlePosition.init(rawValue:)) ?? .bottom
    }

    public func setPosition(_ position: SubtitlePosition, profileID: String?) {
        defaults.set(position.rawValue, forKey: key(profileID))
    }

    /// The `UserDefaults` key for a profile, for `@AppStorage`.
    public static func key(profileID: String?) -> String {
        "\(positionKey).\(profileID ?? "none")"
    }

    private func key(_ profileID: String?) -> String { Self.key(profileID: profileID) }
}
