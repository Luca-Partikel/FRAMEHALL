import FramehallKit
import FramehallUI
import SwiftUI
import UIKit

@main
struct FramehallApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @State private var model: AppModel
    @State private var downloads: DownloadCenter
    @State private var showsIntro: Bool
    private let seedsDemoDownloads: Bool
    private let launch: LaunchOptions

    init() {
        MonaSans.register()
        let launch = LaunchOptions(arguments: ProcessInfo.processInfo.arguments)
        let platform: ClientPlatform = UIDevice.current.userInterfaceIdiom == .pad ? .ipados : .ios
        let client = ClientInfo(
            deviceName: UIDevice.current.name, platform: platform, version: Bundle.main.shortVersion)
        let environment = launch.environment(client: client)
        let offline = launch.downloadCenter(trust: environment.trust)
        AppDelegate.transfer = offline.transfer
        _model = State(initialValue: AppModel(environment: environment))
        _downloads = State(initialValue: offline.center)
        _showsIntro = State(initialValue: !launch.skipsIntro && IntroPreferences.playsIntro)
        seedsDemoDownloads = launch.usesDemoCore
        self.launch = launch
    }

    var body: some Scene {
        WindowGroup {
            RootView(model: model, launch: launch, showsIntro: $showsIntro)
                .managesDownloads(downloads, for: model, seedingDemo: seedsDemoDownloads)
                .preferredColorScheme(.dark)
                .tint(Color.fh.accent)
        }
    }
}

/// Hands the system's background-download events to the download transfer.
final class AppDelegate: NSObject, UIApplicationDelegate {
    @MainActor static var transfer: BackgroundChunkTransfer?

    func application(
        _ application: UIApplication, handleEventsForBackgroundURLSession identifier: String,
        completionHandler: @escaping () -> Void
    ) {
        guard identifier == BackgroundChunkTransfer.sessionIdentifier, let transfer = Self.transfer else {
            completionHandler()
            return
        }
        nonisolated(unsafe) let finish = completionHandler
        transfer.setSystemCompletionHandler { DispatchQueue.main.async { finish() } }
    }
}
