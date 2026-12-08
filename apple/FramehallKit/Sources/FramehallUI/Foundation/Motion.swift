#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI

    extension Animation {
        /// A design-system transition: `.fh(.base, .enter)`.
        public static func fh(_ duration: DesignTokens.Duration, _ easing: DesignTokens.Easing = .standard)
            -> Animation
        {
            let (x1, y1, x2, y2) = easing.controlPoints
            return .timingCurve(x1, y1, x2, y2, duration: duration.seconds)
        }
    }

    extension View {
        /// Animates `value` changes with a design-system curve, or not at all with Reduce Motion.
        public func fhAnimation<V: Equatable>(
            _ duration: DesignTokens.Duration, _ easing: DesignTokens.Easing = .standard, value: V
        ) -> some View {
            modifier(ReducibleAnimation(animation: .fh(duration, easing), value: value))
        }
    }

    private struct ReducibleAnimation<V: Equatable>: ViewModifier {
        let animation: Animation
        let value: V
        @Environment(\.accessibilityReduceMotion) private var reduceMotion

        func body(content: Content) -> some View {
            content.animation(reduceMotion ? nil : animation, value: value)
        }
    }

    /// Runs `body` with a design-system animation unless Reduce Motion is on.
    @MainActor
    public func withFHAnimation(
        _ duration: DesignTokens.Duration, _ easing: DesignTokens.Easing = .standard, reduceMotion: Bool,
        _ body: () -> Void
    ) {
        if reduceMotion {
            body()
        } else {
            withAnimation(.fh(duration, easing), body)
        }
    }

    extension DesignTokens.Radius {
        public var value: CGFloat { CGFloat(points) }
    }

    /// Spacing steps: `Space.s4` is 16 pt.
    public enum Space {
        public static let s1: CGFloat = 4
        public static let s2: CGFloat = 8
        public static let s3: CGFloat = 12
        public static let s4: CGFloat = 16
        public static let s6: CGFloat = 24
        public static let s8: CGFloat = 32
        public static let s10: CGFloat = 40
        public static let s12: CGFloat = 48
        public static let s16: CGFloat = 64
        public static let s24: CGFloat = 96
    }
#endif
