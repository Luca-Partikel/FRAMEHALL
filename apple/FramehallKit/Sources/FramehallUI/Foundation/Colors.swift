#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI

    extension Color {
        /// A colour from the Amethyst tokens.
        public init(_ token: DesignTokens.ColorToken) {
            let value = token.value
            self.init(.sRGB, red: value.red, green: value.green, blue: value.blue, opacity: value.alpha)
        }

        /// The Amethyst palette by token name: `Color.fh.canvas`, `Color.fh.accent`.
        public static let fh = Palette()
    }

    /// The design system's colours. Components never use raw colour values.
    public struct Palette: Sendable {
        public let canvas = Color(.canvas)
        public let surface = Color(.surface)
        public let surfaceRaised = Color(.surfaceRaised)
        public let surfaceOverlay = Color(.surfaceOverlay)
        public let surfaceInverse = Color(.surfaceInverse)
        public let fill = Color(.fill)
        public let fillHover = Color(.fillHover)
        public let fillPressed = Color(.fillPressed)
        public let line = Color(.line)
        public let lineStrong = Color(.lineStrong)
        public let scrim = Color(.scrim)
        public let fg = Color(.fg)
        public let fgMuted = Color(.fgMuted)
        public let fgSubtle = Color(.fgSubtle)
        public let fgInverse = Color(.fgInverse)
        public let accent = Color(.accent)
        public let accentSolid = Color(.accentSolid)
        public let accentSolidHover = Color(.accentSolidHover)
        public let accentSolidPressed = Color(.accentSolidPressed)
        public let accentFg = Color(.accentFg)
        public let accentSubtle = Color(.accentSubtle)
        public let focus = Color(.focus)
        public let danger = Color(.danger)
        public let dangerSubtle = Color(.dangerSubtle)
        public let dangerSolid = Color(.dangerSolid)
        public let dangerSolidHover = Color(.dangerSolidHover)
        public let success = Color(.success)
        public let successSubtle = Color(.successSubtle)
        public let warning = Color(.warning)
        public let warningSubtle = Color(.warningSubtle)
        public let info = Color(.info)
        public let infoSubtle = Color(.infoSubtle)

        /// Profile tone 1…5.
        public func tone(_ index: Int) -> Color {
            switch index {
            case 1: Color(.tone1)
            case 2: Color(.tone2)
            case 3: Color(.tone3)
            case 4: Color(.tone4)
            default: Color(.tone5)
            }
        }
    }

    /// Status tones shared by notices and badges.
    public enum Tone: Sendable {
        case neutral, accent, success, warning, danger, info

        var foreground: Color {
            switch self {
            case .neutral: .fh.fgMuted
            case .accent: .fh.accent
            case .success: .fh.success
            case .warning: .fh.warning
            case .danger: .fh.danger
            case .info: .fh.info
            }
        }

        var background: Color {
            switch self {
            case .neutral: .fh.fill
            case .accent: .fh.accentSubtle
            case .success: .fh.successSubtle
            case .warning: .fh.warningSubtle
            case .danger: .fh.dangerSubtle
            case .info: .fh.infoSubtle
            }
        }
    }
#endif
