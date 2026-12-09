#if canImport(AVKit) && canImport(UIKit)
    import AVFoundation
    import AVKit
    import FramehallKit
    import SwiftUI
    import UIKit
    #if os(iOS)
        import MediaPlayer
    #endif

    #if os(tvOS)
        /// The screen a player runs on: the system player on Apple TV.
        typealias PlayerHost = AVPlayerViewController
    #else
        /// The screen a player runs on: FRAMEHALL's own player on iPhone and iPad.
        typealias PlayerHost = PlayerScreenController
    #endif

    /// What both players (stream and download) share: the screen they run on, the audio
    /// session for films, the file's own audio options (the profile's language chosen, a
    /// new choice remembered), the audio and subtitle lists, the app's subtitle layer and
    /// the Now Playing card.
    ///
    /// iPhone and iPad play with FRAMEHALL's own controls; picture in picture, AirPlay and
    /// the lock screen's card still come from the system. Apple TV keeps the system player
    /// with the app's lists in its menu bar. Either way the player stays embedded in its
    /// full-screen screen, also during picture in picture, so playback never outlives that
    /// screen: closing it, the server ending the session, signing out or another profile
    /// (which all take the screen away) end playback and close the small window with it.
    @MainActor
    class PlayerCoordinator: NSObject {
        /// The subtitles the app draws over the picture.
        let subtitles: SubtitleLayerState
        /// The title, the second line (year or show) and the picture for Now Playing.
        let title: String
        let line: String?
        var artwork: Data?
        #if os(tvOS)
            /// The system player on the screen.
            private(set) var controller: AVPlayerViewController?
            private var subtitleHost: UIHostingController<SubtitleLayer>?
        #else
            /// The app's player on the screen.
            private(set) var screen: PlayerScreenController?
        #endif
        /// The file's own audio options, labelled; nil until known.
        private(set) var fileAudio: [String]?
        /// The file's audio option playing now, by its place in `fileAudio`.
        private(set) var fileAudioSelected: Int?
        /// The language of the file's audio option playing now.
        private(set) var nativeAudioTag: String?
        private(set) var finished = false
        private var audioGroup: AVMediaSelectionGroup?
        private weak var audioItem: AVPlayerItem?
        private var selectionObserver: (any NSObjectProtocol)?
        /// The player whose audio session is active.
        private static var audioOwner: ObjectIdentifier?

        #if os(tvOS)
            /// Apple TV's system menu lists the file's audio options itself.
            static let fileAudioInSystemMenu = true
        #else
            static let fileAudioInSystemMenu = false
        #endif

        init(title: String, line: String?, artwork: Data?, position: SubtitlePosition) {
            self.title = title
            self.line = line
            self.artwork = artwork
            subtitles = SubtitleLayerState(position: position)
            super.init()
        }

        // MARK: For the players

        /// Ends playback: reports the position and stops the player. Runs once.
        func endPlayback() {}

        /// The language the profile wants to hear, in any form (`deu`, `de`).
        var preferredAudioLanguage: String? { nil }

        /// The user chose another of the file's audio options.
        func audioOptionChosen(_ tag: String?) {}

        /// The audio and subtitle lists as they stand; players add their own entries.
        var menus: PlayerMenus {
            PlayerMenus(
                audio: PlayerMenus.audio(
                    fileOptions: fileAudio, fileSelected: fileAudioSelected, streams: [],
                    fileAudioInSystemMenu: Self.fileAudioInSystemMenu))
        }

        /// An entry of the lists was chosen; players handle their own entries.
        func choose(_ choice: PlayerOption.Choice) {
            if case .fileAudio(let position) = choice { selectFileAudio(position) }
        }

        /// Shows the lists as they stand now.
        func menusChanged() {
            guard !finished else { return }
            let menus = self.menus
            #if os(tvOS)
                controller?.transportBarCustomMenuItems = systemMenus(menus)
            #else
                screen?.chrome.menus = menus
            #endif
        }

        // MARK: Life cycle

        /// The screen for a player: the app's own on iPhone and iPad, the system player with
        /// the app's subtitle layer on Apple TV. Films play with sound even with the ring
        /// switch on silent, in picture in picture and on the lock screen.
        func makeHost(player: AVPlayer, allowsAirPlay: Bool, onClose: @escaping () -> Void) -> PlayerHost {
            Self.audioOwner = ObjectIdentifier(self)
            let session = AVAudioSession.sharedInstance()
            try? session.setCategory(.playback, mode: .moviePlayback)
            try? session.setActive(true)
            #if os(tvOS)
                let controller = AVPlayerViewController()
                controller.player = player
                let layer = UIHostingController(rootView: SubtitleLayer(state: subtitles))
                layer.view.backgroundColor = .clear
                layer.view.isUserInteractionEnabled = false
                if let overlay = controller.contentOverlayView {
                    layer.view.frame = overlay.bounds
                    layer.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
                    overlay.addSubview(layer.view)
                }
                subtitleHost = layer
                self.controller = controller
                return controller
            #else
                let chrome = PlayerChromeState(title: title, line: line, allowsAirPlay: allowsAirPlay)
                let screen = PlayerScreenController(player: player, chrome: chrome, subtitles: subtitles, onClose: onClose)
                screen.coordinator = self
                self.screen = screen
                return screen
            #endif
        }

        /// The player's screen went away: playback ends, picture in picture included.
        final func finish() {
            guard !finished else { return }
            finished = true
            if let selectionObserver { NotificationCenter.default.removeObserver(selectionObserver) }
            selectionObserver = nil
            endPlayback()
            #if os(tvOS)
                // Without a player the system player stops.
                controller?.player = nil
            #else
                // Picture in picture, Now Playing and the player end with the screen.
                screen?.end()
            #endif
            if Self.audioOwner == ObjectIdentifier(self) {
                Self.audioOwner = nil
                try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
            }
        }

        // MARK: Items and Now Playing

        /// A player item for a URL, with the title, second line and picture for the lock
        /// screen and Control Center, and none of the file's own subtitles chosen: the app
        /// draws subtitles itself.
        func makeItem(url: URL) -> AVPlayerItem {
            let item = AVPlayerItem(url: url)
            describe(item)
            Task { @MainActor in
                if let legible = try? await item.asset.loadMediaSelectionGroup(for: .legible) {
                    item.select(nil, in: legible)
                }
            }
            return item
        }

        /// Gives an item the title, second line and picture for Now Playing.
        func describe(_ item: AVPlayerItem?) {
            guard let item else { return }
            #if os(tvOS)
                item.externalMetadata = Self.nowPlayingMetadata(title: title, subtitle: line, artwork: artwork)
            #else
                item.nowPlayingInfo = Self.nowPlayingInfo(title: title, line: line, artwork: artwork)
            #endif
        }

        #if os(tvOS)
            /// Title, second line and picture as the system player publishes them, with the
            /// time and the playback buttons.
            static func nowPlayingMetadata(title: String, subtitle: String?, artwork: Data?) -> [AVMetadataItem] {
                var items: [AVMetadataItem] = [metadata(.commonIdentifierTitle, title as NSString)]
                if let subtitle, !subtitle.isEmpty {
                    items.append(metadata(.iTunesMetadataTrackSubTitle, subtitle as NSString))
                }
                if let artwork, let jpeg = UIImage(data: artwork)?.jpegData(compressionQuality: 0.85) {
                    let item = metadata(.commonIdentifierArtwork, jpeg as NSData)
                    item.dataType = kCMMetadataBaseDataType_JPEG as String
                    items.append(item)
                }
                return items
            }

            private static func metadata(_ identifier: AVMetadataIdentifier, _ value: any NSCopying & NSObjectProtocol)
                -> AVMutableMetadataItem
            {
                let item = AVMutableMetadataItem()
                item.identifier = identifier
                item.value = value
                item.extendedLanguageTag = "und"
                return item
            }
        #else
            /// Title, second line and picture for the Now Playing session, which adds the
            /// time, the duration and the playback state from the player itself.
            static func nowPlayingInfo(title: String, line: String?, artwork: Data?) -> [String: Any] {
                var info: [String: Any] = [
                    MPMediaItemPropertyTitle: title,
                    MPNowPlayingInfoPropertyMediaType: MPNowPlayingInfoMediaType.video.rawValue,
                ]
                if let line, !line.isEmpty { info[MPMediaItemPropertyArtist] = line }
                if let artwork, let size = UIImage(data: artwork)?.size {
                    info[MPMediaItemPropertyArtwork] = Self.artwork(artwork, size: size)
                }
                return info
            }

            /// Made outside the main actor: the system asks for the picture on a queue of
            /// its own.
            nonisolated private static func artwork(_ data: Data, size: CGSize) -> MPMediaItemArtwork {
                MPMediaItemArtwork(boundsSize: size) { _ in UIImage(data: data) ?? UIImage() }
            }
        #endif

        // MARK: The file's own audio options

        /// Chooses the profile's language among the item's audio options and watches for a
        /// choice of the user's own.
        func prepareAudio(for item: AVPlayerItem) {
            if let selectionObserver { NotificationCenter.default.removeObserver(selectionObserver) }
            selectionObserver = nil
            audioGroup = nil
            audioItem = item
            fileAudio = nil
            fileAudioSelected = nil
            Task { @MainActor [weak self] in
                let group = try? await item.asset.loadMediaSelectionGroup(for: .audible)
                guard let self, !self.finished, self.audioItem === item else { return }
                guard let group else {
                    self.fileAudio = []
                    self.menusChanged()
                    return
                }
                if let wanted = self.preferredAudioLanguage,
                   let option = group.options.first(where: { PlaybackTracks.sameLanguage(Self.tag(of: $0), wanted) }),
                   item.currentMediaSelection.selectedMediaOption(in: group) != option
                {
                    item.select(option, in: group)
                }
                self.audioGroup = group
                self.fileAudio = Self.labels(of: group.options)
                let selected = item.currentMediaSelection.selectedMediaOption(in: group)
                self.fileAudioSelected = selected.flatMap { group.options.firstIndex(of: $0) }
                self.nativeAudioTag = selected.flatMap(Self.tag(of:))
                self.selectionObserver = NotificationCenter.default.addObserver(
                    forName: AVPlayerItem.mediaSelectionDidChangeNotification, object: item, queue: .main
                ) { [weak self] _ in
                    MainActor.assumeIsolated { self?.audioSelectionChanged() }
                }
                self.menusChanged()
            }
        }

        private func selectFileAudio(_ position: Int) {
            guard let group = audioGroup, let item = audioItem, group.options.indices.contains(position) else { return }
            item.select(group.options[position], in: group)
            audioSelectionChanged()
        }

        private func audioSelectionChanged() {
            guard !finished, let group = audioGroup, let item = audioItem,
                  let option = item.currentMediaSelection.selectedMediaOption(in: group)
            else { return }
            let position = group.options.firstIndex(of: option)
            if position != fileAudioSelected {
                fileAudioSelected = position
                menusChanged()
            }
            let tag = Self.tag(of: option)
            guard tag != nativeAudioTag else { return }
            nativeAudioTag = tag
            audioOptionChosen(tag)
        }

        static func tag(of option: AVMediaSelectionOption) -> String? {
            option.extendedLanguageTag ?? option.locale?.language.languageCode?.identifier
        }

        /// "Deutsch", "English"; two options in one language are told apart by their names
        /// ("English · Commentary"), else by their number.
        static func labels(of options: [AVMediaSelectionOption]) -> [String] {
            let names = options.map { DownloadText.languageName(tag(of: $0)) ?? $0.displayName }
            let named = options.enumerated().map { position, option in
                let name = names[position]
                guard names.filter({ $0 == name }).count > 1, option.displayName != name, !option.displayName.isEmpty else {
                    return name
                }
                return "\(name) · \(option.displayName)"
            }
            return PlayerMenus.distinct(named)
        }

        // MARK: Apple TV's menu bar

        #if os(tvOS)
            /// Audio when the app offers it, and always subtitles.
            private func systemMenus(_ menus: PlayerMenus) -> [UIMenuElement] {
                var result: [UIMenuElement] = []
                if !menus.audio.isEmpty {
                    result.append(
                        UIMenu(
                            title: String(localized: "Audio"), image: UIImage(systemName: "speaker.wave.2"),
                            options: [.singleSelection], children: actions(menus.audio)))
                }
                let subtitles =
                    menus.subtitles.isEmpty
                    ? [UIAction(title: String(localized: "Off"), state: .on) { _ in }] : actions(menus.subtitles)
                result.append(
                    UIMenu(
                        title: String(localized: "Subtitles"), image: UIImage(systemName: "captions.bubble"),
                        options: [.singleSelection], children: subtitles))
                return result
            }

            private func actions(_ options: [PlayerOption]) -> [UIAction] {
                options.map { option in
                    UIAction(title: option.label, state: option.isSelected ? .on : .off) { [weak self] _ in
                        MainActor.assumeIsolated { self?.choose(option.choice) }
                    }
                }
            }
        #endif
    }
#endif
