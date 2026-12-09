#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI
    import UIKit

    /// A download's poster from this device, or its title set in type until there is one.
    /// Works without the server.
    public struct OfflineArtwork: View {
        let item: OfflineItem
        let pixelWidth: Int
        @Environment(DownloadCenter.self) private var downloads
        @State private var image: UIImage?

        public init(item: OfflineItem, pixelWidth: Int = 300) {
            self.item = item
            self.pixelWidth = pixelWidth
        }

        public var body: some View {
            ZStack {
                if let image {
                    Image(uiImage: image)
                        .resizable()
                        .scaledToFill()
                        .transition(.opacity)
                } else {
                    TypographicFace(title: item.title, detail: item.detail, shape: .poster)
                }
            }
            .aspectRatio(ArtworkShape.poster.aspect, contentMode: .fit)
            .clipShape(RoundedRectangle(cornerRadius: DesignTokens.Radius.md.value, style: .continuous))
            .task(id: "\(item.id)#\(downloads.artworkRevision)") { await load() }
            .accessibilityHidden(true)
        }

        private func load() async {
            let url = await downloads.artworkURL(for: item)
            let data = await Task.detached(priority: .utility) { try? Data(contentsOf: url) }.value
            guard let data, let decoded = await ImageDecoding.decode(data, maxPixelSize: pixelWidth * 3 / 2) else { return }
            guard !Task.isCancelled else { return }
            withAnimation(.fh(.base)) { image = decoded }
        }
    }
#endif
