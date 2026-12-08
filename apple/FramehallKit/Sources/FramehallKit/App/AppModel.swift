import Foundation
import Observation

/// Everything one app process needs from the outside world. The apps build it with
/// `AppEnvironment.live(...)`; tests and the demo server swap parts.
public struct AppEnvironment: Sendable {
    public var client: ClientInfo
    public var credentials: any CredentialStore
    public var servers: any ServerStore
    public var trust: ServerTrustPolicy
    public var makeTransport: @Sendable (ServerTrustPolicy) -> any HTTPTransport
    public var now: @Sendable () -> Date
    /// Debug builds with the demo server: a local film the player shows instead of the
    /// demo's stream URLs, which lead nowhere.
    public var demoMedia: URL?
    /// Apple TV with several users: the profile each of them opens. Nil elsewhere.
    public var profileLinks: (any ProfileLinkStore)?

    public init(
        client: ClientInfo, credentials: any CredentialStore, servers: any ServerStore,
        trust: ServerTrustPolicy = ServerTrustPolicy(),
        makeTransport: @escaping @Sendable (ServerTrustPolicy) -> any HTTPTransport = {
            URLSessionTransport(trust: $0)
        },
        now: @escaping @Sendable () -> Date = { Date() },
        demoMedia: URL? = nil,
        profileLinks: (any ProfileLinkStore)? = nil
    ) {
        self.demoMedia = demoMedia
        self.profileLinks = profileLinks
        self.client = client
        self.credentials = credentials
        self.servers = servers
        self.trust = trust
        self.makeTransport = makeTransport
        self.now = now
    }
}

/// The app's state from launch to the home screen: which server, who is signed in, which
/// profile watches. Screens read it and call its methods; it never shows anything itself.
@MainActor
@Observable
public final class AppModel {
    public enum Phase: Equatable, Sendable {
        /// Restoring the last session.
        case launching
        /// No server yet, or the user wants another one.
        case connect
        case signIn
        /// The password was set by someone else and must be changed first.
        case changePassword
        case chooseProfile
        case home
        /// Signed in, but the server cannot be reached right now.
        case serverUnavailable(NetworkFailure)
        /// The server no longer chains to the certificate pinned for it (TR-3). Nothing is
        /// sent until the user pairs again explicitly.
        case certificateChanged(ServerCertificate)
    }

    /// Something to tell the user on the next screen.
    public enum Notice: Equatable, Sendable {
        case signedOut(SignedOutReason)
        /// Signed out here, but the server did not confirm it.
        case signOutNotConfirmed
        case passwordChanged
    }

    public enum ConnectFailure: Error, Equatable, Sendable {
        case address(ServerAddress.ParseError)
        case server(FramehallError)
        /// The server has no administrator yet; setup happens in Studio.
        case setupRequired(ServerAddress)
    }

    public private(set) var phase: Phase = .launching
    public private(set) var server: ServerRecord?
    public private(set) var user: User?
    public private(set) var session: DeviceSession?
    public private(set) var profiles: [Profile] = []
    public private(set) var activeProfile: Profile?
    /// A profile chosen from the profile menu at home: the picker opens with it.
    public private(set) var requestedProfileID: String?
    public var notice: Notice?

    /// tvOS asks who is watching at every launch; phones and tablets keep the last profile.
    public var asksForProfileOnLaunch: Bool
    /// Apple TV with several users: true while this person's profile opens by itself at
    /// launch (straight home, or its PIN pad). Nil where there is nothing to link.
    public private(set) var opensLinkedProfile: Bool?

    public let environment: AppEnvironment
    /// The server has no `GET /search` yet.
    @ObservationIgnored private var searchFallsBack = false
    @ObservationIgnored private var peopleFallBack = false
    private let transport: any HTTPTransport
    private var client: AuthenticatedClient?

    public init(environment: AppEnvironment, asksForProfileOnLaunch: Bool = false) {
        self.environment = environment
        self.asksForProfileOnLaunch = asksForProfileOnLaunch
        self.transport = environment.makeTransport(environment.trust)
        self.opensLinkedProfile = environment.profileLinks?.isEnabled
    }

    /// Whose downloads run now: set once a profile watches, nil before and after.
    public var downloadContext: DownloadContext? {
        guard phase == .home, let server, let user, let client, let activeProfile else { return nil }
        return DownloadContext(
            server: server, userID: user.id, profileID: activeProfile.id, deviceName: environment.client.deviceName,
            clientVersion: environment.client.version, api: client, username: user.username,
            profileName: activeProfile.displayName, profileNeedsPin: activeProfile.hasPin)
    }

