#if canImport(SwiftUI) && canImport(UIKit)
    import CoreText
    import FramehallKit
    import SwiftUI
    import UIKit

    /// Mona Sans, the only typeface (DESIGN_SYSTEM §2.2). Bundled unmodified as the variable
    /// font (SIL OFL 1.1, Resources/Fonts/OFL.txt) and set through its `wght` and `wdth` axes.
    public enum MonaSans {
        static let postScriptName = "MonaSansVF-Regular"
        private static let weightAxis = 0x7767_6874  // 'wght'
        private static let widthAxis = 0x7764_7468  // 'wdth'

        /// Registers the font for this process. Safe to call more than once.
        public static func register() {
            _ = registration
        }

        private static let registration: Bool = {
            guard let url = Bundle.module.url(forResource: "MonaSansVF", withExtension: "ttf", subdirectory: "Fonts")
            else { return false }
            return CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
        }()

        /// The font's licence (SIL OFL 1.1), shown in the apps' About screens.
        public static var licenceText: String {
            guard let url = Bundle.module.url(forResource: "OFL", withExtension: "txt", subdirectory: "Fonts"),
                let text = try? String(contentsOf: url, encoding: .utf8)
            else { return "SIL Open Font License 1.1" }
            return text
        }

        /// The font at a size, weight (200…900) and width (75…125).
        public static func uiFont(size: CGFloat, weight: Double, width: Double = 100) -> UIFont {
            register()
            let variation: [NSNumber: NSNumber] = [
                NSNumber(value: weightAxis): NSNumber(value: weight),
                NSNumber(value: widthAxis): NSNumber(value: width),
            ]
            let descriptor = UIFontDescriptor(fontAttributes: [
                .name: postScriptName,
                UIFontDescriptor.AttributeName(rawValue: kCTFontVariationAttribute as String): variation,
            ])
            return UIFont(descriptor: descriptor, size: size)
        }
    }

    extension DesignTokens.TextStyle {
        /// Point size on this platform before Dynamic Type. tvOS has its own ten-foot scale.
        var platformSize: CGFloat {
            #if os(tvOS)
                switch self {
                case .display1: 96
                case .display2: 76
                case .display3: 57
                case .title1: 48
                case .title2: 38
                case .title3: 32
                case .bodyLarge: 31
                case .body: 29
                case .bodySmall: 25
                case .caption: 23
                }
            #else
                CGFloat(size)
            #endif
        }

        #if !os(tvOS)
            /// The Dynamic Type style the size scales with (tvOS has no Dynamic Type scaling).
            var uiTextStyle: UIFont.TextStyle {
                switch self {
                case .display1, .display2, .display3: .largeTitle
                case .title1: .title1
                case .title2: .title2
                case .title3: .title3
                case .bodyLarge, .body: .body
                case .bodySmall: .footnote
                case .caption: .caption1
                }
            }
        #endif
    }

    /// A type style resolved for the current Dynamic Type size.
    struct ResolvedType {
        let font: UIFont
        let tracking: CGFloat
        let lineSpacing: CGFloat

        init(_ style: DesignTokens.TextStyle, weight: Double?, dynamicTypeSize: DynamicTypeSize) {
            var size = style.platformSize
            #if !os(tvOS)
                let traits = UITraitCollection(preferredContentSizeCategory: UIContentSizeCategory(dynamicTypeSize))
                size = UIFontMetrics(forTextStyle: style.uiTextStyle).scaledValue(for: size, compatibleWith: traits)
            #endif
            font = MonaSans.uiFont(size: size, weight: weight ?? style.weight, width: style.width)
            tracking = size * style.letterSpacingEm
            lineSpacing = max(0, size * style.lineHeight - font.lineHeight)
        }
    }

    struct TypeStyleModifier: ViewModifier {
        let style: DesignTokens.TextStyle
        let weight: Double?
        @Environment(\.dynamicTypeSize) private var dynamicTypeSize

        func body(content: Content) -> some View {
            let resolved = ResolvedType(style, weight: weight, dynamicTypeSize: dynamicTypeSize)
            content
                .font(Font(resolved.font as CTFont))
                .tracking(resolved.tracking)
                .lineSpacing(resolved.lineSpacing)
        }
    }

    extension View {
        /// Sets a design-system type style: `.textStyle(.body)`, `.textStyle(.body, weight: 500)`.
        public func textStyle(_ style: DesignTokens.TextStyle, weight: Double? = nil) -> some View {
            modifier(TypeStyleModifier(style: style, weight: weight))
        }
    }

    extension Font {
        /// A Mona Sans font for places that take a `Font` (navigation titles, pickers).
        public static func mona(_ style: DesignTokens.TextStyle, weight: Double? = nil) -> Font {
            Font(ResolvedType(style, weight: weight, dynamicTypeSize: .large).font as CTFont)
        }
    }
#endif
