import FramehallKit
import FramehallUI
import SwiftUI

/// Settings in the tvOS layout: who and where on the left, the rows on the right.
struct TVSettingsView: View {
    let model: AppModel
    @AppStorage(IntroPreferences.soundKey) private var introSound = true
    @AppStorage(IntroPreferences.filmKey) private var introFilm = true
    @State private var confirmsSignOut = false
    @State private var pairsAgain = false
    @State private var showsOnTopShelf = true

    var body: some View {
        HStack(alignment: .top, spacing: Space.s24) {
            summary
                .frame(width: 560, alignment: .leading)
            List {
                Section {
                    // Straight to another profile: its door, or its PIN, opens in the picker.
                    ForEach(model.profiles.filter { $0.id != model.activeProfile?.id }) { other in
                        Button {
                            Task { await model.switchProfile(to: other) }
                        } label: {
                            HStack(spacing: Space.s4) {
                                ProfileAvatar(model: model, profile: other, size: .small)
                                Text("Switch to \(other.displayName)")
                                if other.hasPin || other.pinLocked {
                                    Image(systemName: "lock.fill").accessibilityLabel(Text("PIN"))
                                }
                            }
                        }
                    }
                    Button("All profiles") { Task { await model.switchProfile() } }
                    if let opens = model.opensLinkedProfile, let profile = model.activeProfile {
                        Toggle(isOn: Binding(get: { opens }, set: { model.setOpensLinkedProfile($0) })) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Open \(profile.displayName) for me")
                                Text(
                                    profile.hasPin
                                        ? "When you use your Apple TV user, FRAMEHALL starts at this profile's PIN."
                                        : "When you use your Apple TV user, FRAMEHALL opens this profile right away."
                                )
                                .textStyle(.caption).foregroundStyle(Color.fh.fgMuted)
                            }
                        }
                    }
                    if let profile = model.activeProfile {
                        if profile.hasPin {
                            Text("Profiles with a PIN stay off the Top Shelf.")
                                .textStyle(.caption).foregroundStyle(Color.fh.fgMuted)
                        } else {
                            Toggle(isOn: Binding(
                                get: { showsOnTopShelf },
                                set: { shown in
                                    showsOnTopShelf = shown
                                    Task { await TopShelfPublisher.shared.setShown(shown, for: profile, model: model) }
                                })
                            ) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Show on the Top Shelf")
                                    Text("What \(profile.displayName) is watching and My List appear above FRAMEHALL on the Home Screen, for anyone in the room.")
                                        .textStyle(.caption).foregroundStyle(Color.fh.fgMuted)
                                }
                            }
                        }
                    }
                } header: {
                    TVSectionTitle("Profile")
                } footer: {
                    if model.opensLinkedProfile != nil {
                        Text("Everyone on this Apple TV shares the sign-in. Each Apple TV user keeps their own profile.")
                            .textStyle(.caption).foregroundStyle(Color.fh.fgSubtle)
                    }
                }

                Section {
                    if let user = model.user {
                        TVRow(label: "Username", value: user.username)
                        TVRow(label: "Role", value: Messages.roleName(user.role))
                    }
                    NavigationLink("Devices") { TVDevicesView(model: model) }
                } header: {
                    TVSectionTitle("Account")
                } footer: {
                    Text("Change your password and manage profiles in Studio.")
                        .textStyle(.caption).foregroundStyle(Color.fh.fgSubtle)
                }

                if let server = model.server {
                    Section {
                        TVRow(label: "Name", value: server.name)
                        TVRow(label: "Address", value: server.address.description)
                        TVRow(label: "Core version", value: server.version)
                        TVRow(label: "Connection", value: connectionText(server))
                        if let certificate = server.trustedCertificate {
                            NavigationLink("Confirmed certificate") { TVFingerprintView(certificate: certificate) }
                            Button("Pair again") { pairsAgain = true }
                        }
                        Button("Use another server") { model.chooseAnotherServer() }
                    } header: {
                        TVSectionTitle("Server")
                    }
                }

                Section {
                    if let profile = model.activeProfile {
                        TVSubtitlePositionPicker(profileID: profile.id)
                    }
                    Toggle(isOn: $introFilm) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Intro at start")
                            Text("The hall film before choosing who is watching.").textStyle(.caption).foregroundStyle(Color.fh.fgMuted)
                        }
                    }
                    Toggle(isOn: $introSound) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Sound at start")
                            Text("The jingle with the intro.").textStyle(.caption).foregroundStyle(Color.fh.fgMuted)
                        }
                    }
                } header: {
                    TVSectionTitle("Playback")
                } footer: {
                    Text("The subtitle position belongs to this profile on this Apple TV. Subtitles that are part of the picture stay where they are.")
                        .textStyle(.caption).foregroundStyle(Color.fh.fgSubtle)
                }

                Section {
                    TVRow(label: "App version", value: Bundle.main.shortVersion)
                    NavigationLink("About and licences") { TVAboutView(model: model) }
                } header: {
                    TVSectionTitle("App")
                }

                Section {
                    Button("Sign out", role: .destructive) { confirmsSignOut = true }
                }
            }
            .frame(maxWidth: .infinity)
        }
        .padding(.horizontal, Space.s16)
        .background(Color.fh.canvas.ignoresSafeArea())
        .fullScreenCover(isPresented: $pairsAgain) {
            if let server = model.server {
                TVRepairView(model: model, address: server.address.description, reconnects: false) { pairsAgain = false }
            }
        }
        .confirmationDialog(
            model.server.map { Text("Sign out of \($0.name)?") } ?? Text("Sign out of this server?"),
            isPresented: $confirmsSignOut, titleVisibility: .visible
        ) {
            Button("Sign out", role: .destructive) { Task { await model.signOut() } }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Everyone using this Apple TV is signed out. Profiles and history stay on the server.")
        }
        .task(id: model.activeProfile?.id) {
            if let profile = model.activeProfile { showsOnTopShelf = TopShelfPublisher.isShown(for: profile) }
        }
    }

    private var summary: some View {
        VStack(alignment: .leading, spacing: Space.s6) {
            if let profile = model.activeProfile {
                ProfileAvatar(model: model, profile: profile, size: .extraLarge)
                VStack(alignment: .leading, spacing: Space.s2) {
                    Text(profile.displayName).textStyle(.title1, weight: 600).foregroundStyle(Color.fh.fg)
                    Text(profileDetail(profile)).textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                }
            }
            if let server = model.server {
                VStack(alignment: .leading, spacing: Space.s1) {
                    Text(server.name).textStyle(.body, weight: 600).foregroundStyle(Color.fh.fg)
                    Text(server.address.description).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                }
            }
        }
        .padding(.top, Space.s12)
        .accessibilityElement(children: .combine)
    }

    private func profileDetail(_ profile: Profile) -> String {
        var parts: [String] = []
        if profile.isChild {
            parts.append(profile.maxAgeRating.map { String(localized: "Child profile, up to \($0)") } ?? String(localized: "Child profile"))
        }
        if profile.hasPin { parts.append("PIN") }
        if let language = profile.language { parts.append(Locale.current.localizedString(forIdentifier: language) ?? language) }
        return parts.isEmpty ? String(localized: "Profile") : parts.joined(separator: " · ")
    }

    private func connectionText(_ server: ServerRecord) -> String {
        if !server.address.isEncrypted { return String(localized: "Not encrypted (local network)") }
        return server.trustedCertificate == nil
            ? String(localized: "Encrypted") : String(localized: "Encrypted, certificate confirmed by you")
    }
}

