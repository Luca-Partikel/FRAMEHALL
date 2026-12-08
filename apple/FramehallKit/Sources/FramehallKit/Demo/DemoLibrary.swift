#if DEBUG
    import Foundation

    /// The demo server's films and series, for screenshots and UI tests. Invented titles,
    /// no artwork (as on a server without metadata providers), and progress per profile.
    struct DemoLibrary {
        enum Answer {
            case json(any Encodable & Sendable)
            case empty
            case problem(Int, String, retryAfter: Int? = nil)
        }

        static let filmsID = "0193a1b2-11b0-7000-8000-000000000001"
        static let seriesID = "0193a1b2-11b0-7000-8000-000000000002"

        private(set) var items: [MediaItem] = []
        private var details: [String: MediaItemDetail] = [:]
        /// Profile id, then item id.
        private var progress: [String: [String: WatchProgress]] = [:]
        private var playback: [String: String] = [:]
        /// Profile id, then item id and when it was added.
        private var watchlist: [String: [String: Date]] = [:]
        /// Items whose first start answered "preparing", as a real server does while it
        /// reads a file's keyframes for the first time.
        private var prepared: Set<String> = []
        private var counter = 0

        init(now: Date) {
            let day: TimeInterval = 86400
            func film(_ n: Int, _ title: String, _ year: Int, _ minutes: Double, _ rating: Int?, _ added: Double, _ overview: String, genres: [String])
            {
                let id = String(format: "0193a1b2-f11e-7000-8000-%012d", n)
                let item = MediaItem(
                    id: id, libraryId: Self.filmsID, kind: .movie, title: title, year: year, ageRating: rating,
                    durationSeconds: minutes * 60, addedAt: now.addingTimeInterval(-added * day))
                items.append(item)
                details[id] = MediaItemDetail(
                    item: item, overview: overview, genres: genres, versions: [
                        MediaVersion(
                            id: id.replacingOccurrences(of: "f11e", with: "5e55"), fileName: "\(title) (\(year)).mp4",
                            sizeBytes: Int64(minutes * 60 * 1_100_000), container: "mp4", durationSeconds: minutes * 60,
                            video: .init(codec: "hevc", width: 3840, height: 1608, hdr: "hdr10"),
                            audio: [
                                .init(index: 1, codec: "eac3", channels: 6, language: "eng", title: "English 5.1", default: true),
                                .init(index: 2, codec: "aac", channels: 2, language: "deu", title: "Deutsch"),
                            ],
                            subtitles: [
                                .init(index: 3, codec: "subrip", language: "deu"),
                                .init(index: 4, codec: "subrip", language: "eng"),
                            ])
                    ])
            }
            film(1, "The Quiet Archive", 2023, 113.7, 12, 2, "A night archivist finds a film reel that was never catalogued, and the people in it start calling the archive.", genres: ["Drama", "Mystery"])
            film(2, "Northern Lines", 2021, 99, 0, 5, "Two cartographers map a coastline that refuses to stay where they drew it.", genres: ["Adventure"])
            film(3, "Paper Harbour", 2024, 105.2, 6, 1, "A harbour town builds a fleet of paper boats for a regatta nobody remembers starting.", genres: ["Family", "Comedy"])
            film(4, "Low Tide Hotel", 2019, 117, 16, 12, "The last guests of a seaside hotel wait out a storm that the radio says isn't there.", genres: ["Thriller"])
            film(5, "Glasshouse Summer", 2022, 93, 0, 20, "A botanist and her grandson spend one summer keeping a glasshouse alive.", genres: ["Drama", "Family"])
            film(6, "The Long Corridor", 2020, 111, 12, 30, "An usher in an old cinema follows a corridor that wasn't on the plans.", genres: ["Mystery"])

            func show(_ n: Int, _ title: String, _ year: Int, _ rating: Int, _ added: Double, _ overview: String, seasons: [(Int, Double)]) {
                let showID = String(format: "0193a1b2-5b0e-7000-8000-%012d", n)
                var showItem = MediaItem(
                    id: showID, libraryId: Self.seriesID, kind: .show, title: title, year: year, ageRating: rating,
                    childCount: seasons.count, addedAt: now.addingTimeInterval(-added * day))
                var all: [MediaItem] = []
                for (s, (episodes, minutes)) in seasons.enumerated() {
                    let seasonID = String(format: "0193a1b2-5ea5-7000-8%03d-%012d", s + 1, n)
                    let season = MediaItem(
                        id: seasonID, libraryId: Self.seriesID, kind: .season, title: "Season \(s + 1)", year: year + s,
                        parentId: showID, showId: showID, seasonNumber: s + 1, ageRating: rating, childCount: episodes,
                        addedAt: showItem.addedAt)
                    all.append(season)
                    for e in 1...episodes {
                        let episodeID = String(format: "0193a1b2-e915-7000-8%03d-%012d", (s + 1) * 100 + e, n)
                        let episode = MediaItem(
                            id: episodeID, libraryId: Self.seriesID, kind: .episode, title: Self.episodeTitles[(e + s * 3 + n) % Self.episodeTitles.count],
                            year: year + s, parentId: seasonID, showId: showID, seasonNumber: s + 1, episodeNumber: e,
                            ageRating: rating, durationSeconds: minutes * 60 + Double(e * 37),
                            addedAt: now.addingTimeInterval(-(added - Double(e) * 0.1) * day))
                        all.append(episode)
                        details[episodeID] = MediaItemDetail(
                            item: episode, overview: "\(title), season \(s + 1), episode \(e).",
                            versions: [MediaVersion(
                                id: episodeID.replacingOccurrences(of: "e915", with: "5e55"),
                                fileName: "\(title) - S\(String(format: "%02d", s + 1))E\(String(format: "%02d", e)).mkv",
                                sizeBytes: Int64(minutes * 60 * 600_000), container: "matroska",
                                video: .init(codec: "h264", width: 1920, height: 1080),
                                audio: [.init(index: 1, codec: "aac", channels: 2, language: "eng", default: true)],
                                subtitles: [.init(index: 2, codec: "subrip", language: "eng")])])
                    }
                }
                showItem.unwatchedCount = all.filter { $0.kind == .episode }.count
                items.append(showItem)
                items += all
                details[showID] = MediaItemDetail(item: showItem, overview: overview, genres: ["Drama"])
                for season in all where season.kind == .season {
                    details[season.id] = MediaItemDetail(item: season, overview: overview)
                }
            }
            show(1, "Signal Hill", 2023, 12, 3, "A small radio station on a hill picks up messages from the town's own future.", seasons: [(6, 45), (4, 48)])
            show(2, "Small Engines", 2021, 0, 8, "A workshop full of clockwork machines that only run when somebody is kind to them.", seasons: [(8, 24)])

            let anna = "0193a1b2-0000-7000-8000-0000000000a1"
            let kids = "0193a1b2-0000-7000-8000-0000000000a2"
            let recently = now.addingTimeInterval(-3600)
            progress[anna] = [
                "0193a1b2-f11e-7000-8000-000000000001": WatchProgress(positionSeconds: 2510, completed: false, playCount: 0, lastPlayedAt: recently),
                episodeID(show: 1, season: 1, episode: 1): WatchProgress(positionSeconds: 2700, completed: true, playCount: 1, lastPlayedAt: recently.addingTimeInterval(-86400)),
                episodeID(show: 1, season: 1, episode: 2): WatchProgress(positionSeconds: 2774, completed: true, playCount: 1, lastPlayedAt: recently.addingTimeInterval(-80000)),
                episodeID(show: 1, season: 1, episode: 3): WatchProgress(positionSeconds: 1205, completed: false, playCount: 0, lastPlayedAt: recently.addingTimeInterval(-600)),
            ]
            watchlist[anna] = [
                "0193a1b2-f11e-7000-8000-000000000004": now.addingTimeInterval(-2 * 86400),
                "0193a1b2-5b0e-7000-8000-000000000002": now.addingTimeInterval(-5 * 86400),
                "0193a1b2-f11e-7000-8000-000000000006": now.addingTimeInterval(-9 * 86400),
            ]
            watchlist[kids] = ["0193a1b2-f11e-7000-8000-000000000003": now.addingTimeInterval(-86400)]
            progress[kids] = [
                episodeID(show: 2, season: 1, episode: 1): WatchProgress(positionSeconds: 1477, completed: true, playCount: 2, lastPlayedAt: recently),
            ]
        }

        private static let episodeTitles = [
            "Pilot", "The Second Frequency", "Static", "Night Shift", "Relay", "Open Channel", "Weather Report",
            "Long Wave", "Quiet Hours", "The Last Mast", "Interference", "Call Sign",
        ]

        private func episodeID(show: Int, season: Int, episode: Int) -> String {
            String(format: "0193a1b2-e915-7000-8%03d-%012d", season * 100 + episode, show)
        }

        // MARK: Requests

        mutating func handle(method: String, path: String, query: [URLQueryItem], body: Data, profile: Profile?) -> Answer? {
            let parts = path.split(separator: "/").map(String.init)
            guard parts.count >= 3, parts[0] == "api", parts[1] == "v1" else { return nil }
            let resource = parts[2]
            if method == "GET", parts.count == 4, resource == "about", parts[3] == "attributions" {
                return .json(Self.attributions)
            }
            guard ["libraries", "home", "items", "playback", "watchlist", "search", "people"].contains(resource) else { return nil }
            guard let profile else { return .problem(409, "profile_required") }

            switch (method, parts.count, resource) {
            case ("GET", 3, "libraries"):
                let visible = self.visible(for: profile)
                return .json([
                    Library(id: Self.filmsID, name: "Films", kind: .movies, language: "en",
                            itemCount: visible.filter { $0.kind == .movie }.count),
                    Library(id: Self.seriesID, name: "Series", kind: .shows, language: "en",
                            itemCount: visible.filter { $0.kind == .show }.count),
                ])
            case ("GET", 3, "home"):
                return .json(home(for: profile))
            case ("GET", 3, "search"):
                return .json(search(query: query, profile: profile))
            case ("GET", 4, "people"):
                guard let page = person(id: parts[3], profile: profile) else { return .problem(404, "person_not_found") }
                return .json(page)
            case ("GET", 3, "items"):
                return .json(list(query: query, profile: profile))
            case ("GET", 4, "items"):
                guard let found = details[parts[3]], isVisible(found.item, profile) else { return .problem(404, "item_not_found") }
                var detail = enriched(found)
                detail.item = decorated(detail.item, profile)
                return .json(detail)
            case ("GET", 5, "items") where parts[4] == "children":
                guard let parent = items.first(where: { $0.id == parts[3] }), isVisible(parent, profile) else {
                    return .problem(404, "item_not_found")
                }
                return .json(children(of: parent.id, profile: profile))
            case ("PUT", 5, "items") where parts[4] == "progress":
                guard let update = try? JSONCoding.decoder().decode(ProgressUpdate.self, from: body) else {
                    return .problem(422, "validation_error")
                }
                return .json(record(itemID: parts[3], position: update.positionSeconds, completed: update.completed, profile: profile))
            case ("DELETE", 5, "items") where parts[4] == "progress":
                progress[profile.id]?[parts[3]] = nil
                return .empty
            case ("POST", 5, "items") where parts[4] == "watched":
                let targets = items.filter { $0.id == parts[3] || $0.parentId == parts[3] || $0.showId == parts[3] }
                    .filter { $0.kind.isPlayable }
                for target in targets {
                    _ = record(itemID: target.id, position: target.durationSeconds ?? 0, completed: true, profile: profile)
                }
                return .empty
            case ("GET", 3, "watchlist"):
                let listed = watchlist[profile.id] ?? [:]
                let mine = visible(for: profile).filter { listed[$0.id] != nil }
                    .sorted { listed[$0.id]! > listed[$1.id]! }
                return .json(Page(items: mine, nextCursor: nil))
            case (_, 4, "watchlist") where method == "PUT" || method == "DELETE":
                guard let item = items.first(where: { $0.id == parts[3] }), isVisible(item, profile) else {
                    return .problem(404, "item_not_found")
                }
                guard item.isListable else { return .problem(422, "item_not_listable") }
                if method == "PUT" {
                    if watchlist[profile.id, default: [:]][item.id] == nil { watchlist[profile.id, default: [:]][item.id] = Date() }
                } else {
                    watchlist[profile.id]?[item.id] = nil
                }
                return .empty
            case ("POST", 4, "playback") where parts[3] == "sessions":
                return startPlayback(body: body, profile: profile)
            case ("POST", 6, "playback") where parts[5] == "progress":
                guard let itemID = playback[parts[4]] else { return .problem(410, "playback_session_ended") }
                if let report = try? JSONCoding.decoder().decode(PlaybackReport.self, from: body) {
                    _ = record(itemID: itemID, position: report.positionSeconds, completed: nil, profile: profile)
                }
                return .empty
            case ("DELETE", 5, "playback"):
                playback[parts[4]] = nil
                return .empty
            default:
                return .problem(404, "not_found")
            }
        }

        private func isVisible(_ item: MediaItem, _ profile: Profile) -> Bool {
            guard profile.isChild || profile.maxAgeRating != nil else { return true }
            guard let rating = item.ageRating else { return !profile.isChild }
            return rating <= (profile.maxAgeRating ?? 99)
        }

        private func visible(for profile: Profile) -> [MediaItem] {
            items.filter { isVisible($0, profile) }.map { decorated($0, profile) }
        }

        private func decorated(_ item: MediaItem, _ profile: Profile) -> MediaItem {
            var item = item
            let mine = progress[profile.id] ?? [:]
            if item.isListable { item.onWatchlist = watchlist[profile.id]?[item.id] != nil }
            if item.kind.isPlayable {
                item.progress = mine[item.id]
            } else {
                let episodes = items.filter { ($0.parentId == item.id || $0.showId == item.id) && $0.kind.isPlayable }
                item.unwatchedCount = episodes.filter { mine[$0.id]?.completed != true }.count
            }
            return item
        }

        private func children(of id: String, profile: Profile) -> [MediaItem] {
            visible(for: profile).filter { $0.parentId == id }
                .sorted { ($0.seasonNumber ?? 0, $0.episodeNumber ?? 0) < ($1.seasonNumber ?? 0, $1.episodeNumber ?? 0) }
        }

        private func list(query: [URLQueryItem], profile: Profile) -> Page<MediaItem> {
            func value(_ name: String) -> String? { query.first { $0.name == name }?.value }
            let kinds = Set(query.filter { $0.name == "kind" }.compactMap { $0.value.flatMap(ItemKind.init(rawValue:)) })
            var result = visible(for: profile).filter { item in
                if let library = value("library_id"), item.libraryId != library { return false }
                if let parent = value("parent_id"), item.parentId != parent { return false }
                if !kinds.isEmpty, !kinds.contains(item.kind) { return false }
                if kinds.isEmpty, value("parent_id") == nil, ![.movie, .show, .video].contains(item.kind) { return false }
                if let q = value("q"), !item.title.localizedCaseInsensitiveContains(q) { return false }
                if let year = value("year").flatMap(Int.init), item.year != year { return false }
                if let genre = value("genre"), !(details[item.id]?.genres ?? []).contains(genre) { return false }
                return true
            }
            switch value("sort").flatMap(ItemSort.init(rawValue:)) ?? .title {
            case .title: result.sort { $0.title.localizedStandardCompare($1.title) == .orderedAscending }
            case .recentlyAdded: result.sort { ($0.addedAt ?? .distantPast) > ($1.addedAt ?? .distantPast) }
            case .year: result.sort { ($0.year ?? 0) > ($1.year ?? 0) }
            case .recentlyPlayed:
                result.sort { ($0.progress?.lastPlayedAt ?? .distantPast) > ($1.progress?.lastPlayedAt ?? .distantPast) }
            }
            return Page(items: result, nextCursor: nil)
        }

        // MARK: Search

        /// Invented people for the demo titles: film or show number, then name and role.
        private static let credits: [String: [(String, CreditRole)]] = [
            "f1": [("Ilse Marten", .director), ("Jonah Reyes", .cast), ("Mara Okafor", .cast)],
            "f2": [("Tomas Lind", .director), ("Mara Okafor", .cast), ("Petra Vale", .cast)],
            "f3": [("Ilse Marten", .director), ("Ben Asari", .cast)],
            "f4": [("Tomas Lind", .director), ("Jonah Reyes", .cast), ("Petra Vale", .cast)],
            "f5": [("Noor Haddad", .director), ("Ben Asari", .cast)],
            "f6": [("Ilse Marten", .director), ("Jonah Reyes", .cast)],
            "s1": [("Noor Haddad", .creator), ("Mara Okafor", .cast)],
            "s2": [("Kit Lorne", .creator), ("Ben Asari", .cast)],
        ]

        /// Parts the demo's actors play, by title and name.
        private static let characters: [String: String] = [
            "f1/Jonah Reyes": "Elias Brandt", "f1/Mara Okafor": "Archivist Wren",
            "f2/Mara Okafor": "June Halloway", "f2/Petra Vale": "Ada Fenn",
            "f3/Ben Asari": "Harbourmaster Pell",
            "f4/Jonah Reyes": "Night Porter", "f4/Petra Vale": "Mrs. Calder",
            "f5/Ben Asari": "Theo",
            "f6/Jonah Reyes": "The Usher",
            "s1/Mara Okafor": "Radio Operator Sela", "s2/Ben Asari": "Dr. Oren Vale",
        ]

        /// Taglines and ratings, as a metadata provider would add them.
        private static let extras: [String: (tagline: String?, ratings: [Rating])] = [
            "f1": ("Some films were never meant to be found.", [Rating(source: "tmdb", value: 7.4, votes: 1832), Rating(source: "imdb", value: 7.6, votes: 24_310)]),
            "f2": (nil, [Rating(source: "tmdb", value: 6.9, votes: 912)]),
            "f3": ("Everyone sails. Nobody remembers why.", [Rating(source: "tmdb", value: 7.1, votes: 540)]),
            "f4": ("Check out before the tide comes in.", [Rating(source: "tmdb", value: 6.6, votes: 2210), Rating(source: "imdb", value: 6.8, votes: 41_200)]),
            "f5": (nil, [Rating(source: "tmdb", value: 7.8, votes: 388)]),
            "f6": ("Every cinema has a door you never noticed.", [Rating(source: "tmdb", value: 7.2, votes: 1420)]),
            "s1": (nil, [Rating(source: "tvmaze", value: 8.1)]),
            "s2": (nil, [Rating(source: "tvmaze", value: 7.5)]),
        ]

        /// What a server with TMDB and TVmaze lists on its About screen.
        static let attributions = [
            Attribution(
                provider: "tmdb", text: "This product uses the TMDB API but is not endorsed or certified by TMDB.",
                url: "https://www.themoviedb.org"),
            Attribution(
                provider: "tvmaze", text: "Series information from TVmaze, licensed under CC BY-SA 4.0.",
                url: "https://www.tvmaze.com", license: "CC BY-SA 4.0"),
        ]

        static func personID(_ name: String) -> String {
            "demo-person-" + name.lowercased().replacingOccurrences(of: " ", with: "-")
        }

        /// A detail with the people, tagline, certification and ratings the demo knows.
        private func enriched(_ detail: MediaItemDetail) -> MediaItemDetail {
            var detail = detail
            guard let key = creditKey(detail.item) else { return detail }
            detail.people = (Self.credits[key] ?? []).map { name, role in
                Credit(id: Self.personID(name), name: name, role: role, character: Self.characters["\(key)/\(name)"])
            }
            if let extra = Self.extras[key] {
                detail.tagline = extra.tagline
                detail.ratings = extra.ratings
            }
            if detail.item.kind == .movie, let age = detail.item.ageRating { detail.certification = "FSK \(age)" }
            return detail
        }

        /// What the demo's "metadata provider" knows about titles that aren't in it.
        private static let elsewhere: [String: (title: String, year: Int, kind: ItemKind, genres: [String])] = [
            "inception": ("Inception", 2010, .movie, ["Mystery", "Thriller", "Adventure"]),
            "the shining": ("The Shining", 1980, .movie, ["Thriller", "Mystery"]),
            "dark": ("Dark", 2017, .show, ["Mystery", "Drama"]),
            "der lange flur": ("Der lange Flur", 2020, .movie, ["Mystery"]),
        ]

        /// Looked-up titles the demo library holds under another name.
        private static let sameTitle: [String: String] = ["der lange flur": "The Long Corridor"]

        private func creditKey(_ item: MediaItem) -> String? {
            guard let number = Int(item.id.suffix(12)) else { return nil }
            switch item.kind {
            case .movie: return "f\(number)"
            case .show: return "s\(number)"
            default: return nil
            }
        }

        /// `GET /people/{id}`: the person's visible films and series, newest first; nil when
        /// the profile may see none.
        private func person(id: String, profile: Profile) -> PersonPage? {
            var name: String?
            var credits: [PersonCredit] = []
            var counts: [CreditRole: Int] = [:]
            let titles = visible(for: profile).filter { [.movie, .show].contains($0.kind) }
                .sorted { ($0.year ?? 0, $1.title) > ($1.year ?? 0, $0.title) }
            for item in titles {
                guard let key = creditKey(item) else { continue }
                let mine = (Self.credits[key] ?? []).filter { Self.personID($0.0) == id }
                guard let first = mine.first else { continue }
                name = first.0
                let roles = mine.map(\.1)
                for role in roles { counts[role, default: 0] += 1 }
                credits.append(PersonCredit(
                    item: decorated(item, profile), roles: roles, character: Self.characters["\(key)/\(first.0)"]))
            }
            guard let name else { return nil }
            let knownFor = counts.max { ($0.value, $1.key.rawValue) < ($1.value, $0.key.rawValue) }?.key
            return PersonPage(id: id, name: name, knownFor: knownFor, items: credits)
        }

        private func search(query: [URLQueryItem], profile: Profile) -> SearchResults {
            let q = (query.first { $0.name == "q" }?.value ?? "").trimmingCharacters(in: .whitespaces)
            let suggest = query.contains { $0.name == "suggest" && $0.value == "true" }
            let titles = visible(for: profile).filter { [.movie, .show, .video].contains($0.kind) }
            let folded = q.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
            var results = SearchResults(q: q)
            results.items = titles.filter {
                $0.title.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil).contains(folded)
            }
            var people: [String: PersonMatch] = [:]
            for item in titles {
                for (name, role) in creditKey(item).flatMap({ Self.credits[$0] }) ?? []
                where name.localizedCaseInsensitiveContains(q) && q.count >= 2 {
                    let id = Self.personID(name)
                    var person = people[id] ?? PersonMatch(id: id, name: name, knownFor: role, itemCount: 0)
                    person.items.append(item)
                    person.itemCount = person.items.count
                    if role != .cast { person.knownFor = role }
                    people[id] = person
                }
            }
            results.people = people.values.sorted { ($0.itemCount ?? 0, $1.name) > ($1.itemCount ?? 0, $0.name) }
            if let years = SearchQuery.years(in: q) {
                let found = titles.filter { years.contains($0.year ?? 0) }.sorted { ($0.year ?? 0) > ($1.year ?? 0) }
                results.year = YearMatch(from: years.lowerBound, to: years.upperBound, items: found)
            }
            let genres = Set(titles.flatMap { details[$0.id]?.genres ?? [] })
            if let genre = genres.first(where: { $0.caseInsensitiveCompare(q) == .orderedSame }) {
                results.genre = GenreMatch(name: genre, items: titles.filter { details[$0.id]?.genres.contains(genre) == true })
            }
            guard results.items.count < 3, results.year == nil, results.genre == nil, results.people.isEmpty, q.count >= 3
            else { return results }
            if suggest, let known = Self.elsewhere[folded] {
                let here = Self.sameTitle[folded].flatMap { name in titles.first { $0.title == name } }
                let scored = titles.compactMap { item -> (MediaItem, Double, [Suggestion.Because])? in
                    if item.id == here?.id { return (item, .infinity, [Suggestion.Because(kind: .sameTitle)]) }
                    let shared = (details[item.id]?.genres ?? []).filter(known.genres.contains)
                    var score = Double(shared.count)
                    if let year = item.year, abs(year - known.year) <= 5 { score += 0.5 }
                    guard score >= 1 else { return nil }
                    return (item, score, shared.prefix(2).map { Suggestion.Because(kind: .genre, name: $0) })
                }
                .sorted { ($0.1, $1.0.title) > ($1.1, $0.0.title) }
                results.suggestions = Suggestions(
                    lookedUp: .init(title: known.title, year: known.year, kind: known.kind, provider: "demo"),
                    items: scored.prefix(12).map { Suggestion(item: $0.0, because: $0.2) })
            } else {
                let found = Set(results.items.map(\.id))
                let close = titles.filter { item in
                    guard !found.contains(item.id) else { return false }
                    let title = item.title.lowercased()
                    return Self.distance(title, folded) <= 3
                        || title.split(separator: " ").contains { Self.distance(String($0), folded) <= 2 && folded.count >= 4 }
                }
                results.suggestions = Suggestions(items: close.map { Suggestion(item: $0, because: [.init(kind: .spelling)]) })
            }
            return results
        }

        /// Edit distance, for "Did you mean".
        static func distance(_ a: String, _ b: String) -> Int {
            let a = Array(a), b = Array(b)
            guard !a.isEmpty else { return b.count }
            guard !b.isEmpty else { return a.count }
            var row = Array(0...b.count)
            for i in 1...a.count {
                var previous = row[0]
                row[0] = i
                for j in 1...b.count {
                    let current = row[j]
                    row[j] = a[i - 1] == b[j - 1] ? previous : min(previous, row[j - 1], row[j]) + 1
                    previous = current
                }
            }
            return row[b.count]
        }

        private func home(for profile: Profile) -> Home {
            let mine = visible(for: profile)
            let started = mine.filter { $0.resumeSeconds != nil }
                .sorted { ($0.progress?.lastPlayedAt ?? .distantPast) > ($1.progress?.lastPlayedAt ?? .distantPast) }
            // Next up: the episode after the last finished one, in shows not already continued.
            var next: [MediaItem] = []
            for show in mine where show.kind == .show {
                let episodes = mine.filter { $0.showId == show.id && $0.kind == .episode }
                    .sorted { ($0.seasonNumber ?? 0, $0.episodeNumber ?? 0) < ($1.seasonNumber ?? 0, $1.episodeNumber ?? 0) }
                guard let last = episodes.lastIndex(where: { $0.isWatched }), last + 1 < episodes.count else { continue }
                let candidate = episodes[last + 1]
                if !started.contains(where: { $0.showId == show.id }) { next.append(candidate) }
            }
            var recent: [String: [MediaItem]] = [:]
            for library in [Self.filmsID, Self.seriesID] {
                recent[library] = mine.filter { $0.libraryId == library && [.movie, .episode].contains($0.kind) }
                    .sorted { ($0.addedAt ?? .distantPast) > ($1.addedAt ?? .distantPast) }
                    .prefix(12).map { $0 }
            }
            return Home(continueWatching: started, nextUp: next, recentlyAdded: recent)
        }

        private mutating func record(itemID: String, position: Double, completed: Bool?, profile: Profile) -> WatchProgress {
            let duration = items.first { $0.id == itemID }?.durationSeconds ?? .infinity
            let done = completed ?? (position >= duration * 0.95 || duration - position <= 180)
            let previous = progress[profile.id]?[itemID]
            let value = WatchProgress(
                positionSeconds: done ? 0 : position, completed: done,
                playCount: (previous?.playCount ?? 0) + (done && previous?.completed != true ? 1 : 0), lastPlayedAt: Date())
            progress[profile.id, default: [:]][itemID] = value
            return value
        }

        private mutating func startPlayback(body: Data, profile: Profile) -> Answer {
            guard let request = try? JSONCoding.decoder().decode(PlaybackSessionRequest.self, from: body) else {
                return .problem(422, "validation_error")
            }
            guard let detail = details[request.itemId], detail.item.kind.isPlayable, isVisible(detail.item, profile),
                let version = detail.versions.first
            else { return .problem(404, "item_not_found") }
            if version.container != "mp4", !prepared.contains(detail.id) {
                prepared.insert(detail.id)
                return .problem(503, "playback_preparing", retryAfter: 1)
            }
            // Like Core: the replaced session ends only when the new one starts.
            if let replaced = request.replaces { playback[replaced] = nil }
            guard playback.count < 5 else { return .problem(429, "playback_session_limit") }
            counter += 1
            let id = String(format: "0193a1b2-p1a7-7000-8000-%012d", counter).replacingOccurrences(of: "p1a7", with: "b1a7")
            playback[id] = detail.id
            let direct = version.container == "mp4"
            let base = "/api/v1/stream/\(id)/fhp_demo\(counter)"
            let session = PlaybackSession(
                id: id, itemId: detail.id, versionId: version.id, mode: direct ? .directPlay : .remux,
                delivery: direct ? .file : .hls, url: StreamPath(direct ? "\(base)/file.mp4" : "\(base)/master.m3u8"),
                subtitles: version.subtitles.compactMap { subtitle in
                    guard let index = subtitle.index else { return nil }
                    return PlaybackSubtitle(
                        index: index, language: subtitle.language, name: nil, forced: subtitle.forced, format: "webvtt",
                        url: StreamPath("\(base)/subtitles/\(index).vtt"))
                },
                durationSeconds: detail.item.durationSeconds, startSeconds: request.startSeconds,
                reasons: direct ? [] : [PlaybackReason(code: "container_unsupported", streamIndex: nil, message: "Matroska isn't played directly.")],
                expiresAt: Date().addingTimeInterval(4 * 3600),
                decision: Self.decision(for: request.request, version: version))
            return .json(session)
        }

        /// Which audio track and subtitle the server would play, chosen as Core does: the
        /// asked track, else the first track in a wished language, else the default one.
        static func decision(for choices: PlaybackChoices, version: MediaVersion) -> PlaybackDecisionInfo {
            let audio =
                choices.audioStreamIndex.flatMap { index in version.audio.first { $0.index == index } }
                ?? choices.audioLanguages.lazy.compactMap { language in version.audio.first { $0.language == language } }.first
                ?? version.audio.first { $0.default } ?? version.audio.first
            let subtitle = choices.subtitleStreamIndex.flatMap { index in version.subtitles.first { $0.index == index } }
            return PlaybackDecisionInfo(
                audio: audio.map { .init(streamIndex: $0.index) },
                subtitle: subtitle.flatMap { subtitle in
                    subtitle.index.map { .init(streamIndex: $0, delivery: subtitle.text ? "external" : "burn_in") }
                })
        }
    }
#endif
