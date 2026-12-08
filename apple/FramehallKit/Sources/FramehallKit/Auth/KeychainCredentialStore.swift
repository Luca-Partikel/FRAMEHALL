#if canImport(Security)
    import Foundation
    import Security

    /// Credentials in the Keychain as generic passwords, one item per server.
    ///
    /// Accessibility is `AfterFirstUnlockThisDeviceOnly`: readable by background downloads
    /// after the first unlock, never restored from a backup onto another device and never
    /// synchronised through iCloud (THREAT_MODEL APPLE-01). On Apple TV every Apple TV user
    /// shares them (`SharedKeychain`).
    public struct KeychainCredentialStore: CredentialStore {
        public struct KeychainError: Error, Equatable {
            public let status: OSStatus
        }

        private let service: String

        public init(service: String = "de.framehall.credentials") {
            self.service = service
        }

        private func query(server: String) -> [String: Any] {
            [
                kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: service,
                kSecAttrAccount as String: server,
                kSecUseDataProtectionKeychain as String: true,
            ]
        }

        public func load(server: String) throws -> Credentials? {
            var query = query(server: server)
            query[kSecReturnData as String] = true
            query[kSecMatchLimit as String] = kSecMatchLimitOne
            var result: CFTypeRef?
            let status = SharedKeychain.status(query) { SecItemCopyMatching($0 as CFDictionary, &result) }
            switch status {
            case errSecSuccess:
                guard let data = result as? Data else { return nil }
                return try? JSONDecoder().decode(Credentials.self, from: data)
            case errSecItemNotFound:
                return nil
            default:
                throw KeychainError(status: status)
            }
        }

        public func save(_ credentials: Credentials, server: String) throws {
            let data = try JSONEncoder().encode(credentials)
            let attributes: [String: Any] = [
                kSecValueData as String: data,
                kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
                kSecAttrSynchronizable as String: false,
            ]
            let status = SharedKeychain.status(query(server: server)) {
                SecItemUpdate($0 as CFDictionary, attributes as CFDictionary)
            }
            if status == errSecItemNotFound {
                let item = query(server: server).merging(attributes) { _, new in new }
                let added = SharedKeychain.status(item) { SecItemAdd($0 as CFDictionary, nil) }
                guard added == errSecSuccess else { throw KeychainError(status: added) }
            } else if status != errSecSuccess {
                throw KeychainError(status: status)
            }
        }

        public func delete(server: String) throws {
            let status = SharedKeychain.status(query(server: server)) { SecItemDelete($0 as CFDictionary) }
            guard status == errSecSuccess || status == errSecItemNotFound else {
                throw KeychainError(status: status)
            }
        }
    }
#endif
