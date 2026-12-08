import Foundation

// Libraries, items and watch progress (docs/API.md, contract "library, playback and
// downloads" v0.3.1). Every list is already filtered by the active profile's restriction.

public enum LibraryKind: String, Codable, Sendable, Equatable {
    case movies
    case shows
    case music
    case videos
    case unknown

    public init(from decoder: any Decoder) throws {
        let value = try decoder.singleValueContainer().decode(String.self)
        self = LibraryKind(rawValue: value) ?? .unknown
    }
}

/// `GET /api/v1/libraries` entries. The apps don't manage libraries (Studio does), so the
/// scan state and server folders are left out.
public struct Library: Codable, Sendable, Equatable, Identifiable, Hashable {
    public var id: String
    public var name: String
    public var kind: LibraryKind
    public var language: String?
    /// Movies, shows, artists or videos the active profile may see.
    public var itemCount: Int

    public init(id: String, name: String, kind: LibraryKind, language: String? = nil, itemCount: Int) {
        self.id = id
        self.name = name
        self.kind = kind
        self.language = language
        self.itemCount = itemCount
    }
}

public enum ItemKind: String, Codable, Sendable, Equatable, CaseIterable {
    case movie
    case show
    case season
    case episode
    case artist
    case album
    case track
    case video
    case unknown

    public init(from decoder: any Decoder) throws {
        let value = try decoder.singleValueContainer().decode(String.self)
        self = ItemKind(rawValue: value) ?? .unknown
    }

    /// Items that play themselves; the others open their children.
    public var isPlayable: Bool {
        switch self {
        case .movie, .episode, .track, .video: true
        case .show, .season, .artist, .album, .unknown: false
        }
    }
}

/// Image paths on the server (`/api/v1/items/{id}/artwork/{kind}?v=`), absent until the
/// server has artwork for the item. `v` changes with the image, so a path can be cached for
/// good. Seasons and episodes without their own get their show's.
public struct Artwork: Codable, Sendable, Equatable, Hashable {
    public var poster: String?
    public var backdrop: String?
    /// The title as a transparent picture, for heroes.
    public var logo: String?
    /// An episode still.
    public var thumb: String?

    public init(poster: String? = nil, backdrop: String? = nil, logo: String? = nil, thumb: String? = nil) {
        self.poster = poster
        self.backdrop = backdrop
        self.logo = logo
        self.thumb = thumb
    }

    public static let none = Artwork()
}

/// The active profile's progress on one item.
public struct WatchProgress: Codable, Sendable, Equatable, Hashable {
    public var positionSeconds: Double
    public var completed: Bool
    public var playCount: Int
    public var lastPlayedAt: Date?

    public init(positionSeconds: Double, completed: Bool, playCount: Int = 0, lastPlayedAt: Date? = nil) {
        self.positionSeconds = positionSeconds
        self.completed = completed
        self.playCount = playCount
        self.lastPlayedAt = lastPlayedAt
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        positionSeconds = try container.decode(Double.self, forKey: .positionSeconds)
        completed = try container.decode(Bool.self, forKey: .completed)
        playCount = try container.decodeIfPresent(Int.self, forKey: .playCount) ?? 0
        lastPlayedAt = try container.decodeIfPresent(Date.self, forKey: .lastPlayedAt)
    }
}

/// An item in lists (`ItemSummary`).
public struct MediaItem: Codable, Sendable, Equatable, Identifiable, Hashable {
    public var id: String
    public var libraryId: String
    public var kind: ItemKind
    public var title: String
    public var year: Int?
    public var parentId: String?
    public var showId: String?
    public var seasonNumber: Int?
    public var episodeNumber: Int?
    public var episodeNumberEnd: Int?
    public var trackNumber: Int?
    public var ageRating: Int?
    public var durationSeconds: Double?
    public var artwork: Artwork
    public var progress: WatchProgress?
    /// Seasons of a show, episodes of a season, albums of an artist, tracks of an album.
    public var childCount: Int?
    /// Episodes or tracks below this item the profile hasn't finished.
    public var unwatchedCount: Int?
    public var addedAt: Date?
    /// On the profile's list ("My List"). Nil from servers without a watchlist.
    public var onWatchlist: Bool?

