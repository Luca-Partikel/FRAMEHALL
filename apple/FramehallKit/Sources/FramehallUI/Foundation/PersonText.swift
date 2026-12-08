#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import Foundation

    /// Words for people in search and on their pages.
    public enum PersonText {
        /// "IM" for "Ilse Marten": the portrait until servers send pictures.
        public static func initials(_ name: String) -> String {
            let words = name.split(separator: " ").filter { $0.first?.isLetter == true }
            let letters = [words.first, words.count > 1 ? words.last : nil].compactMap { $0?.first }
            return String(letters).uppercased()
        }

        public static func role(_ person: PersonMatch) -> String {
            switch person.knownFor {
            case .director: String(localized: "Director")
            case .writer: String(localized: "Writer")
            case .creator: String(localized: "Creator")
            case .cast: String(localized: "Actor")
            case .unknown, nil: String(localized: "Person")
            }
        }

        /// A section of a person's page: what they did on its titles.
        public static func sectionTitle(_ role: CreditRole?) -> String {
            switch role {
            case .director: String(localized: "Directed")
            case .creator: String(localized: "Created")
            case .writer: String(localized: "Written")
            case .cast: String(localized: "Acting")
            case .unknown, nil: String(localized: "On this server")
            }
        }

        /// "as Elias Brandt" under each cover whose character the page names.
        public static func characters(_ person: PersonMatch, _ items: [MediaItem]) -> [String: String] {
            Dictionary(
                items.compactMap { item in person.character(on: item.id).map { (item.id, String(localized: "as \($0)")) } },
                uniquingKeysWith: { first, _ in first })
        }

        /// "Director · 3 films and series on this server".
        public static func summary(_ person: PersonMatch) -> String {
            let count = person.itemCount ?? person.items.count
            let titles = String(localized: "\(count) films and series on this server")
            return "\(role(person)) · \(titles)"
        }
    }
#endif
