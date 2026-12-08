import Foundation

/// Ways to show a SHA-256 fingerprint (`AB:CD:…`, as `openssl x509 -fingerprint -sha256`).
public enum Fingerprint {
    /// Eight bytes per line, every colon kept, so it reads exactly like the installer's
    /// `openssl x509 -fingerprint -sha256` output when compared piece by piece.
    public static func grouped(_ fingerprint: String) -> String {
        let bytes = fingerprint.split(separator: ":")
        return stride(from: 0, to: bytes.count, by: 8).map { start in
            bytes[start..<min(start + 8, bytes.count)].joined(separator: ":")
        }.joined(separator: ":\n")
    }

    /// The first 64 bits in four groups, `E87D 050C D078 2259` (Security TR-1), as the
    /// installer, `diagnose` and Studio print it. Short enough to compare at a glance; making
    /// a certificate whose fingerprint starts with the same 64 bits takes about 2^64 tries.
    public static func short(_ fingerprint: String) -> String {
        let hex = fingerprint.replacingOccurrences(of: ":", with: "").uppercased()
        let prefix = Array(hex.prefix(16))
        return stride(from: 0, to: prefix.count, by: 4).map { String(prefix[$0..<min($0 + 4, prefix.count)]) }
            .joined(separator: " ")
    }

    /// Characters of the fingerprint the user types to pair again (Security AP-1): 32 bits,
    /// the first two groups of the short form.
    public static let confirmationLength = 8

    /// Hex digits only, uppercased: what the user typed without spaces, colons or dashes.
    public static func normalized(_ typed: String) -> String {
        String(typed.uppercased().filter { $0.isHexDigit })
    }

    /// True when `typed` is the start of the fingerprint, at least `confirmationLength`
    /// characters (spaces, colons and case ignored; any other character fails).
    public static func confirms(_ typed: String, _ fingerprint: String) -> Bool {
        let stripped = typed.uppercased().filter { $0 != " " && $0 != ":" && $0 != "-" }
        let entered = normalized(typed)
        let hex = fingerprint.replacingOccurrences(of: ":", with: "").uppercased()
        return entered.count == stripped.count && entered.count >= confirmationLength && hex.hasPrefix(entered)
    }

    public static func spoken(_ fingerprint: String) -> String {
        fingerprint.split(separator: ":").map { $0.map(String.init).joined(separator: " ") }.joined(separator: ", ")
    }
}
