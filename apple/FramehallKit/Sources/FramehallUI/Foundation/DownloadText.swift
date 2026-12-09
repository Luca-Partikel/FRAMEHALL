#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import Foundation

    /// Words for downloads on both apps.
    public enum DownloadText {
        /// "0 KB", "134.2 MB", "5.99 GB" (never "Zero KB").
        public static func bytes(_ count: Int64) -> String {
            let formatter = ByteCountFormatter()
            formatter.countStyle = .file
            formatter.allowedUnits = [.useKB, .useMB, .useGB, .useTB]
            formatter.allowsNonnumericFormatting = false
            return formatter.string(fromByteCount: count)
        }

        public static func quality(_ quality: DownloadQuality) -> String {
            switch quality {
            case .original: String(localized: "Original")
            case .high: String(localized: "High")
            case .medium: String(localized: "Medium")
            case .low: String(localized: "Low")
            case .compatible: String(localized: "Compatible")
            case .other(let value): value.capitalized
            }
        }

        /// One line under the title: what happens now and how far it got.
        public static func status(_ item: OfflineItem) -> String {
            switch item.state {
            case .preparing(let progress):
                if let progress { return String(localized: "Server prepares the copy, \(percent(progress))") }
                return String(localized: "Server prepares the copy")
            case .queued:
                return String(localized: "Waiting · \(bytes(item.sizeBytes))")
            case .downloading:
                return String(localized: "\(bytes(item.bytesReceived)) of \(bytes(item.sizeBytes)) · \(percent(item.fraction))")
            case .paused(let reason):
                switch reason {
                case .user: return String(localized: "Paused · \(percent(item.fraction))")
                case .network: return String(localized: "Waiting for the server · \(percent(item.fraction))")
                case .storage: return String(localized: "Waiting for free space · \(bytes(item.sizeBytes)) needed")
                case .signedOut: return String(localized: "Continues when this profile is signed in")
                }
            case .failed(let code):
                return failure(code)
            case .completed:
                return "\(quality(item.quality)) · \(bytes(item.sizeBytes))"
            case .removedBySystem:
                return String(localized: "Removed by the system to free space")
            }
        }

        public static func failure(_ code: String) -> String {
            switch code {
            case "download_not_found": String(localized: "The server no longer has this download")
            case "download_preparation_failed": String(localized: "The server couldn't prepare this copy")
            case "download_bad_response", "download_failed": String(localized: "Download failed")
            case "download_write_failed": String(localized: "Couldn't save on this device")
            case "not_authenticated": String(localized: "Sign in again to continue")
            default: String(localized: "Download failed (\(code))")
            }
        }

        public static func language(_ code: String?, forced: Bool) -> String {
            let name = languageName(code) ?? code ?? String(localized: "Unknown language")
            return forced ? String(localized: "\(name) (forced)") : name
        }

        /// The language's name in the app's language. The server sends ISO 639-2 codes
        /// ("deu", "eng"); nil for none or "und".
        public static func languageName(_ code: String?) -> String? {
            guard let code, !code.isEmpty, code != "und" else { return nil }
            let short = Locale.LanguageCode(code).identifier(.alpha2) ?? code
            return Locale.current.localizedString(forLanguageCode: short)
        }

        static func percent(_ fraction: Double) -> String {
            fraction.formatted(.percent.precision(.fractionLength(0)))
        }
    }
#endif
