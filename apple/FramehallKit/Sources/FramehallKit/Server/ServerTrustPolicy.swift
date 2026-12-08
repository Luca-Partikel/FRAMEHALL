import Foundation
import Synchronization

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif
#if canImport(Security)
    import CryptoKit
    import Security
#endif

/// A certificate the device refused, with the fingerprint the user confirmed earlier for
/// that server, if any.
public struct TrustRejection: Sendable, Equatable {
    public var certificate: ServerCertificate
    public var pinned: String?
}

/// Server trust for self-hosted servers (THREAT_MODEL APPLE-03, ADR-0015, Security TR-1..3).
///
/// Without a pin, chains the system trusts are accepted as usual; that includes an internal
/// certificate authority whose root the user installed on the device. A chain the system
/// refuses is recorded so the app can show its fingerprint (or the root the server offers)
/// for confirmation before any credentials are sent.
///
/// Once the user confirmed a certificate for a host and port it is pinned (in the
/// Keychain): every later connection must chain to that certificate and to nothing else,
/// with host name, validity dates and signatures still checked. A chain to any other root
/// fails hard, also one the system would trust; replacing the pin takes an explicit
/// "pair again" action. There is no "accept any certificate" path.
public final class ServerTrustPolicy: Sendable {
    private struct State {
        var anchors: [String: ServerCertificate] = [:]
        var rejections: [String: TrustRejection] = [:]
    }

    private let state = Mutex(State())
    private let pins: any PinStore

    public init(pins: any PinStore = InMemoryPinStore()) {
        self.pins = pins
        let stored = pins.all()
        state.withLock { $0.anchors = stored }
    }

    /// `host:port`, lowercased, with the scheme's default port filled in.
    public static func hostKey(for url: URL) -> String? {
        guard let components = URLComponents(url: url, resolvingAgainstBaseURL: false), let host = components.host
        else { return nil }
        return hostKey(host: host, port: components.port ?? (components.scheme == "http" ? 80 : 443))
    }

    /// The one place a pin's key is built (AP-6), for stored addresses and for the host a TLS
    /// challenge names alike: lowercased, without IPv6 brackets or a trailing dot. Any
    /// difference would make a pinned server look unpinned.
    public static func hostKey(host: String, port: Int) -> String? {
        var name = host.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
        if name.hasSuffix(".") { name.removeLast() }
        guard !name.isEmpty, (1...65_535).contains(port) else { return nil }
        return "\(name):\(port)"
    }

    /// Sets or clears the confirmed certificate for the server at `url`.
    public func setTrusted(_ certificate: ServerCertificate?, for url: URL) {
        guard let key = Self.hostKey(for: url) else { return }
        var pinned = certificate
        pinned?.presentedChain = []
        state.withLock { $0.anchors[key] = pinned }
        pins.save(pinned, for: key)
    }

    public func trusted(for url: URL) -> ServerCertificate? {
        guard let key = Self.hostKey(for: url) else { return nil }
        return state.withLock { $0.anchors[key] }
    }

    /// The certificate refused during the last failed request to `url`'s host, removed when read.
    public func takeRejection(for url: URL) -> TrustRejection? {
        guard let key = Self.hostKey(for: url) else { return nil }
        return state.withLock { $0.rejections.removeValue(forKey: key) }
    }

    func recordRejection(_ rejection: TrustRejection, key: String) {
        state.withLock { $0.rejections[key] = rejection }
    }

    func anchor(key: String) -> ServerCertificate? {
        state.withLock { $0.anchors[key] }
    }

    /// Formats a SHA-256 digest as `AB:CD:…`.
    public static func formatFingerprint<Bytes: Sequence<UInt8>>(_ digest: Bytes) -> String {
        digest.map { byte in
            let hex = String(byte, radix: 16, uppercase: true)
            return hex.count == 1 ? "0" + hex : hex
        }.joined(separator: ":")
    }

    #if canImport(Security)
        /// A stored pin with its fingerprint computed again from the DER (TR-2); nil when
        /// the DER isn't a certificate.
        static func certificate(fromPinned stored: ServerCertificate) -> ServerCertificate? {
            guard let certificate = SecCertificateCreateWithData(nil, stored.der as CFData) else { return nil }
            var pin = stored
            pin.sha256 = formatFingerprint(SHA256.hash(data: stored.der))
            pin.subject = (SecCertificateCopySubjectSummary(certificate) as String?) ?? stored.subject
            pin.presentedChain = []
            return pin
        }

        func makeSessionDelegate() -> any URLSessionDelegate {
            TrustDelegate(policy: self)
        }

        /// Decides one server trust challenge.
        func accepts(_ trust: SecTrust, host: String, port: Int) -> Bool {
            var error: CFError?
            guard let key = Self.hostKey(host: host, port: port) else { return false }
            let pinned = anchor(key: key)
            if let pinned {
                // TR-3: the chain must lead to the pinned certificate, not just to any root.
                guard let certificate = SecCertificateCreateWithData(nil, pinned.der as CFData) else { return false }
                SecTrustSetAnchorCertificates(trust, [certificate] as CFArray)
                SecTrustSetAnchorCertificatesOnly(trust, true)
                if SecTrustEvaluateWithError(trust, &error) { return true }
            } else if SecTrustEvaluateWithError(trust, &error) {
                return true
            }

            guard let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
                let leaf = chain.first, let top = chain.last
            else { return false }
            let der = SecCertificateCopyData(top) as Data
            let offered = ServerCertificate(
                sha256: Self.formatFingerprint(SHA256.hash(data: der)),
                subject: (SecCertificateCopySubjectSummary(top) as String?) ?? "",
                der: der,
                serverSubject: (SecCertificateCopySubjectSummary(leaf) as String?) ?? "",
                isSelfSigned: chain.count == 1,
                presentedChain: chain.map { SecCertificateCopyData($0) as Data })
            recordRejection(TrustRejection(certificate: offered, pinned: pinned?.sha256), key: key)
            return false
        }
    #endif
}

