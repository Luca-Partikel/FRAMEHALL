import Foundation
import Synchronization
import Testing
@testable import FramehallKit

struct AuthenticatedClientTests {
    let meJSON = #"""
        {"user":{"id":"u1","username":"anna","role":"user","password_change_required":false},
         "session":{"id":"s1","device_name":"iPhone","platform":"ios","client_version":null,"ip_address":null,
           "profile_id":null,"created_at":"2026-12-08T09:30:00Z","last_seen_at":"2026-12-08T09:30:00Z",
           "refresh_expires_at":"2027-01-07T09:30:00Z","expires_at":"2027-12-08T09:30:00Z","current":true}}
        """#

    @Test func refreshesOnceAfterTokenExpiredAndRetries() async throws {
        let clock = TestClock()
        let store = InMemoryCredentialStore()
        let refreshes = Mutex(0)
        let me = meJSON
        let transport = ScriptedTransport { request in
            switch request.url?.path {
            case "/api/v1/auth/refresh":
                refreshes.withLock { $0 += 1 }
                return (200, tokenJSON(access: "fha_2", refresh: "fhr_2", accessExpires: "2030-01-01T00:00:00Z"), [:])
            default:
                return request.value(forHTTPHeaderField: "Authorization") == "Bearer fha_2"
                    ? (200, me, [:]) : problemJSON(401, "token_expired")
            }
        }
        let client = AuthenticatedClient(
            api: APIClient(server: testServer, transport: transport, clientVersion: "1"), store: store,
            storeKey: "srv", credentials: .sample(accessExpires: clock.now.addingTimeInterval(600)),
            now: { clock.now })

        async let a = client.send(API.me())
        async let b = client.send(API.me())
        async let c = client.send(API.me())
        let results = try await [a, b, c]
        #expect(results.allSatisfy { $0.user.username == "anna" })
        #expect(refreshes.withLock { $0 } == 1)
        #expect(try store.load(server: "srv")?.refreshToken == "fhr_2")
        let refreshBody = try #require(transport.requests.first { $0.url?.path == "/api/v1/auth/refresh" }?.httpBody)
        #expect(String(decoding: refreshBody, as: UTF8.self) == #"{"refresh_token":"fhr_1"}"#)
    }

    @Test func refreshesBeforeTheAccessTokenExpires() async throws {
        let clock = TestClock()
        let me = meJSON
        let transport = ScriptedTransport { request in
            request.url?.path == "/api/v1/auth/refresh"
                ? (200, tokenJSON(access: "fha_2", refresh: "fhr_2", accessExpires: "2030-01-01T00:00:00Z"), [:])
                : (200, me, [:])
        }
        let client = AuthenticatedClient(
            api: APIClient(server: testServer, transport: transport, clientVersion: "1"),
            store: InMemoryCredentialStore(), storeKey: "srv",
            credentials: .sample(accessExpires: clock.now.addingTimeInterval(10)), now: { clock.now })
        _ = try await client.send(API.me())
        #expect(transport.requests.map { $0.url!.path } == ["/api/v1/auth/refresh", "/api/v1/auth/me"])
        #expect(transport.requests[1].value(forHTTPHeaderField: "Authorization") == "Bearer fha_2")
    }

    @Test func reusedRefreshTokenSignsOutAndForgetsTheCredentials() async throws {
        let clock = TestClock()
        let store = InMemoryCredentialStore(["srv": .sample(accessExpires: clock.now)])
        let reasons = Mutex<[SignedOutReason]>([])
        let transport = ScriptedTransport { request in
            request.url?.path == "/api/v1/auth/refresh"
                ? problemJSON(401, "refresh_token_reused") : problemJSON(401, "token_expired")
        }
        let client = AuthenticatedClient(
            api: APIClient(server: testServer, transport: transport, clientVersion: "1"), store: store,
            storeKey: "srv", credentials: .sample(accessExpires: clock.now.addingTimeInterval(600)),
            now: { clock.now }, onSignedOut: { reason in reasons.withLock { $0.append(reason) } })

        await #expect(throws: FramehallError.signedOut(.tokenReused)) { try await client.send(API.me()) }
        #expect(try store.load(server: "srv") == nil)
        #expect(reasons.withLock { $0 } == [.tokenReused])
        await #expect(throws: FramehallError.signedOut(.sessionEnded)) { try await client.send(API.me()) }
        #expect(reasons.withLock { $0 } == [.tokenReused])
    }

    @Test func revokedSessionEndsLocally() async throws {
        let clock = TestClock()
        let transport = ScriptedTransport { _ in problemJSON(401, "invalid_token") }
        let client = AuthenticatedClient(
            api: APIClient(server: testServer, transport: transport, clientVersion: "1"),
            store: InMemoryCredentialStore(), storeKey: "srv",
            credentials: .sample(accessExpires: clock.now.addingTimeInterval(600)), now: { clock.now })
        await #expect(throws: FramehallError.signedOut(.sessionEnded)) { try await client.send(API.me()) }
    }

    @Test func expiredSessionDoesNotTouchTheNetwork() async throws {
        let clock = TestClock()
        let transport = ScriptedTransport { _ in (500, "", [:]) }
        let credentials = Credentials.sample(accessExpires: clock.now.addingTimeInterval(600))
        let client = AuthenticatedClient(
            api: APIClient(server: testServer, transport: transport, clientVersion: "1"),
            store: InMemoryCredentialStore(), storeKey: "srv", credentials: credentials, now: { clock.now })
        clock.advance(366 * 86400)
        await #expect(throws: FramehallError.signedOut(.expired)) { try await client.send(API.me()) }
        #expect(transport.requests.isEmpty)
    }

    @Test func networkFailuresKeepTheSession() async throws {
        let clock = TestClock()
        let store = InMemoryCredentialStore()
        let credentials = Credentials.sample(accessExpires: clock.now.addingTimeInterval(600))
        try store.save(credentials, server: "srv")
        let transport = ScriptedTransport { _ in throw URLError(.notConnectedToInternet) }
        let client = AuthenticatedClient(
            api: APIClient(server: testServer, transport: transport, clientVersion: "1"), store: store,
            storeKey: "srv", credentials: credentials, now: { clock.now })
        await #expect(throws: FramehallError.unreachable(.offline)) { try await client.send(API.me()) }
        #expect(try store.load(server: "srv") == credentials)
    }

    @Test func rotatedRefreshUsesTheNewestStoredTokens() async throws {
        let clock = TestClock()
        let store = InMemoryCredentialStore()
        let me = meJSON
        let newer = Credentials.sample(
            access: "fha_other", refresh: "fhr_other", accessExpires: clock.now.addingTimeInterval(900))
        let transport = ScriptedTransport { request in
            if request.url?.path == "/api/v1/auth/refresh" {
                // Another process of the app refreshed a moment earlier and stored its tokens.
                try store.save(newer, server: "srv")
                return problemJSON(409, "refresh_token_rotated")
            }
            return request.value(forHTTPHeaderField: "Authorization") == "Bearer fha_other"
                ? (200, me, [:]) : problemJSON(401, "token_expired")
        }
        let client = AuthenticatedClient(
            api: APIClient(server: testServer, transport: transport, clientVersion: "1"), store: store,
            storeKey: "srv", credentials: .sample(accessExpires: clock.now.addingTimeInterval(600)),
            now: { clock.now })
        let result = try await client.send(API.me())
        #expect(result.session.id == "s1")
        #expect(await client.currentCredentials == newer)
    }

    @Test func signOutReportsWhetherTheServerConfirmed() async throws {
        let clock = TestClock()
        let offline = ScriptedTransport { _ in throw URLError(.timedOut) }
        let store = InMemoryCredentialStore()
        let credentials = Credentials.sample(accessExpires: clock.now.addingTimeInterval(600))
        try store.save(credentials, server: "srv")
        let client = AuthenticatedClient(
            api: APIClient(server: testServer, transport: offline, clientVersion: "1"), store: store,
            storeKey: "srv", credentials: credentials, now: { clock.now })
        #expect(await client.signOut() == false)
        #expect(try store.load(server: "srv") == nil)

        let online = ScriptedTransport { _ in (204, "", [:]) }
        let client2 = AuthenticatedClient(
            api: APIClient(server: testServer, transport: online, clientVersion: "1"), store: store,
            storeKey: "srv", credentials: credentials, now: { clock.now })
        #expect(await client2.signOut() == true)
    }
}