    /// Changes whenever `downloadContext` belongs to someone else.
    public var downloadOwnerKey: String {
        guard let context = downloadContext else { return "" }
        return "\(context.server.id)|\(context.userID)|\(context.profileID ?? "-")"
    }

    public var knownServers: [ServerRecord] {
        environment.servers.all().sorted { $0.lastUsedAt > $1.lastUsedAt }.map { record in
            var record = record
            record.trustedCertificate = environment.trust.trusted(for: record.address.url)
            return record
        }
    }

    // MARK: - Launch

    /// Restores the last server and session. Call once when the app starts.
    public func start() async {
        guard var record = environment.servers.mostRecent else {
            phase = .connect
            return
        }
        record.trustedCertificate = environment.trust.trusted(for: record.address.url)
        server = record
        guard let stored = try? environment.credentials.load(server: record.id) else {
            phase = .signIn
            return
        }
        client = makeClient(record: record, credentials: stored)
        await resumeSession()
    }

    /// Checks the stored session against the server and continues where the user left off.
    public func resumeSession() async {
        guard let client else {
            phase = server == nil ? .connect : .signIn
            return
        }
        do throws(FramehallError) {
            let me = try await client.send(API.me())
            user = me.user
            session = me.session
            await refreshServerInfo()
            try await continueAfterSignIn(activeProfileID: me.session.profileId, isLaunch: true)
        } catch .unreachable(let failure) {
            phase = .serverUnavailable(failure)
        } catch .untrustedCertificate(let presented, let pinned) {
            phase = pinned == nil ? .serverUnavailable(.secureConnectionFailed) : .certificateChanged(presented)
        } catch .signedOut(let reason) {
            didSignOut(reason)
        } catch {
            phase = .serverUnavailable(.other)
        }
    }

    // MARK: - Server

    /// Checks that `input` is a reachable FRAMEHALL server and makes it the current one.
    ///
    /// A certificate the device doesn't trust comes back as `.untrustedCertificate` for the
    /// user to confirm: the root the server offers when its chain leads there, otherwise the
    /// top of the presented chain. When a certificate is pinned for the server and the chain
    /// doesn't lead to it, the error carries `pinned`; only `repairing` (the explicit "pair
    /// again" action) then offers the server's new root for confirmation.
    public func connect(to input: String, repairing: Bool = false) async throws(ConnectFailure) {
        let address: ServerAddress
        do {
            address = try ServerAddress.parse(input)
        } catch {
            throw .address(error)
        }
        let api = APIClient(server: address, transport: transport, clientVersion: environment.client.version)
        let info: SystemInfo
        let setup: SetupStatus
        do {
            info = try await api.send(API.systemInfo())
            guard info.product.uppercased() == "FRAMEHALL" else { throw FramehallError.notFramehall }
            guard info.apiVersion == "v1" else { throw FramehallError.unsupportedAPIVersion(info.apiVersion) }
            setup = try await api.send(API.setupStatus())
        } catch let error as FramehallError {
            #if canImport(Security)
                if case .untrustedCertificate(let offered, let pinned) = error, pinned == nil || repairing,
                    let root = await environment.trust.fetchOfferedRoot(for: address, rejected: offered)
                {
                    throw .server(.untrustedCertificate(root, pinned: pinned))
                }
            #endif
            if case .problem = error { throw .server(.notFramehall) }
            if case .unexpectedStatus = error { throw .server(.notFramehall) }
            if case .invalidResponse = error { throw .server(.notFramehall) }
            throw .server(error)
        } catch {
            throw .server(.notFramehall)
        }
        guard !setup.setupRequired else { throw .setupRequired(address) }

        var record = environment.servers.record(for: address)
            ?? ServerRecord(address: address, name: info.serverName, version: info.version)
        record.name = info.serverName
        record.version = info.version
        record.trustedCertificate = environment.trust.trusted(for: address.url)
        record.lastUsedAt = environment.now()
        environment.servers.save(record)
        server = record
        if let stored = try? environment.credentials.load(server: record.id) {
            client = makeClient(record: record, credentials: stored)
            await resumeSession()
        } else {
            client = nil
            phase = .signIn
        }
    }

