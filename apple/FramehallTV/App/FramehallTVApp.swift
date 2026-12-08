import FramehallKit
import FramehallUI
import SwiftUI
import TVServices

@main
struct FramehallTVApp: App {
    @State private var model: AppModel
    @State private var showsIntro: Bool
    @State private var links = LinkInbox()
    private let launch: LaunchOptions

    init() {
        MonaSans.register()
        let launch = LaunchOptions(arguments: ProcessInfo.processInfo.arguments)
        let client = ClientInfo(deviceName: "Apple TV", platform: .tvos, version: Bundle.main.shortVersion)
        // With several Apple TV users (and the user-management entitlement) each person
        // opens the profile they chose last; otherwise nothing is remembered.
        let links: (any ProfileLinkStore)? =
            TVUserManager().shouldStorePreferencesForCurrentUser ? DefaultsProfileLinks() : nil
        let environment = launch.environment(client: client, profileLinks: links)
        // A TV is shared: it asks who is watching at every launch, unless the Apple TV user
        // has their own profile.
        _model = State(initialValue: AppModel(environment: environment, asksForProfileOnLaunch: true))
        _showsIntro = State(initialValue: !launch.skipsIntro && IntroPreferences.playsIntro)
        self.launch = launch
    }

    var body: some Scene {
        WindowGroup {
            TVRootView(model: model, launch: launch, showsIntro: $showsIntro)
                .preferredColorScheme(.dark)
                .tint(Color.fh.accent)
                .environment(links)
                // framehall://item/<id> and framehall://play/<id>, from the Top Shelf.
                .onOpenURL { url in
                    if let link = FramehallLink(url: url) { links.pending = link }
                }
        }
    }
}

struct TVRootView: View {
    let model: AppModel
    let launch: LaunchOptions
    @Binding var showsIntro: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        ZStack {
            Color.fh.canvas.ignoresSafeArea()
            screen
                .id(screenID)
                .transition(.opacity)
            if let entrance = sceneEntrance {
                HallScene(model: model, entrance: entrance, media: Self.media) { showsIntro = false }
                    .id(entrance == .intro ? "intro" : "picker")
                    .transition(.opacity)
                    .zIndex(1)
            }
        }
        .animation(reduceMotion ? nil : .fh(.slow, .enter), value: screenID)
        .task { await launch.start(model) }
        .onChange(of: screenID) { _, screen in
            // Signed out or on another server: what was watched leaves the Top Shelf.
            if screen == "connect" || screen == "signIn" { TopShelfPublisher.shared.clear() }
        }
    }

    private var sceneEntrance: StageTimeline.Entrance? {
        if showsIntro { return .intro }
        return model.phase == .chooseProfile ? .picker : nil
    }

    static let media = HallScene.Media(
        landscapeFilm: Bundle.main.url(forResource: "IntroLandscape", withExtension: "mp4"),
        landscapeStill: Image("IntroLandscapeLast"), jingle: IntroPreferences.jingle())

    private var screenID: String {
        switch model.phase {
        case .launching: "launching"
        case .connect: "connect"
        case .signIn: "signIn"
        case .changePassword: "changePassword"
        case .chooseProfile: "chooseProfile"
        case .home: "home"
        case .serverUnavailable: "unavailable"
        case .certificateChanged: "certificateChanged"
        }
    }

    @ViewBuilder private var screen: some View {
        switch model.phase {
        case .launching:
            LoadingLabel(String(localized: "Opening FRAMEHALL")).frame(maxWidth: .infinity, maxHeight: .infinity)
        case .connect:
            TVConnectView(model: model)
        case .signIn:
            TVSignInView(model: model)
        case .changePassword:
            TVPasswordChangeView(model: model)
        case .chooseProfile:
            Color.fh.canvas.ignoresSafeArea()
        case .home:
            TVMainView(model: model)
        case .serverUnavailable(let failure):
            TVUnavailableView(model: model, failure: failure)
        case .certificateChanged(let presented):
            TVCertificateChangedView(model: model, presented: presented)
        }
    }
}
