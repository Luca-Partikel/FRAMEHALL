// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "FramehallKit",
    defaultLocalization: "en",
    platforms: [
        .iOS("26.0"),
        .tvOS("26.0"),
        .macOS("26.0"),
    ],
    products: [
        .library(name: "FramehallKit", targets: ["FramehallKit"]),
        .library(name: "FramehallUI", targets: ["FramehallUI"]),
    ],
    targets: [
        // API client, sign-in, credential storage, server trust and app state.
        // Foundation only, so it also builds and tests on Linux.
        .target(name: "FramehallKit"),
        // Amethyst design system for SwiftUI: tokens, Mona Sans, components, intro.
        // iOS and tvOS only: every file is wrapped in `#if canImport(SwiftUI) && canImport(UIKit)`,
        // so the package still builds and tests on macOS and Linux.
        .target(
            name: "FramehallUI",
            dependencies: ["FramehallKit"],
            resources: [.copy("Resources/Fonts")]
        ),
        .testTarget(name: "FramehallKitTests", dependencies: ["FramehallKit"]),
    ],
    swiftLanguageModes: [.v6]
)
