#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import Foundation

    /// Words for downloads on both apps.
    public enum DownloadText {
        public static func bytes(_ count: Int64) -> String {
            ByteCountFormatter.string(fromByteCount: count, countStyle: .file)
        }

        public static func quality(_ quality: DownloadQuality) -> String {
            switch quality {
            case .original: "Original"
            case .high: "High"
            case .medium: "Medium"
            case .low: "Low"
            case .compatible: "Compatible"
            case .other(let value): value.capitalized
            }
        }

        /// One line under the title: what happens now and how far it got.
        public static func status(_ item: OfflineItem) -> String {
            switch item.state {
            case .preparing(let progress):
                if let progress { return "Server prepares the copy, \(percent(progress))" }
                return "Server prepares the copy"
            case .queued:
                return "Waiting · \(bytes(item.sizeBytes))"
            case .downloading:
                return "\(bytes(item.bytesReceived)) of \(bytes(item.sizeBytes)) · \(percent(item.fraction))"
            case .paused(let reason):
                switch reason {
                case .user: return "Paused · \(percent(item.fraction))"
                case .network: return "Waiting for the server · \(percent(item.fraction))"
                case .storage: return "Waiting for free space · \(bytes(item.sizeBytes)) needed"
                case .signedOut: return "Continues when this profile is signed in"
                }
            case .failed(let code):
                return failure(code)
            case .completed:
                return "\(quality(item.quality)) · \(bytes(item.sizeBytes))"
            case .removedBySystem:
                return "Removed by the system to free space"
            }
        }

        public static func failure(_ code: String) -> String {
            switch code {
            case "download_not_found": "The server no longer has this download"
            case "download_preparation_failed": "The server couldn't prepare this copy"
            case "download_bad_response", "download_failed": "Download failed"
            case "download_write_failed": "Couldn't save on this device"
            case "not_authenticated": "Sign in again to continue"
            default: "Download failed (\(code))"
            }
        }

        public static func language(_ code: String?, forced: Bool) -> String {
            let name = code.flatMap { Locale.current.localizedString(forLanguageCode: $0) } ?? code ?? "Unknown language"
            return forced ? "\(name) (forced)" : name
        }

        static func percent(_ fraction: Double) -> String {
            fraction.formatted(.percent.precision(.fractionLength(0)))
        }
    }
#endif
