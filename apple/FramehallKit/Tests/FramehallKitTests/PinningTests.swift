import Foundation
import Synchronization
import Testing

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif

@testable import FramehallKit

/// Security TR-2 and TR-3: pins live in their own store, never in the server list, and a
/// changed certificate stops the app instead of asking again.
@MainActor
struct PinningTests {
    let root = ServerCertificate(
        sha256: "E8:7D:05:0C:D0:78:22:59:" + Array(repeating: "00", count: 24).joined(separator: ":"),
        subject: "Caddy Local Authority", der: Data([0x30, 0x01, 0x02]), serverSubject: "media.home.arpa",
        isSelfSigned: true, source: .offeredRoot, presentedChain: [Data([0x30, 0x09])])

    @Test func theServerListDoesNotCarryThePin() throws {
        var record = ServerRecord(address: try ServerAddress.parse("media.home.arpa"), name: "Hall", version: "0.1")
        record.trustedCertificate = root
        let json = String(decoding: try JSONEncoder().encode(record), as: UTF8.self)
        #expect(!json.contains("trusted"))
        #expect(try JSONDecoder().decode(ServerRecord.self, from: Data(json.utf8)).trustedCertificate == nil)
    }

    @Test func pinsAreStoredWithoutThePresentedChainAndLoadedAgain() throws {
        let pins = InMemoryPinStore()
        let url = try ServerAddress.parse("media.home.arpa").url
        ServerTrustPolicy(pins: pins).setTrusted(root, for: url)
        #expect(pins.all()["media.home.arpa:443"]?.presentedChain == [])
        #expect(ServerTrustPolicy(pins: pins).trusted(for: url)?.sha256 == root.sha256)
        ServerTrustPolicy(pins: pins).setTrusted(nil, for: url)
        #expect(pins.all().isEmpty)
    }

    @Test func aChangedCertificateStopsTheAppAtLaunch() async throws {
        let core = DemoCore()
        let credentials = InMemoryCredentialStore()
        let servers = InMemoryServerStore()
        let demo = DemoTransport(core: core, latency: .zero)
        let first = AppModel(environment: AppEnvironment(
            client: ClientInfo(deviceName: "iPhone", platform: .ios, version: "1.0"), credentials: credentials,
            servers: servers, makeTransport: { _ in demo }))
        await first.start()
        try await first.connect(to: "media.home.arpa")
        try await first.signIn(username: "anna", password: "amethyst-hall-2026")

        let presented = root
        let intercepted = ScriptedTransport { _ in
            throw FramehallError.untrustedCertificate(presented, pinned: "AA:BB")
        }
        let second = AppModel(environment: AppEnvironment(
            client: ClientInfo(deviceName: "iPhone", platform: .ios, version: "1.0"), credentials: credentials,
            servers: servers, makeTransport: { _ in intercepted }))
        await second.start()
        #expect(second.phase == .certificateChanged(root))
        #expect(intercepted.requests.allSatisfy { $0.value(forHTTPHeaderField: "Authorization") == nil || $0.url?.path == "/api/v1/auth/me" })
    }

    @Test func connectingToAChangedServerOffersNothingToConfirm() async throws {
        let presented = root
        let transport = ScriptedTransport { _ in throw FramehallError.untrustedCertificate(presented, pinned: "AA:BB") }
        let model = AppModel(environment: AppEnvironment(
            client: ClientInfo(deviceName: "iPhone", platform: .ios, version: "1.0"),
            credentials: InMemoryCredentialStore(), servers: InMemoryServerStore(), makeTransport: { _ in transport }))
        await model.start()
        let failure = await #expect(throws: AppModel.ConnectFailure.self) { try await model.connect(to: "media.home.arpa") }
        #expect(failure == .server(.untrustedCertificate(root, pinned: "AA:BB")), "the UI shows the hard stop for a pinned server")
    }
}

extension PinningTests {
    @Test func aChangedCertificateWhileSignedInStopsTheApp() async throws {
        let core = DemoCore()
        let credentials = InMemoryCredentialStore()
        let servers = InMemoryServerStore()
        let demo = DemoTransport(core: core, latency: .zero)
        let model = AppModel(environment: AppEnvironment(
            client: ClientInfo(deviceName: "iPhone", platform: .ios, version: "1.0"), credentials: credentials,
            servers: servers, makeTransport: { _ in demo }))
        await model.start()
        try await model.connect(to: "media.home.arpa")
        try await model.signIn(username: "anna", password: "amethyst-hall-2026")
        let signedIn = model.phase
        model.stopIfCertificateChanged(.unreachable(.offline))
        model.stopIfCertificateChanged(.untrustedCertificate(root, pinned: nil))
        #expect(model.phase == signedIn, "only a pinned server's changed certificate stops the app")
        model.stopIfCertificateChanged(.untrustedCertificate(root, pinned: "AA:BB"))
        #expect(model.phase == .certificateChanged(root))
    }

