#if canImport(AVKit) && canImport(UIKit)
    import AVKit
    import FramehallKit
    import Observation
    import SwiftUI
    import UIKit

    /// A downloaded subtitle the player can show.
    public struct OfflineSubtitleChoice: Identifiable, Hashable, Sendable {
        public var index: Int
        public var label: String
        public var url: URL
        public var forced: Bool
        public var id: Int { index }

        public init(index: Int, label: String, url: URL, forced: Bool) {
            self.index = index
            self.label = label
            self.url = url
            self.forced = forced
        }
    }

    /// What the subtitle layer shows now.
    @MainActor
    @Observable
    final class SubtitleLayerState {
        var text: String?
        var position: SubtitlePosition
        var cues: [SubtitleCue] = []
        /// A short note over the picture, such as a track change in progress.
        var notice: String?

        init(position: SubtitlePosition) {
            self.position = position
        }

        func load(_ choice: OfflineSubtitleChoice?) {
            text = nil
            guard let choice, let source = try? String(contentsOf: choice.url, encoding: .utf8) else {
                cues = []
                return
            }
            cues = WebVTT.parse(source)
        }

        func update(time: Double) {
            let next = WebVTT.text(at: time, in: cues)
            if next != text { text = next }
        }
    }

    /// Subtitles drawn by the app over the picture: plain text on a dark box, at the top or
    /// the bottom as the profile chose, sized from the picture height. `lift` moves subtitles
    /// at the bottom up while the player's controls show.
    struct SubtitleLayer: View {
        let state: SubtitleLayerState
        var lift: CGFloat = 0

        var body: some View {
            GeometryReader { geometry in
                let size = max(15, geometry.size.height * 0.048)
                VStack {
                    if state.position == .bottom { Spacer(minLength: 0) }
                    if let text = state.text {
                        Text(text)
                            .font(Font(MonaSans.uiFont(size: size, weight: 600) as CTFont))
                            .foregroundStyle(Color.white)
                            .multilineTextAlignment(.center)
                            .padding(.horizontal, size * 0.4)
                            .padding(.vertical, size * 0.15)
                            .background(Color.black.opacity(0.72), in: RoundedRectangle(cornerRadius: size * 0.2))
                            .frame(maxWidth: geometry.size.width * 0.8)
                    }
                    if state.position == .top { Spacer(minLength: 0) }
                }
                .frame(maxWidth: .infinity)
                .padding(.top, geometry.size.height * (state.position == .top ? 0.06 : 0))
                .padding(.bottom, state.position == .bottom ? geometry.size.height * 0.1 + lift : 0)
                .overlay(alignment: .center) {
                    if let notice = state.notice {
                        Text(notice)
                            .font(Font(MonaSans.uiFont(size: max(15, size * 0.7), weight: 600) as CTFont))
                            .foregroundStyle(Color.white)
                            .multilineTextAlignment(.center)
                            .padding(.horizontal, size * 0.6)
                            .padding(.vertical, size * 0.3)
                            .background(Color.black.opacity(0.72), in: Capsule())
                            .frame(maxWidth: geometry.size.width * 0.7)
                    }
                }
            }
            .allowsHitTesting(false)
            .accessibilityHidden(true)
        }
    }

    /// Plays a downloaded file with FRAMEHALL's own player (the system player on Apple TV):
    /// the file's audio options, picture in picture and the lock screen's controls.
    /// Subtitles come from the downloaded WebVTT files. `onPosition` receives the playhead every 15 seconds and on
    /// close, for "continue watching" and the later sync with the server.
    public struct OfflinePlayerView: View {
        let media: URL
        let title: String
        /// The episode or year line, under the title on the lock screen.
        let detail: String?
        /// The poster for the lock screen.
        let artwork: Data?
        let startAt: Double?
        let subtitles: [OfflineSubtitleChoice]
        let initialSubtitle: OfflineSubtitleChoice?
        let position: SubtitlePosition
        let onPosition: (Double) -> Void
        let onClose: () -> Void
        @State private var playable: Bool?

        public init(
            media: URL, title: String, detail: String? = nil, artwork: Data? = nil, startAt: Double?,
            subtitles: [OfflineSubtitleChoice],
            initialSubtitle: OfflineSubtitleChoice?, position: SubtitlePosition,
            onPosition: @escaping (Double) -> Void, onClose: @escaping () -> Void
        ) {
            self.media = media
            self.title = title
            self.detail = detail
            self.artwork = artwork
            self.startAt = startAt
            self.subtitles = subtitles
            self.initialSubtitle = initialSubtitle
            self.position = position
            self.onPosition = onPosition
            self.onClose = onClose
        }

        public var body: some View {
            ZStack {
                Color.black.ignoresSafeArea()
                switch playable {
                case .none:
                    ProgressView().tint(Color.fh.fg)
                case .some(true):
                    PlayerController(
                        media: media, title: title, detail: detail, artwork: artwork, startAt: startAt, subtitles: subtitles,
                        initialSubtitle: initialSubtitle, position: position, onPosition: onPosition, onClose: onClose
                    )
                    .ignoresSafeArea()
                case .some(false):
                    VStack(alignment: .leading, spacing: Space.s6) {
                        StatePanel(
                            systemImage: "film", tone: .warning, title: String(localized: "This file doesn't play here"),
                            message: String(localized: "The download is in a format Apple devices can't play, such as MKV. Remove it and download it again in High, Medium or Low quality."))
                        Button("Close", action: onClose).fhButton(.secondary)
                    }
                    .padding(Space.s8)
                    .frame(maxWidth: 720)
                }
            }
            #if os(iOS)
                .persistentSystemOverlays(.hidden)
                .statusBarHidden()
            #endif
            .task {
                let asset = AVURLAsset(url: media)
                playable = (try? await asset.load(.isPlayable)) ?? false
            }
        }
    }

    /// The player for a downloaded file: FRAMEHALL's own on iPhone and iPad, the system
    /// player on Apple TV. It stays embedded in its screen, also in picture in picture, and
    /// ends when that screen goes.
    struct PlayerController: UIViewControllerRepresentable {
        let media: URL
        let title: String
        let detail: String?
        let artwork: Data?
        let startAt: Double?
        let subtitles: [OfflineSubtitleChoice]
        let initialSubtitle: OfflineSubtitleChoice?
        let position: SubtitlePosition
        let onPosition: (Double) -> Void
        let onClose: () -> Void

        func makeCoordinator() -> Coordinator {
            Coordinator(
                title: title, line: detail, artwork: artwork, position: position, choices: subtitles, onPosition: onPosition)
        }

        func makeUIViewController(context: Context) -> PlayerHost {
            let coordinator = context.coordinator
            let item = coordinator.makeItem(url: media)
            let player = AVPlayer(playerItem: item)
            let host = coordinator.makeHost(player: player, allowsAirPlay: true, onClose: onClose)
            coordinator.prepareAudio(for: item)
            coordinator.show(initialSubtitle)
            coordinator.attach(player)
            if let startAt, startAt > 5 {
                player.seek(to: CMTime(seconds: startAt, preferredTimescale: 600))
            }
            player.play()
            return host
        }

        func updateUIViewController(_ host: PlayerHost, context: Context) {
            context.coordinator.subtitles.position = position
        }

        static func dismantleUIViewController(_ host: PlayerHost, coordinator: Coordinator) {
            coordinator.finish()
        }

        @MainActor
        final class Coordinator: PlayerCoordinator {
            let choices: [OfflineSubtitleChoice]
            let onPosition: (Double) -> Void
            private weak var player: AVPlayer?
            private var observer: Any?
            private var lastReported: Double = 0
            /// The downloaded subtitle shown now.
            private var shown: Int?

            init(
                title: String, line: String?, artwork: Data?, position: SubtitlePosition, choices: [OfflineSubtitleChoice],
                onPosition: @escaping (Double) -> Void
            ) {
                self.choices = choices
                self.onPosition = onPosition
                super.init(title: title, line: line, artwork: artwork, position: position)
            }

            func show(_ choice: OfflineSubtitleChoice?) {
                shown = choice?.index
                subtitles.load(choice)
                menusChanged()
            }

            override var menus: PlayerMenus {
                var menus = super.menus
                menus.subtitles = PlayerMenus.subtitles(
                    texts: choices.map { (index: $0.index, label: $0.label) }, shownText: shown,
                    offLabel: String(localized: "Off"))
                return menus
            }

            override func choose(_ choice: PlayerOption.Choice) {
                switch choice {
                case .off: show(nil)
                case .textSubtitle(let index): show(choices.first { $0.index == index })
                default: super.choose(choice)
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
                        if abs(seconds - self.lastReported) >= 15 {
                            self.lastReported = seconds
                            self.onPosition(seconds)
                        }
                    }
                }
            }

            override func endPlayback() {
                guard let player else { return }
                let seconds = player.currentTime().seconds
                if seconds.isFinite { onPosition(seconds) }
                if let observer { player.removeTimeObserver(observer) }
                observer = nil
                player.pause()
            }
        }
    }
#endif
