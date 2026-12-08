import FramehallKit
import FramehallUI
import SwiftUI

struct ConnectView: View {
    let model: AppModel
    @State private var address = ""
    @State private var pending = false
    @State private var fieldError: String?
    @State private var failure: String?
    @State private var setupAddress: ServerAddress?
    @State private var certificate: CertificateCheck?

    struct CertificateCheck: Identifiable {
        let certificate: ServerCertificate
        let pinned: String?
        let input: String
        var id: String { certificate.sha256 }
    }

    var body: some View {
        PreShell(
            title: String(localized: "Connect to your server"),
            lead: String(
                localized:
                    "FRAMEHALL plays from your own server. Enter the address the installer showed at the end of the setup, or the one you open Studio with."
            )
        ) {
            VStack(alignment: .leading, spacing: Space.s6) {
                if let failure {
                    Notice(.danger, message: failure)
                }
                if let setupAddress {
                    Notice(
                        .warning, title: String(localized: "This server isn't set up yet"),
                        message: String(localized: "Open \(setupAddress.url.absoluteString) in a browser to create the first account in Studio, then come back here.")
                    )
                }
                FormField(
                    String(localized: "Server address"), text: $address, kind: .url, prompt: "media.example.com",
                    description: String(localized: "For example media.example.com, or 192.168.1.20:8443 on your home network."),
                    error: fieldError
                )
                .onSubmit(connect)
                .submitLabel(.continue)

                if isPlainHTTP {
                    Notice(
                        .warning, title: String(localized: "Unencrypted connection"),
                        message: String(localized: "Plain HTTP works only on your local network, and anyone on that network can read what this app sends, including your password. Use HTTPS when your server offers it.")
                    )
                }

                PendingButton(
                    String(localized: "Continue"), fullWidth: true, isPending: pending, pendingLabel: String(localized: "Checking the server"),
                    action: connect)

                if !model.knownServers.isEmpty {
                    KnownServers(model: model)
                }
            }
        }
        .sheet(item: $certificate) { check in
            if check.pinned != nil {
                // TR-3: a pinned server with another certificate is a hard stop.
                ChangedCertificateSheet(model: model, check: check) { certificate = nil }
            } else {
                CertificateSheet(check: check) {
                    model.trustCertificate(check.certificate, for: check.input)
                    certificate = nil
                    connect()
                } onCancel: {
                    certificate = nil
                }
            }
        }
        .onAppear {
            if address.isEmpty, let current = model.server { address = current.address.description }
        }
    }

    private var isPlainHTTP: Bool {
        (try? ServerAddress.parse(address))?.isEncrypted == false
    }

    private func connect() {
        guard !pending else { return }
        fieldError = nil
        failure = nil
        setupAddress = nil
        pending = true
        let input = address
        Task {
            defer { pending = false }
            do throws(AppModel.ConnectFailure) {
                try await model.connect(to: input)
            } catch {
                switch error {
                case .address(let parseError):
                    fieldError = Messages.text(for: parseError)
                case .setupRequired(let server):
                    setupAddress = server
                case .server(.untrustedCertificate(let presented, let pinned)):
                    certificate = CertificateCheck(certificate: presented, pinned: pinned, input: input)
                case .server(let serverError):
                    failure = Messages.text(for: serverError)
                }
            }
        }
    }
}

/// Servers this device knows, most recent first.
private struct KnownServers: View {
    let model: AppModel

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s3) {
            Text("Recent servers")
                .textStyle(.title3, weight: 600)
                .foregroundStyle(Color.fh.fg)
                .accessibilityAddTraits(.isHeader)
            VStack(spacing: 0) {
                ForEach(model.knownServers) { record in
                    Button {
                        Task { await model.open(record) }
                    } label: {
                        HStack(spacing: Space.s3) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(record.name).textStyle(.body, weight: 500).foregroundStyle(Color.fh.fg)
                                Text(record.address.description).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                            }
                            Spacer()
                            Image(systemName: "chevron.right").foregroundStyle(Color.fh.fgSubtle)
                        }
                        .padding(.vertical, Space.s3)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .contextMenu {
                        Button("Remove from this device", role: .destructive) {
                            Task { await model.forget(record) }
                        }
                    }
                    Divider().overlay(Color.fh.line)
                }
            }
        }
    }
}

