import FramehallKit
import FramehallUI
import SwiftUI

/// Every device signed in to this account. Selecting one offers to sign it out.
struct TVDevicesView: View {
    let model: AppModel
    @State private var devices: [DeviceSession] = []
    @State private var state: LoadState = .loading
    @State private var revoking: DeviceSession?
    @State private var failure: String?

    enum LoadState: Equatable { case loading, loaded, failed(String) }

    var body: some View {
        List {
            if let failure {
                Notice(.danger, message: failure).listRowBackground(Color.clear)
            }
            switch state {
            case .loading where devices.isEmpty:
                LoadingLabel(String(localized: "Loading devices")).listRowBackground(Color.clear)
            case .failed(let message) where devices.isEmpty:
                StatePanel(systemImage: "exclamationmark.triangle", tone: .danger, title: String(localized: "Devices couldn't be loaded"), message: message) {
                    Button("Try again") { Task { await load() } }.fhButton(.secondary)
                }
                .listRowBackground(Color.clear)
            default:
                Section {
                    ForEach(devices) { device in
                        Button {
                            revoking = device
                        } label: {
                            TVDeviceRow(device: device)
                        }
                        .accessibilityHint(Text("Offers to sign this device out"))
                    }
                } footer: {
                    Text("Signing a device out ends its session at once. Files it downloaded stay on it until you remove them there.")
                        .textStyle(.caption).foregroundStyle(Color.fh.fgSubtle)
                }
            }
        }
        .background(Color.fh.canvas.ignoresSafeArea())
        .navigationTitle("Devices")
        .task { await load() }
        .confirmationDialog(
            revoking.map { Text("Sign out \($0.deviceName)?") } ?? Text(verbatim: ""),
            isPresented: Binding(get: { revoking != nil }, set: { if !$0 { revoking = nil } }),
            titleVisibility: .visible
        ) {
            if let device = revoking {
                Button("Sign out", role: .destructive) { Task { await revoke(device) } }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text(revoking?.current == true ? "This is the Apple TV you're using. It will need to sign in again." : "It will need to sign in again.")
        }
    }

    private func load() async {
        do throws(FramehallError) {
            devices = try await model.loadSessions()
            state = .loaded
        } catch {
            state = .failed(Messages.text(for: error))
        }
    }

    private func revoke(_ device: DeviceSession) async {
        failure = nil
        if device.current {
            await model.signOut()
            return
        }
        do throws(FramehallError) {
            try await model.revoke(device)
            devices.removeAll { $0.id == device.id }
        } catch {
            if error.code == "session_not_found" {
                devices.removeAll { $0.id == device.id }
            } else {
                failure = Messages.text(for: error)
            }
        }
    }
}

private struct TVDeviceRow: View {
    let device: DeviceSession

    var body: some View {
        HStack(alignment: .top, spacing: Space.s6) {
            Image(systemName: icon)
                .frame(width: 48)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: Space.s1) {
                HStack(spacing: Space.s3) {
                    Text(device.deviceName).fontWeight(.semibold)
                    if device.current { Badge(String(localized: "This device"), tone: .accent) }
                }
                Text(details).textStyle(.bodySmall).opacity(0.8)
                Text("Signed in \(device.createdAt.formatted(date: .abbreviated, time: .omitted))\(device.ipAddress.map { " · \($0)" } ?? "")")
                    .textStyle(.caption).opacity(0.7)
            }
        }
        .padding(.vertical, Space.s2)
        .accessibilityElement(children: .combine)
    }

    private var details: String {
        let platform = Messages.platformName(device.platform)
        let version = device.clientVersion.map { " \($0)" } ?? ""
        let seen =
            device.current
            ? String(localized: "active now")
            : String(localized: "last active \(device.lastSeenAt.formatted(.relative(presentation: .named)))")
        return "\(platform)\(version) · \(seen)"
    }

    private var icon: String {
        switch device.platform {
        case "ios": "iphone"
        case "ipados": "ipad"
        case "tvos": "appletv"
        case "web": "globe"
        default: "desktopcomputer"
        }
    }
}
