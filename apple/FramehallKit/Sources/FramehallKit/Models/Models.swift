import Foundation

/// `GET /api/v1/system/info`: public server identification.
public struct SystemInfo: Codable, Sendable, Equatable {
    public var product: String
    public var version: String
    public var apiVersion: String
    public var serverName: String

    public init(product: String, version: String, apiVersion: String, serverName: String) {
        self.product = product
        self.version = version
        self.apiVersion = apiVersion
        self.serverName = serverName
    }
}

/// `GET /api/v1/setup`.
public struct SetupStatus: Codable, Sendable, Equatable {
    public var setupRequired: Bool
}

public enum Role: String, Codable, Sendable, Equatable, CaseIterable {
    case superadmin
    case admin
    case user
    case child

    /// Values this app does not know yet decode as `.user`, which has the fewest rights
    /// of an adult account; the server decides permissions anyway.
    public init(from decoder: any Decoder) throws {
        let value = try decoder.singleValueContainer().decode(String.self)
        self = Role(rawValue: value.lowercased()) ?? .user
    }
}

/// The signed-in account (`user` in login and `/auth/me` answers).
public struct User: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var username: String
    public var role: Role
    public var passwordChangeRequired: Bool

    public init(id: String, username: String, role: Role, passwordChangeRequired: Bool) {
        self.id = id
        self.username = username
        self.role = role
        self.passwordChangeRequired = passwordChangeRequired
    }

    public var isAdministrator: Bool { role == .superadmin || role == .admin }
}

/// A signed-in device (`session` objects).
public struct DeviceSession: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var deviceName: String
    public var platform: String
    public var clientVersion: String?
    public var ipAddress: String?
    public var profileId: String?
    public var createdAt: Date
    public var lastSeenAt: Date
    public var refreshExpiresAt: Date?
    public var expiresAt: Date
    public var current: Bool

    public init(
        id: String, deviceName: String, platform: String, clientVersion: String?, ipAddress: String?,
        profileId: String?, createdAt: Date, lastSeenAt: Date, refreshExpiresAt: Date?, expiresAt: Date,
        current: Bool
    ) {
        self.id = id
        self.deviceName = deviceName
        self.platform = platform
        self.clientVersion = clientVersion
        self.ipAddress = ipAddress
        self.profileId = profileId
        self.createdAt = createdAt
        self.lastSeenAt = lastSeenAt
        self.refreshExpiresAt = refreshExpiresAt
        self.expiresAt = expiresAt
        self.current = current
    }
}

/// Login, setup and refresh answers.
public struct TokenResponse: Codable, Sendable, Equatable {
    public var tokenType: String
    public var accessToken: String?
    public var accessExpiresAt: Date
    public var refreshToken: String?
    public var refreshExpiresAt: Date
    public var csrfToken: String?
    public var user: User
    public var session: DeviceSession
}

/// `GET /api/v1/auth/me`.
public struct Me: Codable, Sendable, Equatable {
    public var user: User
    public var session: DeviceSession
}

/// A viewing profile of an account.
public struct Profile: Codable, Sendable, Equatable, Identifiable, Hashable {
    /// Profile PINs are exactly this many digits (PIN-1); the apps check on the last one.
    public static let pinLength = 4

    public var id: String
    public var userId: String
    public var displayName: String
    public var isChild: Bool
    public var maxAgeRating: Int?
    public var language: String?
    public var hasPin: Bool
    public var pinLocked: Bool
    public var active: Bool
    public var createdAt: Date
    public var updatedAt: Date
    /// `/api/v1/profiles/{id}/avatar?v=`: the profile's picture, a 512 x 512 JPEG (bearer
    /// header, cache by URL); nil shows the initial on the profile's tone.
    public var avatar: String?

    public init(
        id: String, userId: String, displayName: String, isChild: Bool = false, maxAgeRating: Int? = nil,
        language: String? = nil, hasPin: Bool = false, pinLocked: Bool = false, active: Bool = false,
        createdAt: Date = Date(timeIntervalSince1970: 0), updatedAt: Date = Date(timeIntervalSince1970: 0),
        avatar: String? = nil
    ) {
        self.id = id
        self.userId = userId
        self.displayName = displayName
        self.isChild = isChild
        self.maxAgeRating = maxAgeRating
        self.language = language
        self.hasPin = hasPin
        self.pinLocked = pinLocked
        self.active = active
        self.createdAt = createdAt
        self.updatedAt = updatedAt
        self.avatar = avatar
    }
}

/// A page of a cursor-paginated collection.
public struct Page<Item: Codable & Sendable & Equatable>: Codable, Sendable, Equatable {
    public var items: [Item]
    public var nextCursor: String?
}

/// The platform names Core accepts for sessions.
public enum ClientPlatform: String, Codable, Sendable {
    case ios
    case ipados
    case tvos
    case other
}

// MARK: - Request bodies

public struct LoginRequest: Encodable, Sendable {
    public var username: String
    public var password: String
    public var deviceName: String
    public var platform: ClientPlatform
    public var clientVersion: String?
}

public struct RefreshRequest: Encodable, Sendable {
    public var refreshToken: String
}

public struct PasswordChangeRequest: Encodable, Sendable {
    public var currentPassword: String
    public var newPassword: String
}

public struct ReauthenticateRequest: Encodable, Sendable {
    public var password: String
}

public struct SelectProfileRequest: Encodable, Sendable {
    public var pin: String?
}

public struct NewProfileRequest: Encodable, Sendable {
    public var displayName: String
    public var language: String?
}

public struct SetPinRequest: Encodable, Sendable {
    public var pin: String
}
