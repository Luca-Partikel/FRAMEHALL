import FramehallKit
import Foundation
import TVServices

/// The Top Shelf above FRAMEHALL on the Apple TV Home Screen: the films and episodes the
/// profile is in the middle of, its next episodes and "My List", one at a time in the
/// full-width carousel. It reads what the app saved last and never talks to the server;
/// with nothing saved the system shows the app's static Top Shelf image.
final class ContentProvider: TVTopShelfContentProvider {
    override nonisolated(nonsending) func loadTopShelfContent() async -> (any TVTopShelfContent)? {
        guard let store = TopShelfStore.shared(), let snapshot = store.read(),
            let hall = store.hall(double: false), let hallDouble = store.hall(double: true)
        else { return nil }
        let items = snapshot.items.map { entry in
            let item = TVTopShelfCarouselItem(identifier: entry.id)
            item.contextTitle = entry.context
            item.title = entry.title
            item.summary = entry.summary
            item.genre = entry.genre
            if let duration = entry.durationSeconds, duration > 0 { item.duration = duration }
            if let year = entry.year {
                item.creationDate = Calendar(identifier: .gregorian).date(from: DateComponents(year: year, month: 1, day: 1))
            }
            let picture = store.image(for: entry.id)
            item.setImageURL(picture ?? hall, for: .screenScale1x)
            item.setImageURL(picture ?? hallDouble, for: .screenScale2x)
            item.playAction = TVTopShelfAction(url: entry.playLink.url)
            item.displayAction = TVTopShelfAction(url: entry.openLink.url)
            return item
        }
        guard !items.isEmpty else { return nil }
        return TVTopShelfCarouselContent(style: .details, items: items)
    }
}
