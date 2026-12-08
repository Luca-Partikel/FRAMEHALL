import Foundation

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif

/// Sends one HTTP request. `URLSessionTransport` is the real one; tests and the in-process
/// demo server use their own.
public protocol HTTPTransport: Sendable {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse)
}

/// The production transport: an ephemeral `URLSession` (no shared cookies, no disk cache,
/// because answers contain tokens and personal data) with the server trust policy.
public final class URLSessionTransport: HTTPTransport {
    private let session: URLSession
    private let trust: ServerTrustPolicy

    public init(trust: ServerTrustPolicy) {
        self.trust = trust
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpCookieAcceptPolicy = .never
        configuration.httpShouldSetCookies = false
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.timeoutIntervalForRequest = 20
        configuration.timeoutIntervalForResource = 60
        #if canImport(Security)
            session = URLSession(
                configuration: configuration, delegate: trust.makeSessionDelegate(),
                delegateQueue: nil)
        #else
            session = URLSession(configuration: configuration)
        #endif
    }

    deinit {
        session.invalidateAndCancel()
    }

    public func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        do {
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse else {
                throw FramehallError.invalidResponse("Not an HTTP response")
            }
            return (data, http)
        } catch let error as FramehallError {
            throw error
        } catch {
            if let url = request.url, let rejected = trust.takeRejection(for: url) {
                throw FramehallError.untrustedCertificate(rejected.certificate, pinned: rejected.pinned)
            }
            throw Self.classify(error)
        }
    }

    static func classify(_ error: any Error) -> FramehallError {
        guard let urlError = error as? URLError else {
            if error is CancellationError { return .cancelled }
            return .unreachable(.other)
        }
        switch urlError.code {
        case .cancelled:
            return .cancelled
        case .serverCertificateUntrusted, .serverCertificateHasBadDate,
            .serverCertificateHasUnknownRoot, .serverCertificateNotYetValid,
            .secureConnectionFailed:
            return .unreachable(.secureConnectionFailed)
        case .notConnectedToInternet, .networkConnectionLost, .dataNotAllowed,
            .internationalRoamingOff:
            return .unreachable(.offline)
        case .cannotFindHost, .dnsLookupFailed:
            return .unreachable(.hostNotFound)
        case .cannotConnectToHost:
            return .unreachable(.refused)
        case .timedOut:
            return .unreachable(.timedOut)
        case .appTransportSecurityRequiresSecureConnection:
            return .unreachable(.insecureConnection)
        default:
            return .unreachable(.other)
        }
    }
}
