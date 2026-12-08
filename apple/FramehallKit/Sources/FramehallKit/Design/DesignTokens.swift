import Foundation

/// The Amethyst design system's values (docs/design/DESIGN_SYSTEM.md), shared by name with
/// Studio. `studio/src/design-system/tokens.css` is the source; `DesignTokenTests` fails when
/// a value here differs from it. SwiftUI types are made from these in `FramehallUI`.
public enum DesignTokens {}

/// An sRGB colour with alpha, components 0…1.
public struct RGBA: Sendable, Equatable, CustomStringConvertible {
    public var red: Double
    public var green: Double
    public var blue: Double
    public var alpha: Double

    public init(_ hex: UInt32, alpha: Double = 1) {
        red = Double((hex >> 16) & 0xFF) / 255
        green = Double((hex >> 8) & 0xFF) / 255
        blue = Double(hex & 0xFF) / 255
        self.alpha = alpha
    }

    public init(red: Int, green: Int, blue: Int, alpha: Double = 1) {
        self.red = Double(red) / 255
        self.green = Double(green) / 255
        self.blue = Double(blue) / 255
        self.alpha = alpha
    }

    public var description: String {
        "rgb(\(Int((red * 255).rounded())) \(Int((green * 255).rounded())) \(Int((blue * 255).rounded())) / \(alpha))"
    }
}

extension DesignTokens {
    /// Colour tokens by their CSS name (`--color-<rawValue>`).
    public enum ColorToken: String, CaseIterable, Sendable {
        case canvas, surface
        case surfaceRaised = "surface-raised"
        case surfaceOverlay = "surface-overlay"
        case surfaceInverse = "surface-inverse"
        case fill
        case fillHover = "fill-hover"
        case fillPressed = "fill-pressed"
        case line
        case lineStrong = "line-strong"
        case scrim
        case fg
        case fgMuted = "fg-muted"
        case fgSubtle = "fg-subtle"
        case fgInverse = "fg-inverse"
        case accent
        case accentSolid = "accent-solid"
        case accentSolidHover = "accent-solid-hover"
        case accentSolidPressed = "accent-solid-pressed"
        case accentFg = "accent-fg"
        case accentSubtle = "accent-subtle"
        case focus
        case danger
        case dangerSubtle = "danger-subtle"
        case dangerSolid = "danger-solid"
        case dangerSolidHover = "danger-solid-hover"
        case success
        case successSubtle = "success-subtle"
        case warning
        case warningSubtle = "warning-subtle"
        case info
        case infoSubtle = "info-subtle"
        case tone1 = "tone-1"
        case tone2 = "tone-2"
        case tone3 = "tone-3"
        case tone4 = "tone-4"
        case tone5 = "tone-5"

        public var value: RGBA {
            switch self {
            case .canvas: RGBA(0x0B0B0D)
            case .surface: RGBA(0x121114)
            case .surfaceRaised: RGBA(0x1A191C)
            case .surfaceOverlay: RGBA(0x232226)
            case .surfaceInverse: RGBA(0xF2F1F5)
            case .fill: RGBA(0xF2F1F5, alpha: 0.07)
            case .fillHover: RGBA(0xF2F1F5, alpha: 0.12)
            case .fillPressed: RGBA(0xF2F1F5, alpha: 0.16)
            case .line: RGBA(0xF2F1F5, alpha: 0.09)
            case .lineStrong: RGBA(0xF2F1F5, alpha: 0.18)
            case .scrim: RGBA(0x060608, alpha: 0.74)
            case .fg: RGBA(0xF2F1F5)
            case .fgMuted: RGBA(0xBEBCC3)
            case .fgSubtle: RGBA(0xA2A0A8)
            case .fgInverse: RGBA(0x17151A)
            case .accent: RGBA(0xC2A1F4)
            case .accentSolid: RGBA(0x7C49B8)
            case .accentSolidHover: RGBA(0x8754C4)
            case .accentSolidPressed: RGBA(0x7040A7)
            case .accentFg: RGBA(0xFFFFFF)
            case .accentSubtle: RGBA(0x7C49B8, alpha: 0.24)
            case .focus: RGBA(0xD5BEF9)
            case .danger: RGBA(0xF47B74)
            case .dangerSubtle: RGBA(0xF47B74, alpha: 0.14)
            case .dangerSolid: RGBA(0xAC3031)
            case .dangerSolidHover: RGBA(0xBD3D3B)
            case .success: RGBA(0x71D6A3)
            case .successSubtle: RGBA(0x71D6A3, alpha: 0.14)
            case .warning: RGBA(0xF2B966)
            case .warningSubtle: RGBA(0xF2B966, alpha: 0.14)
            case .info: RGBA(0x8EBFF3)
            case .infoSubtle: RGBA(0x8EBFF3, alpha: 0.14)
            case .tone1: RGBA(0x523C6A)
            case .tone2: RGBA(0x623754)
            case .tone3: RGBA(0x394473)
            case .tone4: RGBA(0x1A4F5E)
            case .tone5: RGBA(0x683834)
            }
        }
    }

