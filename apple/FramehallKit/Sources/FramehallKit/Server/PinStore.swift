import Foundation
import Synchronization

#if canImport(Security)
    import Security
#endif

/// Where confirmed server certificates (pinned roots) are kept, by `host:port`.
public protocol PinStore: Sendable {
    func all() -> [String: ServerCertificate]
    func save(_ certificate: ServerCertificate?, for key: String)
}

public final class InMemoryPinStore: PinStore {
    private let pins: Mutex<[String: ServerCertificate]>

    public init(_ pins: [String: ServerCertificate] = [:]) {
        self.pins = Mutex(pins)
    }

    public func all() -> [String: ServerCertificate] { pins.withLock { $0 } }

    public func save(_ certificate: ServerCertificate?, for key: String) {
        pins.withLock { $0[key] = certificate }
    }
}

#if canImport(Security)
    /// Pinned certificates in the Keychain, one generic password per `host:port`, with the
    /// same protection as the credentials: this device only, after first unlock, never
    /// synchronised, shared by every Apple TV user. Only the certificate is stored; its fingerprint is computed again
    /// from the DER when loaded.
    public struct KeychainPinStore: PinStore {
        private let service: String

        public init(service: String = "de.framehall.pins") {
            self.service = service
        }

        private var base: [String: Any] {
            [
                kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: service,
                kSecUseDataProtectionKeychain as String: true,
            ]
        }

        public func all() -> [String: ServerCertificate] {
            var query = base
            query[kSecReturnAttributes as String] = true
            query[kSecReturnData as String] = true
            query[kSecMatchLimit as String] = kSecMatchLimitAll
            var result: CFTypeRef?
            guard SharedKeychain.status(query, { SecItemCopyMatching($0 as CFDictionary, &result) }) == errSecSuccess,
                let items = result as? [[String: Any]]
            else { return [:] }
            var pins: [String: ServerCertificate] = [:]
            for item in items {
                guard let key = item[kSecAttrAccount as String] as? String,
                    let data = item[kSecValueData as String] as? Data,
                    let stored = try? JSONDecoder().decode(ServerCertificate.self, from: data),
                    let certificate = ServerTrustPolicy.certificate(fromPinned: stored)
                else { continue }
                pins[key] = certificate
            }
            return pins
        }

        public func save(_ certificate: ServerCertificate?, for key: String) {
            var query = base
            query[kSecAttrAccount as String] = key
            guard let certificate, let data = try? JSONEncoder().encode(certificate) else {
                _ = SharedKeychain.status(query) { SecItemDelete($0 as CFDictionary) }
                return
            }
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
