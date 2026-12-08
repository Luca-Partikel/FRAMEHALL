import Foundation

/// JSON coders for the Core API: `snake_case` field names and RFC 3339 timestamps in UTC.
enum JSONCoding {
    static func decoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        decoder.dateDecodingStrategy = .custom { decoder in
            let container = try decoder.singleValueContainer()
            let text = try container.decode(String.self)
            guard let date = RFC3339.date(from: text) else {
                throw DecodingError.dataCorruptedError(
                    in: container, debugDescription: "Not an RFC 3339 timestamp: \(text)")
            }
            return date
        }
        return decoder
    }

    static func encoder() -> JSONEncoder {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        encoder.outputFormatting = [.sortedKeys]
        encoder.dateEncodingStrategy = .custom { date, encoder in
            var container = encoder.singleValueContainer()
            try container.encode(RFC3339.string(from: date))
        }
        return encoder
    }
}

/// Parses and formats RFC 3339 timestamps (`2026-12-08T09:30:00Z`, with optional fractional
/// seconds and a numeric offset). Written out by hand so that it behaves the same on every
/// platform and accepts the microseconds Core sends.
public enum RFC3339 {
    public static func date(from text: String) -> Date? {
        let scalars = Array(text.utf8)
        var index = 0

        func digits(_ count: Int) -> Int? {
            guard index + count <= scalars.count else { return nil }
            var value = 0
            for _ in 0..<count {
                let byte = scalars[index]
                guard byte >= 0x30, byte <= 0x39 else { return nil }
                value = value * 10 + Int(byte - 0x30)
                index += 1
            }
            return value
        }

        func expect(_ characters: Set<UInt8>) -> Bool {
            guard index < scalars.count, characters.contains(scalars[index]) else { return false }
            index += 1
            return true
        }

        guard let year = digits(4), expect([0x2D]),
            let month = digits(2), expect([0x2D]),
            let day = digits(2), expect([0x54, 0x74, 0x20]),  // "T", "t" or a space
            let hour = digits(2), expect([0x3A]),
            let minute = digits(2), expect([0x3A]),
            let second = digits(2)
        else { return nil }

        guard (1...12).contains(month), (1...31).contains(day), hour < 24, minute < 60, second < 61
        else { return nil }

        var fraction = 0.0
        if index < scalars.count, scalars[index] == 0x2E {  // "."
            index += 1
            var scale = 0.1
            var sawDigit = false
            while index < scalars.count, scalars[index] >= 0x30, scalars[index] <= 0x39 {
                fraction += Double(scalars[index] - 0x30) * scale
                scale /= 10
                sawDigit = true
                index += 1
            }
            guard sawDigit else { return nil }
        }

        var offsetSeconds = 0
        guard index < scalars.count else { return nil }
        switch scalars[index] {
        case 0x5A, 0x7A:  // "Z" or "z"
            index += 1
        case 0x2B, 0x2D:  // "+" or "-"
            let sign = scalars[index] == 0x2B ? 1 : -1
            index += 1
            guard let offsetHour = digits(2), expect([0x3A]), let offsetMinute = digits(2),
                offsetHour < 24, offsetMinute < 60
            else { return nil }
            offsetSeconds = sign * (offsetHour * 3600 + offsetMinute * 60)
        default:
            return nil
        }
        guard index == scalars.count else { return nil }

        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        let components = DateComponents(
            year: year, month: month, day: day, hour: hour, minute: minute, second: min(second, 59))
        guard let base = calendar.date(from: components),
            calendar.component(.day, from: base) == day
        else { return nil }
        return base.addingTimeInterval(fraction - Double(offsetSeconds))
    }

    public static func string(from date: Date) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        let parts = calendar.dateComponents([.year, .month, .day, .hour, .minute, .second], from: date)
        func pad(_ value: Int?, _ width: Int) -> String {
            let text = String(value ?? 0)
            return String(repeating: "0", count: max(0, width - text.count)) + text
        }
        return "\(pad(parts.year, 4))-\(pad(parts.month, 2))-\(pad(parts.day, 2))T"
            + "\(pad(parts.hour, 2)):\(pad(parts.minute, 2)):\(pad(parts.second, 2))Z"
    }
}
