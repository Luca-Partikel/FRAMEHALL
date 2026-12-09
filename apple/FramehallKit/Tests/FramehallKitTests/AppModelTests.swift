import Foundation
import Testing
@testable import FramehallKit

@MainActor
struct AppModelTests {
    let core = DemoCore()
    let credentials = InMemoryCredentialStore()
    let servers = InMemoryServerStore()

    func makeModel(
        asksForProfile: Bool = false, transport: (any HTTPTransport)? = nil, links: (any ProfileLinkStore)? = nil
    ) -> AppModel {
        let demo = DemoTransport(core: core, latency: .zero)
        return AppModel(
            environment: AppEnvironment(
                client: ClientInfo(deviceName: "Anna's iPhone", platform: .ios, version: "1.0"),
                credentials: credentials, servers: servers,
                makeTransport: { _ in transport ?? demo }, profileLinks: links),
            asksForProfileOnLaunch: asksForProfile)
    }

    /// Apple TV with several users: each one lands in the profile they chose last.
    @Test func anAppleTVUserOpensTheirOwnProfile() async throws {
        let anna = InMemoryProfileLinks()
        let first = makeModel(asksForProfile: true, links: anna)
        await first.start()
        try await first.connect(to: "media.example.com")
        try await first.signIn(username: "anna", password: "amethyst-hall-2026")
        #expect(first.phase == .chooseProfile)
        try await first.select(#require(first.profiles.first { $0.displayName == "Anna" }))

        let again = makeModel(asksForProfile: true, links: anna)
        await again.start()
        #expect(again.phase == .home, "no picker for the linked profile without a PIN")
        #expect(again.activeProfile?.displayName == "Anna")

        // Another Apple TV user with a profile behind a PIN: the picker opens its keypad.
        let kidsUser = InMemoryProfileLinks()
        let kidsModel = makeModel(asksForProfile: true, links: kidsUser)
        await kidsModel.start()
        #expect(kidsModel.phase == .chooseProfile, "nothing linked yet")
        let kids = try #require(kidsModel.profiles.first { $0.displayName == "Kids" })
        try await kidsModel.select(kids, pin: "2468")
        let back = makeModel(asksForProfile: true, links: kidsUser)
        await back.start()
        #expect(back.phase == .chooseProfile)
        #expect(back.activeProfile == nil, "a PIN profile never opens without its PIN")
        #expect(back.takeProfileRequest() == kids.id)

        // Turned off: the picker asks again, and nothing is remembered.
        back.setOpensLinkedProfile(false)
        #expect(back.opensLinkedProfile == false)
        let off = makeModel(asksForProfile: true, links: kidsUser)
        await off.start()
        #expect(off.phase == .chooseProfile)
        #expect(off.takeProfileRequest() == nil)

        // Phones have no links at all.
        #expect(makeModel().opensLinkedProfile == nil)
    }

    @Test func firstLaunchAsksForAServer() async {
        let model = makeModel()
        await model.start()
        #expect(model.phase == .connect)
    }

    @Test func connectsSignsInAndChoosesAProfileWithPIN() async throws {
        let model = makeModel()
        await model.start()
        try await model.connect(to: "media.example.com")
        #expect(model.phase == .signIn)
        #expect(model.server?.name == DemoCore.serverName)

        await #expect(throws: FramehallError.self) { try await model.signIn(username: "anna", password: "wrong") }
        try await model.signIn(username: "Anna ", password: "amethyst-hall-2026")
        #expect(model.phase == .chooseProfile)
        #expect(model.profiles.map(\.displayName) == ["Anna", "Kids", "Max"])
        #expect(model.server?.lastUsername == "anna")

        let kids = try #require(model.profiles.first { $0.displayName == "Kids" })
        await #expect(throws: FramehallError.self) { try await model.select(kids) }
        let wrong = await #expect(throws: FramehallError.self) { try await model.select(kids, pin: "0000") }
        #expect(wrong?.code == "invalid_pin")
        try await model.select(kids, pin: "2468")
        #expect(model.phase == .home)
        #expect(model.activeProfile?.displayName == "Kids")
    }

    @Test func restoresTheSessionAndProfileAtLaunch() async throws {
        let first = makeModel()
        await first.start()
        try await first.connect(to: "media.example.com")
        try await first.signIn(username: "anna", password: "amethyst-hall-2026")
        try await first.select(#require(first.profiles.first { $0.displayName == "Anna" }))

        let second = makeModel()
        await second.start()
        #expect(second.phase == .home)
        #expect(second.activeProfile?.displayName == "Anna")

        let tv = makeModel(asksForProfile: true)
        await tv.start()
        #expect(tv.phase == .chooseProfile)
    }

    @Test func temporaryPasswordMustBeChangedFirst() async throws {
        let model = makeModel()
        await model.start()
        try await model.connect(to: "media.example.com")
        try await model.signIn(username: "ben", password: "temporary-pass-42")
        #expect(model.phase == .changePassword)
        let weak = await #expect(throws: FramehallError.self) {
            try await model.changePassword(current: "temporary-pass-42", new: "short")
        }
        #expect(weak?.code == "weak_password")
        try await model.changePassword(current: "temporary-pass-42", new: "a-much-longer-passphrase")
        // Ben has one profile without a PIN, so there is nothing to choose.
        #expect(model.phase == .home)
        #expect(model.activeProfile?.displayName == "Ben")
        #expect(model.notice == .passwordChanged)
    }

    @Test func sessionRevokedElsewhereReturnsToSignIn() async throws {
        let model = makeModel()
        await model.start()
        try await model.connect(to: "media.example.com")
        try await model.signIn(username: "anna", password: "amethyst-hall-2026")
        await core.revokeAllSessions()
        await #expect(throws: FramehallError.signedOut(.sessionEnded)) { try await model.reloadProfiles() }
        try await Task.sleep(for: .milliseconds(50))
        #expect(model.phase == .signIn)
        #expect(model.notice == .signedOut(.sessionEnded))
        #expect(try credentials.load(server: model.server!.id) == nil)
    }

    @Test func refusesServersThatAreNotFramehallOrNotSetUp() async throws {
        let other = ScriptedTransport { _ in (200, #"{"status":"ok"}"#, [:]) }
        let model = makeModel(transport: other)
        await model.start()
        await #expect(throws: AppModel.ConnectFailure.server(.notFramehall)) {
            try await model.connect(to: "media.example.com")
        }
        await #expect(throws: AppModel.ConnectFailure.address(.insecureOutsideLocalNetwork)) {
            try await model.connect(to: "http://media.example.com")
        }

        await core.setSetupRequired(true)
        let fresh = makeModel()
        await fresh.start()
        await #expect(throws: AppModel.ConnectFailure.self) { try await fresh.connect(to: "nas.local") }
        #expect(fresh.phase == .connect)
    }

    @Test func listsAndRevokesDevices() async throws {
        let phone = makeModel()
        await phone.start()
        try await phone.connect(to: "media.example.com")
        try await phone.signIn(username: "anna", password: "amethyst-hall-2026")

        let otherStore = InMemoryCredentialStore()
        let tv = AppModel(
            environment: AppEnvironment(
                client: ClientInfo(deviceName: "Living room", platform: .tvos, version: "1.0"),
                credentials: otherStore, servers: InMemoryServerStore(),
                makeTransport: { [core] _ in DemoTransport(core: core, latency: .zero) }))
        await tv.start()
        try await tv.connect(to: "media.example.com")
        try await tv.signIn(username: "anna", password: "amethyst-hall-2026")

        let devices = try await phone.loadSessions()
        #expect(devices.map(\.deviceName) == ["Anna's iPhone", "Living room"])
        #expect(devices.first { $0.current }?.deviceName == "Anna's iPhone")
        try await phone.revoke(#require(devices.first { !$0.current }))
        await #expect(throws: FramehallError.signedOut(.sessionEnded)) { try await tv.reloadProfiles() }
    }

    @Test func signOutReturnsToSignInAndForgetsTokens() async throws {
        let model = makeModel()
        await model.start()
        try await model.connect(to: "media.example.com")
        try await model.signIn(username: "anna", password: "amethyst-hall-2026")
        let id = try #require(model.server?.id)
        await model.signOut()
        #expect(model.phase == .signIn)
        #expect(model.notice == nil)
        #expect(try credentials.load(server: id) == nil)
        #expect(model.user == nil)
    }

    /// Every change of who is watching changes the playback owner, so an open player (and its
    /// picture in picture) closes: the profile picker, another profile, sign-out, another server.
    @Test func everyChangeOfWhoIsWatchingChangesThePlaybackOwner() async throws {
        let model = makeModel()
        await model.start()
        try await model.connect(to: "media.example.com")
        try await model.signIn(username: "anna", password: "amethyst-hall-2026")
        let anna = try #require(model.profiles.first { $0.displayName == "Anna" })
        let max = try #require(model.profiles.first { $0.displayName == "Max" })
        try await model.select(anna)
        let annaWatching = model.playbackOwner
        #expect(annaWatching.profileID == anna.id)
        #expect(!annaWatching.choosingProfile)

        // The profile menu goes back to the picker.
        await model.switchProfile(to: max)
        #expect(model.playbackOwner != annaWatching)

        // The picker opens another profile's door first, then its home.
        try await model.select(max, pin: "1357", entersHome: false)
        let opening = model.playbackOwner
        #expect(opening.profileID == max.id)
        #expect(opening != annaWatching)
        model.enterHome()
        #expect(model.playbackOwner != opening)

        // Another profile without the picker.
        let maxWatching = model.playbackOwner
        try await model.select(anna)
        #expect(model.playbackOwner != maxWatching)

        let beforeSignOut = model.playbackOwner
        await model.signOut()
        #expect(model.playbackOwner != beforeSignOut)
        #expect(model.playbackOwner.userID == nil)

        try await model.signIn(username: "anna", password: "amethyst-hall-2026")
        try await model.select(anna)
        let beforeForget = model.playbackOwner
        try await model.forget(#require(model.server))
        #expect(model.playbackOwner != beforeForget)
        #expect(model.playbackOwner.serverID == nil)
    }

    /// A session ended elsewhere signs out, which changes the owner too.
    @Test func aSessionEndedElsewhereChangesThePlaybackOwner() async throws {
        let model = makeModel()
        await model.start()
        try await model.connect(to: "media.example.com")
        try await model.signIn(username: "anna", password: "amethyst-hall-2026")
        try await model.select(#require(model.profiles.first { $0.displayName == "Anna" }))
        let watching = model.playbackOwner
        await core.revokeAllSessions()
        _ = try? await model.reloadProfiles()
        try await Task.sleep(for: .milliseconds(50))
        #expect(model.playbackOwner != watching)
    }

    @Test func lockedProfileOpensAfterThePasswordIsConfirmed() async throws {
        let model = makeModel()
        await model.start()
        try await model.connect(to: "media.example.com")
        try await model.signIn(username: "anna", password: "amethyst-hall-2026")
        let max = try #require(model.profiles.first { $0.displayName == "Max" })
        var codes: [String] = []
        for _ in 0..<10 {
            do throws(FramehallError) { try await model.select(max, pin: "9999") } catch { codes.append(error.code ?? "") }
        }
        #expect(codes.last == "profile_locked")
        #expect(codes.contains("rate_limited"))
        try await model.reauthenticate(password: "amethyst-hall-2026")
        try await model.select(max, pin: "1357")
        #expect(model.activeProfile?.displayName == "Max")
    }
}
