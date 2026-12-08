import Foundation

/// The audio tracks and subtitles of the version a session plays, for the player's menus.
/// The session lists only the text subtitles (as WebVTT); the version also names the
/// picture subtitles, which the server burns into the video when one is chosen.
public struct PlaybackTracks: Sendable, Equatable {
    public struct AudioTrack: Sendable, Equatable, Identifiable {
        /// Stream index in the file (`audio_stream_index`).
        public var index: Int
        /// Position in the file's track list, from 1, for tracks without a language.
        public var number: Int
        public var language: String?
        public var channels: Int?
        public var title: String?
        public var isDefault: Bool
        /// Another track has the same language and channel layout, so the menu shows the
        /// track's title as well.
        public var needsTitle: Bool

        public var id: Int { index }
    }

    public struct PictureSubtitle: Sendable, Equatable, Identifiable {
        /// Stream index in the file (`subtitle_stream_index`).
        public var index: Int
        public var language: String?
        public var title: String?
        public var forced: Bool
        public var hearingImpaired: Bool

        public var id: Int { index }
    }

    public var audio: [AudioTrack]
    public var pictureSubtitles: [PictureSubtitle]
    /// Stream indexes of the text subtitles meant for the hearing impaired (SDH).
    public var hearingImpaired: Set<Int>

    public init(version: MediaVersion) {
        let keys = version.audio.map { Self.key($0) }
        audio = version.audio.enumerated().map { offset, track in
            AudioTrack(
                index: track.index, number: offset + 1, language: track.language, channels: track.channels,
                title: track.title.flatMap { $0.isEmpty ? nil : $0 }, isDefault: track.default,
                needsTitle: keys.filter { $0 == keys[offset] }.count > 1)
        }
        pictureSubtitles = version.subtitles.compactMap { subtitle in
            guard !subtitle.text, let index = subtitle.index else { return nil }
            return PictureSubtitle(
                index: index, language: subtitle.language, title: subtitle.title.flatMap { $0.isEmpty ? nil : $0 },
                forced: subtitle.forced, hearingImpaired: subtitle.hearingImpaired)
        }
        hearingImpaired = Set(version.subtitles.compactMap { $0.text && $0.hearingImpaired ? $0.index : nil })
    }

    /// The tracks of the version a session plays; nil when the item no longer has it.
    public init?(detail: MediaItemDetail, versionID: String) {
        guard let version = detail.versions.first(where: { $0.id == versionID }) else { return nil }
        self.init(version: version)
    }

    /// A menu only makes sense with a choice.
    public var canChooseAudio: Bool { audio.count > 1 }

    /// The track a session plays: the server's decision, else the file's default track.
    public func playingAudio(in session: PlaybackSession?) -> Int? {
        if let index = session?.decision?.audio?.streamIndex { return index }
        return (audio.first { $0.isDefault } ?? audio.first)?.index
    }

    /// The picture subtitle burned into a session's video, if any.
    public static func burnedIn(in session: PlaybackSession?) -> Int? {
        guard let subtitle = session?.decision?.subtitle, subtitle.delivery == "burn_in" else { return nil }
        return subtitle.streamIndex
    }

    /// The language a choice is remembered by, as the server compares it (ISO 639-2).
    public func language(ofAudio index: Int) -> String? {
        audio.first { $0.index == index }?.language.flatMap { $0.isEmpty || $0 == "und" ? nil : $0 }
    }

    /// The file's language for an audio option of the system player (`de`, `de-DE`, `deu`):
    /// what the profile's choice is remembered by.
    public func audioLanguage(matching tag: String?) -> String? {
        guard let wanted = Self.alpha2(tag) else { return nil }
        return audio.first { Self.alpha2($0.language) == wanted }?.language
    }

    /// Whether two language codes name the same language, whatever form each one uses:
    /// ISO 639-1 (`de`), ISO 639-2 (`deu`, `ger`) or a BCP 47 tag (`de-DE`).
    public static func sameLanguage(_ one: String?, _ other: String?) -> Bool {
        guard let one = alpha2(one), let other = alpha2(other) else { return false }
        return one == other
    }

    /// The ISO 639-2/T code the server compares (`deu`) for any form of a language code.
    public static func serverLanguage(_ tag: String?) -> String? {
        guard let base = base(tag) else { return nil }
        return Locale.LanguageCode(base).identifier(.alpha3) ?? base
    }

    static func alpha2(_ tag: String?) -> String? {
        guard let base = base(tag) else { return nil }
        return Locale.LanguageCode(base).identifier(.alpha2) ?? base
    }

    private static func base(_ tag: String?) -> String? {
        guard let tag else { return nil }
        let base = tag.split(whereSeparator: { $0 == "-" || $0 == "_" }).first.map { $0.lowercased() } ?? ""
        guard !base.isEmpty, base != "und", base != "zxx", base != "mul" else { return nil }
        return base
    }

    private static func key(_ track: MediaVersion.Audio) -> String {
        "\(track.language ?? "")|\(track.channels ?? 0)"
    }
}

/// The audio language a profile chose last, kept on this device. Later films start in that
/// language where they have it (`audio_languages`), else in their default track.
public struct AudioPreferences {
    private let defaults: UserDefaults
    static let languageKey = "framehall.audio.language"

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func language(profileID: String?) -> String? {
        defaults.string(forKey: key(profileID))
    }

    public func setLanguage(_ language: String?, profileID: String?) {
        if let language, !language.isEmpty {
            defaults.set(language, forKey: key(profileID))
        } else {
            defaults.removeObject(forKey: key(profileID))
        }
    }

    /// What a new session asks for: the remembered language first.
    public func choices(profileID: String?) -> PlaybackChoices {
        PlaybackChoices(audioLanguages: language(profileID: profileID).map { [$0] } ?? [])
    }

    private func key(_ profileID: String?) -> String { "\(Self.languageKey).\(profileID ?? "none")" }
}
