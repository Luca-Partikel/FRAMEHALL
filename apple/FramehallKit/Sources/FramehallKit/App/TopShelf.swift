import Foundation

/// A link into the Apple TV app, from its Top Shelf: `framehall://item/<id>` opens an item
/// page, `framehall://play/<id>` starts it. Any app can open these, so they carry nothing
/// but an item id, and an id the server doesn't know only fails to load.
public enum FramehallLink: Hashable, Sendable {
    case item(String)
    case play(String)

    public static let scheme = "framehall"

    public init?(url: URL) {
        guard let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
            components.scheme?.lowercased() == Self.scheme,
            components.user == nil, components.password == nil, components.port == nil,
            components.query == nil, components.fragment == nil,
            let host = components.host?.lowercased()
        else { return nil }
        let parts = components.path.split(separator: "/", omittingEmptySubsequences: false)
        guard parts.count == 2, parts[0].isEmpty, Self.isValidID(String(parts[1])) else { return nil }
        let id = String(parts[1])
        switch host {
        case "item": self = .item(id)
        case "play": self = .play(id)
        default: return nil
        }
    }

    public var itemID: String {
        switch self {
        case .item(let id), .play(let id): id
        }
    }

    public var url: URL {
        switch self {
        case .item(let id): URL(string: "\(Self.scheme)://item/\(id)")!
        case .play(let id): URL(string: "\(Self.scheme)://play/\(id)")!
        }
    }

    /// Item ids are UUIDs or similar: ASCII letters, digits, `-` and `_`, at most 128.
    public static func isValidID(_ id: String) -> Bool {
        !id.isEmpty && id.utf8.count <= 128
            && id.utf8.allSatisfy { byte in
                (UInt8(ascii: "a")...UInt8(ascii: "z")).contains(byte)
                    || (UInt8(ascii: "A")...UInt8(ascii: "Z")).contains(byte)
                    || (UInt8(ascii: "0")...UInt8(ascii: "9")).contains(byte)
                    || byte == UInt8(ascii: "-") || byte == UInt8(ascii: "_")
            }
    }
}

/// What the Apple TV Top Shelf shows: the profile's started films and episodes, its next
/// episodes and "My List". The TV app writes it to the shared app group container after
/// home loads; the Top Shelf extension only reads it and never talks to the server.
public struct TopShelfSnapshot: Codable, Sendable, Hashable {
    public static let currentVersion = 1
    public static let maximumItems = 10

    public var version: Int
    public var items: [Entry]

    public init(items: [Entry]) {
        version = Self.currentVersion
        self.items = items
    }

    public struct Entry: Codable, Sendable, Hashable, Identifiable {
        public enum Reason: String, Codable, Sendable {
            case resume, nextUp = "next_up", watchlist
        }

        /// The item id, also the Top Shelf identifier, which stays the same for an item.
        public var id: String
        public var reason: Reason
        /// The series title for an episode.
        public var title: String
        /// "S1 · E3 · Episode title", then the description when known. Plain text.
        public var summary: String?
        public var genre: String?
        public var durationSeconds: Double?
        public var year: Int?
        /// The server's artwork path for the picture, to fetch it again only when it changes.
        public var artwork: String?

        public init(
            id: String, reason: Reason, title: String, summary: String? = nil, genre: String? = nil,
            durationSeconds: Double? = nil, year: Int? = nil, artwork: String? = nil
        ) {
            self.id = id
            self.reason = reason
            self.title = title
            self.summary = summary
            self.genre = genre
            self.durationSeconds = durationSeconds
            self.year = year
            self.artwork = artwork
        }

        /// Why the item is on the shelf, above its title.
        public var context: String {
            switch reason {
            case .resume: Words.text("Continue watching")
            case .nextUp: Words.text("Next up")
            case .watchlist: Words.text("My List")
            }
        }

        public var playLink: FramehallLink { .play(id) }
        public var openLink: FramehallLink { .item(id) }
    }

    /// Started items first, then next episodes, then "My List", each item once.
    public static func make(
        home: Home, watchlist: [MediaItem], featured: [FeaturedItem] = [], showTitle: (MediaItem) -> String? = { _ in nil }
    ) -> TopShelfSnapshot {
        let described = Dictionary(featured.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        var seen = Set<String>()
        var entries: [Entry] = []
        func add(_ items: [MediaItem], _ reason: Entry.Reason, limit: Int) {
            var added = 0
            for item in items where added < limit && entries.count < maximumItems {
                guard FramehallLink.isValidID(item.id), seen.insert(item.id).inserted else { continue }
                entries.append(entry(for: item, reason: reason, featured: described[item.id], showTitle: showTitle(item)))
                added += 1
            }
        }
        add(home.continueWatching, .resume, limit: 4)
        add(home.nextUp, .nextUp, limit: 3)
        add(watchlist.filter(\.isListable), .watchlist, limit: maximumItems)
        return TopShelfSnapshot(items: entries)
    }

    private static func entry(
        for item: MediaItem, reason: Entry.Reason, featured: FeaturedItem?, showTitle: String?
    ) -> Entry {
        var lines: [String] = []
        if item.kind == .episode {
            var code: [String] = []
            if let season = item.seasonNumber { code.append(Words.text("S%@", String(season))) }
            if let episode = item.episodeNumber { code.append(Words.text("E%@", String(episode))) }
            code.append(item.title)
            lines.append(code.joined(separator: " · "))
        }
        if let overview = featured?.overview?.trimmingCharacters(in: .whitespacesAndNewlines), !overview.isEmpty {
            lines.append(overview)
        }
        let artwork = item.artwork.backdrop ?? item.artwork.thumb
        return Entry(
            id: item.id, reason: reason, title: item.kind == .episode ? (showTitle ?? item.title) : item.title,
            summary: lines.isEmpty ? nil : lines.joined(separator: "\n"), genre: featured?.genres.first,
            durationSeconds: item.durationSeconds, year: item.year, artwork: artwork)
    }
}

/// The Top Shelf files in the shared container: `snapshot.json` and one picture per item
/// (`item-<id>.jpg` or `item-<id>.png`), plus the hall for items without artwork.
public struct TopShelfStore: Sendable {
    public static let snapshotName = "snapshot.json"
    public static let hallNames = (standard: "hall-1x.jpg", double: "hall-2x.jpg")
    static let maximumSnapshotBytes = 256 * 1024
    public static let maximumImageBytes = 6 * 1024 * 1024

