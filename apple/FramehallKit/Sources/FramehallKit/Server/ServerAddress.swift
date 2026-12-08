import Foundation

/// A FRAMEHALL server address as the user typed it, normalised to `scheme://host[:port][/path]`.
///
/// HTTPS is the default. Plain HTTP is accepted only for addresses on the local network
/// (private and link-local IP addresses, `.local` names, single-label host names) and the
/// interface warns about it; the apps' transport security exceptions cover exactly these
/// addresses (THREAT_MODEL APPLE-03).
public struct ServerAddress: Sendable, Hashable, Codable, CustomStringConvertible {
    public enum ParseError: Error, Sendable, Equatable {
        case empty
        case invalid
        case unsupportedScheme
        case containsCredentials
        case containsQuery
        /// `http://` for an address outside the local network.
        case insecureOutsideLocalNetwork
    }

    /// Normalised base URL without a trailing slash.
    public let url: URL

    public var isEncrypted: Bool { url.scheme == "https" }
    public var host: String { Self.bareHost(url) }
    public var isLocalNetwork: Bool { Self.isLocalNetworkHost(host) }

    /// What the interface shows: the address without `https://`, with `http://` kept so that
    /// an unencrypted connection is always visible.
    public var description: String {
        let text = url.absoluteString
        return isEncrypted ? String(text.dropFirst("https://".count)) : text
    }

    public init(url: URL) throws(ParseError) {
        self = try Self.parse(url.absoluteString)
    }

    public static func parse(_ input: String) throws(ParseError) -> ServerAddress {
        var text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { throw .empty }
        guard !text.contains(where: { $0.isWhitespace }) else { throw .invalid }
        if !text.contains("://") { text = "https://" + text }

        guard var components = URLComponents(string: text) else { throw .invalid }
        guard let scheme = components.scheme?.lowercased(), ["http", "https"].contains(scheme)
        else { throw .unsupportedScheme }
        guard components.user == nil, components.password == nil else { throw .containsCredentials }
        guard components.query == nil else { throw .containsQuery }
        guard let rawHost = components.host, !rawHost.isEmpty else { throw .invalid }

        let host = rawHost.lowercased()
        let bare = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
        guard Self.isValidHost(bare) else { throw .invalid }
        if let port = components.port, !(1...65535).contains(port) { throw .invalid }

        components.scheme = scheme
        components.percentEncodedHost = components.percentEncodedHost?.lowercased()
        components.fragment = nil
        // Drop default ports so that the same server always has the same address.
        if (scheme == "https" && components.port == 443) || (scheme == "http" && components.port == 80) {
            components.port = nil
        }

        var path = components.percentEncodedPath
        while path.hasSuffix("/") { path.removeLast() }
        // People paste API URLs; the server address is what comes before the API.
        for suffix in ["/api/v1", "/api"] where path.lowercased().hasSuffix(suffix) {
            path.removeLast(suffix.count)
        }
        while path.hasSuffix("/") { path.removeLast() }
        components.percentEncodedPath = path

        guard let url = components.url else { throw .invalid }
        if scheme == "http", !isLocalNetworkHost(bare) { throw .insecureOutsideLocalNetwork }
        return ServerAddress(normalisedURL: url)
    }

    private init(normalisedURL: URL) {
        url = normalisedURL
    }

    /// The URL for an API path such as `/api/v1/system/info`.
    public func url(forPath path: String, query: [URLQueryItem] = []) -> URL {
        var components = URLComponents(url: url, resolvingAgainstBaseURL: false)!
        components.percentEncodedPath += path
        components.queryItems = query.isEmpty ? nil : query
        return components.url!
    }

    // MARK: - Host classification

    static func bareHost(_ url: URL) -> String {
        let host = URLComponents(url: url, resolvingAgainstBaseURL: false)?.host ?? ""
        return host.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
    }

    static func isValidHost(_ host: String) -> Bool {
        if IPv4Address(host) != nil { return true }
        if host.contains(":") { return IPv6Prefix(host) != nil }
        let labels = host.split(separator: ".", omittingEmptySubsequences: false)
        guard !labels.isEmpty, host.count <= 253 else { return false }
        // Something that looks like an IPv4 address but is not one ("300.1.1.1").
        if labels.allSatisfy({ $0.allSatisfy(\.isNumber) }) { return false }
        return labels.allSatisfy { label in
            !label.isEmpty && label.count <= 63 && !label.hasPrefix("-") && !label.hasSuffix("-")
                && label.allSatisfy { $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" }
        }
    }

    /// Hosts that plain HTTP may reach. Kept in step with `NSAppTransportSecurity` in the
    /// apps' Info.plist files.
    public static func isLocalNetworkHost(_ host: String) -> Bool {
        let host = host.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "[]."))
        if let address = IPv4Address(host) { return address.isLocalNetwork }
        if host.contains(":") { return IPv6Prefix(host)?.isLocalNetwork ?? false }
        if host == "localhost" || host.hasSuffix(".localhost") || host.hasSuffix(".local") {
            return true
        }
        // A single-label name ("nas") resolves only through the local network.
        return !host.contains(".")
    }
}

/// A parsed dotted-quad IPv4 address.
struct IPv4Address: Equatable {
    let octets: [UInt8]

    init?(_ text: String) {
        let parts = text.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return nil }
        var octets: [UInt8] = []
        for part in parts {
            guard !part.isEmpty, part.count <= 3, part.allSatisfy(\.isASCII),
                part.allSatisfy(\.isNumber), let value = UInt8(part)
            else { return nil }
            // No leading zeros: "010" is octal to some resolvers.
            if part.count > 1, part.hasPrefix("0") { return nil }
            octets.append(value)
        }
        self.octets = octets
    }

    var isLocalNetwork: Bool {
        let (a, b) = (octets[0], octets[1])
        return a == 10  // 10.0.0.0/8
            || (a == 172 && (16...31).contains(b))  // 172.16.0.0/12
            || (a == 192 && b == 168)  // 192.168.0.0/16
            || (a == 169 && b == 254)  // 169.254.0.0/16 link-local
            || a == 127  // loopback
            || (a == 100 && (64...127).contains(b))  // 100.64.0.0/10 shared space (VPN overlays)
    }
}

/// The first 16 bits of an IPv6 address, enough to classify it.
struct IPv6Prefix: Equatable {
    let first: UInt16
    let isLoopback: Bool

    init?(_ text: String) {
        let host = text.split(separator: "%", maxSplits: 1).first.map(String.init) ?? text
        guard host.contains(":"),
            host.allSatisfy({ $0.isHexDigit || $0 == ":" || $0 == "." })
        else { return nil }
        let groups = host.split(separator: ":", omittingEmptySubsequences: false)
        guard groups.count >= 3, groups.count <= 8 || (groups.count == 9 && host.contains("::")) else {
            return nil
        }
        isLoopback = host == "::1"
        if host.hasPrefix("::") {
            first = 0
        } else {
            guard let value = UInt16(groups[0], radix: 16), groups[0].count <= 4 else { return nil }
            first = value
        }
    }

    var isLocalNetwork: Bool {
        isLoopback
            || (first & 0xFE00) == 0xFC00  // fc00::/7 unique local
            || (first & 0xFFC0) == 0xFE80  // fe80::/10 link-local
    }
}