/// Top or bottom, for this profile on this Apple TV.
struct TVSubtitlePositionPicker: View {
    @AppStorage private var position: SubtitlePosition

    init(profileID: String) {
        _position = AppStorage(wrappedValue: .bottom, SubtitlePreferences.key(profileID: profileID))
    }

    var body: some View {
        Picker("Subtitles", selection: $position) {
            Text("Bottom").tag(SubtitlePosition.bottom)
            Text("Top").tag(SubtitlePosition.top)
        }
    }
}

struct TVSectionTitle: View {
    let text: LocalizedStringKey
    init(_ text: LocalizedStringKey) { self.text = text }

    var body: some View {
        Text(text)
            .textStyle(.bodySmall, weight: 600)
            .foregroundStyle(Color.fh.fgMuted)
            .textCase(nil)
    }
}

/// A read-only row. Focusable, so the list scrolls through it with the remote.
struct TVRow: View {
    let label: LocalizedStringKey
    let value: String

    var body: some View {
        Button {} label: {
            LabeledContent(label) {
                Text(value).multilineTextAlignment(.trailing).lineLimit(2)
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityRemoveTraits(.isButton)
    }
}

struct TVFingerprintView: View {
    let certificate: ServerCertificate

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s8) {
            Text("Confirmed certificate").textStyle(.display3).foregroundStyle(Color.fh.fg)
            Text("You confirmed this certificate when you connected. FRAMEHALL accepts the server only while its certificates lead back to it.")
                .textStyle(.body)
                .foregroundStyle(Color.fh.fgMuted)
                .frame(maxWidth: 1100, alignment: .leading)
            VStack(alignment: .leading, spacing: Space.s3) {
                Text("Fingerprint").textStyle(.bodySmall, weight: 600).foregroundStyle(Color.fh.fg)
                Text(Fingerprint.short(certificate.sha256))
                    .font(.system(size: 44, weight: .semibold, design: .monospaced))
                    .foregroundStyle(Color.fh.fg)
                Text(Fingerprint.grouped(certificate.sha256))
                    .font(.system(size: 26, weight: .medium, design: .monospaced))
                    .foregroundStyle(Color.fh.fgMuted)
                Text(certificate.subject).textStyle(.bodySmall).foregroundStyle(Color.fh.fgSubtle)
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(Text("Fingerprint: \(Fingerprint.spoken(certificate.sha256))"))
            Spacer()
        }
        .padding(Space.s16)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(Color.fh.canvas.ignoresSafeArea())
    }
}

struct TVAboutView: View {
    let model: AppModel
    @State private var credits = Attributions()

