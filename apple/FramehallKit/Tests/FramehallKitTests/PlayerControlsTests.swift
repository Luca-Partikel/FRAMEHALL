import Foundation
import Testing
@testable import FramehallKit

/// The app's own player controls: the time line's clock, the skip buttons and the audio
/// and subtitle lists.
struct PlayerControlsTests {
    @Test func theClockReadsLikeAPlayer() {
        #expect(PlayerClock.text(0) == "0:00")
        #expect(PlayerClock.text(42.9) == "0:42")
        #expect(PlayerClock.text(723) == "12:03")
        #expect(PlayerClock.text(3723) == "1:02:03")
        #expect(PlayerClock.text(-5) == "0:00")
        #expect(PlayerClock.text(.nan) == "0:00")
        #expect(PlayerClock.remaining(0.3, of: 6300) == "-1:45:00")
        #expect(PlayerClock.remaining(6300, of: 6300) == "-0:00")
        #expect(PlayerClock.remaining(10, of: .infinity) == "-0:00")
    }

    @Test func skipsStayInsideTheFilm() {
        #expect(PlayerClock.skip(from: 100, by: 10, duration: 6300) == 110)
        #expect(PlayerClock.skip(from: 4, by: -10, duration: 6300) == 0)
        #expect(PlayerClock.skip(from: 6295, by: 10, duration: 6300) == 6299)
        #expect(PlayerClock.skip(from: 50, by: 10, duration: nil) == 60)
        #expect(PlayerClock.skip(from: .nan, by: 10, duration: 6300) == 10)
    }

    @Test func theTimeLineMapsPlacesToPositions() {
        #expect(PlayerClock.fraction(3150, of: 6300) == 0.5)
        #expect(PlayerClock.fraction(7000, of: 6300) == 1)
        #expect(PlayerClock.fraction(10, of: nil) == 0)
        #expect(PlayerClock.fraction(10, of: .nan) == 0)
        #expect(PlayerClock.position(fraction: 0.25, of: 6000) == 1500)
        #expect(PlayerClock.position(fraction: -1, of: 6000) == 0)
        #expect(PlayerClock.position(fraction: 2, of: 6000) == 6000)
        #expect(PlayerClock.position(fraction: 0.5, of: 0) == 0)
    }

    @Test func controlsStayWhileSomebodyUsesThem() {
        #expect(PlayerClock.controlsHideByThemselves(playing: true, scrubbing: false, choosing: false, voiceOver: false))
        #expect(!PlayerClock.controlsHideByThemselves(playing: false, scrubbing: false, choosing: false, voiceOver: false))
        #expect(!PlayerClock.controlsHideByThemselves(playing: true, scrubbing: true, choosing: false, voiceOver: false))
        #expect(!PlayerClock.controlsHideByThemselves(playing: true, scrubbing: false, choosing: true, voiceOver: false))
        #expect(!PlayerClock.controlsHideByThemselves(playing: true, scrubbing: false, choosing: false, voiceOver: true))
    }

    @Test func aFileWithSeveralAudioOptionsOffersThose() {
        let streams = [PlayerOption(choice: .audioStream(1), label: "Deutsch", isSelected: true)]
        let options = PlayerMenus.audio(fileOptions: ["Deutsch", "English"], fileSelected: 1, streams: streams)
        #expect(options.map(\.choice) == [.fileAudio(0), .fileAudio(1)])
        #expect(options.map(\.isSelected) == [false, true])
        // Apple TV's system menu lists the file's options itself.
        #expect(PlayerMenus.audio(fileOptions: ["Deutsch", "English"], fileSelected: 0, streams: streams, fileAudioInSystemMenu: true).isEmpty)
    }

    @Test func aStreamWithOneTrackOffersTheVersionsStreams() {
        let streams = [
            PlayerOption(choice: .audioStream(1), label: "Deutsch", isSelected: true),
            PlayerOption(choice: .audioStream(2), label: "English", isSelected: false),
        ]
        #expect(PlayerMenus.audio(fileOptions: ["Deutsch"], fileSelected: 0, streams: streams) == streams)
        #expect(PlayerMenus.audio(fileOptions: [], fileSelected: nil, streams: streams, fileAudioInSystemMenu: true) == streams)
        // Until the file's options are known, nothing is offered.
        #expect(PlayerMenus.audio(fileOptions: nil, fileSelected: nil, streams: streams).isEmpty)
    }

    @Test func versionStreamsNeedAChoice() {
        let one = PlaybackTracks(version: Self.version(audio: [(1, "deu")]))
        #expect(PlayerMenus.streams(one, playing: 1) { $0.language ?? "" }.isEmpty)
        let two = PlaybackTracks(version: Self.version(audio: [(1, "deu"), (2, "eng")]))
        let options = PlayerMenus.streams(two, playing: 2) { $0.language ?? "" }
        #expect(options.map(\.choice) == [.audioStream(1), .audioStream(2)])
        #expect(options.map(\.label) == ["deu", "eng"])
        #expect(options.map(\.isSelected) == [false, true])
        #expect(PlayerMenus.streams(nil, playing: nil) { _ in "" }.isEmpty)
    }

    @Test func theSubtitleListMarksWhatIsShown() {
        let texts = [(index: 3, label: "Deutsch"), (index: 4, label: "English")]
        let pictures = [(index: 5, label: "Deutsch (PGS)")]
        let off = PlayerMenus.subtitles(texts: texts, pictures: pictures, shownText: nil, offLabel: "Off")
        #expect(off.map(\.choice) == [.off, .textSubtitle(3), .textSubtitle(4), .pictureSubtitle(5)])
        #expect(off.map(\.isSelected) == [true, false, false, false])
        let text = PlayerMenus.subtitles(texts: texts, pictures: pictures, shownText: 4, offLabel: "Off")
        #expect(text.map(\.isSelected) == [false, false, true, false])
        // A burned-in picture subtitle is what the viewer sees.
        let burned = PlayerMenus.subtitles(texts: texts, pictures: pictures, shownText: 4, burnedIn: 5, offLabel: "Off")
        #expect(burned.map(\.isSelected) == [false, false, false, true])
        #expect(PlayerMenus.subtitles(texts: [], shownText: nil, offLabel: "Off").isEmpty)
        #expect(PlayerMenus(audio: [], subtitles: []).isEmpty)
        #expect(!PlayerMenus(subtitles: off).isEmpty)
    }

    @Test func sameLabelsGetTheirNumber() {
        #expect(PlayerMenus.distinct(["English", "Deutsch", "English"]) == ["English · 1", "Deutsch", "English · 3"])
        #expect(PlayerMenus.distinct(["English", "Deutsch"]) == ["English", "Deutsch"])
    }

    private static func version(audio: [(Int, String)]) -> MediaVersion {
        MediaVersion(
            id: "v1", fileName: "Film.mp4", sizeBytes: 1, container: "mp4", durationSeconds: 6300,
            audio: audio.map { index, language in
                .init(index: index, codec: "aac", channels: 2, language: language, default: index == audio.first?.0)
            })
    }
}
