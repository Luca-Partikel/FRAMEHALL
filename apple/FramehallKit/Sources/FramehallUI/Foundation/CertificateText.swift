#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import Foundation

    /// Words for the certificate check on both apps.
    public enum CertificateText {
        public static func title(for certificate: ServerCertificate) -> String {
            certificate.source == .offeredRoot
                ? String(localized: "Check your server's certificate authority") : String(localized: "Check the certificate")
        }

        public static func explanation(for certificate: ServerCertificate) -> String {
            switch (certificate.source, certificate.isSelfSigned) {
            case (.offeredRoot, _):
                String(localized: "Your server issues its own certificates. Compare this fingerprint with the one the FRAMEHALL installer showed at the end of the setup (also shown by framehall-installer diagnose), and continue only if they match. From then on this app connects to this server only through this certificate authority.")
            case (.handshake, true):
                String(localized: "Your server uses a certificate that it signed itself, so this device can't check it. Compare this fingerprint with your server's certificate and continue only if they match.")
            case (.handshake, false):
                String(localized: "This device doesn't trust the authority that issued your server's certificate. Compare this fingerprint with the issuing certificate on your server and continue only if they match.")
            }
        }

        public static var changedTitle: String { String(localized: "This server's certificate changed") }

        /// TR-3: a different root is a hard stop, not a question.
        public static var changedExplanation: String {
            String(localized: "The server no longer presents the certificate you confirmed for it, so FRAMEHALL sends nothing to it. If you didn't change your server's HTTPS setup, someone may be intercepting the connection: don't continue on this network. If you did, pair again with the fingerprint that framehall-installer diagnose shows.")
        }

        public static var repairTitle: String { String(localized: "Pair with your server again") }

        public static var repairExplanation: String {
            String(localized: "Run framehall-installer diagnose on your server, or open the server's settings in the Studio. Both show the fingerprint of the server's certificate. Type its first eight characters here: this device shows the new fingerprint only when they match the certificate the server offers now.")
        }

        public static var codeLabel: String { String(localized: "First 8 characters of the fingerprint") }

        public static var codeDescription: String { String(localized: "From diagnose or the Studio, not from this screen.") }

        public static var codeMismatch: String {
            String(localized: "These characters don't match the certificate this server offers now. Check them again. If they're right, don't pair: someone may be intercepting the connection.")
        }

        public static var codeMatched: String {
            String(localized: "Compare the rest of the fingerprint with diagnose or the Studio, then pair.")
        }

        public static var repairUnchanged: String {
            String(localized: "The server still uses the certificate you paired with. This device keeps trusting only that one.")
        }

        public static var repairDone: String {
            String(localized: "This device now trusts the new certificate for this server, and only that one.")
        }
    }

#endif
