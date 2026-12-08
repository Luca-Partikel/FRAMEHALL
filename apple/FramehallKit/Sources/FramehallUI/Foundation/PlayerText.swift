#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import Foundation

    /// Words for the player's audio and subtitle menus on both apps.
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

        static func waiting(code: String, seconds: Int) -> String {
            code == "transcode_capacity"
                ? String(localized: "The server is busy with other films. Trying again in \(seconds) seconds.")
                : String(localized: "The server is preparing this file for this device.")
        }
    }
#endif
