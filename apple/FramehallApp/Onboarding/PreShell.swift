import FramehallKit
import FramehallUI
import SwiftUI

/// The shared layout of the screens before the app (DESIGN_SYSTEM §3, "Using them"): the
/// wordmark with where you are, a wide display title, the form without a card around it and
/// the server in the footer, over the hall the intro ends on.
///
/// - iPhone: the doorway in a band above the form that fades into the canvas.
/// - iPad landscape: the hall fills the screen, the doorway on the right, the form in a
///   column on the left, centred in the height.
/// - iPad portrait: the doorway in the upper half, the form below it.
struct PreShell<Content: View>: View {
    var context: String?
    let title: String
    var lead: String?
    var footer: String?
    @ViewBuilder var content: Content
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass

    var body: some View {
        GeometryReader { proxy in
            let size = proxy.size
            // The layout follows the window, not the room the keyboard leaves: switching it
            // while a field is edited would rebuild the form and close the keyboard again.
            let insets = proxy.safeAreaInsets
            let window = CGSize(
                width: size.width + insets.leading + insets.trailing, height: size.height + insets.top + insets.bottom)
            if horizontalSizeClass == .regular && min(window.width, window.height) >= 600 {
                if window.width > window.height {
                    landscape(size)
                } else {
                    portrait(size)
                }
            } else {
                compact
            }
        }
        .background(Color.fh.canvas)
    }

    // MARK: iPad

    private func landscape(_ size: CGSize) -> some View {
        let inset = max(Space.s12, size.width * 0.075)
        let column = min(500, size.width * 0.4)
        return ZStack(alignment: .topLeading) {
            HallBackdrop(
                Image("IntroLandscapeLast"), still: .landscape, door: UnitPoint(x: 0.72, y: 0.42), scrim: .leading)
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    header
                    Spacer(minLength: Space.s10)
                    titleBlock(.display2)
                        .padding(.bottom, Space.s8)
                    content
                    Spacer(minLength: Space.s10)
                    footerText
                }
                .frame(width: column, alignment: .leading)
                .frame(minHeight: size.height - 2 * Space.s10, alignment: .topLeading)
                .padding(.leading, inset)
                .padding(.vertical, Space.s10)
            }
            .scrollBounceBehavior(.basedOnSize)
        }
    }

    private func portrait(_ size: CGSize) -> some View {
        let inset = max(Space.s12, size.width * 0.085)
        return ZStack(alignment: .topLeading) {
            // The doorway sits right of the column, and the scrim is dark before the text
            // starts, so no line runs across the lit door.
            HallBackdrop(
                Image("IntroPortraitLast"), still: .portrait, door: UnitPoint(x: 0.74, y: 0.24),
                scrim: .bottom(from: 0.42))
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    header
                    Spacer(minLength: size.height * 0.34)
                    titleBlock(.display2)
                        .frame(maxWidth: 560, alignment: .leading)
                        .padding(.bottom, Space.s8)
                    content
                        .frame(maxWidth: 560, alignment: .leading)
                    Spacer(minLength: Space.s10)
                    footerText
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .frame(minHeight: size.height - 2 * Space.s10, alignment: .topLeading)
                .padding(.horizontal, inset)
                .padding(.vertical, Space.s10)
            }
            .scrollBounceBehavior(.basedOnSize)
        }
    }

    // MARK: iPhone

    private var compact: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                // The hall runs out into the canvas behind the header: no edge, and the
                // wordmark sits on dark instead of the lit doorway.
                HallBackdrop(
                    Image("IntroPortraitLast"), still: .portrait, door: UnitPoint(x: 0.6, y: 0.5),
                    scrim: .fade(from: 0.45))
                    .frame(height: 320)
                VStack(alignment: .leading, spacing: Space.s8) {
                    header
                    titleBlock(.display3)
                    content
                    footerText
                }
                .padding(.horizontal, Space.s4 + Space.s1)
                .padding(.bottom, Space.s10)
                .offset(y: -Space.s10)
            }
        }
        .scrollBounceBehavior(.basedOnSize)
        .ignoresSafeArea(edges: .top)
    }

    // MARK: Pieces

    private func titleBlock(_ style: DesignTokens.TextStyle) -> some View {
        VStack(alignment: .leading, spacing: Space.s3) {
            Text(title)
                .textStyle(style)
                .foregroundStyle(Color.fh.fg)
                .accessibilityAddTraits(.isHeader)
                .fixedSize(horizontal: false, vertical: true)
            if let lead {
                Text(lead)
                    .textStyle(.bodyLarge)
                    .foregroundStyle(Color.fh.fgMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    @ViewBuilder private var footerText: some View {
        if let footer {
            Text(footer)
                .textStyle(.caption)
                .foregroundStyle(Color.fh.fgSubtle)
        }
    }

    private var header: some View {
        HStack(alignment: .center) {
            Wordmark()
            Spacer(minLength: Space.s4)
            if let context {
                Text(context)
                    .textStyle(.bodySmall)
                    .foregroundStyle(Color.fh.fgMuted)
                    .multilineTextAlignment(.trailing)
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel(Text(["FRAMEHALL", context].compactMap { $0 }.joined(separator: ", ")))
    }
}

extension ServerRecord {
    /// "Hall of Frames · media.example.com"
    var footerText: String {
        "\(name) · \(address.description)"
    }
}
