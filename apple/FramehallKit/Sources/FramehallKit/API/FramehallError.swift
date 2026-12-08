import Foundation

/// An RFC 9457 problem document from Core. Clients branch on `code`, never on `title` or
/// `detail` (docs/API.md, "Errors").
public struct Problem: Error, Sendable, Equatable, Codable {
    public struct FieldError: Sendable, Equatable, Codable {
        public var field: String
        public var message: String

        public init(field: String, message: String) {
            self.field = field
            self.message = message
        }
    }

    public var status: Int
    public var code: String
    public var title: String?
    public var detail: String?
    public var errors: [FieldError]?
    /// Seconds from the `Retry-After` header of a `429` or `503` answer.
    public var retryAfter: Int?

    public init(
        status: Int, code: String, title: String? = nil, detail: String? = nil,
        errors: [FieldError]? = nil, retryAfter: Int? = nil
    ) {
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.errors = errors
        self.retryAfter = retryAfter
    }

    /// The message for one form field, matched on the last part of Core's field path
    /// (`body.username` matches `username`).
    public func message(forField name: String) -> String? {
        errors?.first { error in
            error.field == name || error.field.hasSuffix(".\(name)")
        }?.message
    }
}

/// A certificate the user can choose to trust for one server: the top of the chain the
/// server presented (its own certificate when self-signed, else the highest issuing
/// certificate it sent).
public struct ServerCertificate: Sendable, Equatable, Hashable, Codable {
    /// SHA-256 of `der`, uppercase hex in pairs separated by colons.
    public var sha256: String
    /// Subject summary of this certificate (usually its common name).
    public var subject: String
    /// The certificate itself (DER), used as a trust anchor once confirmed.
    public var der: Data
    /// Subject summary of the server's own certificate.
    public var serverSubject: String
    /// The server sent a single certificate that signs itself.
    public var isSelfSigned: Bool
    /// Where it came from: the server's TLS handshake, or the internal root certificate the
    /// server offers at `/.well-known/framehall/root-ca.crt`.
    public var source: Source
    /// The chain the server presented, server certificate first (DER). Used to check that
    /// an offered root really signs it.
    public var presentedChain: [Data]

    public enum Source: String, Sendable, Codable {
        case handshake
        case offeredRoot
    }

    public init(
        sha256: String, subject: String, der: Data, serverSubject: String, isSelfSigned: Bool,
        source: Source = .handshake, presentedChain: [Data] = []
    ) {
        self.sha256 = sha256
        self.subject = subject
        self.der = der
        self.serverSubject = serverSubject
        self.isSelfSigned = isSelfSigned
        self.source = source
        self.presentedChain = presentedChain
    }
}

/// Every failure the apps show. Problem documents keep their stable code; everything else
/// is classified so that the interface can say what happened and what to do next.
public enum FramehallError: Error, Sendable, Equatable {
    /// Core answered with a problem document.
    case problem(Problem)
    /// Core answered with an error status and no problem document.
    case unexpectedStatus(Int)
    /// The answer could not be read.
    case invalidResponse(String)
    /// The server could not be reached.
    case unreachable(NetworkFailure)
    /// The TLS certificate chain is not trusted by the device and does not lead to the
    /// certificate the user confirmed. `pinned` is the fingerprint of that earlier confirmed
    /// certificate, when there is one: then the server's certificates changed.
    case untrustedCertificate(ServerCertificate, pinned: String?)
    /// The address answers, but it is not a FRAMEHALL server.
    case notFramehall
    /// The server speaks an API version this app does not support.
    case unsupportedAPIVersion(String)
    /// The session ended (signed out elsewhere, revoked, expired). Sign in again.
    case signedOut(SignedOutReason)
    /// The request was cancelled because the screen went away.
    case cancelled

    public var problem: Problem? {
        if case .problem(let problem) = self { return problem }
        return nil
    }

    public var code: String? { problem?.code }
}

/// Why a server could not be reached.
public enum NetworkFailure: String, Sendable, Equatable {
    /// The device has no network connection.
    case offline
    /// The host name does not resolve.
    case hostNotFound
    /// Nothing answers at that address and port.
    case refused
    /// The server did not answer in time.
    case timedOut
    /// The TLS handshake failed for a reason other than an untrusted certificate.
    case secureConnectionFailed
    /// Plain HTTP to an address outside the local network.
    case insecureConnection
    /// Any other transport failure.
    case other
}

public enum SignedOutReason: String, Sendable, Equatable, Codable {
    /// The user signed out on this device.
    case userInitiated
    /// The session was signed out on the server (another device, an administrator, a
    /// password change) or the account was disabled.
    case sessionEnded
    /// The session reached its absolute lifetime.
    case expired
    /// A refresh token was used twice: Core signed the whole session out (token copied).
    case tokenReused
}