    /// Type styles (`--text-<rawValue>`). Sizes in points at the default text size.
    public enum TextStyle: String, CaseIterable, Sendable {
        case display1 = "display-1"
        case display2 = "display-2"
        case display3 = "display-3"
        case title1 = "title-1"
        case title2 = "title-2"
        case title3 = "title-3"
        case bodyLarge = "body-lg"
        case body
        case bodySmall = "body-sm"
        case caption

        /// Size in rem; 1rem is 16 pt.
        public var sizeRem: Double {
            switch self {
            case .display1: 4
            case .display2: 2.875
            case .display3: 2
            case .title1: 1.75
            case .title2: 1.375
            case .title3: 1.125
            case .bodyLarge: 1.0625
            case .body: 0.9375
            case .bodySmall: 0.8125
            case .caption: 0.75
            }
        }

        public var size: Double { sizeRem * 16 }

        /// Line height as a multiple of the size.
        public var lineHeight: Double {
            switch self {
            case .display1: 1
            case .display2: 1.04
            case .display3: 1.08
            case .title1: 1.2
            case .title2: 1.25
            case .title3: 1.35
            case .bodyLarge: 1.55
            case .body: 1.5
            case .bodySmall: 1.45
            case .caption: 1.35
            }
        }

        /// Tracking in em; 0 where the stylesheet sets none.
        public var letterSpacingEm: Double {
            switch self {
            case .display1: -0.035
            case .display2: -0.03
            case .display3: -0.025
            case .title1: -0.015
            case .title2: -0.01
            default: 0
            }
        }

        /// Default weight on the 100–900 scale (titles 600 by the type table, text 400).
        public var weight: Double {
            switch self {
            case .display1, .display2: 650
            case .display3: 640
            case .title1, .title2, .title3: 600
            default: 400
            }
        }

        /// Display styles use Mona Sans at width 125, everything else width 100.
        public var width: Double {
            switch self {
            case .display1, .display2, .display3: 125
            default: 100
            }
        }

        /// Whether the stylesheet sets the weight itself (`--text-*--font-weight`).
        var weightInStylesheet: Bool {
            switch self {
            case .display1, .display2, .display3: true
            default: false
            }
        }
    }

    public enum Radius: String, CaseIterable, Sendable {
        case xs, sm, md, lg, xl, artwork

        public var rem: Double {
            switch self {
            case .xs: 0.1875
            case .sm: 0.25
            case .md: 0.375
            case .lg: 0.5
            case .xl: 0.75
            case .artwork: 0.375
            }
        }

        public var points: Double { rem * 16 }
    }

    public enum Duration: String, CaseIterable, Sendable {
        case instant, fast, base, slow, cinematic

        public var milliseconds: Double {
            switch self {
            case .instant: 80
            case .fast: 140
            case .base: 220
            case .slow: 360
            case .cinematic: 640
            }
        }

        public var seconds: Double { milliseconds / 1000 }
    }

    /// Cubic Bézier control points `(x1, y1, x2, y2)`.
    public enum Easing: String, CaseIterable, Sendable {
        case standard, enter, exit

        public var controlPoints: (Double, Double, Double, Double) {
            switch self {
            case .standard: (0.2, 0, 0, 1)
            case .enter: (0.05, 0.7, 0.1, 1)
            case .exit: (0.3, 0, 0.8, 0.15)
            }
        }
    }

    /// Spacing base unit in points (`--spacing`, 0.25rem).
    public static let spacingUnit = 4.0

    public static let focusRingWidth = 2.0
    public static let focusRingOffset = 2.0

    /// TV focus scale (DESIGN_SYSTEM §6).
    public static let tvFocusScale = 1.08
}

/// How a profile looks on avatars, identical to Studio's `Avatar` so a profile keeps its
/// colour on every device.
public enum ProfileIdentity {
    /// The profile tone 1…5 for a name (FNV-1a over Unicode code points).
    public static func tone(for name: String) -> Int {
        var hash: UInt32 = 0x811C_9DC5
        for scalar in name.unicodeScalars {
            hash = (hash ^ scalar.value) &* 0x0100_0193
        }
        return Int(hash % 5) + 1
    }

    /// First letter of the first two words, in capitals ("Anna Weber" → "AW").
    public static func initials(for name: String) -> String {
        let words = name.split(whereSeparator: { $0.isWhitespace }).prefix(2)
        let letters = words.compactMap { $0.unicodeScalars.first.map { String(Character($0)) } }
        let result = letters.joined().uppercased()
        return result.isEmpty ? "?" : result
    }
}
