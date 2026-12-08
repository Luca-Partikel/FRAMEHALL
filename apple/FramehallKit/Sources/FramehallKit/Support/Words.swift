import Foundation

/// Text that the kit writes for the apps (search sections, Top Shelf labels), in the language
/// the app runs in. The key is the English text with `%@` for each value; the app's string
/// catalog holds the translations, and a translation may reorder values as `%1$@`, `%2$@`.
/// Without a translation, as in tests, the English text is used.
public enum Words {
    public static func text(_ key: String, _ values: String..., bundle: Bundle = .main) -> String {
        fill(bundle.localizedString(forKey: key, value: key, table: nil), values)
    }

    /// Puts `values` into `format` for `%@`, `%1$@` … and `%%`; nothing else is a placeholder.
    static func fill(_ format: String, _ values: [String]) -> String {
        guard format.contains("%") else { return format }
        var result = ""
        var next = 0
        var index = format.startIndex
        while index < format.endIndex {
            let character = format[index]
            index = format.index(after: index)
            guard character == "%", index < format.endIndex else {
                result.append(character)
                continue
            }
            if format[index] == "%" {
                result.append("%")
                index = format.index(after: index)
                continue
            }
            if format[index] == "@" {
                if next < values.count { result += values[next] }
                next += 1
                index = format.index(after: index)
                continue
            }
            var digits = ""
            var scan = index
            while scan < format.endIndex, let digit = format[scan].wholeNumberValue, digit >= 0 {
                digits.append(format[scan])
                scan = format.index(after: scan)
            }
            if !digits.isEmpty, scan < format.endIndex, format[scan] == "$",
                format.index(after: scan) < format.endIndex, format[format.index(after: scan)] == "@",
                let position = Int(digits), position >= 1
            {
                if position <= values.count { result += values[position - 1] }
                index = format.index(scan, offsetBy: 2)
                continue
            }
            result.append(character)
        }
        return result
    }
}
