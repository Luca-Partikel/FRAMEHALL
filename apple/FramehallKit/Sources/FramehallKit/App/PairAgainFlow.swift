import Foundation
import Observation

/// "Pair again" for one server (Security TR-3, AP-1).
///
/// The app fetches the certificate the server offers now but keeps its fingerprint hidden
/// until the user typed the first characters of the fingerprint that `framehall-installer
/// diagnose` or the Studio shows. Only when they match does the app show the new fingerprint
/// for the remaining characters, and only then can it be pinned. Nothing on screen gives the
/// characters away, so the check proves that the server's own certificate is the one offered.
/// Looking at the new certificate changes nothing and sends no credentials.
@MainActor
@Observable
public final class PairAgainFlow {
    public enum State: Equatable, Sendable {
        case checking
        /// The connection chains to what is pinned: there is nothing to pair.
        case unchanged
        /// A new certificate was fetched; the user types the start of the fingerprint the
        /// server's own tools show before the app shows it.
        case awaitingCode
        /// The typed characters matched; the full fingerprint is shown for comparison.
        case offered(ServerCertificate)
        case failed(AppModel.ConnectFailure)
        case paired
    }

    public private(set) var state: State = .checking
    /// What the user typed from the fingerprint `diagnose` or the Studio shows.
    public var typed = "" {
        didSet { if typed != oldValue { mismatch = false } }
    }
    /// The last code didn't match the certificate the server offers now.
    public private(set) var mismatch = false
    public private(set) var isPairing = false
    public let address: String

    /// Connects again after pairing; the app then moves on by itself.
    public let reconnects: Bool
    private let model: AppModel
    private var candidate: ServerCertificate?

    /// - Parameter reconnects: connect again after pairing, as the "certificate changed"
    ///   screen and the server screen do. Settings pairs and stays where it is.
    public init(model: AppModel, address: String, reconnects: Bool) {
        self.model = model
        self.address = address
        self.reconnects = reconnects
    }

    /// The certificate to pin, once the typed code matched it.
    public var offered: ServerCertificate? {
        if case .offered(let certificate) = state { certificate } else { nil }
    }

    /// Enough characters typed to compare.
    public var canVerify: Bool {
        state == .awaitingCode && Fingerprint.normalized(typed).count >= Fingerprint.confirmationLength
    }

    public var canConfirm: Bool {
        offered != nil && !isPairing
    }

    public func check() async {
        state = .checking
        typed = ""
        candidate = nil
        do throws(AppModel.ConnectFailure) {
            if let found = try await model.repairCandidate(for: address) {
                candidate = found
                state = .awaitingCode
            } else {
                state = .unchanged
            }
        } catch {
            state = .failed(error)
        }
    }

    /// Compares the typed characters with the fetched certificate and shows it on a match.
    public func verify() {
        guard canVerify, let candidate else { return }
        if Fingerprint.confirms(typed, candidate.sha256) {
            state = .offered(candidate)
        } else {
            typed = ""
            mismatch = true
        }
    }

    public func confirm() async {
        guard canConfirm, let certificate = offered else { return }
        isPairing = true
        defer { isPairing = false }
        model.trustCertificate(certificate, for: address)
        guard reconnects else {
            state = .paired
            return
        }
        do throws(AppModel.ConnectFailure) {
            try await model.connect(to: address)
            state = .paired
        } catch {
            state = .failed(error)
        }
    }
}