    /// The user compared the fingerprint and trusts this certificate for `input`'s server.
    /// It is saved with the server record when the connection succeeds.
    public func trustCertificate(_ certificate: ServerCertificate, for input: String) {
        guard let address = try? ServerAddress.parse(input) else { return }
        environment.trust.setTrusted(certificate, for: address.url)
        if server?.address == address { server?.trustedCertificate = environment.trust.trusted(for: address.url) }
    }

    /// "Pair again" (TR-3): asks the server at `input` for its certificate without changing
    /// anything in the app. Returns nil while the connection chains to what is pinned (or
    /// to a certificate the system trusts), otherwise the certificate to compare with the
    /// installer: the root the server offers when its chain leads there, else the top of
    /// the presented chain. No credentials are sent.
    public func repairCandidate(for input: String) async throws(ConnectFailure) -> ServerCertificate? {
        let address: ServerAddress
        do {
            address = try ServerAddress.parse(input)
        } catch {
            throw .address(error)
        }
        let api = APIClient(server: address, transport: transport, clientVersion: environment.client.version)
        do throws(FramehallError) {
            _ = try await api.send(API.systemInfo())
            return nil
        } catch .untrustedCertificate(let presented, _) {
            #if canImport(Security)
                if let root = await environment.trust.fetchOfferedRoot(for: address, rejected: presented) {
                    return root
                }
            #endif
            return presented
        } catch {
            throw .server(error)
        }
    }

    /// Stops at the "certificate changed" screen when `error` says the server no longer
    /// chains to its pinned certificate. Screens and the download center pass failures here.
    public func stopIfCertificateChanged(_ error: FramehallError) {
        guard case .untrustedCertificate(let presented, let pinned) = error, pinned != nil, client != nil else { return }
        phase = .certificateChanged(presented)
    }

    /// Goes back to the server screen without forgetting anything.
    public func chooseAnotherServer() {
        phase = .connect
    }

    /// Opens a known server: its session if one is stored, else its sign-in.
    public func open(_ record: ServerRecord) async {
        var record = record
        record.lastUsedAt = environment.now()
        environment.servers.save(record)
        record.trustedCertificate = environment.trust.trusted(for: record.address.url)
        server = record
        if let stored = try? environment.credentials.load(server: record.id) {
            client = makeClient(record: record, credentials: stored)
            phase = .launching
            await resumeSession()
        } else {
            client = nil
            phase = .signIn
        }
    }

    /// Removes a server, its session and its confirmed certificate from this device.
    public func forget(_ record: ServerRecord) async {
        if record.id == server?.id {
            await signOut()
            server = nil
            phase = .connect
        }
        try? environment.credentials.delete(server: record.id)
        environment.trust.setTrusted(nil, for: record.address.url)
        environment.servers.remove(id: record.id)
    }

    // MARK: - Sign-in

    public func signIn(username: String, password: String) async throws(FramehallError) {
        guard var record = server else { throw .signedOut(.sessionEnded) }
        let api = APIClient(server: record.address, transport: transport, clientVersion: environment.client.version)
        let request = LoginRequest(
            username: username.trimmingCharacters(in: .whitespacesAndNewlines), password: password,
            deviceName: environment.client.deviceName, platform: environment.client.platform,
            clientVersion: environment.client.version)
        let response = try await api.send(API.login(request))
        guard let credentials = Credentials(response) else {
            throw .invalidResponse("The server answered without tokens")
        }
        try? environment.credentials.save(credentials, server: record.id)
        record.lastUsername = response.user.username
        record.lastUsedAt = environment.now()
        environment.servers.save(record)
        server = record
        client = makeClient(record: record, credentials: credentials)
        user = response.user
        session = response.session
        notice = nil
        try await continueAfterSignIn(activeProfileID: response.session.profileId, isLaunch: false)
    }

    /// Replaces a temporary password. Core signs out the account's other sessions.
    public func changePassword(current: String, new: String) async throws(FramehallError) {
        _ = try await send(API.changePassword(current: current, new: new))
        user?.passwordChangeRequired = false
        notice = .passwordChanged
        try await continueAfterSignIn(activeProfileID: session?.profileId, isLaunch: false)
    }

    /// Confirms the account password in this session (sensitive changes, locked profiles).
    public func reauthenticate(password: String) async throws(FramehallError) {
        _ = try await send(API.reauthenticate(password: password))
    }

