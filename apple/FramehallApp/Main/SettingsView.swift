import FramehallKit
import FramehallUI
import SwiftUI

/// Settings. On iPad the profile and server sit in a column on the left and the rows on
/// the right, instead of one list stretched across the screen.
struct SettingsView: View {
    let model: AppModel
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass

    var body: some View {
        GeometryReader { proxy in
            if horizontalSizeClass == .regular && proxy.size.width >= 760 {
                HStack(alignment: .top, spacing: Space.s12) {
                    SettingsSummary(model: model)
                        .frame(width: min(360, proxy.size.width * 0.32), alignment: .leading)
                        .padding(.top, Space.s8)
                    SettingsList(model: model, showsProfileRow: false)
                        .frame(maxWidth: 760)
                }
                .padding(.horizontal, max(Space.s10, proxy.size.width * 0.05))
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                SettingsList(model: model, showsProfileRow: true)
            }
        }
        .background(Color.fh.canvas)
        .navigationTitle("Settings")
    }
}

/// Who watches where, for the iPad's left column.
private struct SettingsSummary: View {
    let model: AppModel

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s6) {
            if let profile = model.activeProfile {
                VStack(alignment: .leading, spacing: Space.s4) {
                    ProfileAvatar(model: model, profile: profile, size: .extraLarge)
                    if ProfilePictureActions.isAvailable(model: model, profile: profile) {
                        ProfilePictureActions(model: model, profile: profile, look: .buttons)
                    }
                }
                VStack(alignment: .leading, spacing: Space.s2) {
                    Text(profile.displayName).textStyle(.title1, weight: 600).foregroundStyle(Color.fh.fg)
                    Text(SettingsList.profileDetail(profile)).textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                }
                Button("Switch profile") { Task { await model.switchProfile() } }
                    .fhButton(.secondary)
            }
            if let server = model.server {
                Divider().overlay(Color.fh.line)
                VStack(alignment: .leading, spacing: Space.s1) {
                    Text(server.name).textStyle(.body, weight: 600).foregroundStyle(Color.fh.fg)
                    Text(server.address.description).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                    if let user = model.user {
                        Text("Signed in as \(user.username)").textStyle(.bodySmall).foregroundStyle(Color.fh.fgSubtle)
                    }
                }
            }
        }
        .accessibilityElement(children: .contain)
    }
}

struct SettingsList: View {
    let model: AppModel
    let showsProfileRow: Bool
    @Environment(DownloadCenter.self) private var downloads
    @AppStorage(IntroPreferences.soundKey) private var introSound = true
    @AppStorage(IntroPreferences.filmKey) private var introFilm = true
    @State private var confirmsSignOut = false
    @State private var pairsAgain = false
    @State private var usedBytes: Int64 = 0

