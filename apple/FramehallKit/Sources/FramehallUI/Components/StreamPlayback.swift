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
    /// stops the session when it closes. A file played directly keeps all its audio tracks
    /// for the system's own menu; a stream with one track (or a picture subtitle, burned
    /// into the video) changes with a session that replaces this one, at the same position.
    public struct StreamPlayback: View {
        let model: AppModel
        let item: MediaItem
        let title: String
        let startAt: Double?
        let onClose: () -> Void
        @State private var session: StreamSession?
        @State private var tracks: PlaybackTracks?
        /// The picture for the lock screen and Control Center.
        @State private var artwork: Data?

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
                            url: url, title: title, subtitle: subtitle, artwork: artwork,
                            startAt: max(playback.startSeconds, startAt ?? 0),
                            session: session, tracks: tracks, allowsAirPlay: !session.isProxied,
                            position: SubtitlePreferences().position(profileID: model.activeProfile?.id ?? ""),
                            profileID: model.activeProfile?.id)
                            .ignoresSafeArea()
                    }
                case .waiting(let code, let seconds):
                    message {
                        LoadingLabel(PlayerText.waiting(code: code, seconds: seconds))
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
                    // The system player embedded in this screen has no close button of its own.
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
            // Playback belongs to whoever started it: another profile, the picker, sign-out
            // or another server close the player, and its picture in picture with it.
            .onChange(of: model.playbackOwner) { onClose() }
            .task {
                guard let path = artworkPath else { return }
                artwork = try? await model.artwork(path, width: 600)
            }
            .task {
                let session = StreamSession(model: model)
                self.session = session
                let model = model
                let itemID = item.id
                let profileID = model.activeProfile?.id
                // The version's audio tracks and picture subtitles, for the player's menus.
                async let detail = try? model.loadItem(itemID)
                await session.start(
                    itemID: itemID, from: startAt ?? 0, capabilities: Self.capabilities,
                    choices: AudioPreferences().choices(profileID: profileID))
                if let detail = await detail, let versionID = session.playback?.versionId {
                    tracks = PlaybackTracks(detail: detail, versionID: versionID)
                }
            }
            .onDisappear {
                // The player reports its last position as it goes; a session that never got
                // that far is stopped here.
                if let session, session.state != .ready { Task { await session.stop(at: nil) } }
            }
        }

        /// The year under a film's title; an episode's title already names its show.
        private var subtitle: String? {
            item.kind == .episode ? nil : item.year.map(String.init)
        }

        /// An episode's still, else the poster.
        private var artworkPath: String? {
            item.kind == .episode
                ? item.artwork.thumb ?? item.artwork.poster
                : item.artwork.poster ?? item.artwork.backdrop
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

    /// The system player for a playback session, with the app's own subtitle layer on top
    /// and a menu for the subtitles. The audio tracks of a file played directly are in the
    /// system's own menu; a stream with one track gets a menu of its own for the others.
    /// The player stays embedded in its screen, also in picture in picture, and ends when
    /// that screen goes.
    struct StreamPlayerController: UIViewControllerRepresentable {
        let url: URL
        let title: String
        let subtitle: String?
        let artwork: Data?
        let startAt: Double
        let session: StreamSession
        let tracks: PlaybackTracks?
        let allowsAirPlay: Bool
        let position: SubtitlePosition
        let profileID: String?

        func makeCoordinator() -> Coordinator {
            Coordinator(session: session, title: title, subtitle: subtitle, position: position, profileID: profileID)
        }

        func makeUIViewController(context: Context) -> AVPlayerViewController {
            let coordinator = context.coordinator
            coordinator.artwork = artwork
            let item = Self.item(url: url, metadata: coordinator.nowPlaying)
            let player = AVPlayer(playerItem: item)
            // Through the loopback proxy the stream only exists on this device.
            player.allowsExternalPlayback = allowsAirPlay
            // Subtitles are drawn by the app's own layer (at the profile's position), and the
            // audio track is the profile's language, so the player must not pick a track of
            // the stream by itself as well.
            player.appliesMediaSelectionCriteriaAutomatically = false
            let controller = AVPlayerViewController()
            controller.player = player
            coordinator.opens(controller)
            coordinator.prepareAudio(for: item)
            let layer = UIHostingController(rootView: SubtitleLayer(state: coordinator.subtitles))
            layer.view.backgroundColor = .clear
            layer.view.isUserInteractionEnabled = false
            if let overlay = controller.contentOverlayView {
                layer.view.frame = overlay.bounds
                layer.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
                overlay.addSubview(layer.view)
            }
            coordinator.layer = layer
            coordinator.tracks = tracks
            coordinator.select(session.playback?.subtitles.first { $0.forced })
            #if os(iOS)
                coordinator.addButtons(to: controller)
            #endif
            coordinator.rebuildMenus()
            coordinator.attach(player)
            if startAt > 5 {
                player.seek(to: CMTime(seconds: startAt, preferredTimescale: 600))
            }
            player.play()
            return controller
        }

        func updateUIViewController(_ controller: AVPlayerViewController, context: Context) {
            let coordinator = context.coordinator
            coordinator.subtitles.position = position
            if coordinator.tracks != tracks {
                coordinator.tracks = tracks
                coordinator.rebuildMenus()
            }
            if coordinator.artwork != artwork {
                coordinator.artwork = artwork
                coordinator.player?.currentItem?.externalMetadata = coordinator.nowPlaying
            }
        }

        static func dismantleUIViewController(_ controller: AVPlayerViewController, coordinator: Coordinator) {
            coordinator.finish()
        }

        /// A player item for a session's URL, with the title, year and picture for the
        /// system's controls, the lock screen and Control Center, and no subtitle track of
        /// the stream chosen.
        @MainActor
        static func item(url: URL, metadata: [AVMetadataItem]) -> AVPlayerItem {
            let item = AVPlayerItem(url: url)
            item.externalMetadata = metadata
            Task { @MainActor in
                if let legible = try? await item.asset.loadMediaSelectionGroup(for: .legible) {
                    item.select(nil, in: legible)
                }
            }
            return item
        }

        @MainActor
        final class Coordinator: SystemPlayerCoordinator {
            let subtitles: SubtitleLayerState
            let session: StreamSession
            let title: String
            let subtitle: String?
            var artwork: Data?
            let profileID: String?
            var layer: UIHostingController<SubtitleLayer>?
            var tracks: PlaybackTracks?
            private(set) weak var player: AVPlayer?
            private var observer: Any?
            private var lastReported: Double = -StreamSession.reportInterval
            /// The text subtitle the app draws.
            private var selected: Int?
            private var changingAudio = true
            private var noticeTask: Task<Void, Never>?
            #if os(iOS)
                private var subtitleButton: UIButton?
                private var audioButton: UIButton?
            #endif

            init(session: StreamSession, title: String, subtitle: String?, position: SubtitlePosition, profileID: String?) {
                self.session = session
                self.title = title
                self.subtitle = subtitle
                self.profileID = profileID
                subtitles = SubtitleLayerState(position: position)
                super.init()
                observeTrackChange()
            }

            /// What the lock screen, Control Center and picture in picture show.
            var nowPlaying: [AVMetadataItem] {
                SystemPlayerCoordinator.nowPlayingMetadata(title: title, subtitle: subtitle, artwork: artwork)
            }

            /// The session's text subtitles; their URLs change with each new session.
            private var textSubtitles: [PlaybackSubtitle] { session.playback?.subtitles ?? [] }
            private var playingAudio: Int? { tracks?.playingAudio(in: session.playback) }
            private var burnedIn: Int? { PlaybackTracks.burnedIn(in: session.playback) }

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
                            let state = self.reportState
                            let session = self.session
                            Task { await session.report(seconds: seconds, state: state) }
                        }
                    }
                }
            }

            /// Read from the weak reference: the player keeps this observer, so the observer
            /// must not keep the player (it would play on after its screen closed).
            private var reportState: PlaybackReport.State {
                switch player?.timeControlStatus {
                case .playing?: .playing
                case .paused?: .paused
                case .waitingToPlayAtSpecifiedRate?: .buffering
                default: .playing
                }
            }

            override func endPlayback() {
                noticeTask?.cancel()
                let seconds = player?.currentTime().seconds
                if let observer { player?.removeTimeObserver(observer) }
                observer = nil
                player?.pause()
                let session = session
                Task { await session.stop(at: seconds.flatMap { $0.isFinite ? $0 : nil }) }
            }

            // MARK: Audio track and burned-in subtitles

            override var preferredAudioLanguage: String? { AudioPreferences().language(profileID: profileID) }

            /// A track chosen in the system menu is where later films start too.
            override func audioOptionChosen(_ tag: String?) {
                guard let language = tracks?.audioLanguage(matching: tag) ?? PlaybackTracks.serverLanguage(tag) else { return }
                AudioPreferences().setLanguage(language, profileID: profileID)
            }

            override func nativeAudioChanged() { rebuildMenus() }

            /// The system menu offers the file's tracks itself; a stream with one track
            /// (remuxed, transcoded or with a burned-in subtitle) needs the app's own menu.
            private var needsOwnAudioMenu: Bool {
                guard let tracks, tracks.canChooseAudio, let native = nativeAudioOptions else { return false }
                return native < 2
            }

            func chooseAudio(_ index: Int) {
                guard index != playingAudio else { return }
                var choices = session.choices
                choices.audioStreamIndex = index
                choices.audioLanguages = []
                change(choices, audio: true) { [weak self] in
                    guard let self, let tracks = self.tracks else { return }
                    AudioPreferences().setLanguage(tracks.language(ofAudio: index), profileID: self.profileID)
                }
            }

            /// Text subtitles are drawn by the app; a picture subtitle needs a new session
            /// with the subtitle burned into the video, and leaving one needs a session without.
            func chooseText(_ subtitle: PlaybackSubtitle?) {
                guard burnedIn != nil else {
                    select(subtitle)
                    rebuildMenus()
                    return
                }
                change(subtitleChoices(nil), audio: false) { [weak self] in self?.select(subtitle) }
            }

            func choosePicture(_ index: Int) {
                guard index != burnedIn else { return }
                change(subtitleChoices(index), audio: false) { [weak self] in self?.select(nil) }
            }

            private func subtitleChoices(_ index: Int?) -> PlaybackChoices {
                var choices = session.choices
                // Keep the track that plays now: the one chosen in the system menu, else the
                // session's.
                if (nativeAudioOptions ?? 0) > 1, let tag = nativeAudioTag,
                   let track = tracks?.audio.first(where: { PlaybackTracks.sameLanguage($0.language, tag) })
                {
                    choices.audioStreamIndex = track.index
                    choices.audioLanguages = []
                } else if choices.audioStreamIndex == nil, let playing = session.playback?.decision?.audio?.streamIndex {
                    choices.audioStreamIndex = playing
                    choices.audioLanguages = []
                }
                choices.subtitleStreamIndex = index
                return choices
            }

            /// Asks for the new session while the old stream plays on, then gives the player
            /// the new stream at the position it has reached.
            private func change(_ choices: PlaybackChoices, audio: Bool, then done: @escaping @MainActor () -> Void) {
                guard let player, session.trackChange != .changing else { return }
                if case .waiting = session.trackChange { return }
                changingAudio = audio
                let session = session
                Task { [weak self] in
                    let changed = await session.change(to: choices, at: player.currentTime().seconds)
                    guard let self, !self.finished else { return }
                    if changed, let url = session.playerURL {
                        let wasPlaying = player.rate != 0
                        let position = player.currentTime().seconds
                        let item = StreamPlayerController.item(url: url, metadata: self.nowPlaying)
                        player.replaceCurrentItem(with: item)
                        self.prepareAudio(for: item)
                        if position.isFinite, position > 0 {
                            player.seek(to: CMTime(seconds: position, preferredTimescale: 600)) { _ in }
                        }
                        if wasPlaying { player.play() }
                        done()
                    }
                    self.rebuildMenus()
                }
            }

            /// Shows what a track change is doing over the picture; a failure stays a few
            /// seconds, then the film plays on as before.
            private func observeTrackChange() {
                withObservationTracking {
                    _ = session.trackChange
                } onChange: { [weak self] in
                    Task { @MainActor in
                        self?.showTrackChange()
                        self?.observeTrackChange()
                    }
                }
            }

            private func showTrackChange() {
                guard !finished else { return }
                noticeTask?.cancel()
                switch session.trackChange {
                case .idle:
                    show(nil)
                case .changing:
                    show(PlayerText.changing(audio: changingAudio))
                case .waiting(let code, let seconds):
                    show(PlayerText.waiting(code: code, seconds: seconds))
                case .failed:
                    show(PlayerText.changeFailed(audio: changingAudio))
                    noticeTask = Task { [weak self] in
                        try? await Task.sleep(for: .seconds(4))
                        guard !Task.isCancelled else { return }
                        self?.show(nil)
                    }
                }
            }

            private func show(_ notice: String?) {
                guard subtitles.notice != notice else { return }
                subtitles.notice = notice
                if let notice { UIAccessibility.post(notification: .announcement, argument: notice) }
            }

            // MARK: Menus

            private func audioLabel(_ track: PlaybackTracks.AudioTrack) -> String { PlayerText.audio(track) }

            private func textLabel(_ subtitle: PlaybackSubtitle) -> String {
                PlayerText.subtitle(
                    language: subtitle.language, name: subtitle.name, forced: subtitle.forced,
                    hearingImpaired: tracks?.hearingImpaired.contains(subtitle.index) ?? false)
            }

            private func pictureLabel(_ subtitle: PlaybackTracks.PictureSubtitle) -> String {
                PlayerText.subtitle(
                    language: subtitle.language, name: subtitle.title, forced: subtitle.forced,
                    hearingImpaired: subtitle.hearingImpaired)
            }

            private func audioActions() -> [UIAction] {
                guard let tracks, needsOwnAudioMenu else { return [] }
                let playing = playingAudio
                return tracks.audio.map { track in
                    UIAction(title: audioLabel(track), state: track.index == playing ? .on : .off) { [weak self] _ in
                        MainActor.assumeIsolated { self?.chooseAudio(track.index) }
                    }
                }
            }

            private func subtitleActions() -> [UIAction] {
                let burned = burnedIn
                let off = UIAction(title: String(localized: "Off"), state: selected == nil && burned == nil ? .on : .off) { [weak self] _ in
                    MainActor.assumeIsolated { self?.chooseText(nil) }
                }
                let texts = textSubtitles.map { subtitle in
                    UIAction(title: textLabel(subtitle), state: burned == nil && selected == subtitle.index ? .on : .off) { [weak self] _ in
                        MainActor.assumeIsolated { self?.chooseText(subtitle) }
                    }
                }
                let pictures = (tracks?.pictureSubtitles ?? []).map { subtitle in
                    UIAction(title: pictureLabel(subtitle), state: burned == subtitle.index ? .on : .off) { [weak self] _ in
                        MainActor.assumeIsolated { self?.choosePicture(subtitle.index) }
                    }
                }
                guard !texts.isEmpty || !pictures.isEmpty else { return [] }
                return [off] + texts + pictures
            }

            func rebuildMenus() {
                let audio = audioActions()
                let subtitleChoices = subtitleActions()
                #if os(tvOS)
                    var menus: [UIMenuElement] = []
                    if !audio.isEmpty {
                        menus.append(UIMenu(
                            title: String(localized: "Audio"), image: UIImage(systemName: "speaker.wave.2"),
                            options: [.singleSelection], children: audio))
                    }
                    menus.append(UIMenu(
                        title: String(localized: "Subtitles"), image: UIImage(systemName: "captions.bubble"),
                        options: [.singleSelection], children: subtitleChoices.isEmpty ? [UIAction(title: String(localized: "Off"), state: .on) { _ in }] : subtitleChoices))
                    controller?.transportBarCustomMenuItems = menus
                #else
                    audioButton?.isHidden = audio.isEmpty
                    audioButton?.menu = audio.isEmpty ? nil : UIMenu(title: String(localized: "Audio"), options: [.singleSelection], children: audio)
                    subtitleButton?.isHidden = subtitleChoices.isEmpty
                    subtitleButton?.menu = subtitleChoices.isEmpty
                        ? nil : UIMenu(title: String(localized: "Subtitles"), options: [.singleSelection], children: subtitleChoices)
                #endif
            }

            #if os(iOS)
                /// The iOS player has no place for custom menus, so the app's subtitles (and
                /// the audio of a one-track stream) get buttons in the top corner.
                func addButtons(to controller: AVPlayerViewController) {
                    guard let overlay = controller.view else { return }
                    let audio = Self.menuButton(systemImage: "speaker.wave.2", label: String(localized: "Audio"))
                    let subtitles = Self.menuButton(systemImage: "captions.bubble", label: String(localized: "Subtitles"))
                    let stack = UIStackView(arrangedSubviews: [audio, subtitles])
                    stack.axis = .horizontal
                    stack.spacing = 12
                    stack.translatesAutoresizingMaskIntoConstraints = false
                    overlay.addSubview(stack)
                    NSLayoutConstraint.activate([
                        stack.topAnchor.constraint(equalTo: overlay.safeAreaLayoutGuide.topAnchor, constant: 72),
                        stack.trailingAnchor.constraint(equalTo: overlay.safeAreaLayoutGuide.trailingAnchor, constant: -16),
                    ])
                    audioButton = audio
                    subtitleButton = subtitles
                }

                private static func menuButton(systemImage: String, label: String) -> UIButton {
                    let button = UIButton(type: .system)
                    var configuration = UIButton.Configuration.plain()
                    configuration.image = UIImage(systemName: systemImage)
                    configuration.baseForegroundColor = .white
                    configuration.background.backgroundColor = UIColor.black.withAlphaComponent(0.55)
                    configuration.background.cornerRadius = 22
                    button.configuration = configuration
                    button.accessibilityLabel = label
                    button.showsMenuAsPrimaryAction = true
                    button.isHidden = true
                    NSLayoutConstraint.activate([
                        button.widthAnchor.constraint(equalToConstant: 44),
                        button.heightAnchor.constraint(equalToConstant: 44),
                    ])
                    return button
                }
            #endif
        }
    }
#endif
