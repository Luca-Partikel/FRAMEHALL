import Foundation
import Testing

@testable import FramehallKit

struct WebVTTTests {
    let sample = """
        WEBVTT
        Kind: captions

        NOTE written by hand

        1
        00:00:01.000 --> 00:00:03.500 line:10% align:start
        <i>Hello</i> &amp; welcome

        00:01:02.250 --> 00:01:04.000
        <c.yellow>Two</c>
        lines

        broken --> nothing
        text
        """

    @Test func readsTimingAndPlainText() {
        let cues = WebVTT.parse(sample)
        #expect(cues.count == 2)
        #expect(cues[0] == SubtitleCue(start: 1, end: 3.5, text: "Hello & welcome"))
        #expect(cues[1] == SubtitleCue(start: 62.25, end: 64, text: "Two\nlines"))
    }

    @Test func findsTheCueAtATime() {
        let cues = WebVTT.parse(sample)
        #expect(WebVTT.text(at: 0.5, in: cues) == nil)
        #expect(WebVTT.text(at: 2, in: cues) == "Hello & welcome")
        #expect(WebVTT.text(at: 3.5, in: cues) == nil)
    }

    @Test func markupStaysText() {
        let cues = WebVTT.parse("WEBVTT\n\n00:00.000 --> 00:01.000\n**bold** [link](https://x) &lt;b&gt;\n")
        #expect(cues.first?.text == "**bold** [link](https://x) <b>")
    }

    @Test func rejectsBrokenTimestamps() {
        #expect(WebVTT.timestamp("00:61.000") == nil)
        #expect(WebVTT.timestamp("1:00:00.5") == 3600.5)
        #expect(WebVTT.parse("WEBVTT\n\n00:00:05.000 --> 00:00:04.000\nbackwards\n").isEmpty)
    }
}

struct SubtitlePreferenceTests {
    @Test func eachProfileKeepsItsOwnPosition() {
        let defaults = UserDefaults(suiteName: "fh-subtitles-\(UUID().uuidString)")!
        let preferences = SubtitlePreferences(defaults: defaults)
        #expect(preferences.position(profileID: "p1") == .bottom)
        preferences.setPosition(.top, profileID: "p1")
        #expect(preferences.position(profileID: "p1") == .top)
        #expect(preferences.position(profileID: "p2") == .bottom)
        #expect(SubtitlePosition.top.linePositionPercent < SubtitlePosition.bottom.linePositionPercent)
    }
}
