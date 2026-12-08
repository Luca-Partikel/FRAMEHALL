import FramehallKit
import FramehallUI
import SwiftUI

/// The pinned certificate no longer matches (Security TR-3): a hard stop. Pairing again is
/// a separate, deliberate step that needs the fingerprint from the server's own tools.
struct TVCertificateChangedView: View {
    let model: AppModel
    let presented: ServerCertificate
    @State private var pending = false
    @State private var repairing = false

    var body: some View {
        TVPreShell(
            context: model.server?.name,
            title: CertificateText.changedTitle,
            lead: CertificateText.changedExplanation
        ) {
            VStack(alignment: .leading, spacing: Space.s8) {
                Notice(
                    .danger, title: String(localized: "Connection stopped"),
                    message: model.server.map {
                        String(localized: "Nothing was sent to \($0.address.description). Your sign-in stays on this Apple TV.")
                    } ?? String(localized: "Nothing was sent to the server. Your sign-in stays on this Apple TV."))
                // The fingerprint stays hidden here: pairing again asks for its first
                // characters from the server's own tools before showing it (AP-1).
                VStack(alignment: .leading, spacing: Space.s2) {
                    Text("Presented certificate").textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg)
                    Text(presented.subject.isEmpty ? String(localized: "Unnamed certificate") : presented.subject)
                        .textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                }
                HStack(spacing: Space.s6) {
                    PendingButton(String(localized: "Try again"), variant: .secondary, size: .large, isPending: pending, pendingLabel: String(localized: "Connecting")) {
                        pending = true
                        Task {
                            await model.resumeSession()
                            pending = false
                        }
                    }
                    Button("Pair again") { repairing = true }.fhButton(.ghost, size: .large)
                    Button("Use another server") { model.chooseAnotherServer() }.fhButton(.ghost, size: .large)
                }
            }
        }
        .fullScreenCover(isPresented: $repairing) {
            if let server = model.server {
                TVRepairView(model: model, address: server.address.description, reconnects: true) { repairing = false }
            }
        }
    }
}

/// Pairing again on the TV: first the eight characters from `diagnose` or the Studio on the
/// left; only when they match, the new fingerprint large on the right (Security TR-3, AP-1).
struct TVRepairView: View {
    @State private var flow: PairAgainFlow
    let onDone: () -> Void

    init(model: AppModel, address: String, reconnects: Bool, onDone: @escaping () -> Void) {
        _flow = State(initialValue: PairAgainFlow(model: model, address: address, reconnects: reconnects))
        self.onDone = onDone
    }

    var body: some View {
        ZStack {
            Color.fh.canvas.ignoresSafeArea()
            HStack(alignment: .top, spacing: Space.s24) {
                VStack(alignment: .leading, spacing: Space.s8) {
                    Text(CertificateText.repairTitle).textStyle(.display3).foregroundStyle(Color.fh.fg)
                    Text(CertificateText.repairExplanation)
                        .textStyle(.body)
                        .foregroundStyle(Color.fh.fgMuted)
                        .fixedSize(horizontal: false, vertical: true)
                    controls
                }
                .frame(maxWidth: 820, alignment: .leading)
                if let offered = flow.offered {
                    VStack(alignment: .leading, spacing: Space.s4) {
                        Text("New fingerprint").textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg)
                        Text(Fingerprint.short(offered.sha256))
                            .font(.system(size: 44, weight: .semibold, design: .monospaced))
                            .foregroundStyle(Color.fh.fg)
                        Text(Fingerprint.grouped(offered.sha256))
                            .font(.system(size: 26, weight: .medium, design: .monospaced))
                            .foregroundStyle(Color.fh.fgMuted)
                        Text(offered.subject).textStyle(.bodySmall).foregroundStyle(Color.fh.fgSubtle)
                    }
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(Text("New fingerprint: \(Fingerprint.spoken(offered.sha256))"))
                }
            }
            .padding(Space.s16)
        }
        .onExitCommand(perform: onDone)
        .task { await flow.check() }
        .onChange(of: flow.state) { _, state in
            if state == .paired, flow.reconnects { onDone() }
        }
    }

    @ViewBuilder private var controls: some View {
        switch flow.state {
        case .checking:
            LoadingLabel(String(localized: "Fetching the server's certificate"))
            Button("Cancel", action: onDone).fhButton(.secondary, size: .large)
        case .unchanged:
            Notice(.success, title: String(localized: "Nothing to change"), message: CertificateText.repairUnchanged)
            Button("Done", action: onDone).fhButton(.secondary, size: .large)
        case .failed(let failure):
            Notice(.danger, message: Messages.text(for: failure))
            HStack(spacing: Space.s6) {
                Button("Try again") { Task { await flow.check() } }.fhButton(.secondary, size: .large)
                Button("Cancel", action: onDone).fhButton(.ghost, size: .large)
            }
        case .paired:
            Notice(.success, title: String(localized: "Paired"), message: CertificateText.repairDone)
            Button("Done", action: onDone).fhButton(.primary, size: .large)
        case .awaitingCode:
            FormField(
                CertificateText.codeLabel, text: $flow.typed, kind: .verbatim, prompt: "E87D 050C",
                description: CertificateText.codeDescription,
                error: flow.mismatch ? CertificateText.codeMismatch : nil)
                .onSubmit { flow.verify() }
            HStack(spacing: Space.s6) {
                Button("Check") { flow.verify() }
                    .fhButton(.primary, size: .large)
                    .disabled(!flow.canVerify)
                Button("Cancel", action: onDone).fhButton(.secondary, size: .large)
            }
        case .offered:
            Notice(.success, title: String(localized: "The characters match"), message: CertificateText.codeMatched)
            HStack(spacing: Space.s6) {
                PendingButton(
                    String(localized: "Pair again"), variant: .danger, size: .large, isPending: flow.isPairing, pendingLabel: String(localized: "Pairing")
                ) {
                    Task { await flow.confirm() }
                }
                .disabled(!flow.canConfirm)
                Button("Cancel", action: onDone).fhButton(.secondary, size: .large)
            }
        }
    }
}
