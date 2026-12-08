import FramehallKit
import FramehallUI
import Foundation
import Observation
import TVServices
import UIKit

/// Saves what the Top Shelf shows for the active profile into the shared app group and
/// tells the system. Anyone in the room sees the shelf, so a profile with a PIN never
/// appears there and any other profile can turn it off; the shelf then shows the static
/// image, as it does after signing out.
@MainActor
final class TopShelfPublisher {
    static let shared = TopShelfPublisher()

    private let store = TopShelfStore.shared()
    private var saved: TopShelfSnapshot?
    /// The latest shelf home asked for, to publish it again when the setting is turned on.
    private var requested: TopShelfSnapshot?
    /// The artwork path each saved picture came from, to fetch a picture only when it changes.
    private var pictures: [String: String] = [:]

    /// Per profile, and per Apple TV user (their own defaults).
    private static func hiddenKey(_ profileID: String) -> String { "framehall.topShelf.hidden.\(profileID)" }

    static func isShown(for profile: Profile) -> Bool {
        !profile.hasPin && !UserDefaults.standard.bool(forKey: hiddenKey(profile.id))
    }

    /// Shows the shelf for the active profile, or clears it when the profile stays off it.
    func update(_ snapshot: TopShelfSnapshot, profile: Profile, model: AppModel) async {
        requested = snapshot
        guard Self.isShown(for: profile) else { return clear() }
        await publish(snapshot, model: model)
    }

    func setShown(_ shown: Bool, for profile: Profile, model: AppModel) async {
        UserDefaults.standard.set(!shown, forKey: Self.hiddenKey(profile.id))
        if let requested {
            await update(requested, profile: profile, model: model)
        } else if !shown {
            clear()
        }
    }

    private func publish(_ snapshot: TopShelfSnapshot, model: AppModel) async {
        guard let store, snapshot != saved else { return }
        guard !snapshot.items.isEmpty else { return clear() }
        var images: [String: Data] = [:]
        for entry in snapshot.items {
            guard let path = entry.artwork else { continue }
            if pictures[entry.id] == path, store.image(for: entry.id) != nil { continue }
            // 1920 wide fills the 1x shelf; the 2x shelf scales it.
            // Saved as a JPEG of known size whatever the server sent (WebP, huge PNGs: AP-8).
            guard let raw = try? await model.artwork(path, width: 1920),
                let picture = await ImageDecoding.decode(raw, maxPixelSize: 1920),
                let data = picture.jpegData(compressionQuality: 0.85),
                let name = TopShelfStore.imageName(for: entry.id, data: data)
            else { continue }
            images[name] = data
            pictures[entry.id] = path
        }
        guard !Task.isCancelled else { return }
        do {
            try store.write(snapshot, images: images, hall: store.hall(double: true) == nil ? Self.hall() : nil)
            saved = snapshot
            TVTopShelfContentProvider.topShelfContentDidChange()
        } catch {
            // The shelf keeps what it showed; the next home refresh tries again.
        }
    }

    func clear() {
        guard let store, saved != nil || store.read() != nil else { return }
        store.clear()
        saved = nil
        pictures = [:]
        TVTopShelfContentProvider.topShelfContentDidChange()
    }

    /// The hall for items without artwork, 16:9 at 1920 and 3840 wide.
    private static func hall() -> (standard: Data, double: Data)? {
        func file(_ name: String) -> Data? {
            Bundle.main.url(forResource: name, withExtension: "jpg").flatMap { try? Data(contentsOf: $0) }
        }
        guard let standard = file("TopShelfHall-1x"), let double = file("TopShelfHall-2x") else { return nil }
        return (standard, double)
    }
}

/// A Top Shelf link waiting for the home screen: it opens once a profile is chosen.
@MainActor
@Observable
final class LinkInbox {
    var pending: FramehallLink?
}
