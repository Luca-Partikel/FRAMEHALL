#if canImport(AVKit) && canImport(UIKit)
    import AVFoundation
    import AVKit
    import FramehallKit
    import UIKit

    /// What both players (stream and download) share around the system player: the audio
    /// session for films, the system's own audio menu (the profile's language chosen, a new
    /// choice remembered), and on iPhone and iPad the system's close button, swipe down to
    /// close and picture in picture.
    @MainActor
    class SystemPlayerCoordinator: NSObject {
        /// The system player. Kept while it is open or plays in picture in picture.
        var controller: AVPlayerViewController?
        /// Closes the screen the player was opened from.
        var onClose: () -> Void = {}
        /// The audio tracks the system menu offers for the current item; nil until known.
        private(set) var nativeAudioOptions: Int?
        /// The language of the audio option playing now, as the system player names it.
        private(set) var nativeAudioTag: String?
        private(set) var finished = false
        private(set) var inPictureInPicture = false
        private var audioGroup: AVMediaSelectionGroup?
        private weak var audioItem: AVPlayerItem?
        private var selectionObserver: (any NSObjectProtocol)?
        /// The player that plays on in picture in picture after its screen closed.
        private static var kept: SystemPlayerCoordinator?
        /// The player whose audio session is active.
        private static var audioOwner: ObjectIdentifier?

        // MARK: For the players

        /// Ends playback: reports the position and stops the player. Runs once.
        func endPlayback() {}

        /// The language the profile wants to hear, in any form (`deu`, `de`).
        var preferredAudioLanguage: String? { nil }

        /// The user chose another audio option in the system menu.
        func audioOptionChosen(_ tag: String?) {}

        /// The system menu's audio options are known, or changed with a new item.
        func nativeAudioChanged() {}

        // MARK: Life cycle

        /// A player opens: one still playing in picture in picture ends, and films play with
        /// sound even with the ring switch on silent (and in picture in picture).
        func opens(_ controller: AVPlayerViewController) {
            self.controller = controller
            if let kept = Self.kept, kept !== self {
                kept.finish()
                kept.controller?.player = nil
            }
            Self.audioOwner = ObjectIdentifier(self)
            let session = AVAudioSession.sharedInstance()
            try? session.setCategory(.playback, mode: .moviePlayback)
            try? session.setActive(true)
            #if os(iOS)
                controller.delegate = self
                controller.allowsPictureInPicturePlayback = true
                controller.canStartPictureInPictureAutomaticallyFromInline = true
            #endif
        }

        final func finish() {
            guard !finished else { return }
            finished = true
            if let selectionObserver { NotificationCenter.default.removeObserver(selectionObserver) }
            selectionObserver = nil
            endPlayback()
            if Self.kept === self { Self.kept = nil }
            if Self.audioOwner == ObjectIdentifier(self) {
                Self.audioOwner = nil
                try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
            }
        }

        /// SwiftUI took the player's screen away (closed, or the session ended): playback
        /// ends, unless it goes on in picture in picture.
        func screenGone() {
            guard !inPictureInPicture else { return }
            finish()
            #if os(iOS)
                // A session that ended while the player was up: the screen below shows why.
                if let controller, controller.presentingViewController != nil, !controller.isBeingDismissed {
                    controller.presentingViewController?.dismiss(animated: true)
                }
            #endif
        }

        /// The user closed the system player (its close button or a swipe down).
        func playerClosed() {
            guard !finished, !inPictureInPicture else { return }
            finish()
            let close = onClose
            onClose = {}
            close()
        }

        /// The system player went away. In picture in picture the film plays on in the small
        /// window, so only the screen around it closes.
        func playerDismissed() {
            guard inPictureInPicture else {
                playerClosed()
                return
            }
            let close = onClose
            onClose = {}
            close()
        }

        // MARK: The system audio menu

        /// Chooses the profile's language among the item's audio options and watches the
        /// system menu for a choice of the user's own.
        func prepareAudio(for item: AVPlayerItem) {
            if let selectionObserver { NotificationCenter.default.removeObserver(selectionObserver) }
            selectionObserver = nil
            audioGroup = nil
            audioItem = item
            Task { @MainActor [weak self] in
                let group = try? await item.asset.loadMediaSelectionGroup(for: .audible)
                guard let self, !self.finished, self.audioItem === item else { return }
                guard let group else {
                    self.nativeAudioOptions = 0
                    self.nativeAudioChanged()
                    return
                }
                if let wanted = self.preferredAudioLanguage,
                   let option = group.options.first(where: { PlaybackTracks.sameLanguage(Self.tag(of: $0), wanted) }),
                   item.currentMediaSelection.selectedMediaOption(in: group) != option
                {
                    item.select(option, in: group)
                }
                self.audioGroup = group
                self.nativeAudioOptions = group.options.count
                self.nativeAudioTag = item.currentMediaSelection.selectedMediaOption(in: group).flatMap(Self.tag(of:))
                self.selectionObserver = NotificationCenter.default.addObserver(
                    forName: AVPlayerItem.mediaSelectionDidChangeNotification, object: item, queue: .main
                ) { [weak self] _ in
                    MainActor.assumeIsolated { self?.audioSelectionChanged() }
                }
                self.nativeAudioChanged()
            }
        }

        private func audioSelectionChanged() {
            guard !finished, let group = audioGroup, let item = audioItem,
                  let option = item.currentMediaSelection.selectedMediaOption(in: group)
            else { return }
            let tag = Self.tag(of: option)
            guard tag != nativeAudioTag else { return }
            nativeAudioTag = tag
            audioOptionChosen(tag)
        }

        static func tag(of option: AVMediaSelectionOption) -> String? {
            option.extendedLanguageTag ?? option.locale?.language.languageCode?.identifier
        }
    }

    #if os(iOS)
        /// The completion handler AVKit hands over on the main thread, for UIKit's completion.
        private struct Completion: @unchecked Sendable {
            let call: (Bool) -> Void
        }

        extension SystemPlayerCoordinator: @preconcurrency AVPlayerViewControllerDelegate {
            func playerViewController(
                _ playerViewController: AVPlayerViewController,
                willEndFullScreenPresentationWithAnimationCoordinator coordinator: any UIViewControllerTransitionCoordinator
            ) {
                coordinator.animate(alongsideTransition: nil) { [weak self] context in
                    let cancelled = context.isCancelled
                    MainActor.assumeIsolated {
                        guard !cancelled else { return }
                        self?.playerClosed()
                    }
                }
            }

            func playerViewControllerWillStartPictureInPicture(_ playerViewController: AVPlayerViewController) {
                inPictureInPicture = true
                if let kept = Self.kept, kept !== self { kept.finish() }
                Self.kept = self
            }

            func playerViewController(
                _ playerViewController: AVPlayerViewController, failedToStartPictureInPictureWithError error: any Error
            ) {
                inPictureInPicture = false
                if playerViewController.viewIfLoaded?.window != nil, Self.kept === self { Self.kept = nil }
            }

            func playerViewControllerDidStopPictureInPicture(_ playerViewController: AVPlayerViewController) {
                inPictureInPicture = false
                // Closed in the small window, without going back to the app's player.
                if playerViewController.viewIfLoaded?.window == nil { finish() }
            }

            /// Back from picture in picture: the player opens full screen again, over whatever
            /// the app shows now. Closing it then ends playback.
            func playerViewController(
                _ playerViewController: AVPlayerViewController,
                restoreUserInterfaceForPictureInPictureStopWithCompletionHandler completionHandler: @escaping (Bool) -> Void
            ) {
                let completion = Completion(call: completionHandler)
                guard playerViewController.viewIfLoaded?.window == nil, let top = Self.topViewController() else {
                    completion.call(true)
                    return
                }
                let host = PlayerPresenter(player: playerViewController, coordinator: self, closesItself: true)
                host.modalPresentationStyle = .fullScreen
                top.present(host, animated: false) {
                    MainActor.assumeIsolated {
                        host.showPlayer { completion.call(true) }
                    }
                }
            }

            private static func topViewController() -> UIViewController? {
                let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
                let windows = scenes.flatMap(\.windows)
                var top = (windows.first { $0.isKeyWindow } ?? windows.first)?.rootViewController
                while let presented = top?.presentedViewController, !presented.isBeingDismissed {
                    top = presented
                }
                return top
            }
        }

        /// Shows the system player the way iPhone and iPad expect: presented full screen, with
        /// its own close button, swipe down to close and picture in picture. SwiftUI holds only
        /// this black screen beneath it; when the player is gone, the screen closes too.
        final class PlayerPresenter: UIViewController {
            let player: AVPlayerViewController
            private weak var coordinator: SystemPlayerCoordinator?
            /// Opened by the app itself (back from picture in picture), not by SwiftUI.
            private let closesItself: Bool
            private var stage = Stage.waiting

            private enum Stage { case waiting, showing, gone }

            init(player: AVPlayerViewController, coordinator: SystemPlayerCoordinator, closesItself: Bool = false) {
                self.player = player
                self.coordinator = coordinator
                self.closesItself = closesItself
                super.init(nibName: nil, bundle: nil)
            }

            required init?(coder: NSCoder) { nil }

            override func viewDidLoad() {
                super.viewDidLoad()
                view.backgroundColor = .black
            }

            func showPlayer(then done: (@MainActor @Sendable () -> Void)? = nil) {
                stage = .showing
                player.modalPresentationStyle = .fullScreen
                present(player, animated: false) {
                    MainActor.assumeIsolated { done?() }
                }
                // Films play across the screen; turning the phone upright again still works.
                rotate(to: .landscape)
            }

            override func viewDidAppear(_ animated: Bool) {
                super.viewDidAppear(animated)
                switch stage {
                case .waiting:
                    if !closesItself { showPlayer() }
                case .showing:
                    guard presentedViewController == nil else { return }
                    stage = .gone
                    rotate(to: .portrait)
                    coordinator?.playerDismissed()
                    if closesItself { dismiss(animated: false) }
                case .gone:
                    break
                }
            }

            private func rotate(to orientations: UIInterfaceOrientationMask) {
                guard traitCollection.userInterfaceIdiom == .phone else { return }
                view.window?.windowScene?.requestGeometryUpdate(.iOS(interfaceOrientations: orientations))
            }
        }
    #endif
#endif