    public init(
        id: String, libraryId: String, kind: ItemKind, title: String, year: Int? = nil,
        parentId: String? = nil, showId: String? = nil, seasonNumber: Int? = nil,
        episodeNumber: Int? = nil, episodeNumberEnd: Int? = nil, trackNumber: Int? = nil,
        ageRating: Int? = nil, durationSeconds: Double? = nil, artwork: Artwork = .none,
        progress: WatchProgress? = nil, childCount: Int? = nil, unwatchedCount: Int? = nil,
        addedAt: Date? = nil, onWatchlist: Bool? = nil
    ) {
        self.id = id
        self.libraryId = libraryId
        self.kind = kind
        self.title = title
        self.year = year
        self.parentId = parentId
        self.showId = showId
        self.seasonNumber = seasonNumber
        self.episodeNumber = episodeNumber
        self.episodeNumberEnd = episodeNumberEnd
        self.trackNumber = trackNumber
        self.ageRating = ageRating
        self.durationSeconds = durationSeconds
        self.artwork = artwork
        self.progress = progress
        self.childCount = childCount
        self.unwatchedCount = unwatchedCount
        self.addedAt = addedAt
        self.onWatchlist = onWatchlist
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(String.self, forKey: .id)
        libraryId = try container.decode(String.self, forKey: .libraryId)
        kind = try container.decode(ItemKind.self, forKey: .kind)
        title = try container.decode(String.self, forKey: .title)
        year = try container.decodeIfPresent(Int.self, forKey: .year)
        parentId = try container.decodeIfPresent(String.self, forKey: .parentId)
        showId = try container.decodeIfPresent(String.self, forKey: .showId)
        seasonNumber = try container.decodeIfPresent(Int.self, forKey: .seasonNumber)
        episodeNumber = try container.decodeIfPresent(Int.self, forKey: .episodeNumber)
        episodeNumberEnd = try container.decodeIfPresent(Int.self, forKey: .episodeNumberEnd)
        trackNumber = try container.decodeIfPresent(Int.self, forKey: .trackNumber)
        ageRating = try container.decodeIfPresent(Int.self, forKey: .ageRating)
        durationSeconds = try container.decodeIfPresent(Double.self, forKey: .durationSeconds)
        // `artwork` is null until the server has images.
        artwork = try container.decodeIfPresent(Artwork.self, forKey: .artwork) ?? .none
        progress = try container.decodeIfPresent(WatchProgress.self, forKey: .progress)
        childCount = try container.decodeIfPresent(Int.self, forKey: .childCount)
        unwatchedCount = try container.decodeIfPresent(Int.self, forKey: .unwatchedCount)
        addedAt = try container.decodeIfPresent(Date.self, forKey: .addedAt)
        onWatchlist = try container.decodeIfPresent(Bool.self, forKey: .onWatchlist)
    }

    /// Films, series and videos can go on "My List"; seasons and episodes can't.
    public var isListable: Bool { [.movie, .show, .video].contains(kind) }

    /// Where to continue, when the profile stopped inside the item.
    public var resumeSeconds: Double? {
        guard let progress, !progress.completed, progress.positionSeconds > 5 else { return nil }
        return progress.positionSeconds
    }

    public var isWatched: Bool { progress?.completed == true }

    /// How far the profile got, 0...1, for a progress bar under the artwork.
    public var progressFraction: Double? {
        guard let resume = resumeSeconds, let duration = durationSeconds, duration > 0 else { return nil }
        return min(1, max(0, resume / duration))
    }
}

/// `GET /api/v1/items/{id}`: the item with its description and files.
public struct MediaItemDetail: Codable, Sendable, Equatable, Identifiable {
    public var item: MediaItem
    public var originalTitle: String?
    public var overview: String?
    public var tagline: String?
    public var genres: [String]
    public var studios: [String]
    public var releaseDate: String?
    public var runtimeMinutes: Int?
    /// The provider's certification, for display ("FSK 12", "PG-13"); `ageRating` restricts.
    public var certification: String?
    /// Cast and crew in billing order.
    public var people: [Credit]
    public var ratings: [Rating]
    /// Pages about the title at the metadata providers (IMDb, TMDB, TVmaze).
    public var links: [ExternalLink]
    public var versions: [MediaVersion]

