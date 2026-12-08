#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI

    /// The FRAMEHALL frame mark: four amethyst corners around an F, drawn from the same
    /// 64-unit paths as Studio's `Wordmark` and favicon. `corners` and `letter` (0…1) draw the
    /// strokes progressively for the intro.
    public struct FrameMark: View {
        public var corners: CGFloat
        public var letter: CGFloat

        public init(corners: CGFloat = 1, letter: CGFloat = 1) {
            self.corners = corners
            self.letter = letter
        }

        public var body: some View {
            GeometryReader { proxy in
                let side = min(proxy.size.width, proxy.size.height)
                let style = StrokeStyle(lineWidth: side * 4 / 64, lineCap: .round, lineJoin: .round)
                ZStack {
                    MarkPath(segments: Self.cornerSegments).trim(from: 0, to: corners)
                        .stroke(Color.fh.accent, style: style)
                    MarkPath(segments: Self.letterSegments).trim(from: 0, to: letter)
                        .stroke(Color.fh.fg, style: style)
                }
                .frame(width: side, height: side)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            .aspectRatio(1, contentMode: .fit)
            .accessibilityHidden(true)
        }

        static let cornerSegments: [[CGPoint]] = [
            [CGPoint(x: 14, y: 24), CGPoint(x: 14, y: 14), CGPoint(x: 24, y: 14)],
            [CGPoint(x: 40, y: 14), CGPoint(x: 50, y: 14), CGPoint(x: 50, y: 24)],
            [CGPoint(x: 50, y: 40), CGPoint(x: 50, y: 50), CGPoint(x: 40, y: 50)],
            [CGPoint(x: 24, y: 50), CGPoint(x: 14, y: 50), CGPoint(x: 14, y: 40)],
        ]

        static let letterSegments: [[CGPoint]] = [
            [CGPoint(x: 26, y: 42), CGPoint(x: 26, y: 22), CGPoint(x: 40, y: 22)],
            [CGPoint(x: 26, y: 32), CGPoint(x: 36, y: 32)],
        ]
    }

    private struct MarkPath: Shape {
        let segments: [[CGPoint]]

        func path(in rect: CGRect) -> Path {
            let scale = min(rect.width, rect.height) / 64
            var path = Path()
            for segment in segments {
                guard let first = segment.first else { continue }
                path.move(to: CGPoint(x: rect.minX + first.x * scale, y: rect.minY + first.y * scale))
                for point in segment.dropFirst() {
                    path.addLine(to: CGPoint(x: rect.minX + point.x * scale, y: rect.minY + point.y * scale))
                }
            }
            return path
        }
    }

    /// Mark and logotype. Decorative: the screen names itself elsewhere.
    public struct Wordmark: View {
        public enum Size: Sendable {
            case regular, large

            var mark: CGFloat {
                #if os(tvOS)
                    self == .large ? 96 : 56
                #else
                    self == .large ? 56 : 32
                #endif
            }
        }

        public var size: Size
        public var markOnly: Bool

        public init(size: Size = .regular, markOnly: Bool = false) {
            self.size = size
            self.markOnly = markOnly
        }

        public var body: some View {
            HStack(spacing: size.mark * 0.375) {
                FrameMark().frame(width: size.mark, height: size.mark)
                if !markOnly {
                    Logotype(style: size == .large ? .title2 : .body)
                }
            }
            .accessibilityHidden(true)
        }
    }

    /// "FRAMEHALL" in Mona Sans wide, semibold, tracked 0.32em: the one place with capitals.
    public struct Logotype: View {
        public var style: DesignTokens.TextStyle
        public var tracking: CGFloat

        public init(style: DesignTokens.TextStyle = .body, tracking: CGFloat = 0.32) {
            self.style = style
            self.tracking = tracking
        }

        public var body: some View {
            #if canImport(UIKit)
                let size = style.platformSize
                Text(verbatim: "FRAMEHALL")
                    .font(Font(MonaSans.uiFont(size: size, weight: 600, width: 125) as CTFont))
                    .tracking(size * tracking)
                    .foregroundStyle(Color.fh.fg)
                    .lineLimit(1)
                    .fixedSize()
            #else
                Text(verbatim: "FRAMEHALL")
            #endif
        }
    }
#endif
