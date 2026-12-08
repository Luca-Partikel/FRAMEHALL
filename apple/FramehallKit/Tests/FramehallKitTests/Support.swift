import Foundation
import Synchronization
@testable import FramehallKit

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif

/// A transport that answers from a closure and records every request.
final class ScriptedTransport: HTTPTransport {
    typealias Handler = @Sendable (URLRequest) async throws -> (Int, String, [String: String])
    private let handler: Handler
    private let log = Mutex<[URLRequest]>([])

    init(_ handler: @escaping Handler) {
        self.handler = handler
    }

    var requests: [URLRequest] { log.withLock { $0 } }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        log.withLock { $0.append(request) }
        let (status, body, headers) = try await handler(request)
        let response = HTTPURLResponse(
            url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers)!
        return (Data(body.utf8), response)
    }
}

func problemJSON(_ status: Int, _ code: String) -> (Int, String, [String: String]) {
    (status, #"{"type":"about:blank","title":"t","status":\#(status),"code":"\#(code)"}"#,
     ["Content-Type": "application/problem+json"])
}

/// A clock tests move by hand.
final class TestClock: Sendable {
    private let current = Mutex(Date(timeIntervalSince1970: 1_796_700_000))
    var now: Date { current.withLock { $0 } }
    func advance(_ seconds: TimeInterval) { current.withLock { $0 = $0.addingTimeInterval(seconds) } }
}

let testServer = try! ServerAddress.parse("https://media.example.com")

func tokenJSON(access: String, refresh: String, accessExpires: String = "2026-12-08T09:45:00Z") -> String {
    """
    {"token_type":"Bearer","access_token":"\(access)","access_expires_at":"\(accessExpires)",
     "refresh_token":"\(refresh)","refresh_expires_at":"2027-01-07T09:30:00Z","csrf_token":null,
     "user":{"id":"u1","username":"anna","role":"user","password_change_required":false},
     "session":{"id":"s1","device_name":"iPhone","platform":"ios","client_version":"1.0",
       "ip_address":"192.0.2.10","profile_id":null,"created_at":"2026-12-08T09:30:00.123456Z",
       "last_seen_at":"2026-12-08T09:30:00Z","refresh_expires_at":"2027-01-07T09:30:00Z",
       "expires_at":"2027-12-08T09:30:00Z","current":true}}
    """
}

extension Credentials {
    static func sample(access: String = "fha_1", refresh: String = "fhr_1", accessExpires: Date) -> Credentials {
        Credentials(
            accessToken: access, accessExpiresAt: accessExpires, refreshToken: refresh,
            refreshExpiresAt: accessExpires.addingTimeInterval(30 * 86400),
            sessionExpiresAt: accessExpires.addingTimeInterval(365 * 86400), sessionID: "s1", userID: "u1")
    }
}
