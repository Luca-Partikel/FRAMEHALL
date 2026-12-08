import Foundation
import Testing

@testable import FramehallKit

/// AP-6: one key for a pin, whether it comes from a stored address or from the host a TLS
/// challenge names. Runs everywhere.
struct PinKeyTests {
    @Test func addressesAndChallengeHostsGiveTheSameKey() throws {
        let cases: [(url: String, host: String, port: Int)] = [
            ("https://media.home.arpa", "media.home.arpa", 443),
            ("https://Media.Home.Arpa:8443", "media.home.arpa", 8443),
            ("https://media.home.arpa.", "media.home.arpa", 443),
            ("https://[fd00::1]:8443", "fd00::1", 8443),
            ("https://[FD00::1]:8443", "[fd00::1]", 8443),
            ("http://192.168.1.20:8080", "192.168.1.20", 8080),
        ]
        for item in cases {
            let fromAddress = ServerTrustPolicy.hostKey(for: try #require(URL(string: item.url)))
            #expect(fromAddress != nil)
            #expect(fromAddress == ServerTrustPolicy.hostKey(host: item.host, port: item.port), "\(item.url)")
        }
        #expect(ServerTrustPolicy.hostKey(host: "", port: 443) == nil)
        #expect(ServerTrustPolicy.hostKey(host: "a", port: 0) == nil)
    }
}

#if canImport(Security) && canImport(CryptoKit)
    import Security

    /// Security AP-2: the trust decisions themselves, with certificates made in the test.
    /// Only Apple platforms have `Security`; run with `swift test` on a Mac.
    struct ServerTrustOnDeviceTests {
        let host = "media.home.arpa"
        let authority = TestAuthority(name: "FRAMEHALL Test Authority")
        let stranger = TestAuthority(name: "Somebody Else's Authority")

        func policy(pinning pin: TestAuthority?, for address: String = "https://media.home.arpa") -> ServerTrustPolicy {
            let policy = ServerTrustPolicy()
            if let pin { policy.setTrusted(pin.pin, for: URL(string: address)!) }
            return policy
        }

        @Test func thePinnedRootIsAccepted() {
            let trust = serverTrust(chain: [authority.issue(for: [host]), authority.der], host: host)
            #expect(policy(pinning: authority).accepts(trust, host: host, port: 443))
        }

        @Test func anotherRootIsRefusedEvenWhenTrusted() throws {
            // The stranger's root stands in for one the system trusts: as an anchor of the
            // trust object, the chain is valid until the pin replaces every anchor.
            let trust = serverTrust(chain: [stranger.issue(for: [host]), stranger.der], host: host)
            SecTrustSetAnchorCertificates(trust, [stranger.certificate] as CFArray)
            var error: CFError?
            #expect(SecTrustEvaluateWithError(trust, &error), "the stranger's chain is trusted before the pin applies")

            let pinned = policy(pinning: authority)
            #expect(!pinned.accepts(trust, host: host, port: 443))
            let rejection = try #require(pinned.takeRejection(for: URL(string: "https://media.home.arpa")!))
            #expect(rejection.pinned == authority.fingerprint, "TR-3: the app stops and names the pin")
            #expect(rejection.certificate.sha256 == stranger.fingerprint)
        }

        @Test func withoutAPinASystemTrustedChainIsAccepted() {
            let trust = serverTrust(chain: [stranger.issue(for: [host]), stranger.der], host: host)
            SecTrustSetAnchorCertificates(trust, [stranger.certificate] as CFArray)
            #expect(policy(pinning: nil).accepts(trust, host: host, port: 443))
        }

        @Test func aWrongHostNameIsRefused() {
            let trust = serverTrust(chain: [authority.issue(for: ["other.home.arpa"]), authority.der], host: host)
            #expect(!policy(pinning: authority).accepts(trust, host: host, port: 443))
        }

        @Test func anExpiredServerCertificateIsRefused() {
            let expired = authority.issue(
                for: [host], notBefore: Date().addingTimeInterval(-40 * 86_400),
                notAfter: Date().addingTimeInterval(-86_400))
            let trust = serverTrust(chain: [expired, authority.der], host: host)
            #expect(!policy(pinning: authority).accepts(trust, host: host, port: 443))
        }

