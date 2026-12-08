#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI

    /// A profile's initials on its tone (same tone as in Studio). Decorative: the name is
    /// always shown or announced next to it.
    public struct Avatar: View {
        public enum Size: Sendable {
            case small, medium, large, extraLarge

            var side: CGFloat {
                #if os(tvOS)
                    switch self {
                    case .small: 48
                    case .medium: 64
                    case .large: 120
                    case .extraLarge: 220
                    }
                #else
                    switch self {
                    case .small: 32
                    case .medium: 40
                    case .large: 64
                    case .extraLarge: 112
                    }
                #endif
            }

            var radius: DesignTokens.Radius {
                switch self {
                case .small: .sm
                case .medium: .md
                case .large: .lg
                case .extraLarge: .xl
                }
            }

            var style: DesignTokens.TextStyle {
                switch self {
                case .small: .bodySmall
                case .medium: .body
                case .large: .title2
                case .extraLarge: .display3
                }
            }
        }

        let name: String
        let size: Size
        let locked: Bool

        public init(name: String, size: Size = .medium, locked: Bool = false) {
            self.name = name
            self.size = size
            self.locked = locked
        }

        public var body: some View {
            let shape = RoundedRectangle(cornerRadius: size.radius.value * (size == .extraLarge ? 1.5 : 1), style: .continuous)
            Text(ProfileIdentity.initials(for: name))
                .textStyle(size.style, weight: 600)
                .foregroundStyle(Color.fh.fg)
                .minimumScaleFactor(0.5)
                .frame(width: size.side, height: size.side)
                .background(Color.fh.tone(ProfileIdentity.tone(for: name)), in: shape)
                .overlay(alignment: .bottomTrailing) {
                    if locked {
                        Image(systemName: "lock.fill")
                            .font(.system(size: size.side * 0.12, weight: .semibold))
                            .foregroundStyle(Color.fh.fgMuted)
                            .frame(width: size.side * 0.26, height: size.side * 0.26)
                            .background(Color.fh.surfaceOverlay, in: Circle())
                            .overlay(Circle().strokeBorder(Color.fh.line, lineWidth: 1))
                            .shadow(color: .black.opacity(0.4), radius: 1, y: 1)
                            .offset(x: size.side * 0.06, y: size.side * 0.06)
                    }
                }
                .accessibilityHidden(true)
        }
    }
#endif
