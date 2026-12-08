import Foundation

/// `GET /search`: titles, people, a year or decade, a genre, and suggestions when the title
/// isn't on the server (contract `handoff/apple/contracts/search.md`). Every list only holds
/// what the active profile may open.
public struct SearchResults: Codable, Sendable, Equatable {
    public var q: String
    public var items: [MediaItem]
    public var people: [PersonMatch]
    public var year: YearMatch?
    public var genre: GenreMatch?
    public var suggestions: Suggestions?

    public init(
        q: String, items: [MediaItem] = [], people: [PersonMatch] = [], year: YearMatch? = nil,
        genre: GenreMatch? = nil, suggestions: Suggestions? = nil
    ) {
        self.q = q
        self.items = items
        self.people = people
        self.year = year
        self.genre = genre
        self.suggestions = suggestions
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        q = try container.decodeIfPresent(String.self, forKey: .q) ?? ""
        items = try container.decodeIfPresent([MediaItem].self, forKey: .items) ?? []
        people = try container.decodeIfPresent([PersonMatch].self, forKey: .people) ?? []
        year = try container.decodeIfPresent(YearMatch.self, forKey: .year)
        genre = try container.decodeIfPresent(GenreMatch.self, forKey: .genre)
        suggestions = try container.decodeIfPresent(Suggestions.self, forKey: .suggestions)
    }

    /// Nothing found and nothing to suggest.
    public var isEmpty: Bool {
        items.isEmpty && people.isEmpty && (year?.items.isEmpty ?? true) && (genre?.items.isEmpty ?? true)
            && (suggestions?.items.isEmpty ?? true)
    }
}

/// What a person did on a film or series.
public enum CreditRole: String, Codable, Sendable, Equatable {
    case cast
    case director
    case writer
    case creator
    case unknown

    public init(from decoder: any Decoder) throws {
        let value = try decoder.singleValueContainer().decode(String.self)
        self = CreditRole(rawValue: value) ?? .unknown
    }
}

/// A person in search results (up to 12 of their titles), or with every title and their
/// roles once their page (`GET /people/{id}`) has loaded.
public struct PersonMatch: Codable, Sendable, Equatable, Identifiable, Hashable {
    public var id: String
    public var name: String
    /// Portrait path on the server (like artwork: bearer header, cache by URL).
    public var image: String?
    public var knownFor: CreditRole?
    public var itemCount: Int?
    public var items: [MediaItem]
    /// From the person's page: what they did on each title. nil for a search result.
    public var credits: [PersonCredit]?

    public init(
        id: String, name: String, image: String? = nil, knownFor: CreditRole? = nil, itemCount: Int? = nil,
        items: [MediaItem] = [], credits: [PersonCredit]? = nil
    ) {
        self.id = id
        self.name = name
        self.image = image
        self.knownFor = knownFor
        self.itemCount = itemCount
        self.items = items
        self.credits = credits
    }

    /// The person's page as the apps show it.
    public init(page: PersonPage) {
        self.init(
            id: page.id, name: page.name, image: page.image, knownFor: page.knownFor, itemCount: page.items.count,
            items: page.items.map(\.item), credits: page.items)
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(String.self, forKey: .id)
        name = try container.decode(String.self, forKey: .name)
        image = try container.decodeIfPresent(String.self, forKey: .image)
        knownFor = try container.decodeIfPresent(CreditRole.self, forKey: .knownFor)
        itemCount = try container.decodeIfPresent(Int.self, forKey: .itemCount)
        items = try container.decodeIfPresent([MediaItem].self, forKey: .items) ?? []
        credits = nil
    }

    enum CodingKeys: String, CodingKey { case id, name, image, knownFor, itemCount, items }

    public func hash(into hasher: inout Hasher) { hasher.combine(id) }

    /// The person's titles by what they did, the role they're known for first. Writing
    /// credits leave out titles already listed as directed or created. Without roles (a
    /// search result) one section with every title.
    public var roleSections: [RoleSection] {
        guard let credits, credits.contains(where: { !$0.roles.isEmpty }) else {
            return items.isEmpty ? [] : [RoleSection(role: nil, items: items)]
        }
        var order: [CreditRole] = [.director, .creator, .writer, .cast]
        if let knownFor, let index = order.firstIndex(of: knownFor) { order.insert(order.remove(at: index), at: 0) }
        var behindTheCamera = Set<String>()
        var sections: [RoleSection] = []
        for role in order {
            var found = credits.filter { $0.roles.contains(role) }.map(\.item)
            if role == .writer { found.removeAll { behindTheCamera.contains($0.id) } }
            if role == .director || role == .creator { behindTheCamera.formUnion(found.map(\.id)) }
            if !found.isEmpty { sections.append(RoleSection(role: role, items: found)) }
        }
        let credited = Set(sections.flatMap { $0.items.map(\.id) })
        let rest = credits.map(\.item).filter { !credited.contains($0.id) }
        if !rest.isEmpty { sections.append(RoleSection(role: nil, items: rest)) }
        return sections
    }

