#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import Foundation

    /// Words for the player's controls and its audio and subtitle lists on both apps.
    enum PlayerText {
        /// "Deutsch · 5.1"; the title is added when two tracks share language and layout.
        static func audio(_ track: PlaybackTracks.AudioTrack) -> String {
            let name = DownloadText.languageName(track.language) ?? track.title ?? String(localized: "Track \(track.number)")
            var parts = [name]
            if let layout = layout(track.channels) { parts.append(layout) }
            if track.needsTitle, let title = track.title, title != name { parts.append(title) }
            return parts.joined(separator: " · ")
        }

        static func layout(_ channels: Int?) -> String? {
            switch channels {
            case .none: nil
            case 1: String(localized: "Mono")
            case 2: String(localized: "Stereo")
            case 6: "5.1"
            case 8: "7.1"
            case let count?: String(localized: "\(count) channels")
            }
        }

        static func subtitle(language: String?, name: String?, forced: Bool, hearingImpaired: Bool) -> String {
            var label = DownloadText.language(language, forced: forced)
            if DownloadText.languageName(language) == nil, let name, !name.isEmpty { label = name }
            return hearingImpaired ? String(localized: "\(label) (SDH)") : label
        }

        static func changing(audio: Bool) -> String {
            audio ? String(localized: "Changing the audio track") : String(localized: "Changing the subtitles")
        }

        static func changeFailed(audio: Bool) -> String {
            audio ? String(localized: "The audio track couldn't be changed.") : String(localized: "These subtitles couldn't be shown.")
        }

        /// "Normal", "0,5×", "1,25×".
        static func speed(_ speed: Float) -> String {
            guard speed != 1 else { return String(localized: "Normal") }
            return Double(speed).formatted(.number.precision(.fractionLength(0...2))) + "×"
        }

        /// "12 minutes, 3 seconds of 1 hour, 45 minutes", for VoiceOver on the time line.
        static func spokenPosition(_ time: Double, of duration: Double?) -> String {
            let played = spoken(time)
            guard let duration, duration.isFinite, duration > 0 else { return played }
            return String(localized: "\(played) of \(spoken(duration))")
        }

        private static func spoken(_ seconds: Double) -> String {
            let whole = seconds.isFinite ? max(0, seconds.rounded(.down)) : 0
            let formatter = DateComponentsFormatter()
            formatter.unitsStyle = .full
            formatter.allowedUnits = whole >= 3600 ? [.hour, .minute, .second] : [.minute, .second]
            return formatter.string(from: whole) ?? PlayerClock.text(whole)
        }

        static func waiting(code: String, seconds: Int) -> String {
            code == "transcode_capacity"
                ? String(localized: "The server is busy with other films. Trying again in \(seconds) seconds.")
                : String(localized: "The server is preparing this file for this device.")
        }
    }
#endif
