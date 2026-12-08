import Foundation

/// Sends authenticated requests for one signed-in session and keeps its tokens fresh
/// (docs/API.md, "Authentication"):
///
/// - Access tokens are refreshed shortly before they expire and after `401 token_expired`.
///   Concurrent requests share one refresh, so a rotated refresh token is never sent twice.
/// - `409 refresh_token_rotated` (a race with another process of this app) reloads the newest
///   tokens from the store and retries.
/// - `401 invalid_refresh_token`, `401 refresh_token_reused`, `401 invalid_token` and an
///   expired session end the session locally: the credentials are deleted and
///   `FramehallError.signedOut` is thrown, which the app turns into the sign-in screen.
/// - Network failures keep the credentials, so the app works again when the server returns.
public actor AuthenticatedClient {
    public nonisolated let api: APIClient
    private let store: any CredentialStore
    private let storeKey: String
    private let now: @Sendable () -> Date
    private var credentials: Credentials?
    private var refreshing: Task<Credentials, any Error>?
    private var signedOutHandler: (@Sendable (SignedOutReason) -> Void)?

    /// `onSignedOut` is called once when the session ends for a reason other than this
    /// device signing out.
    public init(
        api: APIClient, store: any CredentialStore, storeKey: String, credentials: Credentials,
        now: @escaping @Sendable () -> Date = { Date() },
        onSignedOut: (@Sendable (SignedOutReason) -> Void)? = nil
    ) {
        self.api = api
        self.store = store
        self.storeKey = storeKey
        self.credentials = credentials
        self.now = now
        self.signedOutHandler = onSignedOut
    }

    public var currentCredentials: Credentials? { credentials }

    /// A usable access token, refreshed first when it is about to expire. Media requests
    /// that cannot go through `send` (downloads, artwork) use it.
    public func accessToken() async throws(FramehallError) -> String {
        try await freshCredentials().accessToken
    }

    public func send<Response>(_ endpoint: Endpoint<Response>) async throws(FramehallError) -> Response {
        let first = try await freshCredentials()
        do throws(FramehallError) {
            return try await api.send(endpoint, accessToken: first.accessToken)
        } catch let error {
            switch error.code {
            case "token_expired":
                let renewed = try await refresh(after: first)
                do throws(FramehallError) {
                    return try await api.send(endpoint, accessToken: renewed.accessToken)
                } catch let retryError {
                    throw handleAuthFailure(retryError)
                }
            default:
                throw handleAuthFailure(error)
            }
        }
    }

    /// A binary answer (artwork) with the same token handling as `send`.
    public func data(path: String, query: [URLQueryItem] = []) async throws(FramehallError) -> Data {
        let first = try await freshCredentials()
        do throws(FramehallError) {
            return try await api.data(path: path, query: query, accessToken: first.accessToken)
        } catch let error {
            guard error.code == "token_expired" else { throw handleAuthFailure(error) }
            let renewed = try await refresh(after: first)
            do throws(FramehallError) {
                return try await api.data(path: path, query: query, accessToken: renewed.accessToken)
            } catch let retryError {
                throw handleAuthFailure(retryError)
            }
        }
    }

    /// Signs this session out on the server (best effort) and forgets the credentials.
    /// Returns whether the server confirmed it; the local sign-out happens either way.
    @discardableResult
    public func signOut() async -> Bool {
        var confirmed = false
        if let credentials {
            do throws(FramehallError) {
                _ = try await api.send(API.logout(), accessToken: credentials.accessToken)
                confirmed = true
            } catch let error {
                // An expired access token cannot sign out; refresh once and try again.
                if error.code == "token_expired", let renewed = try? await refresh(after: credentials) {
                    confirmed = (try? await api.send(API.logout(), accessToken: renewed.accessToken)) != nil
                } else if case .problem(let problem) = error, problem.status == 401 {
                    // The session is already gone on the server.
                    confirmed = true
                }
            }
        }
        forget()
        return confirmed
    }

    // MARK: - Token handling

    private func freshCredentials() async throws(FramehallError) -> Credentials {
        guard let current = credentials else { throw .signedOut(.sessionEnded) }
        let date = now()
        if current.sessionExpiresAt <= date {
            throw end(.expired)
        }
        if current.accessIsFresh(at: date) { return current }
        guard current.canRefresh(at: date) else { throw end(.expired) }
        return try await refresh(after: current)
    }

    /// Exchanges the refresh token once for all callers that saw `stale`.
    private func refresh(after stale: Credentials) async throws(FramehallError) -> Credentials {
        if let current = credentials, current.accessToken != stale.accessToken {
            return current  // Someone else refreshed meanwhile.
        }
        if let refreshing {
            do throws(FramehallError) {
                return try await Self.unwrap(refreshing)
            } catch {
                throw handleAuthFailure(error)
            }
        }
        let task = Task { [api, store, storeKey, now] () throws -> Credentials in
            try await Self.exchange(
                stale, api: api, store: store, storeKey: storeKey, now: now)
        }
        refreshing = task
        defer { refreshing = nil }
        do throws(FramehallError) {
            let renewed = try await Self.unwrap(task)
            credentials = renewed
            return renewed
        } catch {
            throw handleAuthFailure(error)
        }
    }

    private static func unwrap(_ task: Task<Credentials, any Error>) async throws(FramehallError) -> Credentials {
        do {
            return try await task.value
        } catch let error as FramehallError {
            throw error
        } catch {
            throw .cancelled
        }
    }

    private static func exchange(
        _ stale: Credentials, api: APIClient, store: any CredentialStore, storeKey: String,
        now: @Sendable () -> Date
    ) async throws -> Credentials {
        var token = stale.refreshToken
        for attempt in 0..<3 {
            do throws(FramehallError) {
                let response = try await api.send(API.refresh(token))
                guard let renewed = Credentials(response) else {
                    throw .invalidResponse("The server answered without tokens")
                }
                try? store.save(renewed, server: storeKey)
                return renewed
            } catch let error {
                guard error.code == "refresh_token_rotated", attempt < 2 else { throw error }
                // Another process of the app refreshed first: use what it stored.
                try? await Task.sleep(nanoseconds: 300_000_000)
                if let stored = try? store.load(server: storeKey), stored.refreshToken != token {
                    if stored.accessIsFresh(at: now()) { return stored }
                    token = stored.refreshToken
                }
            }
        }
        throw FramehallError.signedOut(.sessionEnded)
    }

    /// Ends the session locally for answers that mean it is gone; passes everything else on.
    private func handleAuthFailure(_ error: FramehallError) -> FramehallError {
        switch error.code {
        case "refresh_token_reused":
            return end(.tokenReused)
        case "invalid_refresh_token", "invalid_token", "not_authenticated":
            return end(.sessionEnded)
        default:
            if case .signedOut(let reason) = error { return end(reason) }
            return error
        }
    }

    private func end(_ reason: SignedOutReason) -> FramehallError {
        let wasSignedIn = credentials != nil
        forget()
        if wasSignedIn { signedOutHandler?(reason) }
        return .signedOut(reason)
    }

    private func forget() {
        credentials = nil
        refreshing?.cancel()
        refreshing = nil
        try? store.delete(server: storeKey)
    }
}