    /// The character played on `itemID`, from the person's page.
    public func character(on itemID: String) -> String? {
        credits?.first { $0.item.id == itemID }?.character
    }

    public struct RoleSection: Sendable, Equatable, Identifiable {
        /// nil: titles without a known role.
        public var role: CreditRole?
        public var items: [MediaItem]
        public var id: String { role?.rawValue ?? "other" }

        public init(role: CreditRole?, items: [MediaItem]) {
            self.role = role
            self.items = items
        }
    }
}

/// `GET /people/{id}`: every title of a person the profile may see, newest first.
public struct PersonPage: Codable, Sendable, Equatable {
    public var id: String
    public var name: String
    public var image: String?
    public var knownFor: CreditRole?
    public var items: [PersonCredit]

    public init(id: String, name: String, image: String? = nil, knownFor: CreditRole? = nil, items: [PersonCredit]) {
        self.id = id
        self.name = name
        self.image = image
        self.knownFor = knownFor
        self.items = items
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(String.self, forKey: .id)
        name = try container.decode(String.self, forKey: .name)
        image = try container.decodeIfPresent(String.self, forKey: .image)
        knownFor = try container.decodeIfPresent(CreditRole.self, forKey: .knownFor)
        items = try container.decodeIfPresent([PersonCredit].self, forKey: .items) ?? []
    }
}

/// A title on a person's page; an episode credit counts for its show.
public struct PersonCredit: Codable, Sendable, Equatable {
    public var item: MediaItem
    public var roles: [CreditRole]
    public var character: String?

    public init(item: MediaItem, roles: [CreditRole], character: String? = nil) {
        self.item = item
        self.roles = roles
        self.character = character
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        item = try container.decode(MediaItem.self, forKey: .item)
        roles = try container.decodeIfPresent([CreditRole].self, forKey: .roles) ?? []
        character = try container.decodeIfPresent(String.self, forKey: .character)
    }
}

/// A year (`1999`) or a decade (`90s`, `90er`).
public struct YearMatch: Codable, Sendable, Equatable {
    public var from: Int
    public var to: Int
    public var items: [MediaItem]

    public init(from: Int, to: Int, items: [MediaItem]) {
        self.from = from
        self.to = to
        self.items = items
    }
}

public struct GenreMatch: Codable, Sendable, Equatable {
    public var name: String
    public var items: [MediaItem]

    public init(name: String, items: [MediaItem]) {
        self.name = name
        self.items = items
    }
}

/// Library titles like the one searched for, when it isn't on the server.
public struct Suggestions: Codable, Sendable, Equatable {
    /// The title the server found at its metadata provider; nil means suggestions by spelling.
    public var lookedUp: LookedUp?
    public var items: [Suggestion]

    public init(lookedUp: LookedUp? = nil, items: [Suggestion]) {
        self.lookedUp = lookedUp
        self.items = items
    }

    public struct LookedUp: Codable, Sendable, Equatable {
        public var title: String
        public var year: Int?
        public var kind: ItemKind?
        public var provider: String?

        public init(title: String, year: Int? = nil, kind: ItemKind? = nil, provider: String? = nil) {
            self.title = title
            self.year = year
            self.kind = kind
            self.provider = provider
        }
    }
}

public struct Suggestion: Codable, Sendable, Equatable, Identifiable {
    public var item: MediaItem
    public var because: [Because]
    public var id: String { item.id }

    public init(item: MediaItem, because: [Because]) {
        self.item = item
        self.because = because
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        item = try container.decode(MediaItem.self, forKey: .item)
        because = try container.decodeIfPresent([Because].self, forKey: .because) ?? []
    }

    enum CodingKeys: String, CodingKey { case item, because }

    /// Why a title is suggested.
    public struct Because: Codable, Sendable, Equatable {
        public enum Kind: String, Codable, Sendable {
            /// The looked-up title is in the library under another name ("Der Pate" for "The Godfather").
            case sameTitle = "same_title"
            case person, genre, year, keyword, spelling, unknown

            public init(from decoder: any Decoder) throws {
                let value = try decoder.singleValueContainer().decode(String.self)
                self = Kind(rawValue: value) ?? .unknown
            }
        }

        public var kind: Kind
        public var role: CreditRole?
        public var name: String?

        public init(kind: Kind, role: CreditRole? = nil, name: String? = nil) {
            self.kind = kind
            self.role = role
            self.name = name
        }

        /// "Same director: Christopher Nolan", "With Anna Berg", "Also Drama".
        public var text: String? { text(year: nil) }

