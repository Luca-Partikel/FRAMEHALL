import FramehallKit
import FramehallUI
import SwiftUI

struct TVConnectView: View {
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
        TVPreShell(
            title: String(localized: "Connect to your server"),
            lead: String(
                localized:
                    "FRAMEHALL plays from your own server. Enter the address the installer showed, for example media.example.com or 192.168.1.20:8443."
            )
        ) {
            VStack(alignment: .leading, spacing: Space.s8) {
                if let failure { Notice(.danger, message: failure) }
                if let setupAddress {
                    Notice(
                        .warning, title: String(localized: "This server isn't set up yet"),
                        message: String(localized: "Open \(setupAddress.url.absoluteString) in a browser to create the first account in Studio, then come back."))
                }
                FormField(String(localized: "Server address"), text: $address, kind: .url, prompt: "media.example.com", error: fieldError)
                    .onSubmit(connect)
                if (try? ServerAddress.parse(address))?.isEncrypted == false {
                    Notice(
                        .warning, title: String(localized: "Unencrypted connection"),
                        message: String(localized: "Plain HTTP works only on your local network, and anyone on it can read what this Apple TV sends, including your password."))
                }
                PendingButton(String(localized: "Continue"), size: .large, isPending: pending, pendingLabel: String(localized: "Checking the server"), action: connect)
                if !model.knownServers.isEmpty {
                    VStack(alignment: .leading, spacing: Space.s4) {
                        Text("Recent servers").textStyle(.title3, weight: 600).foregroundStyle(Color.fh.fg)
                        ForEach(model.knownServers) { record in
                            Button {
                                Task { await model.open(record) }
                            } label: {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(record.name)
                                    Text(record.address.description).textStyle(.bodySmall).opacity(0.8)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.vertical, Space.s3)
                            }
                            .fhButton(.secondary, fullWidth: true)
                            .contextMenu {
                                Button("Remove from this Apple TV", role: .destructive) {
                                    Task { await model.forget(record) }
                                }
                            }
                        }
                    }
                }
            }
        }
        .fullScreenCover(item: $certificate) { check in
            if check.pinned != nil {
                // TR-3: a pinned server with another certificate is a hard stop.
                TVChangedCertificateCover(model: model, check: check) { certificate = nil }
            } else {
                TVCertificateView(check: check) {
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
                case .address(let parseError): fieldError = Messages.text(for: parseError)
                case .setupRequired(let server): setupAddress = server
                case .server(.untrustedCertificate(let presented, let pinned)):
                    certificate = CertificateCheck(certificate: presented, pinned: pinned, input: input)
                case .server(let serverError): failure = Messages.text(for: serverError)
                }
            }
        }
    }
}

/// Trust on first use (THREAT_MODEL APPLE-03, Security TR-1/TR-2): the short fingerprint
/// large, as the installer prints it, the full one below.
private struct TVCertificateView: View {
    let check: TVConnectView.CertificateCheck
    let onTrust: () -> Void
    let onCancel: () -> Void

    var body: some View {
        ZStack {
            Color.fh.canvas.ignoresSafeArea()
            HStack(alignment: .top, spacing: Space.s24) {
                VStack(alignment: .leading, spacing: Space.s8) {
                    Text(CertificateText.title(for: check.certificate))
                        .textStyle(.display3)
                        .foregroundStyle(Color.fh.fg)
                    Text(CertificateText.explanation(for: check.certificate))
                        .textStyle(.body)
                        .foregroundStyle(Color.fh.fgMuted)
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: Space.s6) {
                        Button("Trust and connect", action: onTrust).fhButton(.primary, size: .large)
                        Button("Cancel", action: onCancel).fhButton(.secondary, size: .large)
                    }
                }
                .frame(maxWidth: 820, alignment: .leading)
                VStack(alignment: .leading, spacing: Space.s4) {
                    Text("Fingerprint").textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg)
                    Text(Fingerprint.short(check.certificate.sha256))
                        .font(.system(size: 44, weight: .semibold, design: .monospaced))
                        .foregroundStyle(Color.fh.fg)
                    Text(Fingerprint.grouped(check.certificate.sha256))
                        .font(.system(size: 26, weight: .medium, design: .monospaced))
                        .foregroundStyle(Color.fh.fgMuted)
                    Text(check.certificate.subject).textStyle(.bodySmall).foregroundStyle(Color.fh.fgSubtle)
                }
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(Text("Fingerprint: \(Fingerprint.spoken(check.certificate.sha256))"))
            }
            .padding(Space.s16)
        }
        .onExitCommand(perform: onCancel)
    }
}

/// A server this Apple TV paired with presents another certificate (Security TR-3): a hard
/// stop. "Pair again" switches to the pairing screen, which needs the installer's fingerprint.
private struct TVChangedCertificateCover: View {
    let model: AppModel
    let check: TVConnectView.CertificateCheck
    let onClose: () -> Void
    @State private var repairing = false

    var body: some View {
        if repairing {
            TVRepairView(model: model, address: check.input, reconnects: true, onDone: onClose)
        } else {
            ZStack {
                Color.fh.canvas.ignoresSafeArea()
                VStack(alignment: .leading, spacing: Space.s8) {
                    Text(CertificateText.changedTitle).textStyle(.display3).foregroundStyle(Color.fh.fg)
                    Notice(.danger, title: String(localized: "Connection stopped"), message: CertificateText.changedExplanation)
                    VStack(alignment: .leading, spacing: Space.s2) {
                        Text("Presented certificate").textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg)
                        Text(Fingerprint.short(check.certificate.sha256))
                            .font(.system(size: 38, weight: .semibold, design: .monospaced))
                            .foregroundStyle(Color.fh.fg)
                            .accessibilityLabel(Text(Fingerprint.spoken(check.certificate.sha256)))
                    }
                    HStack(spacing: Space.s6) {
                        Button("Close", action: onClose).fhButton(.secondary, size: .large)
                        Button("Pair again") { repairing = true }.fhButton(.ghost, size: .large)
                    }
                }
                .frame(maxWidth: 1100, alignment: .leading)
                .padding(Space.s16)
            }
            .onExitCommand(perform: onClose)
        }
    }
}
