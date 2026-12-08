#if canImport(SwiftUI) && canImport(UIKit)
    import Foundation
    import ImageIO
    import UIKit

    /// Decodes pictures from the server (covers, logos, photos) without trusting their size:
    /// only JPEG, PNG and WebP, at most 8192 pixels a side, and scaled down to the size
    /// shown while decoding, so a picture with huge dimensions can't exhaust memory (AP-8).
    public enum ImageDecoding {
        static let types: Set<String> = ["public.jpeg", "public.png", "org.webmproject.webp"]
        static let maxSide = 8192

        /// The picture at most `maxPixelSize` on its longer side, decoded off the main
        /// actor; nil for other formats, pictures over 8192 pixels a side, or broken data.
        public nonisolated static func decode(_ data: Data, maxPixelSize: Int) async -> UIImage? {
            cgImage(from: data, maxPixelSize: maxPixelSize).map { UIImage(cgImage: $0) }
        }

        static func cgImage(from data: Data, maxPixelSize: Int) -> CGImage? {
            guard
                let source = CGImageSourceCreateWithData(data as CFData, [kCGImageSourceShouldCache: false] as CFDictionary),
                let type = CGImageSourceGetType(source), types.contains(type as String),
                CGImageSourceGetCount(source) >= 1,
                let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
                let width = (properties[kCGImagePropertyPixelWidth] as? NSNumber)?.intValue,
                let height = (properties[kCGImagePropertyPixelHeight] as? NSNumber)?.intValue,
                width > 0, height > 0, width <= maxSide, height <= maxSide
            else { return nil }
            let options: [CFString: Any] = [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceThumbnailMaxPixelSize: max(1, min(maxPixelSize, max(width, height))),
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceShouldCacheImmediately: true,
            ]
            return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
        }
    }
#endif