    public var id: String { item.id }

    public init(
        item: MediaItem, originalTitle: String? = nil, overview: String? = nil, tagline: String? = nil,
        genres: [String] = [], studios: [String] = [], releaseDate: String? = nil, runtimeMinutes: Int? = nil,
        certification: String? = nil, people: [Credit] = [], ratings: [Rating] = [], links: [ExternalLink] = [],
        versions: [MediaVersion] = []
    ) {
        self.item = item
        self.originalTitle = originalTitle
        self.overview = overview
        self.tagline = tagline
        self.genres = genres
        self.studios = studios
        self.releaseDate = releaseDate
        self.runtimeMinutes = runtimeMinutes
        self.certification = certification
        self.people = people
        self.ratings = ratings
        self.links = links
        self.versions = versions
    }

    private enum CodingKeys: String, CodingKey {
        case originalTitle, overview, tagline, genres, studios, releaseDate, runtimeMinutes, certification
        case people, ratings, links, versions
    }

    public init(from decoder: any Decoder) throws {
        item = try MediaItem(from: decoder)
        let container = try decoder.container(keyedBy: CodingKeys.self)
        originalTitle = try container.decodeIfPresent(String.self, forKey: .originalTitle)
        overview = try container.decodeIfPresent(String.self, forKey: .overview)
        tagline = try container.decodeIfPresent(String.self, forKey: .tagline)
        genres = try container.decodeIfPresent([String].self, forKey: .genres) ?? []
        studios = try container.decodeIfPresent([String].self, forKey: .studios) ?? []
        releaseDate = try container.decodeIfPresent(String.self, forKey: .releaseDate)
        runtimeMinutes = try container.decodeIfPresent(Int.self, forKey: .runtimeMinutes)
        certification = try container.decodeIfPresent(String.self, forKey: .certification)
        people = try container.decodeIfPresent([Credit].self, forKey: .people) ?? []
        ratings = try container.decodeIfPresent([Rating].self, forKey: .ratings) ?? []
        // Links the app can't open safely are dropped here, once.
        links = (try container.decodeIfPresent([ExternalLink].self, forKey: .links) ?? []).filter(\.isOpenable)
        versions = try container.decodeIfPresent([MediaVersion].self, forKey: .versions) ?? []
    }

    public func encode(to encoder: any Encoder) throws {
        try item.encode(to: encoder)
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encodeIfPresent(originalTitle, forKey: .originalTitle)
        try container.encodeIfPresent(overview, forKey: .overview)
        try container.encodeIfPresent(tagline, forKey: .tagline)
        try container.encode(genres, forKey: .genres)
        try container.encode(studios, forKey: .studios)
        try container.encodeIfPresent(releaseDate, forKey: .releaseDate)
        try container.encodeIfPresent(runtimeMinutes, forKey: .runtimeMinutes)
        try container.encodeIfPresent(certification, forKey: .certification)
        try container.encode(people, forKey: .people)
        try container.encode(ratings, forKey: .ratings)
        try container.encode(links, forKey: .links)
        try container.encode(versions, forKey: .versions)
    }

    /// Directors (or creators for a series) first, then the cast, each person once.
    public var directors: [Credit] { people.filter { $0.role == .director || $0.role == .creator } }
    public var cast: [Credit] { people.filter { $0.role == .cast } }
}

/// A person credited on an item.
public struct Credit: Codable, Sendable, Equatable, Hashable, Identifiable {
    public var id: String
    public var name: String
    public var role: CreditRole
    /// The part played, for cast.
    public var character: String?
    /// `/api/v1/people/{id}/image?v=`, nil without a photo.
    public var image: String?

    public init(id: String, name: String, role: CreditRole, character: String? = nil, image: String? = nil) {
        self.id = id
        self.name = name
        self.role = role
        self.character = character
        self.image = image
    }
}

/// A rating from a metadata provider, 0 to 10.
public struct Rating: Codable, Sendable, Equatable, Hashable {
    public var source: String
    public var value: Double
    public var votes: Int?