    var body: some View {
        @Bindable var downloads = downloads
        List {
            if showsProfileRow {
                Section {
                    if let profile = model.activeProfile {
                        HStack(spacing: Space.s3) {
                            ProfileAvatar(model: model, profile: profile, size: .medium)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(profile.displayName).textStyle(.body, weight: 600).foregroundStyle(Color.fh.fg)
                                Text(Self.profileDetail(profile)).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                            }
                        }
                        .accessibilityElement(children: .combine)
                        if ProfilePictureActions.isAvailable(model: model, profile: profile) {
                            ProfilePictureActions(model: model, profile: profile, look: .rows)
                        }
                    }
                    Button("Switch profile") { Task { await model.switchProfile() } }
                        .foregroundStyle(Color.fh.accent)
                } header: {
                    SectionTitle("Profile")
                }
                .fhListSection()
            }

            Section {
                if let profile = model.activeProfile {
                    SubtitlePositionPicker(profileID: profile.id)
                }
                Toggle(isOn: $introFilm) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Intro at start").textStyle(.body).foregroundStyle(Color.fh.fg)
                        Text("The hall film before choosing a profile.")
                            .textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                    }
                }
                .tint(Color.fh.accentSolid)
                Toggle(isOn: $introSound) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Sound at start").textStyle(.body).foregroundStyle(Color.fh.fg)
                        Text("The jingle with the intro. The silent switch always mutes it.")
                            .textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                    }
                }
                .tint(Color.fh.accentSolid)
            } header: {
                SectionTitle("Playback")
            } footer: {
                Text("The subtitle position belongs to this profile on this device. Subtitles that are part of the picture (burned in) stay where they are.")
                    .textStyle(.caption).foregroundStyle(Color.fh.fgSubtle)
            }
            .fhListSection()

            Section {
                Toggle(isOn: $downloads.allowsCellular) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Download over mobile data").textStyle(.body).foregroundStyle(Color.fh.fg)
                        Text("Off: downloads wait for Wi-Fi.").textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                    }
                }
                .tint(Color.fh.accentSolid)
                Row(label: "On this device", value: DownloadText.bytes(usedBytes))
            } header: {
                SectionTitle("Downloads")
            }
            .fhListSection()

            Section {
                if let user = model.user {
                    Row(label: "Username", value: user.username)
                    Row(label: "Role", value: Messages.roleName(user.role))
                }
                NavigationLink {
                    DevicesView(model: model)
                } label: {
                    Text("Devices").textStyle(.body).foregroundStyle(Color.fh.fg)
                }
            } header: {
                SectionTitle("Account")
            } footer: {
                Text("Change your password and manage profiles in Studio.")
                    .textStyle(.caption).foregroundStyle(Color.fh.fgSubtle)
            }
            .fhListSection()

            if let server = model.server {
                Section {
                    Row(label: "Name", value: server.name)
                    Row(label: "Address", value: server.address.description)
                    Row(label: "Core version", value: server.version)
                    Row(label: "Connection", value: Self.connectionText(server))
                    if let certificate = server.trustedCertificate {
                        VStack(alignment: .leading, spacing: Space.s1) {
                            Text("Confirmed certificate").textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                            Text(Fingerprint.short(certificate.sha256))
                                .font(.system(.body, design: .monospaced).weight(.semibold))
                                .foregroundStyle(Color.fh.fg)
                            Text(Fingerprint.grouped(certificate.sha256))
                                .font(.system(.caption2, design: .monospaced))
                                .foregroundStyle(Color.fh.fgMuted)
                                .textSelection(.enabled)
                        }
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel(Text("Confirmed certificate: \(Fingerprint.spoken(certificate.sha256))"))
                        Button("Pair again") { pairsAgain = true }
                            .foregroundStyle(Color.fh.accent)
                            .accessibilityHint(Text("Shows the server's current certificate to compare with the installer."))
                    }
                    Button("Use another server") { model.chooseAnotherServer() }
                        .foregroundStyle(Color.fh.accent)
                } header: {
                    SectionTitle("Server")
                }
                .fhListSection()
            }

            Section {
                NavigationLink {
                    AboutView(model: model)
                } label: {
                    Text("About and licences").textStyle(.body).foregroundStyle(Color.fh.fg)
                }
                Row(label: "App version", value: Bundle.main.shortVersion)
            } header: {
                SectionTitle("App")
            }
            .fhListSection()

            Section {
                Button("Sign out", role: .destructive) { confirmsSignOut = true }
                    .foregroundStyle(Color.fh.danger)
            }
            .fhListSection()
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .background(Color.fh.canvas)
        .task(id: downloads.items.count) { usedBytes = await downloads.bytesOnDevice() }
        .sheet(isPresented: $pairsAgain) {
            if let server = model.server {
                RepairSheet(model: model, address: server.address.description, reconnects: false) { pairsAgain = false }
            }
        }
        .confirmationDialog(
            model.server.map { Text("Sign out of \($0.name)?") } ?? Text("Sign out of this server?"),
            isPresented: $confirmsSignOut, titleVisibility: .visible
        ) {
            Button("Sign out", role: .destructive) { signOut() }
        } message: {
            Text("This account's downloads are removed from this device. Profiles and history stay on the server.")
        }
    }

    private func signOut() {
        Task {
            if let server = model.server, let user = model.user {
                await downloads.removeAll(serverID: server.id, userID: user.id)
            }
            await model.signOut()
        }
    }

    static func profileDetail(_ profile: Profile) -> String {
        var parts: [String] = []
        if profile.isChild {
            parts.append(profile.maxAgeRating.map { String(localized: "Child profile, up to \($0)") } ?? String(localized: "Child profile"))
        }
        if profile.hasPin { parts.append("PIN") }
        if let language = profile.language { parts.append(Locale.current.localizedString(forIdentifier: language) ?? language) }
        return parts.isEmpty ? String(localized: "Profile") : parts.joined(separator: " · ")
    }

    static func connectionText(_ server: ServerRecord) -> String {
        if !server.address.isEncrypted { return String(localized: "Not encrypted (local network)") }
        return server.trustedCertificate == nil
            ? String(localized: "Encrypted") : String(localized: "Encrypted, certificate confirmed by you")
    }
}

