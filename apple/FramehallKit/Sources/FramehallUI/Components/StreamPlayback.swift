#if canImport(AVKit) && canImport(UIKit)
    import AVKit
    import FramehallKit
    import SwiftUI
    import UIKit
    import VideoToolbox

    /// What to play: a film or an episode, where to start, and the title the player shows.
    public struct PlayRequest: Identifiable, Sendable {
        public var item: MediaItem
        public var title: String
        public var startAt: Double?
        public var id: String { item.id }

        public init(item: MediaItem, title: String, startAt: Double?) {
            self.item = item
            self.title = title
            self.startAt = startAt
        }

        /// Films and episodes play themselves, from where the profile stopped; a series or
        /// season plays the episode the profile is at.
        @MainActor
        public static func make(model: AppModel, for item: MediaItem, showTitle: String? = nil) async throws(FramehallError)
            -> PlayRequest?
        {
            if item.kind.isPlayable {
                return PlayRequest(item: item, title: title(item, showTitle: showTitle), startAt: item.resumeSeconds)
            }
            guard let episode = try await model.episodeToPlay(in: item.id) else { return nil }
            let show = item.kind == .show ? item.title : showTitle
            return PlayRequest(item: episode, title: title(episode, showTitle: show), startAt: episode.resumeSeconds)
        }

        /// "Signal Hill · S1 · E3 · Static" for episodes, the title for everything else.
        public static func title(_ item: MediaItem, showTitle: String?) -> String {
            guard item.kind == .episode else { return item.title }
            return [showTitle, MediaText.episodeCode(item), item.title].compactMap { $0 }.joined(separator: " · ")
        }
    }

    /// Plays a film or episode from the server full screen: asks for a playback session,
    /// waits while the server prepares or is busy, plays with the system player, shows the
    /// subtitle the profile picks at its position, reports progress every 10 seconds and
    /// stops the session when it closes.
    public struct StreamPlayback: View {
        let model: AppModel
        let item: MediaItem
        let title: String
        let startAt: Double?
        let onClose: () -> Void
        @State private var session: StreamSession?

        public init(model: AppModel, item: MediaItem, title: String? = nil, startAt: Double? = nil, onClose: @escaping () -> Void) {
            self.model = model
            self.item = item
            self.title = title ?? item.title
            self.startAt = startAt
            self.onClose = onClose
        }

        public var body: some View {
            ZStack {
                Color.black.ignoresSafeArea()
                switch session?.state {
                case .ready:
                    if let session, let url = session.playerURL, let playback = session.playback {
                        StreamPlayerController(
                            url: url, title: title, startAt: max(playback.startSeconds, startAt ?? 0),
                            subtitles: playback.subtitles, session: session, allowsAirPlay: !session.isProxied,
                            position: SubtitlePreferences().position(profileID: model.activeProfile?.id ?? ""))
                            .ignoresSafeArea()
                    }
                case .waiting(let code, let seconds):
                    message {
                        LoadingLabel(
                            code == "transcode_capacity"
                                ? String(localized: "The server is busy with other films. Trying again in \(seconds) seconds.")
                                : String(localized: "The server is preparing this file for this device."))
                    }
                case .ended:
                    message {
                        StatePanel(
                            systemImage: "stop.circle", title: String(localized: "Playback ended"),
                            message: String(localized: "The server ended this playback, for example because the account signed out elsewhere or another device started more films than the server allows.")
                        ) {
                            Button("Close", action: onClose).fhButton(.secondary)
                        }
                    }
                case .failed(let error):
                    message {
                        StatePanel(
                            systemImage: "exclamationmark.triangle", tone: .warning, title: String(localized: "This doesn't play right now"),
                            message: Messages.text(for: error), code: error.code
                        ) {
                            Button("Close", action: onClose).fhButton(.secondary)
                        }
                    }
                case .starting, .none:
                    message { LoadingLabel(String(localized: "Starting \(title)")) }
                }
            }
            #if os(iOS)
                .overlay(alignment: .topLeading) {
                    Button(action: onClose) {
                        Image(systemName: "xmark")
                            .font(.system(size: 17, weight: .semibold))
                            .foregroundStyle(Color.white)
                            .frame(width: 44, height: 44)
                            .background(Color.black.opacity(0.55), in: Circle())
                    }
                    .accessibilityLabel(Text("Close"))
                    .padding(Space.s4)
                }
                .persistentSystemOverlays(.hidden)
            #endif
            .task {
                let session = StreamSession(model: model)
                self.session = session
                await session.start(itemID: item.id, from: startAt ?? 0, capabilities: Self.capabilities)
            }
            .onDisappear {
                // The player reports its last position as it goes; a session that never got
                // that far is stopped here.
                if let session, session.state != .ready { Task { await session.stop(at: nil) } }
            }
        }

        private func message<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
            content()
                .frame(maxWidth: 720, alignment: .leading)
                .padding(Space.s8)
        }

        /// What this device plays without help: HDR formats the screen can show, AV1 where
        /// it decodes in hardware.
        @MainActor static var capabilities: ClientCapabilities {
            var ranges: Set<DynamicRange> = [.sdr]
            if AVPlayer.eligibleForHDRPlayback { ranges.formUnion([.hdr10, .hlg, .dolbyVision]) }
            let av1 = VTIsHardwareDecodeSupported(kCMVideoCodecType_AV1)
            return .apple(dynamicRanges: ranges, av1: av1)
        }
    }

    /// The system player for a playback session, with the app's own subtitle layer on top.
    struct StreamPlayerController: UIViewControllerRepresentable {
        let url: URL
        let title: String
        let startAt: Double
        let subtitles: [PlaybackSubtitle]
        let session: StreamSession
        let allowsAirPlay: Bool
        let position: SubtitlePosition

        func makeCoordinator() -> Coordinator {
            Coordinator(session: session, position: position)
        }

        func makeUIViewController(context: Context) -> AVPlayerViewController {
            let coordinator = context.coordinator
            let item = AVPlayerItem(url: url)
            item.externalMetadata = [PlayerController.titleMetadata(title)]
            let player = AVPlayer(playerItem: item)
            // Through the loopback proxy the stream only exists on this device.
            player.allowsExternalPlayback = allowsAirPlay
            // Subtitles are drawn by the app's own layer (at the profile's position), so the
            // player must not pick a text track of an HLS stream by itself as well.
            player.appliesMediaSelectionCriteriaAutomatically = false
            Task { @MainActor in
                if let legible = try? await item.asset.loadMediaSelectionGroup(for: .legible) {
                    item.select(nil, in: legible)
                }
            }
            let controller = AVPlayerViewController()
            controller.player = player
            #if os(iOS)
                controller.allowsPictureInPicturePlayback = true
            #endif
            let layer = UIHostingController(rootView: SubtitleLayer(state: coordinator.subtitles))
            layer.view.backgroundColor = .clear
            layer.view.isUserInteractionEnabled = false
            if let overlay = controller.contentOverlayView {
                layer.view.frame = overlay.bounds
                layer.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
                overlay.addSubview(layer.view)
            }
            coordinator.layer = layer
            let initial = subtitles.first { $0.forced }
            coordinator.select(initial)
            #if os(tvOS)
                controller.transportBarCustomMenuItems = [coordinator.subtitleMenu(subtitles, selected: initial)]
            #else
                coordinator.addSubtitleButton(to: controller, choices: subtitles, selected: initial)
            #endif
            coordinator.attach(player)
            if startAt > 5 {
                player.seek(to: CMTime(seconds: startAt, preferredTimescale: 600))
            }
            player.play()
            return controller
        }

        func updateUIViewController(_ controller: AVPlayerViewController, context: Context) {
            context.coordinator.subtitles.position = position
        }

        static func dismantleUIViewController(_ controller: AVPlayerViewController, coordinator: Coordinator) {
            coordinator.finish()
        }

        @MainActor
        final class Coordinator: NSObject {
            let subtitles: SubtitleLayerState
            let session: StreamSession
            var layer: UIHostingController<SubtitleLayer>?
            private weak var player: AVPlayer?
            private var observer: Any?
            private var lastReported: Double = -StreamSession.reportInterval
            private var selected: Int?
            #if os(iOS)
                private var subtitleButton: UIButton?
            #endif

            init(session: StreamSession, position: SubtitlePosition) {
                self.session = session
                subtitles = SubtitleLayerState(position: position)
            }

            func select(_ subtitle: PlaybackSubtitle?) {
                selected = subtitle?.index
                subtitles.text = nil
                guard let subtitle else {
                    subtitles.cues = []
                    return
                }
                Task {
                    let cues = await session.cues(for: subtitle)
                    if selected == subtitle.index { subtitles.cues = cues }
                }
            }

            func attach(_ player: AVPlayer) {
                self.player = player
                observer = player.addPeriodicTimeObserver(
                    forInterval: CMTime(value: 1, timescale: 10), queue: .main
                ) { [weak self] time in
                    MainActor.assumeIsolated {
                        guard let self else { return }
                        let seconds = time.seconds
                        guard seconds.isFinite else { return }
                        self.subtitles.update(time: seconds)
                        if abs(seconds - self.lastReported) >= StreamSession.reportInterval {
                            self.lastReported = seconds
                            let state = self.reportState(player)
                            Task { await self.session.report(seconds: seconds, state: state) }
                        }
                    }
                }
            }

            private func reportState(_ player: AVPlayer) -> PlaybackReport.State {
                switch player.timeControlStatus {
                case .playing: .playing
                case .paused: .paused
                case .waitingToPlayAtSpecifiedRate: .buffering
                @unknown default: .playing
                }
            }

            func finish() {
                let seconds = player?.currentTime().seconds
                if let observer { player?.removeTimeObserver(observer) }
                observer = nil
                player?.pause()
                let session = session
                Task { await session.stop(at: seconds.flatMap { $0.isFinite ? $0 : nil }) }
            }

            private func label(_ subtitle: PlaybackSubtitle) -> String {
                if let name = subtitle.name, !name.isEmpty { return name }
                return DownloadText.language(subtitle.language, forced: subtitle.forced)
            }

            #if os(tvOS)
                func subtitleMenu(_ choices: [PlaybackSubtitle], selected: PlaybackSubtitle?) -> UIMenu {
                    let off = UIAction(title: String(localized: "Off"), state: selected == nil ? .on : .off) { [weak self] _ in
                        MainActor.assumeIsolated { self?.select(nil) }
                    }
                    let options = choices.map { choice in
                        UIAction(title: label(choice), state: selected == choice ? .on : .off) { [weak self] _ in
                            MainActor.assumeIsolated { self?.select(choice) }
                        }
                    }
                    return UIMenu(
                        title: String(localized: "Subtitles"), image: UIImage(systemName: "captions.bubble"),
                        options: [.singleSelection], children: [off] + options)
                }
            #else
                /// The iOS player has no place for custom menus, so subtitles get a button of
                /// their own in the top corner, beside the player's controls.
                func addSubtitleButton(to controller: AVPlayerViewController, choices: [PlaybackSubtitle], selected: PlaybackSubtitle?) {
                    guard !choices.isEmpty, let overlay = controller.view else { return }
                    let button = UIButton(type: .system)
                    var configuration = UIButton.Configuration.plain()
                    configuration.image = UIImage(systemName: "captions.bubble")
                    configuration.baseForegroundColor = .white
                    configuration.background.backgroundColor = UIColor.black.withAlphaComponent(0.55)
                    configuration.background.cornerRadius = 22
                    button.configuration = configuration
                    button.accessibilityLabel = String(localized: "Subtitles")
                    button.showsMenuAsPrimaryAction = true
                    button.translatesAutoresizingMaskIntoConstraints = false
                    overlay.addSubview(button)
                    NSLayoutConstraint.activate([
                        button.widthAnchor.constraint(equalToConstant: 44),
                        button.heightAnchor.constraint(equalToConstant: 44),
                        button.topAnchor.constraint(equalTo: overlay.safeAreaLayoutGuide.topAnchor, constant: 72),
                        button.trailingAnchor.constraint(equalTo: overlay.safeAreaLayoutGuide.trailingAnchor, constant: -16),
                    ])
                    subtitleButton = button
                    rebuildMenu(choices)
                }

                private func rebuildMenu(_ choices: [PlaybackSubtitle]) {
                    let off = UIAction(title: String(localized: "Off"), state: selected == nil ? .on : .off) { [weak self] _ in
                        MainActor.assumeIsolated {
                            self?.select(nil)
                            self?.rebuildMenu(choices)
                        }
                    }
                    let options = choices.map { choice in
                        UIAction(title: label(choice), state: selected == choice.index ? .on : .off) { [weak self] _ in
                            MainActor.assumeIsolated {
                                self?.select(choice)
                                self?.rebuildMenu(choices)
                            }
                        }
                    }
                    subtitleButton?.menu = UIMenu(title: String(localized: "Subtitles"), options: [.singleSelection], children: [off] + options)
                }
            #endif
        }
    }
#endif
