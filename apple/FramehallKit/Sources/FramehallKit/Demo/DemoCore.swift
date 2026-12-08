#if DEBUG
    import Foundation

    #if canImport(FoundationNetworking)
        import FoundationNetworking
    #endif

    /// An in-process stand-in for FRAMEHALL Core, compiled into debug builds only. UI tests,
    /// SwiftUI previews and screenshots use it through `DemoTransport`; it follows the
    /// documented behaviour of the endpoints the apps call (docs/API.md), not every rule.
    ///
    /// Accounts: `anna` / `amethyst-hall-2026` (profiles Anna, Kids with PIN 2468, Max with
    /// PIN 1357) and `ben` / `temporary-pass-42` (temporary password).
    public actor DemoCore {
        public static let serverName = "Hall of Frames"

        struct Account {
            var user: User
            var password: String
            var profiles: [Profile]
        }

        struct SessionState {
            var info: DeviceSession
            var userID: String
            var access: String
            var accessExpires: Date
            var refresh: String
            var previousRefresh: String?
        }

        private var accounts: [String: Account] = [:]
        private var sessions: [String: SessionState] = [:]
        private var pinFailures: [String: Int] = [:]
        /// Profile pictures as uploaded, and their versions for the `v` in their URLs.
        private var avatars: [String: Data] = [:]
        private var avatarVersions: [String: Int] = [:]
        private var library: DemoLibrary
        private let now: @Sendable () -> Date
        private var counter = 0
        public var accessLifetime: TimeInterval = 15 * 60
        public var setupRequired = false

        public init(now: @escaping @Sendable () -> Date = { Date() }) {
            self.now = now
            library = DemoLibrary(now: now())
            let created = Date(timeIntervalSince1970: 1_796_700_000)
            let annaID = "0193a1b2-0000-7000-8000-000000000001"
            accounts["anna"] = Account(
                user: User(id: annaID, username: "anna", role: .admin, passwordChangeRequired: false),
                password: "amethyst-hall-2026",
                profiles: [
                    Profile(
                        id: "0193a1b2-0000-7000-8000-0000000000a1", userId: annaID, displayName: "Anna",
                        language: "de", createdAt: created, updatedAt: created),
                    Profile(
                        id: "0193a1b2-0000-7000-8000-0000000000a2", userId: annaID, displayName: "Kids",
                        isChild: true, maxAgeRating: 6, language: "de", hasPin: true, createdAt: created,
                        updatedAt: created),
                    Profile(
                        id: "0193a1b2-0000-7000-8000-0000000000a3", userId: annaID, displayName: "Max",
                        maxAgeRating: 16, hasPin: true, createdAt: created, updatedAt: created),
                ])
            let benID = "0193a1b2-0000-7000-8000-000000000002"
            accounts["ben"] = Account(
                user: User(id: benID, username: "ben", role: .user, passwordChangeRequired: true),
                password: "temporary-pass-42",
                profiles: [
                    Profile(
                        id: "0193a1b2-0000-7000-8000-0000000000b1", userId: benID, displayName: "Ben",
                        createdAt: created, updatedAt: created)
                ])
        }

        private static let pins = [
            "0193a1b2-0000-7000-8000-0000000000a2": "2468",
            "0193a1b2-0000-7000-8000-0000000000a3": "1357",
        ]

        public func setAccessLifetime(_ seconds: TimeInterval) { accessLifetime = seconds }
        public func setSetupRequired(_ value: Bool) { setupRequired = value }

        /// Ends every session, as an administrator or a password change elsewhere would.
        public func revokeAllSessions() { sessions.removeAll() }

        // MARK: - Routing

        func handle(_ request: URLRequest) -> (Int, Data, [String: String]) {
            let method = request.httpMethod ?? "GET"
            let path = request.url?.path ?? ""
            let body = request.httpBody ?? Data()
            let parts = path.split(separator: "/").map(String.init)

            switch (method, path) {
            case ("GET", "/api/v1/system/info"):
                return ok(SystemInfo(product: "FRAMEHALL", version: "0.1.0", apiVersion: "v1", serverName: Self.serverName))
            case ("GET", "/api/v1/setup"):
                return ok(SetupStatus(setupRequired: setupRequired))
            case ("POST", "/api/v1/auth/login"):
                return login(body)
            case ("POST", "/api/v1/auth/refresh"):
                return refresh(body)
            default:
                break
            }

            guard let sessionID = authenticate(request) else {
                return problem(401, "not_authenticated")
            }
            if let failure = sessionID.failure { return failure }
            let session = sessionID.id
            guard let state = sessions[session], var account = accounts[accountKey(state.userID)] else {
                return problem(401, "invalid_token")
            }
            let passwordChangeEndpoints = ["/api/v1/auth/me", "/api/v1/auth/logout", "/api/v1/auth/password"]
            if account.user.passwordChangeRequired, !passwordChangeEndpoints.contains(path) {
                return problem(403, "password_change_required")
            }

            switch (method, path) {
            case ("GET", "/api/v1/auth/me"):
                return ok(Me(user: account.user, session: info(state, current: true)))
            case ("POST", "/api/v1/auth/logout"):
                sessions.removeValue(forKey: session)
                return (204, Data(), [:])
            case ("POST", "/api/v1/auth/password"):
                guard let change = decode(PasswordBody.self, body) else { return problem(422, "validation_error") }
                guard change.current_password == account.password else {
                    return problem(403, "invalid_current_password")
                }
                guard change.new_password.count >= 12, change.new_password != account.password else {
                    return problem(422, "weak_password", detail: "Use at least 12 characters.")
                }
                account.password = change.new_password
                account.user.passwordChangeRequired = false
                accounts[account.user.username] = account
                sessions = sessions.filter { $0.key == session || $0.value.userID != account.user.id }
                return (204, Data(), [:])
            case ("POST", "/api/v1/auth/reauthenticate"):
                guard let reauth = decode([String: String].self, body), reauth["password"] == account.password else {
                    return problem(403, "invalid_current_password")
                }
                for profile in account.profiles { pinFailures[profile.id] = 0 }
                setLocked(false, account: account.user.username, profileIDs: account.profiles.map(\.id))
                return (204, Data(), [:])
            case ("GET", "/api/v1/auth/sessions"):
                let items = sessions.values.filter { $0.userID == account.user.id }
                    .map { info($0, current: $0.info.id == session) }
                    .sorted { $0.createdAt < $1.createdAt }
                return ok(Page(items: items, nextCursor: nil))
            case ("GET", "/api/v1/profiles"):
                let items = account.profiles.map { profile in
                    var profile = profile
                    profile.active = profile.id == state.info.profileId
                    return profile
                }
                return ok(Page(items: items, nextCursor: nil))
            default:
                break
            }

            if method == "DELETE", parts.count == 5, parts[2] == "auth", parts[3] == "sessions" {
                guard let target = sessions[parts[4]], target.userID == account.user.id else {
                    return problem(404, "session_not_found")
                }
                sessions.removeValue(forKey: target.info.id)
                return (204, Data(), [:])
            }
            if method == "POST", parts.count == 5, parts[2] == "profiles", parts[4] == "select" {
                return select(profileID: parts[3], body: body, session: session, account: account)
            }
            if parts.count == 5, parts[2] == "profiles", parts[4] == "avatar" {
                return avatar(
                    method: method, profileID: parts[3], request: request, body: body,
                    activeProfile: state.info.profileId, account: accountKey(state.userID))
            }
            let profile = account.profiles.first { $0.id == state.info.profileId }
            let query = request.url.flatMap { URLComponents(url: $0, resolvingAgainstBaseURL: false)?.queryItems } ?? []
            switch library.handle(method: method, path: path, query: query, body: body, profile: profile) {
            case .json(let value): return ok(value)
            case .empty: return (204, Data(), [:])
            case .problem(let status, let code, let retryAfter): return problem(status, code, retryAfter: retryAfter)
            case nil: return problem(404, "not_found")
            }
        }

        // MARK: - Endpoints

        private struct LoginBody: Decodable {
            var username: String
            var password: String
            var device_name: String
            var platform: String
            var client_version: String?
        }

        private struct PasswordBody: Decodable {
            var current_password: String
            var new_password: String
        }

        private func login(_ body: Data) -> (Int, Data, [String: String]) {
            guard let login = decode(LoginBody.self, body) else { return problem(422, "validation_error") }
            guard let account = accounts[login.username.lowercased()], account.password == login.password else {
                return problem(401, "invalid_credentials")
            }
            counter += 1
            let created = now()
            let id = String(format: "0193a1b2-5e55-7000-8000-%012d", counter)
            let state = SessionState(
                info: DeviceSession(
                    id: id, deviceName: login.device_name, platform: login.platform,
                    clientVersion: login.client_version, ipAddress: "192.168.1.24", profileId: nil,
                    createdAt: created, lastSeenAt: created, refreshExpiresAt: created.addingTimeInterval(30 * 86400),
                    expiresAt: created.addingTimeInterval(365 * 86400), current: true),
                userID: account.user.id, access: token("fha"), accessExpires: created.addingTimeInterval(accessLifetime),
                refresh: token("fhr"))
            sessions[id] = state
            return ok(tokenResponse(state, user: account.user))
        }

        private func refresh(_ body: Data) -> (Int, Data, [String: String]) {
            guard let refresh = decode([String: String].self, body)?["refresh_token"] else {
                return problem(401, "invalid_refresh_token")
            }
            if let reused = sessions.values.first(where: { $0.previousRefresh == refresh }) {
                sessions.removeValue(forKey: reused.info.id)
                return problem(401, "refresh_token_reused")
            }
            guard var state = sessions.values.first(where: { $0.refresh == refresh }),
                let account = accounts[accountKey(state.userID)]
            else { return problem(401, "invalid_refresh_token") }
            state.previousRefresh = state.refresh
            state.refresh = token("fhr")
            state.access = token("fha")
            state.accessExpires = now().addingTimeInterval(accessLifetime)
            sessions[state.info.id] = state
            return ok(tokenResponse(state, user: account.user))
        }

        private func select(profileID: String, body: Data, session: String, account: Account)
            -> (Int, Data, [String: String])
        {
            guard var profile = account.profiles.first(where: { $0.id == profileID }) else {
                return problem(404, "profile_not_found")
            }
            if account.user.role == .child, !profile.isChild { return problem(403, "profile_not_allowed") }
            let alreadyActive = sessions[session]?.info.profileId == profileID
            if profile.hasPin, !alreadyActive {
                if profile.pinLocked { return problem(423, "profile_locked") }
                guard let pin = decode([String: String?].self, body)?["pin"] ?? nil else {
                    return problem(403, "pin_required")
                }
                guard pin == Self.pins[profileID] else {
                    let failures = (pinFailures[profileID] ?? 0) + 1
                    pinFailures[profileID] = failures
                    if failures >= 10 {
                        setLocked(true, account: account.user.username, profileIDs: [profileID])
                        return problem(423, "profile_locked")
                    }
                    if failures % 5 == 0 { return problem(429, "rate_limited", retryAfter: 900) }
                    return problem(403, "invalid_pin")
                }
                pinFailures[profileID] = 0
            }
            sessions[session]?.info.profileId = profileID
            profile.active = true
            return ok(profile)
        }

        // MARK: - Helpers

        private func authenticate(_ request: URLRequest) -> (id: String, failure: (Int, Data, [String: String])?)? {
            guard let header = request.value(forHTTPHeaderField: "Authorization"), header.hasPrefix("Bearer ") else {
                return nil
            }
            let token = String(header.dropFirst("Bearer ".count))
            guard let state = sessions.values.first(where: { $0.access == token }) else {
                return ("", problem(401, "invalid_token"))
            }
            if state.accessExpires <= now() { return ("", problem(401, "token_expired")) }
            sessions[state.info.id]?.info.lastSeenAt = now()
            return (state.info.id, nil)
        }

        /// `GET`, `PUT` and `DELETE /profiles/{id}/avatar`. The demo keeps the bytes as sent
        /// instead of making a 512 x 512 JPEG of them.
        private func avatar(
            method: String, profileID: String, request: URLRequest, body: Data, activeProfile: String?, account key: String
        ) -> (Int, Data, [String: String]) {
            guard var stored = accounts[key], let index = stored.profiles.firstIndex(where: { $0.id == profileID }) else {
                return problem(404, "profile_not_found")
            }
            if method == "GET" {
                guard let data = avatars[profileID] else { return problem(404, "avatar_not_found") }
                return (200, data, ["Content-Type": "image/jpeg"])
            }
            if stored.profiles.contains(where: { $0.id == activeProfile && $0.isChild }) {
                return problem(403, "child_profile_active")
            }
            switch method {
            case "DELETE":
                avatars[profileID] = nil
                stored.profiles[index].avatar = nil
                accounts[key] = stored
                return (204, Data(), [:])
            case "PUT":
                let type = request.value(forHTTPHeaderField: "Content-Type") ?? ""
                guard ["image/jpeg", "image/png", "image/webp"].contains(type) else {
                    return problem(415, "avatar_type_unsupported")
                }
                guard body.count <= 10 * 1024 * 1024 else { return problem(413, "avatar_too_large") }
                guard Self.isImage(body) else { return problem(422, "invalid_avatar") }
                let version = (avatarVersions[profileID] ?? 0) + 1
                avatarVersions[profileID] = version
                avatars[profileID] = body
                stored.profiles[index].avatar = "/api/v1/profiles/\(profileID)/avatar?v=\(version)"
                accounts[key] = stored
                var answer = stored.profiles[index]
                answer.active = profileID == activeProfile
                return ok(answer)
            default:
                return problem(405, "method_not_allowed")
            }
        }

        /// JPEG, PNG or WebP by their first bytes.
        static func isImage(_ data: Data) -> Bool {
            let bytes = [UInt8](data.prefix(12))
            if bytes.starts(with: [0xFF, 0xD8, 0xFF]) || bytes.starts(with: [0x89, 0x50, 0x4E, 0x47]) { return true }
            return bytes.count == 12 && bytes.starts(with: Array("RIFF".utf8)) && Array(bytes[8..<12]) == Array("WEBP".utf8)
        }

        private func setLocked(_ locked: Bool, account: String, profileIDs: [String]) {
            guard var stored = accounts[account] else { return }
            stored.profiles = stored.profiles.map { profile in
                var profile = profile
                if profileIDs.contains(profile.id) { profile.pinLocked = locked }
                return profile
            }
            accounts[account] = stored
        }

        private func accountKey(_ userID: String) -> String {
            accounts.first { $0.value.user.id == userID }?.key ?? ""
        }

        private func info(_ state: SessionState, current: Bool) -> DeviceSession {
            var info = state.info
            info.current = current
            return info
        }

        private func tokenResponse(_ state: SessionState, user: User) -> TokenResponse {
            TokenResponse(
                tokenType: "Bearer", accessToken: state.access, accessExpiresAt: state.accessExpires,
                refreshToken: state.refresh, refreshExpiresAt: state.info.refreshExpiresAt ?? state.info.expiresAt,
                csrfToken: nil, user: user, session: state.info)
        }

        private func token(_ prefix: String) -> String {
            counter += 1
            return "\(prefix)_demo\(counter)_\(UUID().uuidString.prefix(8))"
        }

        private func decode<T: Decodable>(_ type: T.Type, _ data: Data) -> T? {
            try? JSONDecoder().decode(type, from: data)
        }

        private func ok<T: Encodable>(_ value: T) -> (Int, Data, [String: String]) {
            let data = (try? JSONCoding.encoder().encode(value)) ?? Data()
            return (200, data, ["Content-Type": "application/json"])
        }

        private func problem(_ status: Int, _ code: String, detail: String? = nil, retryAfter: Int? = nil)
            -> (Int, Data, [String: String])
        {
            let body = Problem(status: status, code: code, title: code, detail: detail)
            var headers = ["Content-Type": "application/problem+json"]
            if let retryAfter { headers["Retry-After"] = String(retryAfter) }
            return (status, (try? JSONCoding.encoder().encode(body)) ?? Data(), headers)
        }
    }

    /// Routes every request, whatever the host, to a `DemoCore`.
    public struct DemoTransport: HTTPTransport {
        public let core: DemoCore
        /// Simulated network time, so that pending states are visible in the UI.
        public var latency: Duration

        public init(core: DemoCore = DemoCore(), latency: Duration = .milliseconds(350)) {
            self.core = core
            self.latency = latency
        }

        public func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
            if latency > .zero { try await Task.sleep(for: latency) }
            let (status, data, headers) = await core.handle(request)
            let response = HTTPURLResponse(
                url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers)!
            return (data, response)
        }
    }
#endif
