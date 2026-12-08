import Foundation

/// The Core endpoints the apps use (docs/API.md, core/openapi.json). `EndpointContractTests`
/// checks every path and method against the checked-in OpenAPI document.
public enum API {
    public static func systemInfo() -> Endpoint<SystemInfo> {
        Endpoint(.get, "/api/v1/system/info", authenticated: false)
    }

    public static func setupStatus() -> Endpoint<SetupStatus> {
        Endpoint(.get, "/api/v1/setup", authenticated: false)
    }

    public static func login(_ request: LoginRequest) -> Endpoint<TokenResponse> {
        Endpoint(.post, "/api/v1/auth/login", body: request, authenticated: false)
    }

    public static func refresh(_ refreshToken: String) -> Endpoint<TokenResponse> {
        Endpoint(
            .post, "/api/v1/auth/refresh", body: RefreshRequest(refreshToken: refreshToken),
            authenticated: false)
    }

    public static func logout() -> Endpoint<NoContent> {
        Endpoint(.post, "/api/v1/auth/logout")
    }

    public static func me() -> Endpoint<Me> {
        Endpoint(.get, "/api/v1/auth/me")
    }

    public static func changePassword(current: String, new: String) -> Endpoint<NoContent> {
        Endpoint(
            .post, "/api/v1/auth/password",
            body: PasswordChangeRequest(currentPassword: current, newPassword: new))
    }

    public static func reauthenticate(password: String) -> Endpoint<NoContent> {
        Endpoint(.post, "/api/v1/auth/reauthenticate", body: ReauthenticateRequest(password: password))
    }

    public static func sessions(cursor: String? = nil, limit: Int = 50) -> Endpoint<Page<DeviceSession>> {
        var query = [URLQueryItem(name: "limit", value: String(limit))]
        if let cursor { query.append(URLQueryItem(name: "cursor", value: cursor)) }
        return Endpoint(.get, "/api/v1/auth/sessions", query: query)
    }

    public static func deleteSession(id: String) -> Endpoint<NoContent> {
        Endpoint(.delete, "/api/v1/auth/sessions/\(pathComponent(id))")
    }

    /// The account's profiles, always one page.
    public static func profiles() -> Endpoint<Page<Profile>> {
        Endpoint(.get, "/api/v1/profiles")
    }

    public static func createProfile(displayName: String, language: String? = nil) -> Endpoint<Profile> {
        Endpoint(.post, "/api/v1/profiles", body: NewProfileRequest(displayName: displayName, language: language))
    }

    public static func selectProfile(id: String, pin: String?) -> Endpoint<Profile> {
        Endpoint(.post, "/api/v1/profiles/\(pathComponent(id))/select", body: SelectProfileRequest(pin: pin))
    }

    public static func setPin(profileID: String, pin: String) -> Endpoint<NoContent> {
        Endpoint(.put, "/api/v1/profiles/\(pathComponent(profileID))/pin", body: SetPinRequest(pin: pin))
    }

    public static func removePin(profileID: String) -> Endpoint<NoContent> {
        Endpoint(.delete, "/api/v1/profiles/\(pathComponent(profileID))/pin")
    }

    /// A new picture: JPEG, PNG or WebP bytes; Core keeps a 512 x 512 JPEG of them.
    public static func setAvatar(profileID: String, upload: Upload) -> Endpoint<Profile> {
        var endpoint = Endpoint<Profile>(.put, "/api/v1/profiles/\(pathComponent(profileID))/avatar")
        endpoint.upload = upload
        return endpoint
    }

    public static func removeAvatar(profileID: String) -> Endpoint<NoContent> {
        Endpoint(.delete, "/api/v1/profiles/\(pathComponent(profileID))/avatar")
    }

    // MARK: Library (contract v0.3.1, sections 1 to 3)

    public static func libraries() -> Endpoint<[Library]> {
        Endpoint(.get, "/api/v1/libraries")
    }

    public static func home() -> Endpoint<Home> {
        Endpoint(.get, "/api/v1/home")
    }

    /// Credits the metadata providers' terms require on About screens.
    public static func attributions() -> Endpoint<[Attribution]> {
        Endpoint(.get, "/api/v1/about/attributions")
    }