        /// Like `text`, with the suggested item's year for a year reason that names none.
        public func text(year: Int?) -> String? {
            switch kind {
            case .person:
                guard let name else { return nil }
                switch role {
                case .director: return Words.text("Same director: %@", name)
                case .writer: return Words.text("Same writer: %@", name)
                case .creator: return Words.text("Same creator: %@", name)
                default: return Words.text("With %@", name)
                }
            case .genre: return name.map { Words.text("Also %@", $0) }
            case .year: return (name ?? year.map(String.init)).map { Words.text("Also from %@", $0) }
            case .keyword: return name.map { Words.text("Also about %@", $0) }
            case .sameTitle, .spelling, .unknown: return nil
            }
        }
    }
}

/// What a typed search means before the server answers.
public enum SearchQuery {
    /// A year (`1999`) or a decade (`1990s`, `90s`, `'90s`, `90er`, `1990er`), else nil.
    public static func years(in text: String, now: Date = Date()) -> ClosedRange<Int>? {
        var value = text.trimmingCharacters(in: .whitespaces).lowercased()
        value = value.replacingOccurrences(of: "\u{2019}", with: "'")
        if value.hasPrefix("'") { value.removeFirst() }
        let current = Calendar(identifier: .gregorian).component(.year, from: now)
        if value.count == 4, let year = Int(value), (1880...(current + 1)).contains(year) {
            return year...year
        }
        for suffix in ["'s", "s", "er"] where value.hasSuffix(suffix) {
            let digits = String(value.dropLast(suffix.count))
            guard digits.allSatisfy(\.isASCII), let number = Int(digits), number % 10 == 0 else { continue }
            let start: Int
            switch digits.count {
            case 2: start = number >= 30 ? 1900 + number : 2000 + number
            case 4: start = number
            default: continue
            }
            guard (1880...current).contains(start) else { continue }
            return start...(start + 9)
        }
        return nil
    }
}

/// The search screen's sections, in the order the apps show them.
public struct SearchSection: Sendable, Equatable, Identifiable {
    public enum ID: String, Sendable {
        case sameTitle, items, year, genre, suggestions
    }

    public var id: ID
    public var title: String
    /// A second line, such as "Not on this server".
    public var detail: String?
    public var items: [MediaItem]
    /// A line under a card, by item id ("Same director: …").
    public var captions: [String: String]

    public init(id: ID, title: String, detail: String? = nil, items: [MediaItem], captions: [String: String] = [:]) {
        self.id = id
        self.title = title
        self.detail = detail
        self.items = items
        self.captions = captions
    }
}

extension SearchResults {
    public var sections: [SearchSection] {
        var sections: [SearchSection] = []
        if let year, !year.items.isEmpty {
            let title =
                year.from == year.to
                ? Words.text("From %@", String(year.from)) : Words.text("From the %@s", String(year.from))
            sections.append(SearchSection(id: .year, title: title, items: year.items))
        }
        if let genre, !genre.items.isEmpty {
            sections.append(SearchSection(id: .genre, title: genre.name, items: genre.items))
        }
        if !items.isEmpty {
            let title = sections.isEmpty ? Words.text("Films and series") : Words.text("Titles with \u{201C}%@\u{201D}", q)
            sections.insert(SearchSection(id: .items, title: title, items: items), at: 0)
        }
        if let suggestions, !suggestions.items.isEmpty {
            let isSameTitle = { (suggestion: Suggestion) in suggestion.because.contains { $0.kind == .sameTitle } }
            let same = suggestions.items.filter(isSameTitle)
            let close = suggestions.items.filter { !isSameTitle($0) }
            let captions = Dictionary(
                close.compactMap { suggestion in
                    suggestion.because.lazy.compactMap { $0.text(year: suggestion.item.year) }.first
                        .map { (suggestion.item.id, $0) }
                }, uniquingKeysWith: { first, _ in first })
            if let lookedUp = suggestions.lookedUp {
                let year = lookedUp.year.map { " (\($0))" } ?? ""
                if let here = same.first {
                    let title = same.count == 1 ? Words.text("On this server as %@", here.item.title) : Words.text("On this server")
                    sections.insert(SearchSection(
                        id: .sameTitle, title: title, detail: Words.text("%@%@ has another title here.", lookedUp.title, year),
                        items: same.map(\.item)), at: 0)
                }
                if !close.isEmpty {
                    sections.append(SearchSection(
                        id: .suggestions, title: Words.text("Like %@", lookedUp.title),
                        detail: same.isEmpty ? Words.text("%@%@ isn't on this server. These are close.", lookedUp.title, year) : nil,
                        items: close.map(\.item), captions: captions))
                }
            } else {
                sections.append(SearchSection(
                    id: .suggestions, title: Words.text("Did you mean"), items: suggestions.items.map(\.item), captions: captions))
            }
        }
        return sections
    }
}
