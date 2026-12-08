#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI

    /// Button variants (DESIGN_SYSTEM §3): one `primary` per view, `secondary` for the rest,
    /// `ghost` in toolbars and dense lists, `danger` for actions that end or delete something.
    public enum ButtonVariant: Sendable {
        case primary, secondary, ghost, danger
    }

    public enum ButtonSize: Sendable {
        case small, medium, large
    }

    /// The Amethyst button. On tvOS focus lifts the button (scale and shadow) and turns it
    /// light; elsewhere presses settle to 98 %.
    public struct FHButtonStyle: ButtonStyle {
        public var variant: ButtonVariant
        public var size: ButtonSize
        public var fullWidth: Bool

        public init(_ variant: ButtonVariant = .secondary, size: ButtonSize = .medium, fullWidth: Bool = false) {
            self.variant = variant
            self.size = size
            self.fullWidth = fullWidth
        }

        public func makeBody(configuration: Configuration) -> some View {
            FHButtonBody(configuration: configuration, variant: variant, size: size, fullWidth: fullWidth)
        }
    }

    private struct FHButtonBody: View {
        let configuration: ButtonStyleConfiguration
        let variant: ButtonVariant
        let size: ButtonSize
        let fullWidth: Bool
        @Environment(\.isEnabled) private var isEnabled
        @Environment(\.isFocused) private var isFocused
        @Environment(\.accessibilityReduceMotion) private var reduceMotion

        var body: some View {
            configuration.label
                .textStyle(textStyle, weight: 600)
                .lineLimit(1)
                .padding(.horizontal, horizontalPadding)
                .frame(minHeight: height)
                .frame(maxWidth: fullWidth ? .infinity : nil)
                .foregroundStyle(foreground)
                .background(background, in: RoundedRectangle(cornerRadius: DesignTokens.Radius.md.value, style: .continuous))
                .contentShape(RoundedRectangle(cornerRadius: DesignTokens.Radius.md.value, style: .continuous))
                .opacity(isEnabled ? 1 : 0.45)
                .scaleEffect(scale)
                #if os(tvOS)
                    .shadow(color: .black.opacity(isFocused ? 0.85 : 0), radius: isFocused ? 20 : 0, y: isFocused ? 18 : 0)
                #endif
                .animation(reduceMotion ? nil : .fh(.fast), value: configuration.isPressed)
                .animation(reduceMotion ? nil : .fh(.base, .enter), value: isFocused)
        }

        private var textStyle: DesignTokens.TextStyle {
            switch size {
            case .small: .bodySmall
            case .medium: .body
            case .large: .bodyLarge
            }
        }

        private var height: CGFloat {
            #if os(tvOS)
                switch size {
                case .small: 56
                case .medium: 66
                case .large: 76
                }
            #else
                switch size {
                case .small: 36
                case .medium: 44
                case .large: 52
                }
            #endif
        }

        private var horizontalPadding: CGFloat {
            #if os(tvOS)
                size == .small ? 28 : 40
            #else
                size == .small ? Space.s3 : Space.s4 + Space.s1
            #endif
        }

        private var scale: CGFloat {
            #if os(tvOS)
                isFocused ? (configuration.isPressed ? 1.02 : 1.06) : 1
            #else
                configuration.isPressed ? 0.98 : 1
            #endif
        }

        private var foreground: Color {
            #if os(tvOS)
                if isFocused { return .fh.fgInverse }
            #endif
            switch variant {
            case .primary, .danger: return .fh.accentFg
            case .secondary, .ghost: return .fh.fg
            }
        }

        private var background: Color {
            let pressed = configuration.isPressed
            #if os(tvOS)
                if isFocused {
                    switch variant {
                    case .primary: return .fh.accent
                    case .danger: return .fh.danger
                    case .secondary, .ghost: return .fh.fg
                    }
                }
            #endif
            switch variant {
            case .primary: return pressed ? .fh.accentSolidPressed : .fh.accentSolid
            case .danger: return pressed ? .fh.dangerSolidHover : .fh.dangerSolid
            case .secondary: return pressed ? .fh.fillPressed : .fh.fill
            case .ghost: return pressed ? .fh.fillHover : .clear
            }
        }
    }

    /// A button that shows progress while its action runs: it keeps its width, shows a
    /// spinner, announces `pendingLabel` and ignores presses.
    public struct PendingButton<Label: View>: View {
        let variant: ButtonVariant
        let size: ButtonSize
        let fullWidth: Bool
        let isPending: Bool
        let pendingLabel: String
        let action: () -> Void
        let label: Label

        public init(
            _ variant: ButtonVariant = .primary, size: ButtonSize = .medium, fullWidth: Bool = false,
            isPending: Bool, pendingLabel: String, action: @escaping () -> Void, @ViewBuilder label: () -> Label
        ) {
            self.variant = variant
            self.size = size
            self.fullWidth = fullWidth
            self.isPending = isPending
            self.pendingLabel = pendingLabel
            self.action = action
            self.label = label()
        }

        public var body: some View {
            Button {
                if !isPending { action() }
            } label: {
                ZStack {
                    label.opacity(isPending ? 0 : 1)
                    if isPending {
                        ProgressView()
                            .progressViewStyle(.circular)
                            .tint(variant == .primary || variant == .danger ? Color.fh.accentFg : Color.fh.fg)
                            .controlSize(.small)
                    }
                }
            }
            .buttonStyle(FHButtonStyle(variant, size: size, fullWidth: fullWidth))
            .accessibilityLabel(Text(pendingLabel), isEnabled: isPending)
            .accessibilityAddTraits(isPending ? .updatesFrequently : [])
        }
    }

    extension PendingButton where Label == Text {
        public init(
            _ title: String, variant: ButtonVariant = .primary, size: ButtonSize = .medium, fullWidth: Bool = false,
            isPending: Bool, pendingLabel: String, action: @escaping () -> Void
        ) {
            self.init(
                variant, size: size, fullWidth: fullWidth, isPending: isPending, pendingLabel: pendingLabel,
                action: action
            ) { Text(title) }
        }
    }

    extension View {
        /// Applies `FHButtonStyle`.
        public func fhButton(_ variant: ButtonVariant = .secondary, size: ButtonSize = .medium, fullWidth: Bool = false)
            -> some View
        {
            buttonStyle(FHButtonStyle(variant, size: size, fullWidth: fullWidth))
        }
    }
#endif
