#if canImport(AVKit) && os(iOS)
    import AVFoundation
    import AVKit
    import FramehallKit
    import MediaPlayer
    import Observation
    import SwiftUI
    import UIKit

    /// What the player's own controls show.
    @MainActor
    @Observable
    final class PlayerChromeState {
        let title: String
        let line: String?
        /// Through the loopback proxy a stream only exists on this device.
        let allowsAirPlay: Bool
        /// The viewer wants the film to play (it may still be loading).
        var isPlaying = false
        var isBuffering = false
        var time: Double = 0
        var duration: Double?
        var speed: Float = 1
        var menus = PlayerMenus()
        var canPictureInPicture = false
        var inPictureInPicture = false
        var onOtherScreen = false
        /// The picture fills the screen instead of fitting into it.
        var fills = false

        init(title: String, line: String?, allowsAirPlay: Bool) {
            self.title = title
            self.line = line
            self.allowsAirPlay = allowsAirPlay
        }

        /// Sets a value only when it changed, so the controls redraw only then.
        func set<Value: Equatable>(_ keyPath: ReferenceWritableKeyPath<PlayerChromeState, Value>, _ value: Value) {
            if self[keyPath: keyPath] != value { self[keyPath: keyPath] = value }
        }
    }

    /// What the player's controls do; made and used on the main actor.
    struct PlayerActions {
        var close: () -> Void
        var togglePlay: () -> Void
        var skip: (Double) -> Void
        var seek: (Double) -> Void
        var choose: (PlayerOption.Choice) -> Void
        var setSpeed: (Float) -> Void
        var fill: (Bool) -> Void
        var togglePictureInPicture: () -> Void
    }

    /// A view whose layer shows the player's picture.
    final class PlayerPictureView: UIView {
        override class var layerClass: AnyClass { AVPlayerLayer.self }
        var playerLayer: AVPlayerLayer? { layer as? AVPlayerLayer }
    }

    /// FRAMEHALL's own full-screen player for iPhone and iPad: the picture, the app's
    /// subtitles and the app's controls (close, title, ±10 seconds, play and pause, the
    /// time line, audio and subtitles, speed, AirPlay and picture in picture). Picture in
    /// picture, AirPlay and the Now Playing card on the lock screen and in Control Center
    /// come from the system.
    final class PlayerScreenController: UIViewController {
        let player: AVPlayer
        let chrome: PlayerChromeState
        /// Where the lists' choices go.
        weak var coordinator: PlayerCoordinator?
        private let subtitles: SubtitleLayerState
        private let onClose: () -> Void
        private let picture = PlayerPictureView()
        private var pictureInPicture: AVPictureInPictureController?
        private var nowPlaying: MPNowPlayingSession?
        private var observations: [NSKeyValueObservation] = []
        private var timeObserver: Any?
        /// A seek in progress: the time line shows its target until the player gets there.
        private var seekTarget: Double?
        private var seekStarted = Date.distantPast
        private(set) var ended = false
        private var closing = false

        init(player: AVPlayer, chrome: PlayerChromeState, subtitles: SubtitleLayerState, onClose: @escaping () -> Void) {
            self.player = player
            self.chrome = chrome
            self.subtitles = subtitles
            self.onClose = onClose
            super.init(nibName: nil, bundle: nil)
        }

        @available(*, unavailable)
        required init?(coder: NSCoder) {
            fatalError("PlayerScreenController is made in code")
        }

        override func viewDidLoad() {
            super.viewDidLoad()
            view.backgroundColor = .black
            picture.frame = view.bounds
            picture.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            picture.playerLayer?.player = player
            picture.playerLayer?.videoGravity = .resizeAspect
            view.addSubview(picture)

            let controls = UIHostingController(
                rootView: PlayerChrome(state: chrome, subtitles: subtitles, actions: actions))
            controls.view.backgroundColor = .clear
            addChild(controls)
            controls.view.frame = view.bounds
            controls.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(controls.view)
            controls.didMove(toParent: self)

            setUpPictureInPicture()
            setUpNowPlaying()
            watchPlayer()
        }

        private var actions: PlayerActions {
            PlayerActions(
                close: { [weak self] in self?.close() },
                togglePlay: { [weak self] in self?.togglePlay() },
                skip: { [weak self] seconds in self?.skip(by: seconds) },
                seek: { [weak self] seconds in self?.seek(to: seconds) },
                choose: { [weak self] choice in self?.coordinator?.choose(choice) },
                setSpeed: { [weak self] speed in self?.setSpeed(speed) },
                fill: { [weak self] fills in self?.fill(fills) },
                togglePictureInPicture: { [weak self] in self?.togglePictureInPicture() })
        }

        // MARK: Playback

        /// Closing takes this screen away, its controls included, so it waits until the
        /// controls' button action has returned: SwiftUI must not tear the controls down
        /// while they still run that action.
        private func close() {
            guard !closing else { return }
            closing = true
            Task { @MainActor [weak self] in self?.onClose() }
        }

        func play() {
            guard !ended else { return }
            // At the end, play starts the film again.
            if let duration = chrome.duration, player.currentTime().seconds >= duration - 0.5 {
                seek(to: 0)
            }
            // Plays at the speed chosen (`defaultRate`).
            player.play()
            refresh()
        }

        func pause() {
            guard !ended else { return }
            player.pause()
            refresh()
        }

        func togglePlay() {
            if player.rate == 0 { play() } else { pause() }
        }

        func skip(by seconds: Double) {
            let from = seekTarget ?? player.currentTime().seconds
            seek(to: PlayerClock.skip(from: from, by: seconds, duration: chrome.duration))
        }

        func seek(to seconds: Double) {
            guard !ended, seconds.isFinite else { return }
            seekTarget = seconds
            seekStarted = .now
            chrome.set(\.time, seconds)
            player.seek(to: CMTime(seconds: seconds, preferredTimescale: 600))
        }

        private func setSpeed(_ speed: Float) {
            guard !ended else { return }
            chrome.set(\.speed, speed)
            player.defaultRate = speed
            if player.rate != 0 { player.rate = speed }
        }

        private func fill(_ fills: Bool) {
            chrome.set(\.fills, fills)
            picture.playerLayer?.videoGravity = fills ? .resizeAspectFill : .resizeAspect
        }

        // MARK: The controls follow the player

        private func watchPlayer() {
            timeObserver = player.addPeriodicTimeObserver(
                forInterval: CMTime(value: 1, timescale: 4), queue: .main
            ) { [weak self] _ in
                MainActor.assumeIsolated { self?.refresh() }
            }
            let changed: @Sendable () -> Void = { [weak self] in
                guard let self else { return }
                Task { @MainActor in self.refresh() }
            }
            observations = [
                Self.watch(player, \.timeControlStatus, changed),
                Self.watch(player, \.isExternalPlaybackActive, changed),
                Self.watch(player, \.currentItem, changed),
            ]
            if let pictureInPicture {
                observations.append(Self.watch(pictureInPicture, \.isPictureInPicturePossible, changed))
            }
            refresh()
        }

        /// Key-value changes come on any thread: made outside the main actor, the handler
        /// only hands the change to the main actor.
        nonisolated private static func watch<Object: NSObject, Value>(
            _ object: Object, _ keyPath: KeyPath<Object, Value>, _ changed: @escaping @Sendable () -> Void
        ) -> NSKeyValueObservation {
            object.observe(keyPath, options: [.new]) { _, _ in changed() }
        }

        /// Brings the controls up to date with the player.
        private func refresh() {
            guard !ended else { return }
            var seconds = player.currentTime().seconds
            if let target = seekTarget {
                if abs(seconds - target) < 1.5 || Date.now.timeIntervalSince(seekStarted) > 3 {
                    seekTarget = nil
                } else {
                    seconds = target
                }
            }
            if seconds.isFinite { chrome.set(\.time, seconds) }
            let duration = player.currentItem?.duration.seconds
            chrome.set(\.duration, duration.flatMap { $0.isFinite && $0 > 0 ? $0 : nil })
            chrome.set(\.isPlaying, player.rate != 0)
            chrome.set(\.isBuffering, player.timeControlStatus == .waitingToPlayAtSpecifiedRate)
            chrome.set(\.onOtherScreen, player.isExternalPlaybackActive)
            chrome.set(\.canPictureInPicture, pictureInPicture?.isPictureInPicturePossible ?? false)
        }

        // MARK: Picture in picture

        private func setUpPictureInPicture() {
            guard AVPictureInPictureController.isPictureInPictureSupported(), let layer = picture.playerLayer else { return }
            let controller = AVPictureInPictureController(contentSource: .init(playerLayer: layer))
            controller.delegate = self
            // Leaving the app while a film plays moves it into the small window.
            controller.canStartPictureInPictureAutomaticallyFromInline = true
            pictureInPicture = controller
        }

        private func togglePictureInPicture() {
            guard !ended, let controller = pictureInPicture else { return }
            if controller.isPictureInPictureActive {
                controller.stopPictureInPicture()
            } else if controller.isPictureInPicturePossible {
                controller.startPictureInPicture()
            }
        }

        // MARK: Now Playing

        /// The lock screen's and Control Center's card: title, second line and picture from
        /// the item, time and state from the player, and buttons for play, pause, ±10
        /// seconds and the time line.
        private func setUpNowPlaying() {
            let session = MPNowPlayingSession(players: [player])
            session.automaticallyPublishesNowPlayingInfo = true
            Self.listen(to: session.remoteCommandCenter, for: self)
            session.becomeActiveIfPossible(completion: nil)
            nowPlaying = session
        }

        /// The system calls the buttons on a queue of its own: made outside the main actor,
        /// each hands its work to the main actor.
        nonisolated private static func listen(to commands: MPRemoteCommandCenter, for screen: PlayerScreenController) {
            _ = commands.playCommand.addTarget { [weak screen] _ in
                guard let screen else { return .commandFailed }
                Task { @MainActor in screen.play() }
                return .success
            }
            _ = commands.pauseCommand.addTarget { [weak screen] _ in
                guard let screen else { return .commandFailed }
                Task { @MainActor in screen.pause() }
                return .success
            }
            _ = commands.togglePlayPauseCommand.addTarget { [weak screen] _ in
                guard let screen else { return .commandFailed }
                Task { @MainActor in screen.togglePlay() }
                return .success
            }
            let interval = [NSNumber(value: PlayerClock.skipSeconds)]
            commands.skipForwardCommand.preferredIntervals = interval
            _ = commands.skipForwardCommand.addTarget { [weak screen] _ in
                guard let screen else { return .commandFailed }
                Task { @MainActor in screen.skip(by: PlayerClock.skipSeconds) }
                return .success
            }
            commands.skipBackwardCommand.preferredIntervals = interval
            _ = commands.skipBackwardCommand.addTarget { [weak screen] _ in
                guard let screen else { return .commandFailed }
                Task { @MainActor in screen.skip(by: -PlayerClock.skipSeconds) }
                return .success
            }
            _ = commands.changePlaybackPositionCommand.addTarget { [weak screen] event in
                guard let screen, let position = (event as? MPChangePlaybackPositionCommandEvent)?.positionTime else {
                    return .commandFailed
                }
                Task { @MainActor in screen.seek(to: position) }
                return .success
            }
            commands.nextTrackCommand.isEnabled = false
            commands.previousTrackCommand.isEnabled = false
        }

        // MARK: The end

        /// The screen goes: picture in picture, Now Playing and the player end with it.
        func end() {
            guard !ended else { return }
            ended = true
            if let timeObserver { player.removeTimeObserver(timeObserver) }
            timeObserver = nil
            observations.forEach { $0.invalidate() }
            observations = []
            if let nowPlaying {
                let commands = nowPlaying.remoteCommandCenter
                let all: [MPRemoteCommand] = [
                    commands.playCommand, commands.pauseCommand, commands.togglePlayPauseCommand,
                    commands.skipForwardCommand, commands.skipBackwardCommand, commands.changePlaybackPositionCommand,
                ]
                all.forEach { $0.removeTarget(nil) }
                // The player first: turning automatic publishing off removes the session's
                // observers of its players, and removing a player after that removes them
                // again, which throws.
                nowPlaying.removePlayer(player)
                nowPlaying.automaticallyPublishesNowPlayingInfo = false
            }
            nowPlaying = nil
            pictureInPicture?.stopPictureInPicture()
            pictureInPicture = nil
            player.pause()
            picture.playerLayer?.player = nil
            player.replaceCurrentItem(with: nil)
        }
    }

    extension PlayerScreenController: @preconcurrency AVPictureInPictureControllerDelegate {
        func pictureInPictureControllerWillStartPictureInPicture(_ controller: AVPictureInPictureController) {
            chrome.set(\.inPictureInPicture, true)
        }

        func pictureInPictureControllerDidStopPictureInPicture(_ controller: AVPictureInPictureController) {
            chrome.set(\.inPictureInPicture, false)
        }

        func pictureInPictureController(
            _ controller: AVPictureInPictureController, failedToStartPictureInPictureWithError error: any Error
        ) {
            chrome.set(\.inPictureInPicture, false)
        }

        /// Back from picture in picture: the player is still on its screen, unless that
        /// screen has gone.
        func pictureInPictureController(
            _ controller: AVPictureInPictureController,
            restoreUserInterfaceForPictureInPictureStopWithCompletionHandler completionHandler: @escaping (Bool) -> Void
        ) {
            completionHandler(!ended)
        }
    }
#endif
