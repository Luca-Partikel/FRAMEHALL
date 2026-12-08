#if canImport(ImageIO)
    import CoreGraphics
    import Foundation
    import ImageIO
    import UniformTypeIdentifiers

    /// Makes a profile picture from a photo: the centre square, at most `side` pixels, as a
    /// JPEG. Any format the device reads works (HEIC too, which Core refuses), the photo's
    /// orientation is applied, and nothing of its metadata (place, time, camera) is kept.
    public enum PictureEncoder {
        public static let side = 1024

        /// Photo formats the encoder reads; anything else is refused before decoding.
        static let types: Set<String> = [
            UTType.jpeg.identifier, UTType.heic.identifier, UTType.heif.identifier, UTType.png.identifier,
            UTType.webP.identifier, UTType.tiff.identifier,
        ]

        /// nil when `data` isn't a JPEG, HEIC, PNG, WebP or TIFF picture the device can read.
        public nonisolated static func squareJPEG(from data: Data, side: Int = side) async -> Upload? {
            guard
                let source = CGImageSourceCreateWithData(data as CFData, [kCGImageSourceShouldCache: false] as CFDictionary),
                let type = CGImageSourceGetType(source) as String?, types.contains(type),
                CGImageSourceGetCount(source) > 0,
                let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
                let width = properties[kCGImagePropertyPixelWidth] as? Int,
                let height = properties[kCGImagePropertyPixelHeight] as? Int,
                width > 0, height > 0
            else { return nil }
            // Decode no more than the square needs: its side on the photo's shorter side,
            // so the longer one scales along (and at most four times the square for panoramas).
            let ratio = Double(max(width, height)) / Double(min(width, height))
            let longest = min(Int((Double(side) * min(ratio, 4)).rounded(.up)), max(width, height))
            let options: [CFString: Any] = [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceShouldCacheImmediately: true,
                kCGImageSourceThumbnailMaxPixelSize: longest,
            ]
            guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else { return nil }
            let square = min(image.width, image.height)
            let crop = CGRect(x: (image.width - square) / 2, y: (image.height - square) / 2, width: square, height: square)
            guard let cropped = image.cropping(to: crop) else { return nil }
            let output = min(square, side)
            guard let scaled = draw(cropped, side: output) else { return nil }

            let encoded = NSMutableData()
            guard let destination = CGImageDestinationCreateWithData(encoded, UTType.jpeg.identifier as CFString, 1, nil)
            else { return nil }
            CGImageDestinationAddImage(destination, scaled, [kCGImageDestinationLossyCompressionQuality: 0.9] as CFDictionary)
            guard CGImageDestinationFinalize(destination) else { return nil }
            return Upload(data: encoded as Data, contentType: "image/jpeg")
        }

        /// `image` at `side` x `side` in sRGB, without alpha (Core puts transparent parts on
        /// its own background anyway).
        private static func draw(_ image: CGImage, side: Int) -> CGImage? {
            guard let space = CGColorSpace(name: CGColorSpace.sRGB),
                let context = CGContext(
                    data: nil, width: side, height: side, bitsPerComponent: 8, bytesPerRow: 0, space: space,
                    bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
            else { return nil }
            context.setFillColor(red: 14 / 255, green: 12 / 255, blue: 20 / 255, alpha: 1)
            context.fill(CGRect(x: 0, y: 0, width: side, height: side))
            context.interpolationQuality = .high
            context.draw(image, in: CGRect(x: 0, y: 0, width: side, height: side))
            return context.makeImage()
        }
    }
#endif
