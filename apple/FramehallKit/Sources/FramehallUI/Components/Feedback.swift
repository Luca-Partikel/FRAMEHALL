#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI

    /// An inline message above a form or in a list: tinted background, icon beside the text,
    /// optional fix as a button. Errors that appear after an action are announced.
    public struct Notice<Actions: View>: View {
        let tone: Tone
        let title: String?
        let message: String
        let actions: Actions

        public init(_ tone: Tone, title: String? = nil, message: String, @ViewBuilder actions: () -> Actions) {
            self.tone = tone
            self.title = title
            self.message = message
            self.actions = actions()
        }

        public var body: some View {
            HStack(alignment: .firstTextBaseline, spacing: Space.s3) {
                Image(systemName: icon)
                    .foregroundStyle(tone.foreground)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: Space.s2) {
                    if let title {
                        Text(title).textStyle(.body, weight: 600).foregroundStyle(Color.fh.fg)
                    }
                    Text(message).textStyle(.bodySmall).foregroundStyle(Color.fh.fg)
                        .fixedSize(horizontal: false, vertical: true)
                    actions
                }
                Spacer(minLength: 0)
            }
            .padding(Space.s3 + Space.s1)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(tone.background, in: RoundedRectangle(cornerRadius: DesignTokens.Radius.md.value, style: .continuous))
            .accessibilityElement(children: .combine)
            .onAppear {
                guard tone == .danger || tone == .warning else { return }
                #if os(iOS)
                    AccessibilityNotification.Announcement(message).post()
                #endif
            }
        }

        private var icon: String {
            switch tone {
            case .danger: "exclamationmark.circle"
            case .warning: "exclamationmark.triangle"
            case .success: "checkmark.circle"
            case .info, .accent, .neutral: "info.circle"
            }
        }
    }

    extension Notice where Actions == EmptyView {
        public init(_ tone: Tone, title: String? = nil, message: String) {
            self.init(tone, title: title, message: message) { EmptyView() }
        }
    }

    /// A standalone state (DESIGN_SYSTEM `ErrorState` and `EmptyState`): left-aligned, icon
    /// beside the title, a human explanation, Core's problem code for support, and the next step.
    public struct StatePanel<Actions: View>: View {
        let systemImage: String
        let tone: Tone
        let title: String
        let message: String
        let code: String?
        let actions: Actions

        public init(
            systemImage: String, tone: Tone = .neutral, title: String, message: String, code: String? = nil,
            @ViewBuilder actions: () -> Actions
        ) {
            self.systemImage = systemImage
            self.tone = tone
            self.title = title
            self.message = message
            self.code = code
            self.actions = actions()
        }

        public var body: some View {
            VStack(alignment: .leading, spacing: Space.s4) {
                HStack(alignment: .firstTextBaseline, spacing: Space.s3) {
                    Image(systemName: systemImage)
                        .foregroundStyle(tone == .neutral ? Color.fh.fgMuted : tone.foreground)
                        .accessibilityHidden(true)
                    Text(title)
                        .textStyle(.title3, weight: 600)
                        .foregroundStyle(Color.fh.fg)
                        .accessibilityAddTraits(.isHeader)
                }
                Text(message)
                    .textStyle(.body)
                    .foregroundStyle(Color.fh.fgMuted)
                    .fixedSize(horizontal: false, vertical: true)
                if let code {
                    Text("Code: \(code)")
                        .font(.system(.caption, design: .monospaced))
                        .foregroundStyle(Color.fh.fgSubtle)
                        .selectableText()
                }
                HStack(spacing: Space.s3) { actions }
            }
            .padding(Space.s6)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.fh.surface, in: RoundedRectangle(cornerRadius: DesignTokens.Radius.lg.value, style: .continuous))
        }
    }

    extension StatePanel where Actions == EmptyView {
        public init(systemImage: String, tone: Tone = .neutral, title: String, message: String, code: String? = nil) {
            self.init(systemImage: systemImage, tone: tone, title: title, message: message, code: code) {
                EmptyView()
            }
        }
    }

    /// A short status or quality label in sentence case, flat tint.
    public struct Badge: View {
        let text: String
        let tone: Tone

        public init(_ text: String, tone: Tone = .neutral) {
            self.text = text
            self.tone = tone
        }

        public var body: some View {
            Text(text)
                .textStyle(.caption, weight: 600)
                .foregroundStyle(tone.foreground)
                .padding(.horizontal, Space.s2)
                .padding(.vertical, 2)
                .background(tone.background, in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm.value, style: .continuous))
        }
    }

    /// A labelled short wait.
    public struct LoadingLabel: View {
        let text: String

        public init(_ text: String) { self.text = text }

        public var body: some View {
            HStack(spacing: Space.s3) {
                ProgressView().tint(Color.fh.accent)
                Text(text).textStyle(.body).foregroundStyle(Color.fh.fgMuted)
            }
            .accessibilityElement(children: .combine)
        }
    }

    /// Artwork with the design system's scrims, so text on top stays legible. The only place
    /// gradients appear.
    public struct Backdrop: View {
        let image: Image
        let edges: Edges
        let alignment: Alignment

        public struct Edges: OptionSet, Sendable {
            public let rawValue: Int
            public init(rawValue: Int) { self.rawValue = rawValue }
            public static let bottom = Edges(rawValue: 1)
            public static let leading = Edges(rawValue: 2)
        }

        public init(_ image: Image, scrims edges: Edges = [.bottom], alignment: Alignment = .center) {
            self.image = image
            self.edges = edges
            self.alignment = alignment
        }

        public var body: some View {
            GeometryReader { proxy in
                image
                    .resizable()
                    .aspectRatio(contentMode: .fill)
                    .frame(width: proxy.size.width, height: proxy.size.height, alignment: alignment)
                    .clipped()
                    .overlay {
                        if edges.contains(.bottom) {
                            LinearGradient(
                                stops: [
                                    .init(color: Self.canvas(0.94), location: 0),
                                    .init(color: Self.canvas(0.6), location: 0.38),
                                    .init(color: Self.canvas(0), location: 0.72),
                                ], startPoint: .bottom, endPoint: .top)
                        }
                    }
                    .overlay {
                        if edges.contains(.leading) {
                            LinearGradient(
                                stops: [
                                    .init(color: Self.canvas(0.92), location: 0),
                                    .init(color: Self.canvas(0.55), location: 0.45),
                                    .init(color: Self.canvas(0), location: 0.8),
                                ], startPoint: .leading, endPoint: .trailing)
                        }
                    }
            }
            .accessibilityHidden(true)
            // The filled image reaches past its clipped frame; without this it swallows taps
            // meant for the form beside it (iPad sign-in screens).
            .allowsHitTesting(false)
        }

        /// `--scrim-*` colour: canvas at an opacity.
        static func canvas(_ opacity: Double) -> Color {
            Color(.canvas).opacity(opacity)
        }
    }
#endif

#if canImport(SwiftUI) && canImport(UIKit)
    import SwiftUI

    extension View {
        /// Lets people copy the text where the platform supports it (not on tvOS).
        @ViewBuilder public func selectableText() -> some View {
            #if os(tvOS)
                self
            #else
                textSelection(.enabled)
            #endif
        }

        /// Rows on the canvas separated by hairlines: lists are rows, not cards.
        public func fhListSection() -> some View {
            self
                .listRowBackground(Color.fh.canvas)
                #if os(iOS)
                    .listRowSeparatorTint(Color.fh.line)
                    .listSectionSeparator(.hidden, edges: .top)
                #endif
        }
    }
#endif