    public static func items(
        libraryID: String? = nil, kinds: [ItemKind] = [], parentID: String? = nil, unwatched: Bool = false,
        search: String? = nil, year: Int? = nil, genre: String? = nil, sort: ItemSort = .title, limit: Int = 60,
        cursor: String? = nil
    ) -> Endpoint<Page<MediaItem>> {
        var query: [URLQueryItem] = []
        if let libraryID { query.append(URLQueryItem(name: "library_id", value: libraryID)) }
        for kind in kinds { query.append(URLQueryItem(name: "kind", value: kind.rawValue)) }
        if let parentID { query.append(URLQueryItem(name: "parent_id", value: parentID)) }
        if unwatched { query.append(URLQueryItem(name: "unwatched", value: "true")) }
        if let year { query.append(URLQueryItem(name: "year", value: String(year))) }
        if let genre { query.append(URLQueryItem(name: "genre", value: String(genre.prefix(100)))) }
        if let search, !search.isEmpty { query.append(URLQueryItem(name: "q", value: String(search.prefix(200)))) }
        query.append(URLQueryItem(name: "sort", value: sort.rawValue))
        query.append(URLQueryItem(name: "limit", value: String(limit)))
        if let cursor { query.append(URLQueryItem(name: "cursor", value: cursor)) }
        return Endpoint(.get, "/api/v1/items", query: query)
    }

    /// Titles, people, a year or genre, and with `suggest` a lookup at the server's metadata
    /// provider for titles that aren't on the server. Send `suggest` on submit or after a
    /// pause, never on every keystroke.
    public static func search(_ text: String, suggest: Bool = false, limit: Int = 30) -> Endpoint<SearchResults> {
        var query = [URLQueryItem(name: "q", value: String(text.prefix(100)))]
        if suggest { query.append(URLQueryItem(name: "suggest", value: "true")) }
        query.append(URLQueryItem(name: "limit", value: String(limit)))
        return Endpoint(.get, "/api/v1/search", query: query)
    }

    /// Every title of a person the profile may see, with their roles and characters.
    public static func person(id: String) -> Endpoint<PersonPage> {
        Endpoint(.get, "/api/v1/people/\(pathComponent(id))")
    }

    public static func item(id: String) -> Endpoint<MediaItemDetail> {
        Endpoint(.get, "/api/v1/items/\(pathComponent(id))")
    }

    /// Seasons of a show, episodes of a season, tracks of an album.
    public static func children(of id: String) -> Endpoint<[MediaItem]> {
        Endpoint(.get, "/api/v1/items/\(pathComponent(id))/children")
    }

    public static func setProgress(itemID: String, _ update: ProgressUpdate) -> Endpoint<WatchProgress> {
        Endpoint(.put, "/api/v1/items/\(pathComponent(itemID))/progress", body: update)
    }

    /// Marks the item unwatched.
    public static func clearProgress(itemID: String) -> Endpoint<NoContent> {
        Endpoint(.delete, "/api/v1/items/\(pathComponent(itemID))/progress")
    }

    /// Marks the item watched; a show or season marks all its episodes.
    public static func markWatched(itemID: String) -> Endpoint<NoContent> {
        Endpoint(.post, "/api/v1/items/\(pathComponent(itemID))/watched")
    }

    // MARK: My List (watchlist)

    /// The profile's list, newest first.
    public static func watchlist(limit: Int = 100, cursor: String? = nil) -> Endpoint<Page<MediaItem>> {
        var query = [URLQueryItem(name: "limit", value: String(limit))]
        if let cursor { query.append(URLQueryItem(name: "cursor", value: cursor)) }
        return Endpoint(.get, "/api/v1/watchlist", query: query)
    }

    /// Adds a film, series or video; adding twice is fine.
    public static func addToWatchlist(itemID: String) -> Endpoint<NoContent> {
        Endpoint(.put, "/api/v1/watchlist/\(pathComponent(itemID))")
    }

    public static func removeFromWatchlist(itemID: String) -> Endpoint<NoContent> {
        Endpoint(.delete, "/api/v1/watchlist/\(pathComponent(itemID))")
    }

    // MARK: Playback sessions (contract section 4)

    public static func startPlayback(_ request: PlaybackSessionRequest) -> Endpoint<PlaybackSession> {
        Endpoint(.post, "/api/v1/playback/sessions", body: request)
    }

    /// Every 10 seconds while the player is open; `410` once the session has ended.
    public static func reportPlayback(sessionID: String, _ report: PlaybackReport) -> Endpoint<NoContent> {
        Endpoint(.post, "/api/v1/playback/sessions/\(pathComponent(sessionID))/progress", body: report)
    }

    public static func stopPlayback(sessionID: String) -> Endpoint<NoContent> {
        Endpoint(.delete, "/api/v1/playback/sessions/\(pathComponent(sessionID))")
    }

    /// Ids come from the server, but are escaped anyway so that no value can change the path.
    static func pathComponent(_ value: String) -> String {
        var allowed = CharacterSet.alphanumerics
        allowed.insert(charactersIn: "-_.~")
        return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? ""
    }
}
