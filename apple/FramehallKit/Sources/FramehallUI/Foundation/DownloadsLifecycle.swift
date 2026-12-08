#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import SwiftUI

    extension View {
        /// Puts `downloads` in the environment and keeps it with the profile that watches:
        /// attached while a profile is open, detached on sign-out or a profile switch. A
        /// changed server certificate stops the app as any other request does.
        public func managesDownloads(_ downloads: DownloadCenter, for model: AppModel, seedingDemo: Bool = false)
            -> some View
        {
            modifier(DownloadsLifecycle(downloads: downloads, model: model, seedsDemo: seedingDemo))
        }
    }

    private struct DownloadsLifecycle: ViewModifier {
        let downloads: DownloadCenter
        let model: AppModel
        let seedsDemo: Bool

        func body(content: Content) -> some View {
            content
                .environment(downloads)
                .task {
                    downloads.onUntrustedCertificate = { [model] error in model.stopIfCertificateChanged(error) }
                    await downloads.start()
                }
                .task(id: model.downloadOwnerKey) {
                    await downloads.detach()
                    guard let context = model.downloadContext else { return }
                    await downloads.attach(context)
                    if seedsDemo {
                        await downloads.seedDemoDownloads { year, seconds in
                            [String(year), MediaText.duration(seconds)].compactMap { $0 }.joined(separator: " · ")
                        }
                    }
                }
        }
    }
#endif
