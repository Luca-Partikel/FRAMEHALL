#if canImport(AVKit) && canImport(UIKit)
    import AVFoundation
    import AVKit
    import FramehallKit
    import UIKit

    /// What both players (stream and download) share around the system player: the audio
    /// session for films, the system's own audio menu (the profile's language chosen, a new
    /// choice remembered), the Now Playing card and picture in picture.
    ///
    /// The player stays embedded in its full-screen screen, also during picture in picture,
    /// so playback never outlives that screen: closing it, the server ending the session,
    /// signing out or another profile (which all take the screen away) end playback and
    /// close the small window with it.
    @MainActor
    class SystemPlayerCoordinator: NSObject {
        /// The system player on the screen.
        var controller: AVPlayerViewController?
        /// The audio tracks the system menu offers for the current item; nil until known.
        private(set) var nativeAudioOptions: Int?
        /// The language of the audio option playing now, as the system player names it.
        private(set) var nativeAudioTag: String?
        private(set) var finished = false
        private var audioGroup: AVMediaSelectionGroup?
        private weak var audioItem: AVPlayerItem?
        private var selectionObserver: (any NSObjectProtocol)?
        /// The player whose audio session is active.
        private static var audioOwner: ObjectIdentifier?

        // MARK: For the players

        /// Ends playback: reports the position and stops the player. Runs once.
        func endPlayback() {}

        /// The language the profile wants to hear, in any form (`deu`, `de`).
        var preferredAudioLanguage: String? { nil }

        /// The user chose another audio option in the system menu.
        func audioOptionChosen(_ tag: String?) {}

        /// The system menu's audio options are known, or changed with a new item.
        func nativeAudioChanged() {}

        // MARK: Life cycle

        /// A player opens: films play with sound even with the ring switch on silent, in
        /// picture in picture and on the lock screen.
        func opens(_ controller: AVPlayerViewController) {
            self.controller = controller
            Self.audioOwner = ObjectIdentifier(self)
            let session = AVAudioSession.sharedInstance()
            try? session.setCategory(.playback, mode: .moviePlayback)
            try? session.setActive(true)
            #if os(iOS)
                controller.delegate = self
                controller.allowsPictureInPicturePlayback = true
                controller.canStartPictureInPictureAutomaticallyFromInline = true
            #endif
        }

        /// The player's screen went away: playback ends, picture in picture included.
        final func finish() {
            guard !finished else { return }
            finished = true
            if let selectionObserver { NotificationCenter.default.removeObserver(selectionObserver) }
            selectionObserver = nil
            endPlayback()
            // Without a player the small window closes too.
            controller?.player = nil
            if Self.audioOwner == ObjectIdentifier(self) {
                Self.audioOwner = nil
                try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
            }
        }

        // MARK: The system audio menu

        /// Chooses the profile's language among the item's audio options and watches the
        /// system menu for a choice of the user's own.
        func prepareAudio(for item: AVPlayerItem) {
            if let selectionObserver { NotificationCenter.default.removeObserver(selectionObserver) }
            selectionObserver = nil
            audioGroup = nil
            audioItem = item
            Task { @MainActor [weak self] in
                let group = try? await item.asset.loadMediaSelectionGroup(for: .audible)
                guard let self, !self.finished, self.audioItem === item else { return }
                guard let group else {
                    self.nativeAudioOptions = 0
                    self.nativeAudioChanged()
                    return
                }
                if let wanted = self.preferredAudioLanguage,
                   let option = group.options.first(where: { PlaybackTracks.sameLanguage(Self.tag(of: $0), wanted) }),
                   item.currentMediaSelection.selectedMediaOption(in: group) != option
                {
                    item.select(option, in: group)
                }
                self.audioGroup = group
                self.nativeAudioOptions = group.options.count
                self.nativeAudioTag = item.currentMediaSelection.selectedMediaOption(in: group).flatMap(Self.tag(of:))
                self.selectionObserver = NotificationCenter.default.addObserver(
                    forName: AVPlayerItem.mediaSelectionDidChangeNotification, object: item, queue: .main
                ) { [weak self] _ in
                    MainActor.assumeIsolated { self?.audioSelectionChanged() }
                }
                self.nativeAudioChanged()
            }
        }

        private func audioSelectionChanged() {
            guard !finished, let group = audioGroup, let item = audioItem,
                  let option = item.currentMediaSelection.selectedMediaOption(in: group)
            else { return }
            let tag = Self.tag(of: option)
            guard tag != nativeAudioTag else { return }
            nativeAudioTag = tag
            audioOptionChosen(tag)
        }

        static func tag(of option: AVMediaSelectionOption) -> String? {
            option.extendedLanguageTag ?? option.locale?.language.languageCode?.identifier
        }

        // MARK: Now Playing

        /// Title, a second line (the year) and the picture for the lock screen, Control
        /// Center and picture in picture. The system player publishes them with the time and
        /// the playback buttons.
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

        private static func metadata(_ identifier: AVMetadataIdentifier, _ value: any NSCopying & NSObjectProtocol) -> AVMutableMetadataItem {
            let item = AVMutableMetadataItem()
            item.identifier = identifier
            item.value = value
            item.extendedLanguageTag = "und"
            return item
        }
    }

    #if os(iOS)
        extension SystemPlayerCoordinator: @preconcurrency AVPlayerViewControllerDelegate {
            /// The player is embedded, not presented: nothing to dismiss when the small window
            /// opens, and its screen stays for the way back.
            func playerViewControllerShouldAutomaticallyDismissAtPictureInPictureStart(
                _ playerViewController: AVPlayerViewController
            ) -> Bool {
                false
            }

            /// Back from picture in picture: the player is still on its screen.
            func playerViewController(
                _ playerViewController: AVPlayerViewController,
                restoreUserInterfaceForPictureInPictureStopWithCompletionHandler completionHandler: @escaping (Bool) -> Void
            ) {
                completionHandler(!finished)
            }
        }
    #endif
#endif
