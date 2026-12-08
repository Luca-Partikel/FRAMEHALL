import Foundation
import Testing
@testable import FramehallKit

/// The Apple apps use Studio's tokens by name (DESIGN_SYSTEM §6). These tests read
/// `studio/src/design-system/tokens.css` and fail when a value differs.
struct DesignTokenTests {
    static let css: [String: String] = {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("studio/src/design-system/tokens.css")
        let text = try! String(contentsOf: url, encoding: .utf8)
        var values: [String: String] = [:]
        // First definition wins: later ones are media-query overrides (reduced motion, gutters).
        for line in text.split(separator: "\n") {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            guard trimmed.hasPrefix("--"), let colon = trimmed.firstIndex(of: ":") else { continue }
            let name = String(trimmed[trimmed.index(trimmed.startIndex, offsetBy: 2)..<colon])
            var value = trimmed[trimmed.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            if value.hasSuffix(";") { value.removeLast() }
            if values[name] == nil { values[name] = value }
        }
        return values
    }()

    static func parseColour(_ text: String) -> RGBA? {
        if text.hasPrefix("#"), text.count == 7, let hex = UInt32(text.dropFirst(), radix: 16) {
            return RGBA(hex)
        }
        guard text.hasPrefix("rgb("), text.hasSuffix(")") else { return nil }
        let inner = text.dropFirst(4).dropLast().replacingOccurrences(of: "/", with: " ")
        let parts = inner.split(separator: " ").compactMap { Double($0) }
        guard parts.count == 4 else { return nil }
        return RGBA(red: Int(parts[0]), green: Int(parts[1]), blue: Int(parts[2]), alpha: parts[3])
    }

    static func number(_ text: String?, unit: String) -> Double? {
        guard let text, text.hasSuffix(unit) else { return nil }
        return Double(text.dropLast(unit.count))
    }

    @Test func everyStylesheetColourExistsWithTheSameValue() throws {
        let cssColours = Self.css.keys.filter { $0.hasPrefix("color-") && Self.css[$0] != "initial" }
        let swiftNames = Set(DesignTokens.ColorToken.allCases.map { "color-\($0.rawValue)" })
        #expect(Set(cssColours) == swiftNames)
        for token in DesignTokens.ColorToken.allCases {
            let value = try #require(Self.css["color-\(token.rawValue)"].flatMap(Self.parseColour), "\(token)")
            #expect(value == token.value, "\(token.rawValue): css \(value), swift \(token.value)")
        }
    }

    @Test func typeScaleMatches() throws {
        for style in DesignTokens.TextStyle.allCases {
            let key = "text-\(style.rawValue)"
            #expect(Self.number(Self.css[key], unit: "rem") == style.sizeRem, "\(key)")
            #expect(Double(Self.css["\(key)--line-height"] ?? "") == style.lineHeight, "\(key) line height")
            let tracking = Self.number(Self.css["\(key)--letter-spacing"], unit: "em") ?? 0
            #expect(tracking == style.letterSpacingEm, "\(key) tracking")
            if style.weightInStylesheet {
                #expect(Double(Self.css["\(key)--font-weight"] ?? "") == style.weight, "\(key) weight")
            } else {
                #expect(Self.css["\(key)--font-weight"] == nil, "\(key) weight is set in the stylesheet now")
            }
        }
    }

    @Test func radiiDurationsAndEasingMatch() throws {
        for radius in DesignTokens.Radius.allCases {
            #expect(Self.number(Self.css["radius-\(radius.rawValue)"], unit: "rem") == radius.rem, "\(radius)")
        }
        for duration in DesignTokens.Duration.allCases {
            #expect(Self.number(Self.css["duration-\(duration.rawValue)"], unit: "ms") == duration.milliseconds)
        }
        for easing in DesignTokens.Easing.allCases {
            let (a, b, c, d) = easing.controlPoints
            #expect(Self.css["ease-\(easing.rawValue)"] == "cubic-bezier(\(f(a)), \(f(b)), \(f(c)), \(f(d)))")
        }
        #expect(Self.number(Self.css["spacing"], unit: "rem").map { $0 * 16 } == DesignTokens.spacingUnit)
        #expect(Self.number(Self.css["focus-ring-width"], unit: "px") == DesignTokens.focusRingWidth)
        #expect(Self.number(Self.css["focus-ring-offset"], unit: "px") == DesignTokens.focusRingOffset)
    }

    private func f(_ value: Double) -> String {
        value == value.rounded() ? String(Int(value)) : String(value)
    }

    /// Expected values computed with Studio's `Avatar` code.
    @Test(arguments: [
        ("Anna", 3, "A"), ("Kids", 4, "K"), ("Max", 5, "M"), ("Ben", 2, "B"), ("Anna Weber", 3, "AW"),
        ("Zoë", 3, "Z"), ("ébène", 3, "É"), ("  ", 4, "?"), ("Jean-Luc Picard Junior", 5, "JP"),
    ])
    func profileIdentityMatchesStudio(_ name: String, _ tone: Int, _ initials: String) {
        #expect(ProfileIdentity.tone(for: name) == tone)
        #expect(ProfileIdentity.initials(for: name) == initials)
    }
}
