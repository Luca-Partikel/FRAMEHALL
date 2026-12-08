import FramehallKit
import FramehallUI
import SwiftUI

/// The pinned certificate no longer matches (Security TR-3): a hard stop with no way to
/// accept the new certificate here. Pairing again is a separate, deliberate step.
struct CertificateChangedView: View {
    let model: AppModel
    let presented: ServerCertificate
    @State private var pending = false
    @State private var repairing = false

    var body: some View {
        PreShell(
            context: model.server?.name,
            title: CertificateText.changedTitle,
            lead: CertificateText.changedExplanation,
            footer: model.server?.footerText
        ) {
            VStack(alignment: .leading, spacing: Space.s6) {
                Notice(
                    .danger, title: String(localized: "Connection stopped"),
                    message: model.server.map {
                        String(localized: "Nothing was sent to \($0.address.description). Your sign-in stays on this device.")
                    } ?? String(localized: "Nothing was sent to the server. Your sign-in stays on this device."))
                // The fingerprint stays hidden here: pairing again asks for its first
                // characters from the server's own tools before showing it (AP-1).
                VStack(alignment: .leading, spacing: Space.s1) {
                    Text("Presented certificate").textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg)
                    Text(presented.subject.isEmpty ? String(localized: "Unnamed certificate") : presented.subject)
                        .textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                }
                PendingButton(String(localized: "Try again"), variant: .secondary, fullWidth: true, isPending: pending, pendingLabel: String(localized: "Connecting")) {
                    pending = true
                    Task {
                        await model.resumeSession()
                        pending = false
                    }
                }
                Button("Pair again") { repairing = true }
                    .fhButton(.ghost, fullWidth: true)
                Button("Use another server") { model.chooseAnotherServer() }
                    .fhButton(.ghost, fullWidth: true)
            }
        }
        .sheet(isPresented: $repairing) {
            if let server = model.server {
                RepairSheet(model: model, address: server.address.description, reconnects: true) { repairing = false }
            }
        }
    }
}

/// Pairing again in a sheet of its own (the "certificate changed" screen, Settings).
struct RepairSheet: View {
    let model: AppModel
    let address: String
    let reconnects: Bool
    let onDone: () -> Void

    var body: some View {
        NavigationStack {
            RepairForm(model: model, address: address, reconnects: reconnects, onDone: onDone)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancel", action: onDone) }
                }
        }
    }
}

/// Pairing again: fetches the server's current root, asks for the first eight characters
/// of the fingerprint `diagnose` or the Studio shows, and only on a match shows the new
/// fingerprint to compare and pin (Security TR-3, AP-1).
struct RepairForm: View {
    @State private var flow: PairAgainFlow
    let onDone: () -> Void

    init(model: AppModel, address: String, reconnects: Bool, onDone: @escaping () -> Void) {
        _flow = State(initialValue: PairAgainFlow(model: model, address: address, reconnects: reconnects))
        self.onDone = onDone
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.s6) {
                Text(CertificateText.repairExplanation)
                    .textStyle(.body)
                    .foregroundStyle(Color.fh.fgMuted)
                    .fixedSize(horizontal: false, vertical: true)
                switch flow.state {
                case .checking:
                    LoadingLabel(String(localized: "Fetching the server's certificate"))
                case .unchanged:
                    Notice(.success, title: String(localized: "Nothing to change"), message: CertificateText.repairUnchanged)
                    Button("Done", action: onDone).fhButton(.secondary, fullWidth: true)
                case .failed(let failure):
                    Notice(.danger, message: Messages.text(for: failure))
                    Button("Try again") { Task { await flow.check() } }.fhButton(.secondary, fullWidth: true)
                case .paired:
                    Notice(.success, title: String(localized: "Paired"), message: CertificateText.repairDone)
                    Button("Done", action: onDone).fhButton(.primary, fullWidth: true)
                case .awaitingCode:
                    FormField(
                        CertificateText.codeLabel, text: $flow.typed, kind: .verbatim, prompt: "E87D 050C",
                        description: CertificateText.codeDescription,
                        error: flow.mismatch ? CertificateText.codeMismatch : nil)
                        .onSubmit { flow.verify() }
                    Button("Check") { flow.verify() }
                        .fhButton(.primary, fullWidth: true)
                        .disabled(!flow.canVerify)
                case .offered(let offered):
                    Notice(.success, title: String(localized: "The characters match"), message: CertificateText.codeMatched)
                    VStack(alignment: .leading, spacing: Space.s2) {
                        Text("New fingerprint").textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg)
                        Text(Fingerprint.short(offered.sha256))
                            .font(.system(.title3, design: .monospaced).weight(.semibold))
                            .foregroundStyle(Color.fh.fg)
                        Text(Fingerprint.grouped(offered.sha256))
                            .font(.system(.caption, design: .monospaced))
                            .foregroundStyle(Color.fh.fgMuted)
                            .textSelection(.enabled)
                        Text(offered.subject).textStyle(.caption).foregroundStyle(Color.fh.fgSubtle)
                    }
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(Text("New fingerprint: \(Fingerprint.spoken(offered.sha256))"))
                    PendingButton(
                        String(localized: "Pair again"), variant: .danger, fullWidth: true, isPending: flow.isPairing, pendingLabel: String(localized: "Pairing")
                    ) {
                        Task { await flow.confirm() }
                    }
                    .disabled(!flow.canConfirm)
                }
            }
            .padding(Space.s6)
        }
        .background(Color.fh.surfaceOverlay)
        .navigationTitle(CertificateText.repairTitle)
        .navigationBarTitleDisplayMode(.inline)
        .task { await flow.check() }
        .onChange(of: flow.state) { _, state in
            // After reconnecting the app moves on by itself; close the sheet with it.
            if state == .paired, flow.reconnects { onDone() }
        }
    }
}