    /// Signs this device out. The sign-in screen says so when the server did not confirm it.
    public func signOut() async {
        guard let client else {
            phase = server == nil ? .connect : .signIn
            return
        }
        let confirmed = await client.signOut()
        self.client = nil
        clearAccount()
        notice = confirmed ? nil : .signOutNotConfirmed
        phase = .signIn
    }

    // MARK: - Profiles

    /// Gives `profile` a new picture. `upload` is JPEG, PNG or WebP (the apps send a JPEG
    /// they made on the device). Errors: `avatar_too_large`, `avatar_type_unsupported`,
    /// `invalid_avatar`, `rate_limited`, 403 while a child profile is active.
    public func setPicture(_ upload: Upload, for profile: Profile) async throws(FramehallError) {
        replace(try await send(API.setAvatar(profileID: profile.id, upload: upload)))
    }

    public func removePicture(for profile: Profile) async throws(FramehallError) {
        _ = try await send(API.removeAvatar(profileID: profile.id))
        var changed = profiles.first { $0.id == profile.id } ?? profile
        changed.avatar = nil
        replace(changed)
    }

    /// Puts a profile the server sent back into the list and the active profile.
    private func replace(_ profile: Profile) {
        profiles = profiles.map { $0.id == profile.id ? Self.keepingSessionState(of: $0, in: profile) : $0 }
        if activeProfile?.id == profile.id, let active = activeProfile {
            activeProfile = Self.keepingSessionState(of: active, in: profile)
        }
    }

    /// `active` is this session's, not the answer's.
    private static func keepingSessionState(of old: Profile, in new: Profile) -> Profile {
        var new = new
        new.active = old.active
        return new
    }

    public func reloadProfiles() async throws(FramehallError) {
        let page = try await send(API.profiles())
        profiles = page.items
        if let active = page.items.first(where: \.active) { activeProfile = active }
    }

    /// Makes `profile` the session's profile. Errors: `pin_required`, `invalid_pin`,
    /// `profile_locked` (confirm the password first), `rate_limited`.
    ///
    /// With `entersHome` false the app stays on the picker until `enterHome()`, so the
    /// picker can open the profile's door first.
    public func select(_ profile: Profile, pin: String? = nil, entersHome: Bool = true) async throws(FramehallError) {
        let selected = try await send(API.selectProfile(id: profile.id, pin: pin))
        activeProfile = selected
        profiles = profiles.map { candidate in
            var candidate = candidate
            candidate.active = candidate.id == selected.id
            if candidate.id == selected.id { candidate.pinLocked = false }
            return candidate
        }
        session?.profileId = selected.id
        if let links = environment.profileLinks, let server, let user {
            links.link(selected.id, server: server.id, user: user.id)
        }
        if entersHome { phase = .home }
    }

    /// Turns the Apple TV user's own profile on or off; on links the profile watching now.
    public func setOpensLinkedProfile(_ on: Bool) {
        guard let links = environment.profileLinks else { return }
        links.setEnabled(on)
        if on, let server, let user, let activeProfile {
            links.link(activeProfile.id, server: server.id, user: user.id)
        }
        opensLinkedProfile = links.isEnabled
    }

    /// Opens the app for the profile chosen with `select(_:pin:entersHome: false)`.
    public func enterHome() {
        guard activeProfile != nil, phase == .chooseProfile else { return }
        phase = .home
    }

    /// Back to the profile choice. With a profile, the picker opens that profile's door (or
    /// its PIN) by itself, so switching from the profile menu takes one tap.
    public func switchProfile(to profile: Profile? = nil) async {
        requestedProfileID = profile?.id
        phase = .chooseProfile
        try? await reloadProfiles()
    }

    /// The picker took the request from `switchProfile(to:)`.
    public func takeProfileRequest() -> String? {
        defer { requestedProfileID = nil }
        return requestedProfileID
    }

    // MARK: - Devices

    /// Every signed-in device of the account, oldest first.
    public func loadSessions() async throws(FramehallError) -> [DeviceSession] {
        var all: [DeviceSession] = []
        var cursor: String?
        repeat {
            let page = try await send(API.sessions(cursor: cursor, limit: 200))
            all += page.items
            cursor = page.nextCursor
        } while cursor != nil && all.count < 1000
        return all
    }

    /// Signs another device out. Signing out this device goes through `signOut()`.
    public func revoke(_ device: DeviceSession) async throws(FramehallError) {
        _ = try await send(API.deleteSession(id: device.id))
    }