    @Test func pairingAgainChangesNothingUntilConfirmed() async throws {
        let presented = root
        let pins = InMemoryPinStore()
        let answer = Mutex<FramehallError?>(.untrustedCertificate(presented, pinned: "AA:BB"))
        let transport = ScriptedTransport { _ in
            if let failure = answer.withLock({ $0 }) { throw failure }
            return (200, #"{"product":"FRAMEHALL","api_version":"v1","server_name":"Hall","version":"0.1"}"#,
                    ["Content-Type": "application/json"])
        }
        let model = AppModel(environment: AppEnvironment(
            client: ClientInfo(deviceName: "iPhone", platform: .ios, version: "1.0"),
            credentials: InMemoryCredentialStore(), servers: InMemoryServerStore(),
            trust: ServerTrustPolicy(pins: pins), makeTransport: { _ in transport }))
        await model.start()
        let candidate = try await model.repairCandidate(for: "media.home.arpa")
        #expect(candidate == root)
        #expect(pins.all().isEmpty, "looking at the new certificate pins nothing")
        #expect(model.phase == .connect)
        #expect(transport.requests.allSatisfy { $0.value(forHTTPHeaderField: "Authorization") == nil })

        model.trustCertificate(root, for: "media.home.arpa")
        #expect(pins.all()["media.home.arpa:443"]?.sha256 == root.sha256)
        answer.withLock { $0 = nil }
        #expect(try await model.repairCandidate(for: "media.home.arpa") == nil)
    }
}

struct FingerprintTests {
    let full = "E8:7D:05:0C:D0:78:22:59:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11"

    @Test func shortFormIsTheFirstSixtyFourBitsInFourGroups() {
        #expect(Fingerprint.short(full) == "E87D 050C D078 2259")
    }

    @Test func confirmationNeedsTheFirstEightCharacters() {
        #expect(Fingerprint.confirms("e87d050c", full))
        #expect(Fingerprint.confirms("E87D 050C", full))
        #expect(Fingerprint.confirms("E8:7D:05:0C", full))
        #expect(Fingerprint.confirms("E87D 050C D078", full))
        #expect(!Fingerprint.confirms("e87d", full), "four characters are not enough any more")
        #expect(!Fingerprint.confirms("E87D050", full))
        #expect(!Fingerprint.confirms("E87D050D", full))
        #expect(!Fingerprint.confirms("E87D_050C", full), "other characters fail instead of being skipped")
    }

    @Test func groupedKeepsEveryColon() {
        let grouped = Fingerprint.grouped(full)
        #expect(grouped.split(separator: "\n").count == 4)
        #expect(grouped.replacingOccurrences(of: "\n", with: "") == full)
    }
}

/// What the scripted server answers with; nil means it answers normally.
final class ScriptedFailure: Sendable {
    let value: Mutex<FramehallError?>
    init(_ error: FramehallError?) { value = Mutex(error) }
}

@MainActor
struct PairAgainFlowTests {
    let root = ServerCertificate(
        sha256: "E8:7D:05:0C:D0:78:22:59:" + Array(repeating: "00", count: 24).joined(separator: ":"),
        subject: "Caddy Local Authority", der: Data([0x30, 0x01, 0x02]), serverSubject: "media.home.arpa",
        isSelfSigned: true, source: .offeredRoot, presentedChain: [])

    func model(pins: InMemoryPinStore, failing: ScriptedFailure) -> AppModel {
        let transport = ScriptedTransport { request in
            if let failure = failing.value.withLock({ $0 }) { throw failure }
            if request.url?.path == "/api/v1/setup" {
                return (200, #"{"setup_required":false}"#, ["Content-Type": "application/json"])
            }
            return (200, #"{"product":"FRAMEHALL","api_version":"v1","server_name":"Hall","version":"0.1"}"#,
                    ["Content-Type": "application/json"])
        }
        return AppModel(environment: AppEnvironment(
            client: ClientInfo(deviceName: "Apple TV", platform: .tvos, version: "1.0"),
            credentials: InMemoryCredentialStore(), servers: InMemoryServerStore(),
            trust: ServerTrustPolicy(pins: pins), makeTransport: { _ in transport }))
    }

    @Test func pinsOnlyAfterTheFingerprintWasTyped() async throws {
        let pins = InMemoryPinStore()
        let failing = ScriptedFailure(.untrustedCertificate(root, pinned: "AA:BB"))
        let flow = PairAgainFlow(model: model(pins: pins, failing: failing), address: "media.home.arpa", reconnects: true)
        await flow.check()
        #expect(flow.state == PairAgainFlow.State.awaitingCode)
        #expect(flow.offered == nil, "the new fingerprint stays hidden until the code matches (AP-1)")
        await flow.confirm()
        #expect(pins.all().isEmpty, "nothing typed, nothing pinned")
        flow.typed = "e87d"
        #expect(!flow.canVerify)
        flow.typed = "E87D 050D"
        flow.verify()
        #expect(flow.mismatch && flow.typed.isEmpty)
        #expect(flow.state == PairAgainFlow.State.awaitingCode)
        flow.typed = "e87d 050c"
        #expect(!flow.mismatch)
        flow.verify()
        #expect(flow.state == PairAgainFlow.State.offered(root))
        #expect(flow.canConfirm)
        failing.value.withLock { $0 = nil }
        await flow.confirm()
        #expect(flow.state == PairAgainFlow.State.paired)
        #expect(pins.all()["media.home.arpa:443"]?.sha256 == root.sha256)
    }

    @Test func aServerThatStillMatchesHasNothingToPair() async throws {
        let flow = PairAgainFlow(
            model: model(pins: InMemoryPinStore(), failing: ScriptedFailure(nil)), address: "media.home.arpa", reconnects: false)
        await flow.check()
        #expect(flow.state == PairAgainFlow.State.unchanged)
    }

    @Test func anUnreachableServerSaysSo() async throws {
        let flow = PairAgainFlow(
            model: model(pins: InMemoryPinStore(), failing: ScriptedFailure(.unreachable(.offline))), address: "media.home.arpa",
            reconnects: false)
        await flow.check()
        #expect(flow.state == PairAgainFlow.State.failed(.server(.unreachable(.offline))))
    }
}