/// Top or bottom, for this profile on this device.
struct SubtitlePositionPicker: View {
    @AppStorage private var position: SubtitlePosition

    init(profileID: String) {
        _position = AppStorage(wrappedValue: .bottom, SubtitlePreferences.key(profileID: profileID))
    }

    var body: some View {
        Picker(selection: $position) {
            Text("Bottom").tag(SubtitlePosition.bottom)
            Text("Top").tag(SubtitlePosition.top)
        } label: {
            Text("Subtitles").textStyle(.body).foregroundStyle(Color.fh.fg)
        }
        .pickerStyle(.menu)
    }
}

struct SectionTitle: View {
    let text: LocalizedStringKey
    init(_ text: LocalizedStringKey) { self.text = text }

    var body: some View {
        Text(text)
            .textStyle(.bodySmall, weight: 600)
            .foregroundStyle(Color.fh.fgMuted)
            .textCase(nil)
    }
}

struct Row: View {
    let label: LocalizedStringKey
    let value: String

    var body: some View {
        LabeledContent {
            Text(value).textStyle(.body).foregroundStyle(Color.fh.fgMuted).multilineTextAlignment(.trailing)
        } label: {
            Text(label).textStyle(.body).foregroundStyle(Color.fh.fg)
        }
        .accessibilityElement(children: .combine)
    }
}

struct AboutView: View {
    let model: AppModel
    @State private var credits = Attributions()

    var body: some View {
        List {
            Section {
                Text("FRAMEHALL is free and open-source software under the GNU Affero General Public License 3.0. It runs on your own server; this app talks only to the servers you add.")
                    .textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                Link("Source code on GitHub", destination: URL(string: "https://github.com/Luca-Partikel/FRAMEHALL")!)
                    .foregroundStyle(Color.fh.accent)
            } header: {
                SectionTitle("FRAMEHALL")
            }
            .fhListSection()
            if !credits.items.isEmpty {
                Section {
                    ForEach(credits.items, id: \.self) { credit in
                        VStack(alignment: .leading, spacing: Space.s1) {
                            Text(Attributions.name(credit)).textStyle(.body, weight: 600).foregroundStyle(Color.fh.fg)
                            Text(credit.text).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                            if let license = credit.license, !license.isEmpty {
                                Text("Licence: \(license)").textStyle(.caption).foregroundStyle(Color.fh.fgSubtle)
                            }
                            if let url = Attributions.link(credit) {
                                Link(url.host() ?? url.absoluteString, destination: url)
                                    .textStyle(.bodySmall, weight: 600)
                                    .foregroundStyle(Color.fh.accent)
                            }
                        }
                        .padding(.vertical, Space.s1)
                    }
                } header: {
                    SectionTitle("Film and series information")
                } footer: {
                    Text("Your server fetches this information; this app never contacts these services.")
                        .textStyle(.caption).foregroundStyle(Color.fh.fgSubtle)
                }
                .fhListSection()
            }
            Section {
                Text("Mona Sans, copyright 2022 The Mona Sans Project Authors, under the SIL Open Font License 1.1.")
                    .textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                NavigationLink("Licence text") {
                    ScrollView {
                        Text(MonaSans.licenceText)
                            .font(.system(.footnote, design: .monospaced))
                            .foregroundStyle(Color.fh.fgMuted)
                            .padding(Space.s4)
                            .textSelection(.enabled)
                    }
                    .background(Color.fh.canvas)
                    .navigationTitle("SIL Open Font License")
                }
            } header: {
                SectionTitle("Typeface")
            }
            .fhListSection()
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .background(Color.fh.canvas)
        .navigationTitle("About")
        .task { await credits.load(model: model) }
    }
}