    // MARK: - Library and playback

    public func loadLibraries() async throws(FramehallError) -> [Library] {
        try await send(API.libraries())
    }

    public func loadHome() async throws(FramehallError) -> Home {
        try await send(API.home())
    }

    public func loadItems(
        libraryID: String? = nil, kinds: [ItemKind] = [], parentID: String? = nil, search: String? = nil,
        sort: ItemSort = .title, cursor: String? = nil
    ) async throws(FramehallError) -> Page<MediaItem> {
        try await send(API.items(libraryID: libraryID, kinds: kinds, parentID: parentID, search: search, sort: sort, cursor: cursor))
    }

    /// Searches titles, people, years and genres. Servers without `GET /search` answer it
    /// from `GET /items` (titles, and a single year).
    public func search(_ text: String, suggest: Bool = false) async throws(FramehallError) -> SearchResults {
        let query = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty else { return SearchResults(q: "") }
        if !searchFallsBack {
            do throws(FramehallError) {
                return try await send(API.search(query, suggest: suggest))
            } catch let error where error.problem?.status == 404 || error == .unexpectedStatus(404) {
                searchFallsBack = true
            }
        }
        let kinds: [ItemKind] = [.movie, .show, .video]
        let titles = try await send(API.items(kinds: kinds, search: query, sort: .title, limit: 30)).items
        var results = SearchResults(q: query, items: titles)
        if let years = SearchQuery.years(in: query), years.count == 1 {
            let found = try await send(API.items(kinds: kinds, year: years.lowerBound, sort: .title, limit: 60)).items
            results.year = YearMatch(from: years.lowerBound, to: years.upperBound, items: found)
        }
        return results
    }

    /// The server has `GET /search`, so it can also suggest titles it doesn't have.
    public var searchSuggests: Bool { !searchFallsBack }

    /// A person's page: every film and series the profile may see, with their roles. nil
    /// when the profile may see none of them, or the server has no person pages yet.
    public func loadPerson(_ id: String) async throws(FramehallError) -> PersonMatch? {
        guard !peopleFallBack else { return nil }
        do throws(FramehallError) {
            return PersonMatch(page: try await send(API.person(id: id)))
        } catch let error where error.code == "person_not_found" {
            return nil
        } catch let error where error.problem?.status == 404 || error == .unexpectedStatus(404) {
            peopleFallBack = true
            return nil
        }
    }

    /// A credited person with their films and series on this server: their page, or on
    /// servers without person pages a search by name. nil when the server doesn't know them
    /// or can't search people (`searchSuggests` is then false).
    public func person(for credit: Credit) async throws(FramehallError) -> PersonMatch? {
        if !peopleFallBack {
            let page = try await loadPerson(credit.id)
            if !peopleFallBack { return page }
        }
        let people = try await search(credit.name).people
        return people.first { $0.id == credit.id }
            ?? people.first { $0.name.compare(credit.name, options: [.caseInsensitive, .diacriticInsensitive]) == .orderedSame }
    }

    /// Films and series, newest first: what the search screen shows before anything is typed.
    public func loadBrowse(cursor: String? = nil) async throws(FramehallError) -> Page<MediaItem> {
        try await send(API.items(kinds: [.movie, .show], sort: .recentlyAdded, limit: 60, cursor: cursor))
    }

    public func loadItem(_ id: String) async throws(FramehallError) -> MediaItemDetail {
        try await send(API.item(id: id))
    }

    public func loadChildren(of id: String) async throws(FramehallError) -> [MediaItem] {
        try await send(API.children(of: id))
    }

    public func markWatched(_ id: String) async throws(FramehallError) {
        _ = try await send(API.markWatched(itemID: id))
    }

    public func markUnwatched(_ id: String) async throws(FramehallError) {
        _ = try await send(API.clearProgress(itemID: id))
    }

    @discardableResult
    public func saveProgress(itemID: String, seconds: Double, completed: Bool? = nil, playedAt: Date? = nil)
        async throws(FramehallError) -> WatchProgress
    {
        try await send(API.setProgress(itemID: itemID, ProgressUpdate(positionSeconds: seconds, completed: completed, playedAt: playedAt)))
    }

