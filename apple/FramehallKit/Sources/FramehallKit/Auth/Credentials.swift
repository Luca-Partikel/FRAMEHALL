import Foundation
import Synchronization

/// The bearer tokens of one signed-in session. Stored only in the Keychain
/// (THREAT_MODEL APPLE-01); never logged, never in preferences.
public struct Credentials: Codable, Sendable, Equatable {
    public var accessToken: String
    public var accessExpiresAt: Date
    public var refreshToken: String
    public var refreshExpiresAt: Date
    /// The session's absolute end; no refresh extends it.
    public var sessionExpiresAt: Date
    public var sessionID: String
    public var userID: String

    public init(
        accessToken: String, accessExpiresAt: Date, refreshToken: String, refreshExpiresAt: Date,
        sessionExpiresAt: Date, sessionID: String, userID: String
    ) {
        self.accessToken = accessToken
        self.accessExpiresAt = accessExpiresAt
        self.refreshToken = refreshToken
        self.refreshExpiresAt = refreshExpiresAt
        self.sessionExpiresAt = sessionExpiresAt
        self.sessionID = sessionID
        self.userID = userID
    }

    /// Credentials from a bearer login or refresh answer. `nil` for a cookie answer.
    public init?(_ response: TokenResponse) {
        guard let access = response.accessToken, let refresh = response.refreshToken else { return nil }
        self.init(
            accessToken: access, accessExpiresAt: response.accessExpiresAt, refreshToken: refresh,
            refreshExpiresAt: response.refreshExpiresAt, sessionExpiresAt: response.session.expiresAt,
            sessionID: response.session.id, userID: response.user.id)
    }

    /// The access token is still usable for at least `margin` seconds.
    public func accessIsFresh(at now: Date, margin: TimeInterval = 30) -> Bool {
        accessExpiresAt.timeIntervalSince(now) > margin
    }

    /// The session can still be refreshed.
    public func canRefresh(at now: Date) -> Bool {
        refreshExpiresAt > now && sessionExpiresAt > now
    }
}

/// Where credentials live, one entry per server. The apps use `KeychainCredentialStore`.
public protocol CredentialStore: Sendable {
    func load(server: String) throws -> Credentials?
    func save(_ credentials: Credentials, server: String) throws
    func delete(server: String) throws
}

/// For tests, previews and the demo server.
public final class InMemoryCredentialStore: CredentialStore {
    private let entries = Mutex<[String: Credentials]>([:])

    public init(_ initial: [String: Credentials] = [:]) {
        entries.withLock { $0 = initial }
    }

    public func load(server: String) throws -> Credentials? {
        entries.withLock { $0[server] }
    }

    public func save(_ credentials: Credentials, server: String) throws {
        entries.withLock { $0[server] = credentials }
    }

    public func delete(server: String) throws {
        _ = entries.withLock { $0.removeValue(forKey: server) }
    }
}
