import Foundation

/// One subtitle line group with its time range.
public struct SubtitleCue: Sendable, Equatable {
    public var start: Double
    public var end: Double
    /// Plain text: tags such as `<i>` or `<c.yellow>` are removed, entities decoded.
    public var text: String

    public init(start: Double, end: Double, text: String) {
        self.start = start
        self.end = end
        self.text = text
    }
}

/// A small WebVTT reader for downloaded subtitles (Core converts text subtitles to WebVTT).
/// It keeps timing and text and ignores styling, regions and cue settings: the app places
/// subtitles itself, at the top or bottom as the profile prefers. Text is never
/// interpreted as markup (Security MN-3).
public enum WebVTT {
    public static func parse(_ source: String) -> [SubtitleCue] {
        let normalized = source.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n")
        var cues: [SubtitleCue] = []
        for block in normalized.components(separatedBy: "\n\n") {
            var lines = block.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
            while let first = lines.first, first.trimmingCharacters(in: .whitespaces).isEmpty { lines.removeFirst() }
            guard let timingIndex = lines.firstIndex(where: { $0.contains("-->") }), timingIndex <= 1 else { continue }
            let parts = lines[timingIndex].components(separatedBy: "-->")
            guard parts.count == 2,
                let start = timestamp(parts[0]),
                let end = timestamp(parts[1].split(separator: " ", omittingEmptySubsequences: true).first.map(String.init) ?? ""),
                end > start
            else { continue }
            let text = lines[(timingIndex + 1)...]
                .map(plainText)
                .joined(separator: "\n")
                .trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty else { continue }
            cues.append(SubtitleCue(start: start, end: end, text: text))
        }
        return cues.sorted { $0.start < $1.start }
    }

    /// The cues showing at `time`, joined top to bottom.
    public static func text(at time: Double, in cues: [SubtitleCue]) -> String? {
        let showing = cues.filter { $0.start <= time && time < $0.end }
        return showing.isEmpty ? nil : showing.map(\.text).joined(separator: "\n")
    }

    /// `hh:mm:ss.ttt` or `mm:ss.ttt`.
    static func timestamp(_ raw: String) -> Double? {
        let value = raw.trimmingCharacters(in: .whitespaces)
        let fields = value.split(separator: ":")
        guard fields.count == 2 || fields.count == 3 else { return nil }
        let secondsField = fields.last!.replacingOccurrences(of: ",", with: ".")
        guard let seconds = Double(secondsField), seconds >= 0, seconds < 60 else { return nil }
        guard let minutes = Int(fields[fields.count - 2]), (0..<60).contains(minutes) else { return nil }
        let hours = fields.count == 3 ? Int(fields[0]) : 0
        guard let hours, hours >= 0 else { return nil }
        return Double(hours * 3600 + minutes * 60) + seconds
    }

    static func plainText(_ line: String) -> String {
        var output = ""
        var inTag = false
        for character in line {
            if character == "<" {
                inTag = true
            } else if character == ">" && inTag {
                inTag = false
            } else if !inTag {
                output.append(character)
            }
        }
        return output
            .replacingOccurrences(of: "&lt;", with: "<")
            .replacingOccurrences(of: "&gt;", with: ">")
            .replacingOccurrences(of: "&nbsp;", with: "\u{00A0}")
            .replacingOccurrences(of: "&lrm;", with: "\u{200E}")
            .replacingOccurrences(of: "&rlm;", with: "\u{200F}")
            .replacingOccurrences(of: "&amp;", with: "&")
    }
}