    /// The episode "Play" starts for a series or season: the one in progress, else the first
    /// one not watched yet, else the very first (watching it again).
    public func episodeToPlay(in id: String) async throws(FramehallError) -> MediaItem? {
        var children = try await loadChildren(of: id)
        if children.contains(where: { $0.kind == .season }) {
            var episodes: [MediaItem] = []
            for season in children where season.kind == .season {
                episodes += try await loadChildren(of: season.id).filter { $0.kind == .episode }
            }
            children = episodes
        }
        let episodes = children.filter { $0.kind == .episode }
        return episodes.first { $0.resumeSeconds != nil } ?? episodes.first { !$0.isWatched } ?? episodes.first
    }

    /// The profile's list, newest first (one page of up to 100).
    public func loadWatchlist() async throws(FramehallError) -> [MediaItem] {
        try await send(API.watchlist()).items
    }

    public func setOnWatchlist(_ itemID: String, _ listed: Bool) async throws(FramehallError) {
        if listed {
            _ = try await send(API.addToWatchlist(itemID: itemID))
        } else {
            _ = try await send(API.removeFromWatchlist(itemID: itemID))
        }
    }

    /// The hero's films and series: the server's choice, or `FeaturedPicker`'s with each
    /// item's description loaded. Items that fail to load are left out.
    public func loadFeatured(home: Home, watchlist: [MediaItem], now: Date = Date()) async -> [FeaturedItem] {
        if let featured = home.featured { return featured }
        guard let profile = activeProfile else { return [] }
        let candidates = FeaturedPicker.candidates(
            home: home, watchlist: watchlist, seed: FeaturedPicker.seed(profileID: profile.id, date: now))
        // One after another: at most five small requests on the home server.
        var featured: [FeaturedItem] = []
        for candidate in candidates {
            guard let detail = try? await loadItem(candidate.itemID) else { continue }
            featured.append(FeaturedItem(detail: detail, reason: candidate.reason))
        }
        return featured
    }

    public func startPlayback(_ request: PlaybackSessionRequest) async throws(FramehallError) -> PlaybackSession {
        try await send(API.startPlayback(request))
    }

    public func reportPlayback(sessionID: String, _ report: PlaybackReport) async throws(FramehallError) {
        _ = try await send(API.reportPlayback(sessionID: sessionID, report))
    }

    /// Ends a playback session; best effort, the server ends idle sessions after 30 minutes.
    public func stopPlayback(sessionID: String) async {
        _ = try? await send(API.stopPlayback(sessionID: sessionID))
    }

    /// The player's URL for a stream path of the server in use, nil for anything else.
    public func streamURL(_ path: StreamPath) -> URL? {
        guard let server else { return nil }
        return path.url(on: server.address.url)
    }

    /// A small file of a playback session (a WebVTT subtitle). Stream paths carry their own
    /// token, so no access token is sent.
    public func streamData(_ path: StreamPath) async throws(FramehallError) -> Data {
        guard let server, let url = path.url(on: server.address.url),
            let components = URLComponents(url: url, resolvingAgainstBaseURL: false)
        else { throw .invalidResponse("Unexpected stream path") }
        let api = APIClient(server: server.address, transport: transport, clientVersion: environment.client.version)
        do {
            return try await api.data(
                path: components.path, query: components.queryItems ?? [], accessToken: nil, accept: "text/vtt, */*")
        } catch {
            stopIfCertificateChanged(error)
            throw error
        }
    }

    /// True when the server's certificate is one the user confirmed (pinned) rather than one
    /// the device trusts by itself: the system player then needs `StreamProxy`.
    public var serverUsesPinnedCertificate: Bool {
        guard let server, server.address.isEncrypted else { return false }
        return environment.trust.trusted(for: server.address.url) != nil
    }

    /// Artwork bytes for a path from `Artwork`, or a person's photo from `Credit.image`. Only
    /// these image paths on this server are fetched, so the access token goes nowhere else.
    public func artwork(_ path: String, width: Int) async throws(FramehallError) -> Data {
        guard let components = URLComponents(string: path), Self.isImagePath(components) else {
            throw .invalidResponse("Unexpected artwork path")
        }
        var query = components.queryItems ?? []
        // Profile pictures come in one size (512 x 512).
        if !components.path.hasSuffix("/avatar") {
            query.append(URLQueryItem(name: "width", value: String(width)))
        }
        do {
            return try await requireClient().data(path: components.path, query: query)
        } catch {
            stopIfCertificateChanged(error)
            throw error
        }
    }

