import Foundation

#if canImport(CoreGraphics)
    import CoreGraphics
#endif

/// Curves and helpers for the hall scene, the same as the motion spec's prototype
/// (design/profile-transition/prototype/index.html) so both render identical frames.
public enum StageEase {
    /// A CSS `cubic-bezier(x1, y1, x2, y2)` curve.
    public struct Curve: Sendable {
        let x1, y1, x2, y2: Double

        public init(_ x1: Double, _ y1: Double, _ x2: Double, _ y2: Double) {
            self.x1 = x1
            self.y1 = y1
            self.x2 = x2
            self.y2 = y2
        }

        public func callAsFunction(_ x: Double) -> Double {
            if x <= 0 { return 0 }
            if x >= 1 { return 1 }
            var low = 0.0
            var high = 1.0
            for _ in 0..<28 {
                let mid = (low + high) / 2
                if sample(mid, x1, x2) < x { low = mid } else { high = mid }
            }
            return sample((low + high) / 2, y1, y2)
        }

        private func sample(_ t: Double, _ a: Double, _ b: Double) -> Double {
            ((1 - 3 * b + 3 * a) * t + (3 * b - 6 * a)) * t * t + 3 * a * t
        }
    }

    /// `--ease-standard`
    public static let standard = Curve(0.2, 0, 0, 1)
    /// `--ease-enter`
    public static let enter = Curve(0.05, 0.7, 0.1, 1)
    /// `--ease-exit`
    public static let exit = Curve(0.3, 0, 0.8, 0.15)
    /// The frame's flight: leaves fast, lands softly.
    public static let travel = Curve(0.55, 0, 0.1, 1)
    /// The door opening on a selection.
    public static let zoom = Curve(0.65, 0, 0.35, 1)

    /// Progress of a step that starts at `start` and lasts `duration` ms, eased.
    public static func progress(_ t: Double, _ start: Double, _ duration: Double, _ curve: Curve = standard) -> Double {
        curve(min(1, max(0, (t - start) / duration)))
    }
}

func lerp(_ a: Double, _ b: Double, _ p: Double) -> Double { a + (b - a) * p }

func clamp01(_ x: Double) -> Double { min(1, max(0, x)) }

extension CGRect {
    func lerp(to other: CGRect, _ p: Double) -> CGRect {
        CGRect(
            x: FramehallKit.lerp(minX, other.minX, p), y: FramehallKit.lerp(minY, other.minY, p),
            width: FramehallKit.lerp(width, other.width, p), height: FramehallKit.lerp(height, other.height, p))
    }

    func inflated(by d: Double) -> CGRect {
        CGRect(x: minX - d, y: minY - d, width: width + 2 * d, height: height + 2 * d)
    }

    func scaledAroundCenter(_ s: Double) -> CGRect {
        CGRect(
            x: minX + width * (1 - s) / 2, y: minY + height * (1 - s) / 2, width: width * s, height: height * s)
    }
}
