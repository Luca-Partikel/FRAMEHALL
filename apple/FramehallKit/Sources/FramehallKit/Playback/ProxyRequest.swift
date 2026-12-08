import Foundation

/// One request the system player sent to the loopback stream proxy, checked before anything
/// leaves the device (see `StreamProxy`).
///
/// The proxy forwards only `GET` and `HEAD`, only below `/<secret>/api/v1/stream/<session>/`,
/// and only the headers a media player needs. Everything else gets the same `404`, so a
/// probe learns nothing about which part was wrong.
struct ProxyRequest: Equatable, Sendable {
    var method: String
    /// Path on the server, starting with `/api/v1/stream/<session>/`; never a query.
    var target: String
    /// Forwarded request headers, lowercased names.
    var headers: [String: String]

    static let maximumHeadBytes = 16 * 1024
    static let forwardedRequestHeaders: Set<String> = [
        "range", "if-range", "if-none-match", "if-modified-since", "accept", "user-agent",
    ]
    static let forwardedResponseHeaders = [
        "Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "ETag", "Last-Modified", "Cache-Control",
    ]

    /// Parses a request head (everything before the empty line). Nil means "refuse".
    static func parse(head: Data, secret: String, allowedPrefix: String) -> ProxyRequest? {
        guard head.count <= maximumHeadBytes, let text = String(data: head, encoding: .utf8) else { return nil }
        var lines = text.components(separatedBy: "\r\n")
        guard !lines.isEmpty else { return nil }
        let requestLine = lines.removeFirst().split(separator: " ", omittingEmptySubsequences: false)
        guard requestLine.count == 3, ["GET", "HEAD"].contains(requestLine[0]), requestLine[2].hasPrefix("HTTP/1.")
        else { return nil }

        // `/<secret>/api/v1/stream/…`: the secret is compared in constant time (AP-3), and
        // the query is dropped, since stream URLs carry everything in the path.
        let rawTarget = requestLine[1]
        guard !secret.isEmpty, rawTarget.first == "/" else { return nil }
        let afterSlash = rawTarget.dropFirst()
        guard let secretEnd = afterSlash.firstIndex(of: "/"),
            constantTimeEquals(Array(afterSlash[..<secretEnd].utf8), Array(secret.utf8))
        else { return nil }
        let rest = afterSlash[secretEnd...]
        let path = String(rest.split(separator: "?", maxSplits: 1, omittingEmptySubsequences: false).first ?? "")
        guard isSafe(path: path), path.hasPrefix(allowedPrefix), path.count > allowedPrefix.count else { return nil }
        let target = path

        var headers: [String: String] = [:]
        for line in lines where !line.isEmpty {
            guard let colon = line.firstIndex(of: ":") else { return nil }
            let name = line[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
            let value = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            guard !name.isEmpty, !value.contains("\r"), !value.contains("\n") else { return nil }
            if forwardedRequestHeaders.contains(name) { headers[name] = value }
        }
        return ProxyRequest(method: String(requestLine[0]), target: target, headers: headers)
    }

    /// Compares every byte whatever the first difference, so the time a refusal takes says
    /// nothing about how much of a guessed secret was right.
    static func constantTimeEquals(_ lhs: [UInt8], _ rhs: [UInt8]) -> Bool {
        guard lhs.count == rhs.count else { return false }
        var difference: UInt8 = 0
        for index in lhs.indices { difference |= lhs[index] ^ rhs[index] }
        return difference == 0
    }

    /// No dot segments, no escaped slashes or dots, no backslashes, no empty segments.
    static func isSafe(path: String) -> Bool {
        let lowered = path.lowercased()
        for forbidden in ["%2e", "%2f", "%5c", "\\", "//", "%00"] where lowered.contains(forbidden) { return false }
        let segments = path.split(separator: "/", omittingEmptySubsequences: false).dropFirst()
        return !segments.contains { $0 == "." || $0 == ".." }
            && path.allSatisfy { $0.isASCII && !$0.isWhitespace && $0 != "#" }
    }

    /// The response head for the player: the server's status and media headers, then close.
    static func responseHead(status: Int, headers: [AnyHashable: Any]) -> Data {
        var lines = ["HTTP/1.1 \(status) \(reason(status))"]
        let lookup = Dictionary(
            headers.compactMap { key, value -> (String, String)? in
                guard let key = key as? String, let value = value as? String else { return nil }
                return (key.lowercased(), value)
            }, uniquingKeysWith: { first, _ in first })
        for name in forwardedResponseHeaders {
            if let value = lookup[name.lowercased()], !value.contains("\r"), !value.contains("\n") {
                lines.append("\(name): \(value)")
            }
        }
        lines.append("Connection: close")
        return Data((lines.joined(separator: "\r\n") + "\r\n\r\n").utf8)
    }

    static func reason(_ status: Int) -> String {
        switch status {
        case 200: "OK"
        case 206: "Partial Content"
        case 304: "Not Modified"
        case 400: "Bad Request"
        case 404: "Not Found"
        case 416: "Range Not Satisfiable"
        case 502: "Bad Gateway"
        default: "Status"
        }
    }
}