    /// `/api/v1/items/{id}/artwork/{kind}`, `/api/v1/people/{id}/image` and
    /// `/api/v1/profiles/{id}/avatar`, relative, nothing else.
    nonisolated static func isImagePath(_ components: URLComponents) -> Bool {
        guard components.host == nil, components.scheme == nil, components.user == nil else { return false }
        let parts = components.path.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
        guard parts.count >= 5, parts[0].isEmpty, parts[1] == "api", parts[2] == "v1",
            parts.allSatisfy({ $0 != ".." && $0 != "." }), FramehallLink.isValidID(parts[4])
        else { return false }
        switch parts[3] {
        case "items": return parts.count == 7 && parts[5] == "artwork" && ["poster", "backdrop", "logo", "thumb"].contains(parts[6])
        case "people": return parts.count == 6 && parts[5] == "image"
        case "profiles": return parts.count == 6 && parts[5] == "avatar"
        default: return false
        }
    }

    public func loadAttributions() async throws(FramehallError) -> [Attribution] {
        try await send(API.attributions())
    }

    // MARK: - Internals

    /// A valid access token for requests outside `AuthenticatedClient` (artwork, media).
    public func accessToken() async throws(FramehallError) -> String {
        try await requireClient().accessToken()
    }

    private func requireClient() throws(FramehallError) -> AuthenticatedClient {
        guard let client else { throw .signedOut(.sessionEnded) }
        return client
    }

    /// A signed-in request. A changed certificate stops the app (TR-3).
    private func send<Response>(_ endpoint: Endpoint<Response>) async throws(FramehallError) -> Response {
        do {
            return try await requireClient().send(endpoint)
        } catch {
            stopIfCertificateChanged(error)
            throw error
        }
    }

    private func continueAfterSignIn(activeProfileID: String?, isLaunch: Bool) async throws(FramehallError) {
        if user?.passwordChangeRequired == true {
            phase = .changePassword
            return
        }
        try await reloadProfiles()
        let current = profiles.first { $0.id == activeProfileID }
        if isLaunch, let linked = linkedProfile() {
            // The Apple TV user's own profile: straight home, or the picker opens its PIN.
            if !linked.hasPin, !linked.pinLocked {
                if current?.id == linked.id {
                    activeProfile = current
                    phase = .home
                    return
                }
                do throws(FramehallError) {
                    try await select(linked)
                    return
                } catch .problem {
                    // Not allowed any more, or it needs a PIN now: the picker decides.
                }
            }
            activeProfile = nil
            requestedProfileID = linked.id
            phase = .chooseProfile
            return
        }
        if let current, !(isLaunch && asksForProfileOnLaunch) {
            activeProfile = current
            phase = .home
        } else if profiles.count == 1, let only = profiles.first, !only.hasPin, !only.pinLocked {
            // One profile without a PIN: nothing to choose.
            try await select(only)
        } else {
            activeProfile = nil
            phase = .chooseProfile
        }
    }

    /// The profile linked to the current Apple TV user, if it still exists.
    private func linkedProfile() -> Profile? {
        guard let links = environment.profileLinks, let server, let user,
            let id = links.profileID(server: server.id, user: user.id)
        else { return nil }
        guard let profile = profiles.first(where: { $0.id == id }) else {
            links.link(nil, server: server.id, user: user.id)
            return nil
        }
        return profile
    }

    private func refreshServerInfo() async {
        guard var record = server else { return }
        let api = APIClient(server: record.address, transport: transport, clientVersion: environment.client.version)
        guard let info = try? await api.send(API.systemInfo()) else { return }
        record.name = info.serverName
        record.version = info.version
        environment.servers.save(record)
        server = record
    }

    private func makeClient(record: ServerRecord, credentials: Credentials) -> AuthenticatedClient {
        let api = APIClient(server: record.address, transport: transport, clientVersion: environment.client.version)
        return AuthenticatedClient(
            api: api, store: environment.credentials, storeKey: record.id, credentials: credentials,
            now: environment.now,
            onSignedOut: { [weak self] reason in
                Task { @MainActor in self?.didSignOut(reason) }
            })
    }

    private func didSignOut(_ reason: SignedOutReason) {
        client = nil
        clearAccount()
        notice = .signedOut(reason)
        phase = .signIn
    }

    private func clearAccount() {
        user = nil
        session = nil
        profiles = []
        activeProfile = nil
        requestedProfileID = nil
    }
}
