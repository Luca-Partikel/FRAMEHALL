#if canImport(AVKit) && canImport(UIKit)
    import FramehallKit
    import SwiftUI

    /// Plays a finished download full screen: finds its files, starts where the profile
    /// stopped, shows the chosen subtitle at the profile's position and records progress.
    public struct OfflinePlayback: View {
        let item: OfflineItem
        /// The subtitle to start with; nil picks a forced subtitle if there is one.
        let subtitleIndex: Int?
        let onClose: () -> Void
        @Environment(DownloadCenter.self) private var downloads
        @State private var media: URL?
        @State private var choices: [OfflineSubtitleChoice] = []
        @State private var artwork: Data?

        public init(item: OfflineItem, subtitleIndex: Int? = nil, onClose: @escaping () -> Void) {
            self.item = item
            self.subtitleIndex = subtitleIndex
            self.onClose = onClose
        }

        public var body: some View {
            ZStack {
                Color.black.ignoresSafeArea()
                if let media {
                    OfflinePlayerView(
                        media: media, title: item.title, detail: item.detail, artwork: artwork, startAt: resumePosition,
                        subtitles: choices,
                        initialSubtitle: initialChoice,
                        position: SubtitlePreferences().position(profileID: item.profileID),
                        onPosition: { seconds in
                            Task { await downloads.recordPosition(item.id, seconds: seconds) }
                        },
                        onClose: onClose)
                }
            }
            .task {
                choices = await Self.choices(for: item, in: downloads)
                let poster = await downloads.artworkURL(for: item)
                artwork = await Task.detached(priority: .utility) { try? Data(contentsOf: poster) }.value
                media = await downloads.mediaURL(for: item)
            }
        }

        /// Where the profile stopped, unless that was in the first seconds.
        private var resumePosition: Double? {
            guard let position = item.positionSeconds, position > 5 else { return nil }
            return position
        }

        private var initialChoice: OfflineSubtitleChoice? {
            if let subtitleIndex { return choices.first { $0.index == subtitleIndex } }
            return choices.first { $0.forced }
        }

        static func choices(for item: OfflineItem, in downloads: DownloadCenter) async -> [OfflineSubtitleChoice] {
            var result: [OfflineSubtitleChoice] = []
            for subtitle in item.subtitles where subtitle.downloaded {
                result.append(
                    OfflineSubtitleChoice(
                        index: subtitle.index, label: DownloadText.language(subtitle.language, forced: subtitle.forced),
                        url: await downloads.subtitleURL(for: item, index: subtitle.index), forced: subtitle.forced))
            }
            return result
        }
    }

    extension DownloadText {
        /// "Continue at 20:50" for a position in seconds.
        public static func position(_ seconds: Double) -> String {
            let total = Int(seconds)
            let hours = total / 3600
            let minutes = (total % 3600) / 60
            let secs = total % 60
            return hours > 0
                ? String(format: "%d:%02d:%02d", hours, minutes, secs) : String(format: "%d:%02d", minutes, secs)
        }
    }
#endif
