#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import Foundation

    /// How this process was started. Release builds always use the real server and stores;
    /// debug builds accept `-demo-core` (the in-process demo server, nothing stored on the
    /// device), `-demo-signed-in` (starts signed in to it, so the intro opens into the
    /// profiles) and `-skip-intro` for UI tests and screenshots.
    public struct LaunchOptions: Sendable {
        public let usesDemoCore: Bool
        public let startsSignedIn: Bool
        public let skipsIntro: Bool

        public init(arguments: [String]) {
            #if DEBUG
                usesDemoCore = arguments.contains("-demo-core") || arguments.contains("-demo-signed-in")
                startsSignedIn = arguments.contains("-demo-signed-in")
                skipsIntro = arguments.contains("-skip-intro")
            #else
                usesDemoCore = false
                startsSignedIn = false
                skipsIntro = false
            #endif
        }

        /// Starts the model; with `-demo-signed-in` it then signs in to the demo server as a
        /// returning user would be, while the intro still plays.
        @MainActor
        public func start(_ model: AppModel) async {
            await model.start()
            #if DEBUG
                guard usesDemoCore, startsSignedIn else { return }
                do {
                    try await model.connect(to: "demo.framehall.test")
                    try await model.signIn(username: "anna", password: "amethyst-hall-2026")
                } catch {
                    // The demo server always accepts these; a failure leaves the normal way in.
                }
            #endif
        }

        /// - Parameter profileLinks: Apple TV with several users: the profile each one opens.
        public func environment(client: ClientInfo, profileLinks: (any ProfileLinkStore)? = nil) -> AppEnvironment {
            #if DEBUG
                if usesDemoCore {
                    let transport = DemoTransport()
                    // The demo server has no files: every film plays the bundled intro film.
                    return AppEnvironment(
                        client: client, credentials: InMemoryCredentialStore(), servers: InMemoryServerStore(),
                        makeTransport: { _ in transport },
                        demoMedia: Bundle.main.url(forResource: "IntroLandscape", withExtension: "mp4"),
                        profileLinks: profileLinks.map { _ in InMemoryProfileLinks() })
                }
            #endif
            #if os(tvOS)
                // Preferences are per Apple TV user; the server list is shared like the sign-in.
                let servers: any ServerStore = KeychainServerStore()
            #else
                let servers: any ServerStore = DefaultsServerStore()
            #endif
            return AppEnvironment(
                client: client, credentials: KeychainCredentialStore(), servers: servers,
                trust: ServerTrustPolicy(pins: KeychainPinStore()), profileLinks: profileLinks)
        }
    }

    extension LaunchOptions {
        /// The download center, with the background transfer the app delegate reconnects.
        /// The demo server keeps its examples in a throwaway folder and transfers nothing.
        @MainActor
        public func downloadCenter(trust: ServerTrustPolicy) -> (center: DownloadCenter, transfer: BackgroundChunkTransfer?) {
            #if DEBUG
                if usesDemoCore {
                    let root = FileManager.default.temporaryDirectory
                        .appendingPathComponent("framehall-demo-downloads-\(UUID().uuidString)", isDirectory: true)
                    let suite = "framehall-demo-\(UUID().uuidString)"
                    let center = DownloadCenter(
                        store: OfflineStore(root: root), transfer: IdleChunkTransfer(),
                        defaults: UserDefaults(suiteName: suite) ?? .standard)
                    return (center, nil)
                }
            #endif
            let root = OfflineStore.defaultRoot()
            let transfer = BackgroundChunkTransfer(root: root, trust: trust)
            return (DownloadCenter(store: OfflineStore(root: root), transfer: transfer), transfer)
        }
    }

    extension Bundle {
        public var shortVersion: String {
            object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0"
        }
    }
#endif
