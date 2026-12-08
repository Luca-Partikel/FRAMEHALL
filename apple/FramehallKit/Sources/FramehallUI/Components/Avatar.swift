#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI

    /// A profile's picture, or its initials on its tone (same tone as in Studio). Decorative:
    /// the name is always shown or announced next to it.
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
        let picture: UIImage?

        public init(name: String, size: Size = .medium, locked: Bool = false, picture: UIImage? = nil) {
            self.name = name
            self.size = size
            self.locked = locked
            self.picture = picture
        }

        public var body: some View {
            let shape = RoundedRectangle(cornerRadius: size.radius.value * (size == .extraLarge ? 1.5 : 1), style: .continuous)
            ZStack {
                Color.fh.tone(ProfileIdentity.tone(for: name))
                if let picture {
                    Image(uiImage: picture)
                        .resizable()
                        .scaledToFill()
                        .transition(.opacity)
                } else {
                    Text(ProfileIdentity.initials(for: name))
                        .textStyle(size.style, weight: 600)
                        .foregroundStyle(Color.fh.fg)
                        .minimumScaleFactor(0.5)
                }
            }
            .frame(width: size.side, height: size.side)
            .clipShape(shape)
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

    /// `Avatar` for a profile: its picture from the server once loaded, its initials until
    /// then and without one.
    public struct ProfileAvatar: View {
        let model: AppModel
        let profile: Profile
        let size: Avatar.Size
        let locked: Bool
        @State private var picture: UIImage?

        public init(model: AppModel, profile: Profile, size: Avatar.Size = .medium, locked: Bool = false) {
            self.model = model
            self.profile = profile
            self.size = size
            self.locked = locked
        }

        public var body: some View {
            Avatar(name: profile.displayName, size: size, locked: locked, picture: picture)
                .task(id: profile.avatar) {
                    if let cached = ProfilePicture.cached(profile.avatar) {
                        picture = cached
                        return
                    }
                    let loaded = await ProfilePicture.load(model: model, path: profile.avatar)
                    guard !Task.isCancelled else { return }
                    withAnimation(.easeOut(duration: 0.2)) { picture = loaded }
                }
        }
    }

    /// Profile pictures are one 512 x 512 JPEG each, kept at that size in `ArtworkCache`.
    enum ProfilePicture {
        static let side = 512

        @MainActor static func cached(_ path: String?) -> UIImage? {
            path.flatMap { ArtworkCache.shared.image("\($0)#\(side)") }
        }

        @MainActor static func load(model: AppModel, path: String?) async -> UIImage? {
            await ArtworkCache.load(model: model, path: path, width: side)
        }
    }
#endif