    var body: some View {
        List {
            Section {
                TVParagraph(
                    String(
                        localized:
                            "FRAMEHALL is free and open-source software under the GNU Affero General Public License 3.0. It runs on your own server; this app talks only to the servers you add."
                    ))
                TVParagraph(String(localized: "Source code: github.com/Luca-Partikel/FRAMEHALL"))
            } header: {
                TVSectionTitle("FRAMEHALL")
            }
            if !credits.items.isEmpty {
                Section {
                    ForEach(credits.items, id: \.self) { credit in
                        TVParagraph(Self.text(credit))
                    }
                    TVParagraph(String(localized: "Your server fetches this information; this app never contacts these services."))
                } header: {
                    TVSectionTitle("Film and series information")
                }
            }
            Section {
                TVParagraph(String(localized: "Mona Sans, copyright 2022 The Mona Sans Project Authors, under the SIL Open Font License 1.1."))
                ForEach(Array(paragraphs.enumerated()), id: \.offset) { _, paragraph in
                    TVParagraph(paragraph, monospaced: true)
                }
            } header: {
                TVSectionTitle("Typeface")
            }
        }
        .background(Color.fh.canvas.ignoresSafeArea())
        .navigationTitle("About")
        .task { await credits.load(model: model) }
    }

    /// "TMDB: This product uses … Licence: … www.themoviedb.org", as one paragraph.
    private static func text(_ credit: Attribution) -> String {
        var parts = ["\(Attributions.name(credit)): \(credit.text)"]
        if let license = credit.license, !license.isEmpty { parts.append(String(localized: "Licence: \(license).")) }
        if let url = Attributions.link(credit) { parts.append(url.host() ?? url.absoluteString) }
        return parts.joined(separator: " ")
    }

    /// The licence in paragraphs, each one a focus stop so the remote can scroll through it.
    private var paragraphs: [String] {
        MonaSans.licenceText
            .components(separatedBy: "\n\n")
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }
}

private struct TVParagraph: View {
    let text: String
    let monospaced: Bool

    init(_ text: String, monospaced: Bool = false) {
        self.text = text
        self.monospaced = monospaced
    }

    var body: some View {
        Button {} label: {
            Text(text)
                .font(monospaced ? .system(size: 24, design: .monospaced) : nil)
                .frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityRemoveTraits(.isButton)
    }
}