    public init(source: String, value: Double, votes: Int? = nil) {
        self.source = source
        self.value = value
        self.votes = votes
    }

    public var isIMDb: Bool { source.lowercased() == "imdb" }

    /// "IMDb", "TMDB", "TVmaze".
    public var sourceName: String { ExternalLink.name(of: source) }

    /// "7.8".
    public var valueText: String {
        let clamped = min(10, max(0, value))
        return String(format: "%.1f", locale: Locale(identifier: "en_US_POSIX"), clamped)
    }

    /// Shown with any IMDb rating, as IMDb's terms require.
    public static let imdbCredit = "Information courtesy of IMDb (https://www.imdb.com). Used with permission."
}

/// A page about the title at a metadata provider.
public struct ExternalLink: Codable, Sendable, Equatable, Hashable {
    public var source: String
    public var url: String

    public init(source: String, url: String) {
        self.source = source
        self.url = url
    }

    public var name: String { Self.name(of: source) }

    /// Only https pages on the provider's own site open.
    public var openableURL: URL? {
        guard let components = URLComponents(string: url), components.scheme?.lowercased() == "https",
            components.user == nil, components.password == nil, let host = components.host?.lowercased(),
            Self.hosts.contains(where: { host == $0 || host.hasSuffix("." + $0) })
        else { return nil }
        return components.url
    }

    var isOpenable: Bool { openableURL != nil }

    static let hosts = ["imdb.com", "themoviedb.org", "tvmaze.com", "thetvdb.com"]

    static func name(of source: String) -> String {
        switch source.lowercased() {
        case "imdb": "IMDb"
        case "tmdb": "TMDB"
        case "tvmaze": "TVmaze"
        case "tvdb": "TheTVDB"
        default: source
        }
    }
}

/// `GET /about/attributions`: credits the metadata providers' terms require on About screens.
public struct Attribution: Codable, Sendable, Equatable, Hashable {
    public var provider: String
    /// Plain text (MN-3).
    public var text: String
    public var url: String?
    public var license: String?

    public init(provider: String, text: String, url: String? = nil, license: String? = nil) {
        self.provider = provider
        self.text = text
        self.url = url
        self.license = license
    }
}

/// One file of an item (`VersionOut`). Server paths are never used by the apps.
public struct MediaVersion: Codable, Sendable, Equatable, Identifiable, Hashable {
    public struct Video: Codable, Sendable, Equatable, Hashable {
        public var codec: String
        public var width: Int?
        public var height: Int?
        public var hdr: String

        public init(codec: String, width: Int? = nil, height: Int? = nil, hdr: String = "sdr") {
            self.codec = codec
            self.width = width
            self.height = height
            self.hdr = hdr
        }
    }

    public struct Audio: Codable, Sendable, Equatable, Hashable {
        public var index: Int
        public var codec: String
        public var channels: Int?
        public var language: String?
        public var title: String?
        public var `default`: Bool

        public init(index: Int, codec: String, channels: Int? = nil, language: String? = nil, title: String? = nil, default isDefault: Bool = false) {
            self.index = index
            self.codec = codec
            self.channels = channels
            self.language = language
            self.title = title
            self.default = isDefault
        }
    }

    public struct Subtitle: Codable, Sendable, Equatable, Hashable {
        /// Stream index in the file; nil for a separate subtitle file.
        public var index: Int?
        public var codec: String
        public var language: String?
        public var title: String?
        public var forced: Bool
        public var hearingImpaired: Bool
        /// Text subtitles arrive as WebVTT; picture subtitles are burned into the video.
        public var text: Bool

        public init(index: Int?, codec: String, language: String? = nil, title: String? = nil, forced: Bool = false, hearingImpaired: Bool = false, text: Bool = true) {
            self.index = index
            self.codec = codec
            self.language = language
            self.title = title
            self.forced = forced
            self.hearingImpaired = hearingImpaired
            self.text = text
        }
    }

    public var id: String
    public var fileName: String
    public var edition: String?
    public var sizeBytes: Int64
    public var container: String?
    public var durationSeconds: Double?
    public var video: Video?
    public var audio: [Audio]
    public var subtitles: [Subtitle]