        @Test func aPinForOneHostIsNotUsedForAnother() throws {
            let other = "b.home.arpa"
            let trust = serverTrust(chain: [authority.issue(for: [other]), authority.der], host: other)
            let pinned = policy(pinning: authority, for: "https://a.home.arpa")
            #expect(!pinned.accepts(trust, host: other, port: 443))
            #expect(try #require(pinned.takeRejection(for: URL(string: "https://b.home.arpa")!)).pinned == nil)
            #expect(!pinned.accepts(trust, host: "a.home.arpa", port: 8443), "another port is another server")
        }

        @Test(arguments: ["fd00::1", "[fd00::1]", "FD00::1"])
        func anIPv6ServerFindsItsPin(challengeHost: String) {
            let trust = serverTrust(chain: [authority.issue(for: ["fd00::1"]), authority.der], host: "fd00::1")
            let pinned = policy(pinning: authority, for: "https://[fd00::1]:8443")
            #expect(pinned.accepts(trust, host: challengeHost, port: 8443))
        }
    }
#endif

#if canImport(Network) && canImport(Security)
    import Network
    import Synchronization

    /// Security AP-2: the loopback stream proxy through a real listener, in front of a
    /// plain-HTTP stand-in for the server that records what reaches it.
    struct StreamProxyOnDeviceTests {
        @Test func forwardsOnlyTheSessionsStreamsWithoutCredentials() async throws {
            let server = try await RecordingServer.start()
            defer { server.stop() }
            let proxy = StreamProxy(
                upstream: URL(string: "http://127.0.0.1:\(server.port)")!, sessionID: "s1", trust: ServerTrustPolicy())
            try await proxy.start()
            defer { proxy.stop() }
            let stream = try #require(proxy.localURL(for: URL(string: "/api/v1/stream/s1/fhp_t/file.mp4?x=1", relativeTo: server.url)!))
            #expect(stream.query == nil, "queries are dropped")
            let secret = try #require(stream.path.split(separator: "/").first)

            let answer = try await rawRequest(
                port: proxy.port,
                "GET \(stream.path) HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer fh_secret\r\nCookie: framehall_access=abc\r\nRange: bytes=0-1\r\n\r\n")
            #expect(answer.hasPrefix("HTTP/1.1 200 OK\r\n"))
            #expect(answer.hasSuffix("\r\n\r\nok"))
            let upstream = try #require(server.requests.first?.lowercased())
            #expect(upstream.hasPrefix("get /api/v1/stream/s1/fhp_t/file.mp4 http/1.1"))
            #expect(upstream.contains("range: bytes=0-1"))
            #expect(!upstream.contains("authorization") && !upstream.contains("cookie") && !upstream.contains("fh_secret"))

            for refused in [
                "GET /0000\(secret.dropFirst(4))/api/v1/stream/s1/fhp_t/file.mp4 HTTP/1.1",
                "GET /\(secret)/api/v1/stream/s2/fhp_t/file.mp4 HTTP/1.1",
                "GET /\(secret)/api/v1/auth/me HTTP/1.1",
                "POST /\(secret)/api/v1/stream/s1/fhp_t/file.mp4 HTTP/1.1",
            ] {
                let answer = try await rawRequest(port: proxy.port, refused + "\r\nHost: 127.0.0.1\r\n\r\n")
                #expect(answer.hasPrefix("HTTP/1.1 404 Not Found\r\n"), "\(refused)")
            }
            #expect(server.requests.count == 1, "refused requests never reach the server")
        }

        @Test func closesIdleConnectionsAndCapsThem() async throws {
            let proxy = StreamProxy(
                upstream: URL(string: "http://127.0.0.1:9")!, sessionID: "s1", trust: ServerTrustPolicy(),
                headTimeout: 2, maximumConnections: 2)
            try await proxy.start()
            defer { proxy.stop() }
            let clock = ContinuousClock()

            let idle = [try await openConnection(port: proxy.port), try await openConnection(port: proxy.port)]
            try await Task.sleep(for: .milliseconds(200))
            let third = try await openConnection(port: proxy.port)
            let refusedAfter = try await clock.measure { try await waitUntilClosed(third) }
            #expect(refusedAfter < .seconds(1), "over the cap: closed at once")

            let start = clock.now
            for connection in idle { try await waitUntilClosed(connection) }
            let idleFor = clock.now - start
            #expect(idleFor > .milliseconds(1_000) && idleFor < .seconds(5), "no request head: closed after the timeout")
        }

        // MARK: Helpers

