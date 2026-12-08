import Foundation

/// Chooses the films and series for the home screen's hero when the server doesn't
/// (`Home.featured` is nil). Only what the profile may see reaches it, because it only uses
/// the profile's own home rows and list.
///
/// The order is the same all day for a profile, so the hero doesn't jump on every refresh,
/// and changes from one day to the next.
public enum FeaturedPicker {
    public struct Candidate: Equatable, Sendable {
        /// A film, video or series id (episodes are replaced by their series).
        public var itemID: String
        public var reason: FeaturedItem.Reason

        public init(itemID: String, reason: FeaturedItem.Reason) {
            self.itemID = itemID
            self.reason = reason
        }
    }

    /// Per profile and UTC day, like the server's own choice.
    public static func seed(profileID: String, date: Date) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        let day = calendar.dateComponents([.year, .month, .day], from: date)
        return "\(profileID)|\(day.year ?? 0)-\(day.month ?? 0)-\(day.day ?? 0)"
    }

    public static func candidates(home: Home, watchlist: [MediaItem] = [], seed: String, limit: Int = 5) -> [Candidate] {
        /// The film itself, or the series of an episode or season.
        func target(_ item: MediaItem) -> String? {
            switch item.kind {
            case .movie, .video, .show: item.id
            case .episode, .season: item.showId
            default: nil
            }
        }
        func untouched(_ item: MediaItem) -> Bool { item.progress == nil && !item.isWatched }

        let recent = home.recentlyAdded.values.joined()
            .sorted { ($0.addedAt ?? .distantPast) > ($1.addedAt ?? .distantPast) }
        // A series counts as new only while none of its episodes has been started.
        let startedShows = Set((home.continueWatching + home.nextUp).compactMap(\.showId))
        let new = recent.filter { untouched($0) && !(target($0).map(startedShows.contains) ?? true) }
            .compactMap { target($0) }
        let listed = watchlist.filter { $0.isListable && untouched($0) }.map(\.id)
        let resume = home.continueWatching.compactMap { target($0) }
        let next = home.nextUp.compactMap { target($0) }
        let picks = recent.filter(untouched).compactMap { target($0) }
            .sorted { hash("\(seed)|\($0)") < hash("\(seed)|\($1)") }

        // Take turns, so a day with many new films still shows the list and a series to go on with.
        var queues: [(FeaturedItem.Reason, [String])] = [(.new, new), (.watchlist, listed), (.nextUp, next), (.resume, resume)]
        let start = Int(hash(seed) % UInt64(queues.count))
        queues = Array(queues[start...] + queues[..<start])
        var result: [Candidate] = []
        var seen = Set<String>()
        func add(_ id: String, _ reason: FeaturedItem.Reason) {
            guard result.count < limit, seen.insert(id).inserted else { return }
            result.append(Candidate(itemID: id, reason: reason))
        }
        var round = 0
        while result.count < limit, queues.contains(where: { round < $0.1.count }) {
            for (reason, ids) in queues where round < ids.count { add(ids[round], reason) }
            round += 1
        }
        for id in picks { add(id, .pick) }
        return result
    }

    /// FNV-1a, so the order doesn't depend on Swift's per-launch hash seed.
    static func hash(_ text: String) -> UInt64 {
        var value: UInt64 = 0xcbf2_9ce4_8422_2325
        for byte in text.utf8 {
            value ^= UInt64(byte)
            value = value &* 0x0000_0100_0000_01b3
        }
        return value
    }
}
