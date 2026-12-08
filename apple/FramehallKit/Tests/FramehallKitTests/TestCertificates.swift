#if canImport(Security) && canImport(CryptoKit)
    import CryptoKit
    import Foundation
    import Security

    @testable import FramehallKit

    /// X.509 certificates made in the test (Security AP-2): a certificate authority and the
    /// server certificates it issues, P-256 keys, signed with ECDSA SHA-256. Nothing is read
    /// from disk, so nothing expires in the repository.
    struct TestAuthority {
        let name: String
        let key: P256.Signing.PrivateKey
        let der: Data

        init(name: String, validFor days: Double = 365) {
            let key = P256.Signing.PrivateKey()
            self.name = name
            self.key = key
            der = TestCertificateBuilder.certificate(
                subject: name, issuer: name, publicKey: key.publicKey, signingKey: key,
                notBefore: Date().addingTimeInterval(-3600), notAfter: Date().addingTimeInterval(days * 86_400),
                isAuthority: true, issuerPublicKey: key.publicKey)
        }

        /// A server certificate for `hosts` (names or IP literals).
        func issue(
            for hosts: [String], notBefore: Date = Date().addingTimeInterval(-3600),
            notAfter: Date = Date().addingTimeInterval(30 * 86_400)
        ) -> Data {
            let leafKey = P256.Signing.PrivateKey()
            return TestCertificateBuilder.certificate(
                subject: hosts.first ?? "server", issuer: name, publicKey: leafKey.publicKey, signingKey: key,
                notBefore: notBefore, notAfter: notAfter, isAuthority: false, issuerPublicKey: key.publicKey,
                hosts: hosts)
        }

        var certificate: SecCertificate { SecCertificateCreateWithData(nil, der as CFData)! }

        var fingerprint: String { ServerTrustPolicy.formatFingerprint(SHA256.hash(data: der)) }

        /// What the app pins after the user confirmed this authority.
        var pin: ServerCertificate {
            ServerCertificate(
                sha256: fingerprint, subject: name, der: der, serverSubject: "", isSelfSigned: true,
                source: .offeredRoot)
        }
    }

    /// A trust object as URLSession hands it over: the chain the server presented, checked
    /// with the SSL policy for `host`, no network fetches.
    func serverTrust(chain: [Data], host: String) -> SecTrust {
        let certificates = chain.map { SecCertificateCreateWithData(nil, $0 as CFData)! }
        var trust: SecTrust?
        SecTrustCreateWithCertificates(certificates as CFArray, SecPolicyCreateSSL(true, host as CFString), &trust)
        SecTrustSetNetworkFetchAllowed(trust!, false)
        return trust!
    }

    /// Minimal DER writer for the certificates above.
    enum TestCertificateBuilder {
        static func certificate(
            subject: String, issuer: String, publicKey: P256.Signing.PublicKey, signingKey: P256.Signing.PrivateKey,
            notBefore: Date, notAfter: Date, isAuthority: Bool, issuerPublicKey: P256.Signing.PublicKey,
            hosts: [String] = []
        ) -> Data {
            let algorithm = sequence(oid("1.2.840.10045.4.3.2"))
            var extensions: [[UInt8]] = [
                `extension`("2.5.29.19", critical: true, value: sequence(isAuthority ? boolean(true) : [])),
                `extension`(
                    "2.5.29.15", critical: true,
                    // digitalSignature (+ keyCertSign, cRLSign for an authority)
                    value: isAuthority ? [0x03, 0x02, 0x01, 0x86] : [0x03, 0x02, 0x07, 0x80]),
                `extension`("2.5.29.14", critical: false, value: octets(keyIdentifier(publicKey))),
                `extension`(
                    "2.5.29.35", critical: false, value: sequence(tagged(0x80, keyIdentifier(issuerPublicKey)))),
            ]
            if !isAuthority {
                extensions.append(`extension`("2.5.29.37", critical: false, value: sequence(oid("1.3.6.1.5.5.7.3.1"))))
                extensions.append(
                    `extension`("2.5.29.17", critical: false, value: sequence(hosts.flatMap(generalName))))
            }
            var serial = [UInt8](repeating: 0, count: 8)
            _ = SecRandomCopyBytes(kSecRandomDefault, serial.count, &serial)
            serial[0] &= 0x7F
            serial[0] |= 0x01
            var body: [UInt8] = tagged(0xA0, integer([0x02]))  // version 3
            body += integer(serial)
            body += algorithm
            body += name(issuer)
            body += sequence(time(notBefore) + time(notAfter))
            body += name(subject)
            body += subjectPublicKeyInfo(publicKey)
            body += tagged(0xA3, sequence(extensions.flatMap { $0 }))
            let tbs = sequence(body)
            let signature = try! signingKey.signature(for: Data(tbs)).derRepresentation
            var certificate = tbs
            certificate += algorithm
            certificate += bitString([UInt8](signature))
            return Data(sequence(certificate))
        }

        // MARK: DER

        static func length(_ count: Int) -> [UInt8] {
            if count < 0x80 { return [UInt8(count)] }
            var bytes: [UInt8] = []
            var rest = count
            while rest > 0 {
                bytes.insert(UInt8(rest & 0xFF), at: 0)
                rest >>= 8
            }
            return [0x80 | UInt8(bytes.count)] + bytes
        }

        static func tagged(_ tag: UInt8, _ content: [UInt8]) -> [UInt8] { [tag] + length(content.count) + content }
        static func sequence(_ content: [UInt8]) -> [UInt8] { tagged(0x30, content) }
        static func set(_ content: [UInt8]) -> [UInt8] { tagged(0x31, content) }
        static func octets(_ content: [UInt8]) -> [UInt8] { tagged(0x04, content) }
        static func bitString(_ content: [UInt8]) -> [UInt8] { tagged(0x03, [0x00] + content) }
        static func boolean(_ value: Bool) -> [UInt8] { [0x01, 0x01, value ? 0xFF : 0x00] }

        static func integer(_ bytes: [UInt8]) -> [UInt8] {
            let positive = bytes.first.map { $0 & 0x80 != 0 } == true ? [0x00] + bytes : bytes
            return tagged(0x02, positive)
        }

        static func oid(_ dotted: String) -> [UInt8] {
            let parts = dotted.split(separator: ".").map { Int($0)! }
            var body: [UInt8] = [UInt8(parts[0] * 40 + parts[1])]
            for part in parts.dropFirst(2) {
                var chunk: [UInt8] = [UInt8(part & 0x7F)]
                var rest = part >> 7
                while rest > 0 {
                    chunk.insert(UInt8(rest & 0x7F) | 0x80, at: 0)
                    rest >>= 7
                }
                body += chunk
            }
            return tagged(0x06, body)
        }

        static func name(_ commonName: String) -> [UInt8] {
            sequence(set(sequence(oid("2.5.4.3") + tagged(0x0C, Array(commonName.utf8)))))
        }

        /// UTCTime before 2050, GeneralizedTime from then on (RFC 5280 4.1.2.5).
        static func time(_ date: Date) -> [UInt8] {
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.timeZone = TimeZone(identifier: "UTC")
            let year = Calendar(identifier: .gregorian).dateComponents(in: TimeZone(identifier: "UTC")!, from: date).year!
            if year < 2050 {
                formatter.dateFormat = "yyMMddHHmmss'Z'"
                return tagged(0x17, Array(formatter.string(from: date).utf8))
            }
            formatter.dateFormat = "yyyyMMddHHmmss'Z'"
            return tagged(0x18, Array(formatter.string(from: date).utf8))
        }

        static func subjectPublicKeyInfo(_ key: P256.Signing.PublicKey) -> [UInt8] {
            sequence(
                sequence(oid("1.2.840.10045.2.1") + oid("1.2.840.10045.3.1.7"))
                    + bitString([UInt8](key.x963Representation)))
        }

        static func keyIdentifier(_ key: P256.Signing.PublicKey) -> [UInt8] {
            Array(Insecure.SHA1.hash(data: key.x963Representation))
        }

        static func `extension`(_ id: String, critical: Bool, value: [UInt8]) -> [UInt8] {
            sequence(oid(id) + (critical ? boolean(true) : []) + octets(value))
        }

        /// dNSName, or iPAddress for an IPv4 or IPv6 literal.
        static func generalName(_ host: String) -> [UInt8] {
            var v4 = in_addr()
            if inet_pton(AF_INET, host, &v4) == 1 {
                return tagged(0x87, withUnsafeBytes(of: &v4) { Array($0) })
            }
            var v6 = in6_addr()
            if inet_pton(AF_INET6, host, &v6) == 1 {
                return tagged(0x87, withUnsafeBytes(of: &v6) { Array($0) })
            }
            return tagged(0x82, Array(host.utf8))
        }
    }
#endif
