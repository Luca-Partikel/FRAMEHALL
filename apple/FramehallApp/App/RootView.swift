import FramehallKit
import FramehallUI
import SwiftUI

/// Shows the screen for the app's phase. The hall scene (intro, then the profile picker)
/// lies on top while it runs.
struct RootView: View {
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
    }

    /// The intro at a cold start; afterwards the picker whenever a profile is chosen.
    private var sceneEntrance: StageTimeline.Entrance? {
        if showsIntro { return .intro }
        return model.phase == .chooseProfile ? .picker : nil
    }

    static let media = HallScene.Media(
        landscapeFilm: Bundle.main.url(forResource: "IntroLandscape", withExtension: "mp4"),
        portraitFilm: Bundle.main.url(forResource: "IntroPortrait", withExtension: "mp4"),
        landscapeStill: Image("IntroLandscapeLast"), portraitStill: Image("IntroPortraitLast"),
        jingle: IntroPreferences.jingle())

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
            LoadingLabel(String(localized: "Opening FRAMEHALL"))
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .connect:
            ConnectView(model: model)
        case .signIn:
            SignInView(model: model)
        case .changePassword:
            PasswordChangeView(model: model)
        case .chooseProfile:
            // The hall scene draws the picker.
            Color.fh.canvas.ignoresSafeArea()
        case .home:
            MainView(model: model)
        case .serverUnavailable(let failure):
            UnavailableView(model: model, failure: failure)
        case .certificateChanged(let presented):
            CertificateChangedView(model: model, presented: presented)
        }
    }
}
