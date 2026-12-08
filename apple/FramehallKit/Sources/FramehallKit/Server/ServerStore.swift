import Foundation
import Synchronization

/// A server this device has connected to. Nothing in here is secret: tokens live in the
/// Keychain under `id`, certificates are public.
public struct ServerRecord: Codable, Sendable, Equatable, Identifiable {
    /// Local id, also the Keychain account of the server's credentials.
    public var id: String
    public var address: ServerAddress
    public var name: String
    public var version: String
    /// The certificate the user confirmed (pinned) for this server. Kept in the Keychain by
    /// `ServerTrustPolicy`, not with the record; filled in when the record is loaded.
    public var trustedCertificate: ServerCertificate?
    /// Prefills the sign-in form. Never the password.
    public var lastUsername: String?
    public var lastUsedAt: Date

    public init(
        id: String = UUID().uuidString, address: ServerAddress, name: String, version: String,
        trustedCertificate: ServerCertificate? = nil, lastUsername: String? = nil, lastUsedAt: Date = Date()
    ) {
        self.id = id
        self.address = address
        self.name = name
        self.version = version
        self.trustedCertificate = trustedCertificate
        self.lastUsername = lastUsername
        self.lastUsedAt = lastUsedAt
    }

    enum CodingKeys: String, CodingKey {
        case id, address, name, version, lastUsername, lastUsedAt
    }
}

/// The list of known servers.
public protocol ServerStore: Sendable {
    func all() -> [ServerRecord]
    func save(_ record: ServerRecord)
    func remove(id: String)
}

extension ServerStore {
    public var mostRecent: ServerRecord? { all().max { $0.lastUsedAt < $1.lastUsedAt } }

    public func record(for address: ServerAddress) -> ServerRecord? {
        all().first { $0.address == address }
    }
}

/// Known servers as JSON in the app's preferences.
public final class DefaultsServerStore: ServerStore, @unchecked Sendable {
    // UserDefaults is documented as thread-safe; the lock keeps read-modify-write atomic.
    private let defaults: UserDefaults
    private let key: String
    private let lock = Mutex(())

    public init(defaults: UserDefaults = .standard, key: String = "framehall.servers") {
        self.defaults = defaults
        self.key = key
    }

    public func all() -> [ServerRecord] {
        lock.withLock { _ in read() }
    }

    public func save(_ record: ServerRecord) {
        lock.withLock { _ in
            var records = read().filter { $0.id != record.id }
            records.append(record)
            write(records)
        }
    }

    public func remove(id: String) {
        lock.withLock { _ in write(read().filter { $0.id != id }) }
    }

    private func read() -> [ServerRecord] {
        guard let data = defaults.data(forKey: key) else { return [] }
        return (try? JSONDecoder().decode([ServerRecord].self, from: data)) ?? []
    }

    private func write(_ records: [ServerRecord]) {
        if let data = try? JSONEncoder().encode(records) {
            defaults.set(data, forKey: key)
        }
    }
}

public final class InMemoryServerStore: ServerStore {
    private let records = Mutex<[ServerRecord]>([])

    public init(_ initial: [ServerRecord] = []) {
        records.withLock { $0 = initial }
    }

    public func all() -> [ServerRecord] { records.withLock { $0 } }

    public func save(_ record: ServerRecord) {
        records.withLock { list in
            list.removeAll { $0.id == record.id }
            list.append(record)
        }
    }

    public func remove(id: String) {
        records.withLock { $0.removeAll { $0.id == id } }
    }
}

#if canImport(Security)
    import Security

    /// Known servers in the Keychain, for the Apple TV: the app keeps preferences per Apple
    /// TV user, but every user of the Apple TV shares the server and its sign-in
    /// (`SharedKeychain`). Nothing in a record is secret; the Keychain is only the place
    /// that all users share.
    public final class KeychainServerStore: ServerStore, @unchecked Sendable {
        private let service: String
        private let lock = Mutex(())

        public init(service: String = "de.framehall.servers") {
            self.service = service
        }

        private var query: [String: Any] {
            [
                kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: service,
                kSecAttrAccount as String: "servers",
                kSecUseDataProtectionKeychain as String: true,
            ]
        }

        public func all() -> [ServerRecord] {
            lock.withLock { _ in read() }
        }

        public func save(_ record: ServerRecord) {
            lock.withLock { _ in
                var records = read().filter { $0.id != record.id }
                records.append(record)
                write(records)
            }
        }

        public func remove(id: String) {
            lock.withLock { _ in write(read().filter { $0.id != id }) }
        }

        private func read() -> [ServerRecord] {
            var request = query
            request[kSecReturnData as String] = true
            request[kSecMatchLimit as String] = kSecMatchLimitOne
            var result: CFTypeRef?
            guard SharedKeychain.status(request, { SecItemCopyMatching($0 as CFDictionary, &result) }) == errSecSuccess,
                let data = result as? Data
            else { return [] }
            return (try? JSONDecoder().decode([ServerRecord].self, from: data)) ?? []
        }

        private func write(_ records: [ServerRecord]) {
            guard let data = try? JSONEncoder().encode(records) else { return }
            let attributes: [String: Any] = [
                kSecValueData as String: data,
                kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
                kSecAttrSynchronizable as String: false,
            ]
            let updated = SharedKeychain.status(query) { SecItemUpdate($0 as CFDictionary, attributes as CFDictionary) }
            if updated == errSecItemNotFound {
                let item = query.merging(attributes) { _, new in new }
                _ = SharedKeychain.status(item) { SecItemAdd($0 as CFDictionary, nil) }
            }
        }
    }
#endif