#if canImport(Security)
    private final class TrustDelegate: NSObject, URLSessionTaskDelegate, Sendable {
        let policy: ServerTrustPolicy

        init(policy: ServerTrustPolicy) {
            self.policy = policy
        }

        func urlSession(
            _ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
            completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
        ) {
            let space = challenge.protectionSpace
            guard space.authenticationMethod == NSURLAuthenticationMethodServerTrust,
                let trust = space.serverTrust
            else {
                completionHandler(.performDefaultHandling, nil)
                return
            }
            if policy.accepts(trust, host: space.host, port: space.port) {
                completionHandler(.useCredential, URLCredential(trust: trust))
            } else {
                completionHandler(.cancelAuthenticationChallenge, nil)
            }
        }

        func urlSession(
            _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void
        ) {
            // The API never redirects, and requests carry the bearer token (AP-5): the 3xx
            // answer itself is the result.
            completionHandler(nil)
        }
    }
#endif

#if canImport(Security)
    extension ServerTrustPolicy {
        /// Path where a FRAMEHALL-managed Caddy with its internal certificate authority offers
        /// that authority's root certificate (PEM or DER). The root lives for years, while the
        /// certificates Caddy sends in the handshake renew every few hours and days.
        public static let offeredRootPath = "/.well-known/framehall/root-ca.crt"

        /// Fetches the root certificate the server offers and returns it only when the chain
        /// the server presented (`rejected.presentedChain`) is valid for `address` with that
        /// root as the only anchor. The download itself is not trusted: nothing is sent, no
        /// more than 64 KiB are read, and the user still confirms the root's fingerprint.
        public func fetchOfferedRoot(for address: ServerAddress, rejected: ServerCertificate) async
            -> ServerCertificate?
        {
            guard !rejected.isSelfSigned, !rejected.presentedChain.isEmpty,
                var components = URLComponents(url: address.url, resolvingAgainstBaseURL: false)
            else { return nil }
            components.percentEncodedPath = Self.offeredRootPath
            components.query = nil
            guard let url = components.url else { return nil }

            var request = URLRequest(url: url, timeoutInterval: 10)
            request.httpShouldHandleCookies = false
            let configuration = URLSessionConfiguration.ephemeral
            configuration.urlCache = nil
            let session = URLSession(
                configuration: configuration, delegate: DownloadOnlyTrustDelegate(), delegateQueue: nil)
            defer { session.invalidateAndCancel() }
            guard let data = await Self.download(request, session: session, limit: Self.offeredRootLimit),
                let der = Self.certificateDER(from: data),
                let root = SecCertificateCreateWithData(nil, der as CFData)
            else { return nil }

            let chain = rejected.presentedChain.compactMap { SecCertificateCreateWithData(nil, $0 as CFData) }
            var trust: SecTrust?
            let policy = SecPolicyCreateSSL(true, address.host as CFString)
            guard SecTrustCreateWithCertificates(chain as CFArray, policy, &trust) == errSecSuccess,
                let trust
            else { return nil }
            SecTrustSetAnchorCertificates(trust, [root] as CFArray)
            SecTrustSetAnchorCertificatesOnly(trust, true)
            var error: CFError?
            guard SecTrustEvaluateWithError(trust, &error) else { return nil }

            return ServerCertificate(
                sha256: Self.formatFingerprint(SHA256.hash(data: der)),
                subject: (SecCertificateCopySubjectSummary(root) as String?) ?? "",
                der: der, serverSubject: rejected.serverSubject, isSelfSigned: true, source: .offeredRoot,
                presentedChain: rejected.presentedChain)
        }

        /// Largest root certificate file read at first contact.
        static let offeredRootLimit = 65_536

        /// The body of a `200` answer, read no further than `limit` bytes (AP-7): a larger
        /// announced or actual body is dropped without reading the rest.
        static func download(_ request: URLRequest, session: URLSession, limit: Int) async -> Data? {
            guard let (bytes, response) = try? await session.bytes(for: request),
                (response as? HTTPURLResponse)?.statusCode == 200, response.expectedContentLength <= Int64(limit)
            else { return nil }
            var data = Data()
            do {
                for try await byte in bytes {
                    guard data.count < limit else {
                        bytes.task.cancel()
                        return nil
                    }
                    data.append(byte)
                }
            } catch {
                return nil
            }
            return data
        }

        /// DER from a PEM or DER certificate file.
        static func certificateDER(from data: Data) -> Data? {
            guard let text = String(data: data, encoding: .utf8), text.contains("-----BEGIN CERTIFICATE-----") else {
                return data.first == 0x30 ? data : nil
            }
            guard let start = text.range(of: "-----BEGIN CERTIFICATE-----"),
                let end = text.range(of: "-----END CERTIFICATE-----", range: start.upperBound..<text.endIndex)
            else { return nil }
            let body = text[start.upperBound..<end.lowerBound].filter { !$0.isWhitespace }
            return Data(base64Encoded: String(body))
        }
    }

    /// Accepts the server's chain for one download of a public certificate. Never used for
    /// requests that carry credentials or personal data.
    private final class DownloadOnlyTrustDelegate: NSObject, URLSessionDelegate, Sendable {
        func urlSession(
            _ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
            completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
        ) {
            guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
                let trust = challenge.protectionSpace.serverTrust
            else {
                completionHandler(.performDefaultHandling, nil)
                return
            }
            completionHandler(.useCredential, URLCredential(trust: trust))
        }
    }
#endif