        func openConnection(port: UInt16) async throws -> NWConnection {
            let connection = NWConnection(host: "127.0.0.1", port: NWEndpoint.Port(rawValue: port)!, using: .tcp)
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, any Error>) in
                let once = FirstOnly()
                connection.stateUpdateHandler = { state in
                    switch state {
                    case .ready: if once.take() { continuation.resume() }
                    case .failed(let error): if once.take() { continuation.resume(throwing: error) }
                    default: break
                    }
                }
                connection.start(queue: .global())
            }
            return connection
        }

        /// Reads until the other side closes; fails after 8 seconds.
        func waitUntilClosed(_ connection: NWConnection) async throws {
            _ = try await readAll(connection)
        }

        func readAll(_ connection: NWConnection) async throws -> Data {
            try await withThrowingTaskGroup(of: Data.self) { group in
                group.addTask {
                    var data = Data()
                    while true {
                        let (chunk, done) = try await receive(connection)
                        data.append(chunk)
                        if done { return data }
                    }
                }
                group.addTask {
                    try await Task.sleep(for: .seconds(8))
                    connection.cancel()
                    throw CancellationError()
                }
                let data = try await group.next()!
                group.cancelAll()
                return data
            }
        }

        func receive(_ connection: NWConnection) async throws -> (Data, Bool) {
            try await withCheckedThrowingContinuation { continuation in
                connection.receive(minimumIncompleteLength: 1, maximumLength: 65_536) { data, _, isComplete, error in
                    if let error {
                        // A reset from the proxy counts as closed.
                        if case .posix(let code) = error, code == .ECONNRESET || code == .ECANCELED {
                            continuation.resume(returning: (data ?? Data(), true))
                        } else {
                            continuation.resume(throwing: error)
                        }
                    } else {
                        continuation.resume(returning: (data ?? Data(), isComplete))
                    }
                }
            }
        }

        func rawRequest(port: UInt16, _ head: String) async throws -> String {
            let connection = try await openConnection(port: port)
            defer { connection.cancel() }
            connection.send(content: Data(head.utf8), completion: .contentProcessed { _ in })
            return String(decoding: try await readAll(connection), as: UTF8.self)
        }
    }

    /// True for the first caller only.
    final class FirstOnly: Sendable {
        private let done = Mutex(false)

        func take() -> Bool {
            done.withLock { done in
                defer { done = true }
                return !done
            }
        }
    }

    /// A one-answer HTTP server on 127.0.0.1 that keeps every request head it gets.
    final class RecordingServer: @unchecked Sendable {
        let listener: NWListener
        let port: UInt16
        private let received = Mutex<[String]>([])
        var requests: [String] { received.withLock { $0 } }
        var url: URL { URL(string: "http://127.0.0.1:\(port)")! }

        private init(listener: NWListener, port: UInt16) {
            self.listener = listener
            self.port = port
        }

        static func start() async throws -> RecordingServer {
            let parameters = NWParameters.tcp
            parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: .any)
            let listener = try NWListener(using: parameters)
            let port: UInt16 = try await withCheckedThrowingContinuation { continuation in
                let once = FirstOnly()
                listener.stateUpdateHandler = { state in
                    switch state {
                    case .ready: if once.take() { continuation.resume(returning: listener.port?.rawValue ?? 0) }
                    case .failed(let error): if once.take() { continuation.resume(throwing: error) }
                    default: break
                    }
                }
                listener.newConnectionHandler = { _ in }
                listener.start(queue: .global())
            }
            let server = RecordingServer(listener: listener, port: port)
            listener.newConnectionHandler = { [server] connection in server.serve(connection) }
            return server
        }

        func stop() { listener.cancel() }

        private func serve(_ connection: NWConnection) {
            connection.start(queue: .global())
            read(connection, buffer: Data())
        }

        private func read(_ connection: NWConnection, buffer: Data) {
            connection.receive(minimumIncompleteLength: 1, maximumLength: 65_536) { [self] data, _, isComplete, error in
                var buffer = buffer
                if let data { buffer.append(data) }
                if let end = buffer.range(of: Data("\r\n\r\n".utf8)) {
                    received.withLock { $0.append(String(decoding: buffer[..<end.lowerBound], as: UTF8.self)) }
                    let answer = "HTTP/1.1 200 OK\r\nContent-Type: video/mp4\r\nContent-Length: 2\r\nSet-Cookie: a=b\r\n\r\nok"
                    connection.send(
                        content: Data(answer.utf8), contentContext: .finalMessage, isComplete: true,
                        completion: .contentProcessed { _ in connection.cancel() })
                } else if isComplete || error != nil {
                    connection.cancel()
                } else {
                    read(connection, buffer: buffer)
                }
            }
        }
    }
#endif
