import Foundation

/// One entry of the player's audio or subtitle list.
public struct PlayerOption: Identifiable, Equatable, Sendable {
    /// What choosing the entry does.
    public enum Choice: Hashable, Sendable {
        /// No subtitles.
        case off
        /// An audio option of the file itself, by its place among the item's audio options.
        case fileAudio(Int)
        /// An audio stream of the version, played through a new session.
        case audioStream(Int)
        /// A text subtitle, drawn by the app.
        case textSubtitle(Int)
        /// A picture subtitle, burned into the video by a new session.
        case pictureSubtitle(Int)
    }

    public var choice: Choice
    public var label: String
    public var isSelected: Bool
    public var id: Choice { choice }

    public init(choice: Choice, label: String, isSelected: Bool) {
        self.choice = choice
        self.label = label
        self.isSelected = isSelected
    }
}

/// What the player's audio and subtitle lists hold now.
public struct PlayerMenus: Equatable, Sendable {
    public var audio: [PlayerOption]
    public var subtitles: [PlayerOption]

    public init(audio: [PlayerOption] = [], subtitles: [PlayerOption] = []) {
        self.audio = audio
        self.subtitles = subtitles
    }

    /// Nothing to choose: the player shows no button for the lists.
    public var isEmpty: Bool { audio.isEmpty && subtitles.isEmpty }

    /// The audio list. A file with several audio options offers those; a stream with one
    /// track offers the version's streams, each through a new session. Empty while the
    /// file's options are unknown, and when the system player lists the file's options in
    /// its own menu (Apple TV).
    public static func audio(
        fileOptions: [String]?, fileSelected: Int?, streams: [PlayerOption], fileAudioInSystemMenu: Bool = false
    ) -> [PlayerOption] {
        guard let fileOptions else { return [] }
        guard fileOptions.count > 1 else { return streams }
        if fileAudioInSystemMenu { return [] }
        return fileOptions.enumerated().map { position, label in
            PlayerOption(choice: .fileAudio(position), label: label, isSelected: position == fileSelected)
        }
    }

    /// The version's audio streams, when there is more than one.
    public static func streams(_ tracks: PlaybackTracks?, playing: Int?, label: (PlaybackTracks.AudioTrack) -> String)
        -> [PlayerOption]
    {
        guard let tracks, tracks.canChooseAudio else { return [] }
        return tracks.audio.map { track in
            PlayerOption(choice: .audioStream(track.index), label: label(track), isSelected: track.index == playing)
        }
    }

    /// "Off", then the text subtitles, then the picture subtitles; empty when there are
    /// none. A picture subtitle burned into the video is the one shown, whatever text
    /// subtitle was chosen before.
    public static func subtitles(
        texts: [(index: Int, label: String)], pictures: [(index: Int, label: String)] = [],
        shownText: Int?, burnedIn: Int? = nil, offLabel: String
    ) -> [PlayerOption] {
        guard !texts.isEmpty || !pictures.isEmpty else { return [] }
        let off = PlayerOption(choice: .off, label: offLabel, isSelected: shownText == nil && burnedIn == nil)
        let textOptions = texts.map { text in
            PlayerOption(
                choice: .textSubtitle(text.index), label: text.label,
                isSelected: burnedIn == nil && shownText == text.index)
        }
        let pictureOptions = pictures.map { picture in
            PlayerOption(choice: .pictureSubtitle(picture.index), label: picture.label, isSelected: burnedIn == picture.index)
        }
        return [off] + textOptions + pictureOptions
    }

    /// Labels for the file's audio options: two options with the same label get their
    /// number added, so every entry can be told apart.
    public static func distinct(_ labels: [String]) -> [String] {
        var counts: [String: Int] = [:]
        for label in labels { counts[label, default: 0] += 1 }
        return labels.enumerated().map { position, label in
            (counts[label] ?? 0) > 1 ? "\(label) · \(position + 1)" : label
        }
    }
}

/// Times and jumps on the player's time line.
public enum PlayerClock {
    /// How far the skip buttons and a double tap jump.
    public static let skipSeconds: Double = 10

    /// "0:42", "12:03", "1:02:03".
    public static func text(_ seconds: Double) -> String {
        let total = seconds.isFinite ? max(0, Int(seconds.rounded(.down))) : 0
        let hours = total / 3600
        let minutes = (total % 3600) / 60
        let secs = total % 60
        return hours > 0
            ? String(format: "%d:%02d:%02d", hours, minutes, secs) : String(format: "%d:%02d", minutes, secs)
    }

    /// "-1:23:45": what is left of the film.
    public static func remaining(_ time: Double, of duration: Double) -> String {
        guard duration.isFinite, time.isFinite else { return "-" + text(0) }
        return "-" + text(max(0, duration - time).rounded(.up))
    }

    /// Where a skip lands: not before the start, and not past the last second.
    public static func skip(from time: Double, by delta: Double, duration: Double?) -> Double {
        let start = time.isFinite ? time : 0
        var target = max(0, start + delta)
        if let duration, duration.isFinite, duration > 0 { target = min(target, max(0, duration - 1)) }
        return target
    }

    /// The share of the film played, 0…1, for the time line.
    public static func fraction(_ time: Double, of duration: Double?) -> Double {
        guard let duration, duration.isFinite, duration > 0, time.isFinite else { return 0 }
        return min(max(time / duration, 0), 1)
    }

    /// The position for a place on the time line, 0…1.
    public static func position(fraction: Double, of duration: Double) -> Double {
        guard duration.isFinite, duration > 0, fraction.isFinite else { return 0 }
        return min(max(fraction, 0), 1) * duration
    }

    /// Controls hide by themselves only while the film plays and nobody uses them; with
    /// VoiceOver they stay.
    public static func controlsHideByThemselves(playing: Bool, scrubbing: Bool, choosing: Bool, voiceOver: Bool) -> Bool {
        playing && !scrubbing && !choosing && !voiceOver
    }
}