/// Trust on first use for certificates the device does not trust (THREAT_MODEL APPLE-03,
/// Security TR-1/TR-2): the short fingerprint first, as the installer prints it.
private struct CertificateSheet: View {
    let check: ConnectView.CertificateCheck
    let onTrust: () -> Void
    let onCancel: () -> Void

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: Space.s6) {
                    Text(CertificateText.explanation(for: check.certificate))
                        .textStyle(.body)
                        .foregroundStyle(Color.fh.fgMuted)
                        .fixedSize(horizontal: false, vertical: true)
                    VStack(alignment: .leading, spacing: Space.s2) {
                        Text("Fingerprint").textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg)
                        Text(Fingerprint.short(check.certificate.sha256))
                            .font(.system(.title2, design: .monospaced).weight(.semibold))
                            .foregroundStyle(Color.fh.fg)
                        Text(Fingerprint.grouped(check.certificate.sha256))
                            .font(.system(.caption, design: .monospaced))
                            .foregroundStyle(Color.fh.fgMuted)
                            .textSelection(.enabled)
                    }
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(Text("Fingerprint: \(Fingerprint.spoken(check.certificate.sha256))"))
                    VStack(alignment: .leading, spacing: Space.s2) {
                        Text("Certificate").textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg)
                        Text(check.certificate.subject).textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                        if check.certificate.serverSubject != check.certificate.subject {
                            Text("Server: \(check.certificate.serverSubject)")
                                .textStyle(.bodySmall).foregroundStyle(Color.fh.fgSubtle)
                        }
                    }
                    VStack(spacing: Space.s3) {
                        Button("Trust and connect", action: onTrust).fhButton(.primary, fullWidth: true)
                        Button("Cancel", action: onCancel).fhButton(.secondary, fullWidth: true)
                    }
                }
                .padding(Space.s6)
            }
            .background(Color.fh.surfaceOverlay)
            .navigationTitle(CertificateText.title(for: check.certificate))
            .navigationBarTitleDisplayMode(.inline)
        }
        .presentationDetents([.large])
    }
}

/// A server this device paired with presents another certificate (Security TR-3): nothing
/// to accept here. Pairing again is a separate step that needs the installer's fingerprint.
private struct ChangedCertificateSheet: View {
    let model: AppModel
    let check: ConnectView.CertificateCheck
    let onClose: () -> Void

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: Space.s6) {
                    Notice(.danger, title: String(localized: "Connection stopped"), message: CertificateText.changedExplanation)
                    VStack(alignment: .leading, spacing: Space.s1) {
                        Text("Presented certificate").textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg)
                        Text(Fingerprint.short(check.certificate.sha256))
                            .font(.system(.body, design: .monospaced).weight(.semibold))
                            .foregroundStyle(Color.fh.fg)
                            .accessibilityLabel(Text(Fingerprint.spoken(check.certificate.sha256)))
                        Text(check.certificate.subject).textStyle(.caption).foregroundStyle(Color.fh.fgMuted)
                    }
                    VStack(spacing: Space.s3) {
                        Button("Close", action: onClose).fhButton(.secondary, fullWidth: true)
                        NavigationLink("Pair again") {
                            RepairForm(model: model, address: check.input, reconnects: true, onDone: onClose)
                        }
                        .fhButton(.ghost, fullWidth: true)
                    }
                }
                .padding(Space.s6)
            }
            .background(Color.fh.surfaceOverlay)
            .navigationTitle(CertificateText.changedTitle)
            .navigationBarTitleDisplayMode(.inline)
        }
        .presentationDetents([.large])
    }
}
