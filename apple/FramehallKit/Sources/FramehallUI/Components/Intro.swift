#if canImport(SwiftUI) && canImport(AVFoundation) && canImport(UIKit)
    import AVFoundation
    import AVKit
    import FramehallKit
    import SwiftUI

    /// Startup preferences kept on the device.
    public enum IntroPreferences {
        public static let soundKey = "framehall.intro.sound"
        public static let filmKey = "framehall.intro.enabled"

        /// The intro plays at a cold start unless the user turned it off.
        public static var playsIntro: Bool {
            UserDefaults.standard.object(forKey: filmKey) as? Bool ?? true
        }

        /// The jingle plays unless the user turned it off.
        public static var playsSound: Bool {
            UserDefaults.standard.object(forKey: soundKey) as? Bool ?? true
        }

        /// The start jingle in `bundle`: `Jingle.m4a`, `Jingle.caf` or `Jingle.wav`.
        public static func jingle(in bundle: Bundle = .main) -> URL? {
            for type in ["m4a", "caf", "wav"] {
                if let url = bundle.url(forResource: "Jingle", withExtension: type) { return url }
            }
            return nil
        }
    }

    /// Keeps the jingle playing after the intro view is gone.
    @MainActor
    public final class JinglePlayer {
        public static let shared = JinglePlayer()
        private var player: AVAudioPlayer?

        public func play(_ url: URL) {
            let session = AVAudioSession.sharedInstance()
            try? session.setCategory(.ambient, mode: .default, options: [.mixWithOthers])
            try? session.setActive(true)
            guard let player = try? AVAudioPlayer(contentsOf: url) else { return }
            player.volume = 0.9
            player.play()
            self.player = player
        }

        public func fadeOut(after delay: Duration) {
            guard let player, player.isPlaying else { return }
            Task {
                try? await Task.sleep(for: delay)
                player.setVolume(0, fadeDuration: 0.6)
                try? await Task.sleep(for: .milliseconds(650))
                player.stop()
                if self.player === player { self.player = nil }
            }
        }
    }

    /// A bare video layer without playback controls.
    struct IntroVideoLayer: UIViewRepresentable {
        let player: AVPlayer

        func makeUIView(context: Context) -> PlayerView {
            let view = PlayerView()
            view.playerLayer.player = player
            view.playerLayer.videoGravity = .resizeAspectFill
            return view
        }

        func updateUIView(_ view: PlayerView, context: Context) {}

        final class PlayerView: UIView {
            override static var layerClass: AnyClass { AVPlayerLayer.self }
            var playerLayer: AVPlayerLayer { layer as! AVPlayerLayer }
        }
    }
#endif
