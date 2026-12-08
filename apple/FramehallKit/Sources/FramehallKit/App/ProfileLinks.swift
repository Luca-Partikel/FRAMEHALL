import Foundation
import Synchronization

/// The profile each Apple TV user opens, like the big streaming apps do: the person who
/// switches to their Apple TV user lands in their own profile, or on its PIN pad when it
/// has one. Kept where the system separates data per Apple TV user (the app's
/// preferences), so the store itself only knows "the current person".
public protocol ProfileLinkStore: Sendable {
    /// False when the person turned it off; nothing is remembered then.
    var isEnabled: Bool { get }
    func setEnabled(_ enabled: Bool)
    func profileID(server: String, user: String) -> String?
    func link(_ profileID: String?, server: String, user: String)
}

/// Links in `UserDefaults.standard`, which tvOS keeps per Apple TV user once the app runs
/// as the current user.
public final class DefaultsProfileLinks: ProfileLinkStore, @unchecked Sendable {
    // UserDefaults is documented as thread-safe.
    private let defaults: UserDefaults
    private let prefix: String

    public init(defaults: UserDefaults = .standard, prefix: String = "framehall.profileLink") {
        self.defaults = defaults
        self.prefix = prefix
    }

    public var isEnabled: Bool { !defaults.bool(forKey: "\(prefix).off") }

    public func setEnabled(_ enabled: Bool) {
        defaults.set(!enabled, forKey: "\(prefix).off")
        if !enabled {
            for key in defaults.dictionaryRepresentation().keys where key.hasPrefix("\(prefix).") && key != "\(prefix).off" {
                defaults.removeObject(forKey: key)
            }
        }
    }

    public func profileID(server: String, user: String) -> String? {
        guard isEnabled else { return nil }
        return defaults.string(forKey: key(server: server, user: user))
    }

    public func link(_ profileID: String?, server: String, user: String) {
        guard isEnabled || profileID == nil else { return }
        defaults.set(profileID, forKey: key(server: server, user: user))
    }

    private func key(server: String, user: String) -> String { "\(prefix).\(server).\(user)" }
}

public final class InMemoryProfileLinks: ProfileLinkStore {
    private struct State {
        var enabled = true
        var links: [String: String] = [:]
    }

    private let state = Mutex(State())

    public init() {}

    public var isEnabled: Bool { state.withLock { $0.enabled } }

    public func setEnabled(_ enabled: Bool) {
        state.withLock { state in
            state.enabled = enabled
            if !enabled { state.links = [:] }
        }
    }

    public func profileID(server: String, user: String) -> String? {
        state.withLock { $0.enabled ? $0.links["\(server)|\(user)"] : nil }
    }

    public func link(_ profileID: String?, server: String, user: String) {
        state.withLock { state in
            guard state.enabled || profileID == nil else { return }
            state.links["\(server)|\(user)"] = profileID
        }
    }
}
