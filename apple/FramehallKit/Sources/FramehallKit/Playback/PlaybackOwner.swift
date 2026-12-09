/// Who a player plays for: the server, the account and the profile, and whether the app is
/// back at the profile picker. A player closes as soon as this changes (the picker, another
/// profile, sign-out, a session ended elsewhere, another or a forgotten server), and with its
/// screen the playback ends, picture in picture included. Downloads have no server session to
/// end them, so this is what stops a parent's film from playing on for a child's profile.
///
/// The connection is not part of it: a download keeps playing when the server goes out of
/// reach or comes back.
public struct PlaybackOwner: Equatable, Sendable {
    public var serverID: String?
    public var userID: String?
    public var profileID: String?
    public var choosingProfile: Bool

    public init(serverID: String?, userID: String?, profileID: String?, choosingProfile: Bool) {
        self.serverID = serverID
        self.userID = userID
        self.profileID = profileID
        self.choosingProfile = choosingProfile
    }
}

extension AppModel {
    /// Who is watching now; players close when it changes.
    public var playbackOwner: PlaybackOwner {
        PlaybackOwner(
            serverID: server?.id, userID: user?.id, profileID: activeProfile?.id,
            choosingProfile: phase == .chooseProfile)
    }
}