    public let directory: URL

    public init(directory: URL) {
        self.directory = directory
    }

    #if canImport(Darwin)
        /// The store in the app group named by the bundle's `FramehallAppGroup` key; nil when
        /// the build has no app group (the Top Shelf then shows its static image).
        public static func shared(bundle: Bundle = .main) -> TopShelfStore? {
            guard let group = bundle.object(forInfoDictionaryKey: "FramehallAppGroup") as? String,
                group.hasPrefix("group."),
                let container = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)
            else { return nil }
            return TopShelfStore(directory: container.appending(path: "Library/Caches/TopShelf", directoryHint: .isDirectory))
        }
    #endif

    /// A picture's file name for an item, from its first bytes: JPEG and PNG only.
    public static func imageName(for id: String, data: Data) -> String? {
        guard FramehallLink.isValidID(id), data.count <= maximumImageBytes else { return nil }
        if data.starts(with: [0xFF, 0xD8, 0xFF]) { return "item-\(id).jpg" }
        if data.starts(with: [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]) { return "item-\(id).png" }
        return nil
    }

    /// The item id in a picture's file name, nil for any other name.
    static func itemID(inImageName name: String) -> String? {
        guard name.hasPrefix("item-") else { return nil }
        for suffix in [".jpg", ".png"] where name.hasSuffix(suffix) {
            let id = String(name.dropFirst(5).dropLast(suffix.count))
            return FramehallLink.isValidID(id) ? id : nil
        }
        return nil
    }

    /// The picture for an item: its own, else nil (the caller uses the hall).
    public func image(for id: String) -> URL? {
        guard FramehallLink.isValidID(id) else { return nil }
        for name in ["item-\(id).jpg", "item-\(id).png"] {
            let url = directory.appending(path: name)
            if FileManager.default.fileExists(atPath: url.path) { return url }
        }
        return nil
    }

    public func hall(double: Bool) -> URL? {
        let url = directory.appending(path: double ? Self.hallNames.double : Self.hallNames.standard)
        return FileManager.default.fileExists(atPath: url.path) ? url : nil
    }

    public func read() -> TopShelfSnapshot? {
        let url = directory.appending(path: Self.snapshotName)
        guard let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize,
            size <= Self.maximumSnapshotBytes,
            let data = try? Data(contentsOf: url),
            var snapshot = try? JSONDecoder().decode(TopShelfSnapshot.self, from: data),
            snapshot.version == TopShelfSnapshot.currentVersion
        else { return nil }
        snapshot.items = Array(snapshot.items.filter { FramehallLink.isValidID($0.id) }.prefix(TopShelfSnapshot.maximumItems))
        return snapshot
    }

    /// Saves the snapshot with the new pictures (by file name from `imageName(for:data:)`),
    /// keeps the pictures of items still on it, and removes the rest.
    public func write(_ snapshot: TopShelfSnapshot, images: [String: Data] = [:], hall: (standard: Data, double: Data)? = nil) throws {
        let files = FileManager.default
        try files.createDirectory(at: directory, withIntermediateDirectories: true)
        for (name, data) in images where Self.itemID(inImageName: name) != nil && data.count <= Self.maximumImageBytes {
            try data.write(to: directory.appending(path: name), options: .atomic)
        }
        if let hall {
            try hall.standard.write(to: directory.appending(path: Self.hallNames.standard), options: .atomic)
            try hall.double.write(to: directory.appending(path: Self.hallNames.double), options: .atomic)
        }
        try JSONEncoder().encode(snapshot).write(to: directory.appending(path: Self.snapshotName), options: .atomic)
        let kept = Set(snapshot.items.map(\.id))
        for name in (try? files.contentsOfDirectory(atPath: directory.path)) ?? [] {
            guard let id = Self.itemID(inImageName: name), !kept.contains(id) else { continue }
            try? files.removeItem(at: directory.appending(path: name))
        }
    }

    /// Removes everything: after sign-out, and for a profile with a PIN, whose list stays private.
    public func clear() {
        try? FileManager.default.removeItem(at: directory)
    }
}
