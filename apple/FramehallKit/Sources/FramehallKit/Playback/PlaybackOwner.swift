/// Who a player plays for: the server, the account, the profile and the screen the app shows.
/// A player closes as soon as this changes (another profile, the profile picker, sign-out, a
/// session ended elsewhere, another or a forgotten server), and with its screen the playback
/// ends, picture in picture included. Downloads have no server session to end them, so this
/// is the only thing that stops a parent's film from playing on for a child's profile.
public struct PlaybackOwner: Equatable, Sendable {
    public var serverID: String?
    public var userID: String?
    public var profileID: String?
    public var phase: AppModel.Phase

    public init(serverID: String?, userID: String?, profileID: String?, phase: AppModel.Phase) {
        self.serverID = serverID
        self.userID = userID
        self.profileID = profileID
        self.phase = phase
    }
}

extension AppModel {
    /// Who is watching now; players close when it changes.
    public var playbackOwner: PlaybackOwner {
        PlaybackOwner(serverID: server?.id, userID: user?.id, profileID: activeProfile?.id, phase: phase)
    }
}
