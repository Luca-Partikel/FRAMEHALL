#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI

    /// The intro's hall as a full-bleed background, framed so its doorway sits where the
    /// screen wants it (`door`, as a fraction of the view), as far as the picture allows.
    /// The same frame the intro ends on, so the screens after it continue the scene.
    public struct HallBackdrop: View {
        let image: Image
        let still: StageLayout.Still
        let door: UnitPoint
        let scrim: Scrim

        public enum Scrim: Sendable {
            /// Darkens the leading side for a column of text (landscape).
            case leading
            /// Darkens the lower part for content under the doorway (portrait).
            case bottom(from: Double)
            /// Runs out into the canvas from `from` down, so a band of the hall has no edge.
            case fade(from: Double)
            case none
        }

        public init(_ image: Image, still: StageLayout.Still, door: UnitPoint, scrim: Scrim) {
            self.image = image
            self.still = still
            self.door = door
            self.scrim = scrim
        }

        public var body: some View {
            GeometryReader { proxy in
                let frame = Self.frame(still: still, in: proxy.size, door: door)
                image.resizable()
                    .frame(width: frame.width, height: frame.height)
                    .offset(x: frame.minX, y: frame.minY)
                    .frame(width: proxy.size.width, height: proxy.size.height, alignment: .topLeading)
                    .clipped()
                    // On the visible part only: the picture itself reaches past the view.
                    .overlay { scrimView }
            }
            .ignoresSafeArea()
            .accessibilityHidden(true)
        }

        @ViewBuilder private var scrimView: some View {
            switch scrim {
            case .leading:
                LinearGradient(
                    stops: [
                        .init(color: Color.fh.canvas.opacity(0.94), location: 0),
                        .init(color: Color.fh.canvas.opacity(0.82), location: 0.36),
                        .init(color: Color.fh.canvas.opacity(0), location: 0.62),
                    ], startPoint: .leading, endPoint: .trailing)
            case .bottom(let from):
                LinearGradient(
                    stops: [
                        .init(color: Color.fh.canvas.opacity(0), location: max(0, from - 0.14)),
                        .init(color: Color.fh.canvas.opacity(0.9), location: from),
                        .init(color: Color.fh.canvas.opacity(0.96), location: 1),
                    ], startPoint: .top, endPoint: .bottom)
            case .fade(let from):
                // Eased (smoothstep), so the ramp shows no band where it starts or ends.
                LinearGradient(
                    stops: (0...8).map { step in
                        let t = Double(step) / 8
                        return .init(
                            color: Color.fh.canvas.opacity(t * t * (3 - 2 * t)),
                            location: from + (1 - from) * t)
                    }, startPoint: .top, endPoint: .bottom)
            case .none:
                EmptyView()
            }
        }

        /// The picture's rect: it fills the view and moves the doorway towards `door`.
        public static func frame(still: StageLayout.Still, in size: CGSize, door: UnitPoint) -> CGRect {
            let scale = max(size.width / still.size.width, size.height / still.size.height)
            let width = still.size.width * scale
            let height = still.size.height * scale
            let doorX = still.door.midX * scale
            let doorY = still.door.midY * scale
            let x = min(0, max(size.width - width, size.width * door.x - doorX))
            let y = min(0, max(size.height - height, size.height * door.y - doorY))
            return CGRect(x: x, y: y, width: width, height: height)
        }
    }
#endif
