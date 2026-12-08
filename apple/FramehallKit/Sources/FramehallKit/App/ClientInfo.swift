import Foundation

/// What this app tells Core about itself when it signs in.
public struct ClientInfo: Sendable, Equatable {
    /// Shown in the session list ("Anna's iPhone", "Living room").
    public var deviceName: String
    public var platform: ClientPlatform
    /// The app version, `CFBundleShortVersionString`.
    public var version: String

    public init(deviceName: String, platform: ClientPlatform, version: String) {
        self.deviceName = String(deviceName.prefix(100))
        self.platform = platform
        self.version = String(version.prefix(50))
    }
}
