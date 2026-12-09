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
    /// the bottom as the profile chose, sized from the picture height.
    struct SubtitleLayer: View {
        let state: SubtitleLayerState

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
                .padding(.bottom, geometry.size.height * (state.position == .bottom ? 0.1 : 0))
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

    /// Plays a downloaded file with the system player: its audio menu, picture in picture and
    /// the lock screen's controls, with the app's close button. Subtitles come from the
    /// downloaded WebVTT files. `onPosition` receives the playhead every 15 seconds and on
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
                        initialSubtitle: initialSubtitle, position: position, onPosition: onPosition
                    )
                    .ignoresSafeArea()
                    #if os(iOS)
                        // The system player embedded in this screen has no close button of its own.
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
                    #endif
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
            .task {
                let asset = AVURLAsset(url: media)
                playable = (try? await asset.load(.isPlayable)) ?? false
            }
        }
    }

    /// The system player for a downloaded file. It stays embedded in its screen, also in
    /// picture in picture, and ends when that screen goes.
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

        func makeCoordinator() -> Coordinator {
            Coordinator(position: position, onPosition: onPosition)
        }

        func makeUIViewController(context: Context) -> AVPlayerViewController {
            let coordinator = context.coordinator
            let item = AVPlayerItem(url: media)
            item.externalMetadata = SystemPlayerCoordinator.nowPlayingMetadata(title: title, subtitle: detail, artwork: artwork)
            let player = AVPlayer(playerItem: item)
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
            coordinator.subtitles.load(initialSubtitle)
            #if os(tvOS)
                controller.transportBarCustomMenuItems = [coordinator.subtitleMenu(subtitles, selected: initialSubtitle)]
            #endif
            coordinator.attach(player)
            if let startAt, startAt > 5 {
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
        final class Coordinator: SystemPlayerCoordinator {
            let subtitles: SubtitleLayerState
            let onPosition: (Double) -> Void
            var layer: UIHostingController<SubtitleLayer>?
            private weak var player: AVPlayer?
            private var observer: Any?
            private var lastReported: Double = 0

            init(position: SubtitlePosition, onPosition: @escaping (Double) -> Void) {
                subtitles = SubtitleLayerState(position: position)
                self.onPosition = onPosition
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

            #if os(tvOS)
                func subtitleMenu(_ choices: [OfflineSubtitleChoice], selected: OfflineSubtitleChoice?) -> UIMenu {
                    let off = UIAction(title: String(localized: "Off"), state: selected == nil ? .on : .off) { [weak self] _ in
                        MainActor.assumeIsolated { self?.subtitles.load(nil) }
                    }
                    let options = choices.map { choice in
                        UIAction(title: choice.label, state: selected == choice ? .on : .off) { [weak self] _ in
                            MainActor.assumeIsolated { self?.subtitles.load(choice) }
                        }
                    }
                    return UIMenu(
                        title: String(localized: "Subtitles"), image: UIImage(systemName: "captions.bubble"),
                        options: [.singleSelection], children: [off] + options)
                }
            #endif
        }
    }
#endif