    public init(
        id: String, fileName: String, edition: String? = nil, sizeBytes: Int64, container: String? = nil,
        durationSeconds: Double? = nil, video: Video? = nil, audio: [Audio] = [], subtitles: [Subtitle] = []
    ) {
        self.id = id
        self.fileName = fileName
        self.edition = edition
        self.sizeBytes = sizeBytes
        self.container = container
        self.durationSeconds = durationSeconds
        self.video = video
        self.audio = audio
        self.subtitles = subtitles
    }
}

/// `GET /api/v1/home` for the active profile.
public struct Home: Codable, Sendable, Equatable {
    public var continueWatching: [MediaItem]
    public var nextUp: [MediaItem]
    /// Newest items per library id.
    public var recentlyAdded: [String: [MediaItem]]
    /// Films and series the server suggests for the hero. Nil from servers that don't
    /// choose them yet: the apps then pick with `FeaturedPicker`.
    public var featured: [FeaturedItem]?

    public init(
        continueWatching: [MediaItem] = [], nextUp: [MediaItem] = [], recentlyAdded: [String: [MediaItem]] = [:],
        featured: [FeaturedItem]? = nil
    ) {
        self.continueWatching = continueWatching
        self.nextUp = nextUp
        self.recentlyAdded = recentlyAdded
        self.featured = featured
    }

    public var isEmpty: Bool {
        continueWatching.isEmpty && nextUp.isEmpty && recentlyAdded.values.allSatisfy(\.isEmpty)
    }
}

/// A film or series for the hero at the top of the home screen.
public struct FeaturedItem: Codable, Sendable, Equatable, Identifiable {
    public enum Reason: String, Codable, Sendable, Equatable {
        /// Added recently and not started.
        case new
        /// On "My List" and not started.
        case watchlist
        /// Started and not finished.
        case resume
        /// A series with its next episode waiting.
        case nextUp = "next_up"
        /// Something else the profile hasn't seen.
        case pick
        case unknown

        public init(from decoder: any Decoder) throws {
            self = Reason(rawValue: try decoder.singleValueContainer().decode(String.self)) ?? .unknown
        }
    }

    public var item: MediaItem
    /// Plain text (MN-3), never markup.
    public var overview: String?
    public var genres: [String]
    public var reason: Reason

    public var id: String { item.id }

    public init(item: MediaItem, overview: String? = nil, genres: [String] = [], reason: Reason) {
        self.item = item
        self.overview = overview
        self.genres = genres
        self.reason = reason
    }

    public init(detail: MediaItemDetail, reason: Reason) {
        self.init(item: detail.item, overview: detail.overview, genres: Array(detail.genres.prefix(3)), reason: reason)
    }

    private enum CodingKeys: String, CodingKey {
        case overview, genres, reason
    }

    public init(from decoder: any Decoder) throws {
        item = try MediaItem(from: decoder)
        let container = try decoder.container(keyedBy: CodingKeys.self)
        overview = try container.decodeIfPresent(String.self, forKey: .overview)
        genres = try container.decodeIfPresent([String].self, forKey: .genres) ?? []
        reason = try container.decodeIfPresent(Reason.self, forKey: .reason) ?? .pick
    }

    public func encode(to encoder: any Encoder) throws {
        try item.encode(to: encoder)
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encodeIfPresent(overview, forKey: .overview)
        try container.encode(genres, forKey: .genres)
        try container.encode(reason, forKey: .reason)
    }
}

/// Sort orders `GET /items` accepts.
public enum ItemSort: String, Sendable, CaseIterable {
    case title
    case recentlyAdded = "-added_at"
    case year = "-year"
    case recentlyPlayed = "-last_played_at"
}

/// `PUT /items/{id}/progress`.
public struct ProgressUpdate: Codable, Sendable, Equatable {
    public var positionSeconds: Double
    /// Nil lets the server decide (the last 5 % or 3 minutes count as watched).
    public var completed: Bool?
    /// When it was played, for progress kept offline and sent later; the newest wins.
    public var playedAt: Date?

    public init(positionSeconds: Double, completed: Bool? = nil, playedAt: Date? = nil) {
        self.positionSeconds = positionSeconds
        self.completed = completed
        self.playedAt = playedAt
    }
}
