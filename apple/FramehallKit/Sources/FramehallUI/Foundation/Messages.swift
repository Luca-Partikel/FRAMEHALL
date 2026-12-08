#if canImport(SwiftUI) && canImport(UIKit)
    import FramehallKit
    import Foundation

    /// The words for every failure and notice. Mapped from Core's stable codes, never from
    /// its titles; Core's `detail` is used where it says which rule failed.
    public enum Messages {
        public static func text(for error: FramehallError) -> String {
            switch error {
            case .problem(let problem):
                return text(for: problem)
            case .unexpectedStatus(let status):
                return String(localized: "The server answered with an error (HTTP \(status)). Try again in a moment.")
            case .invalidResponse:
                return String(localized: "The server's answer couldn't be read. The server may run a version this app doesn't know.")
            case .unreachable(let failure):
                return text(for: failure)
            case .untrustedCertificate:
                return String(localized: "This server's certificate isn't trusted by this device.")
            case .notFramehall:
                return String(localized: "Something answers at this address, but it isn't a FRAMEHALL server.")
            case .unsupportedAPIVersion(let version):
                return String(localized: "This server uses API \(version), which this version of the app doesn't support. Update the app.")
            case .signedOut(let reason):
                return text(for: reason)
            case .cancelled:
                return String(localized: "The request was cancelled.")
            }
        }

        public static func text(for problem: Problem) -> String {
            switch problem.code {
            case "invalid_credentials":
                return String(localized: "The username or password is wrong.")
            case "account_disabled":
                return String(localized: "This account is disabled. Ask an administrator of this server.")
            case "rate_limited":
                if let seconds = problem.retryAfter, seconds > 0 {
                    let minutes = Int((Double(seconds) / 60).rounded(.up))
                    return minutes <= 1
                        ? String(localized: "Too many attempts. Try again in a minute.")
                        : String(localized: "Too many attempts. Try again in \(minutes) minutes.")
                }
                return String(localized: "Too many attempts. Try again later.")
            case "server_busy":
                return String(localized: "The server is busy. Try again in a moment.")
            case "rate_limiter_unavailable":
                return String(localized: "The server can't check sign-ins right now because one of its services is down. Try again later.")
            case "weak_password":
                return fromServer(problem.detail) ?? String(localized: "Choose a longer, less common password.")
            case "invalid_current_password":
                return String(localized: "The current password is wrong.")
            case "password_change_required":
                return String(localized: "Change your temporary password first.")
            case "pin_required":
                return String(localized: "Enter this profile's PIN.")
            case "invalid_pin":
                return String(localized: "Wrong PIN.")
            case "weak_pin":
                return String(localized: "Choose a less obvious PIN, not repeated or consecutive digits like 0000 or 1234.")
            case "profile_locked":
                return String(localized: "This profile is locked after too many wrong PINs. Confirm your account password to unlock it.")
            case "profile_not_allowed":
                return String(localized: "This account can only use child profiles.")
            case "profile_not_found":
                return String(localized: "This profile no longer exists.")
            case "session_not_found":
                return String(localized: "That device is already signed out.")
            case "avatar_too_large":
                return String(localized: "This picture is too large. Choose one under 10 MB.")
            case "avatar_type_unsupported", "invalid_avatar":
                return String(localized: "This picture can't be used. Choose another photo.")
            case "avatar_processing_unavailable":
                return String(localized: "This server can't take pictures. An administrator can see why in the server's log.")
            case "child_profile_active":
                return String(localized: "A child profile is active. Switch to another profile for this.")
            case "profile_required":
                return String(localized: "Choose a profile first.")
            case "reauthentication_required":
                return String(localized: "Confirm your password first.")
            case "validation_error":
                return fromServer(problem.errors?.first?.message) ?? String(localized: "Check the highlighted fields.")
            default:
                return fromServer(problem.detail) ?? String(localized: "Something went wrong on the server (\(problem.code)).")
            }
        }

        public static func text(for failure: NetworkFailure) -> String {
            switch failure {
            case .offline:
                return String(localized: "This device is offline.")
            case .hostNotFound:
                return String(localized: "No server was found at this address. Check the spelling.")
            case .refused:
                return String(localized: "Nothing answers at this address and port. Check that FRAMEHALL is running.")
            case .timedOut:
                return String(localized: "The server didn't answer in time.")
            case .secureConnectionFailed:
                return String(localized: "A secure connection couldn't be established.")
            case .insecureConnection:
                return String(localized: "This address needs HTTPS.")
            case .other:
                return String(localized: "The server couldn't be reached.")
            }
        }

        public static func text(for reason: SignedOutReason) -> String {
            switch reason {
            case .userInitiated:
                return String(localized: "You signed out.")
            case .sessionEnded:
                return String(localized: "You were signed out, from another device, by an administrator or after a password change.")
            case .expired:
                return String(localized: "Your session reached its maximum age. Sign in again.")
            case .tokenReused:
                return String(localized: "You were signed out for safety: this session's sign-in data was used twice, which can mean it was copied.")
            }
        }

        public static func text(for error: ServerAddress.ParseError) -> String {
            switch error {
            case .empty:
                return String(localized: "Enter your server's address.")
            case .invalid:
                return String(localized: "This isn't a valid address. Example: media.example.com or 192.168.1.20:8000")
            case .unsupportedScheme:
                return String(localized: "Use an address that starts with https:// or http://.")
            case .containsCredentials:
                return String(localized: "Leave the username and password out of the address; you sign in on the next screen.")
            case .containsQuery:
                return String(localized: "Use the server's address without anything after a question mark.")
            case .insecureOutsideLocalNetwork:
                return String(localized: "Plain HTTP is only allowed on your local network. Use https:// for this address.")
            }
        }

        public static func text(for failure: AppModel.ConnectFailure) -> String {
            switch failure {
            case .address(let error): text(for: error)
            case .server(let error): text(for: error)
            case .setupRequired: String(localized: "This server isn't set up yet. Create the first account in Studio, then come back here.")
            }
        }

        /// Text for a notice on the sign-in screen.
        public static func text(for notice: AppModel.Notice) -> String {
            switch notice {
            case .signedOut(let reason):
                return text(for: reason)
            case .signOutNotConfirmed:
                return String(localized: "You're signed out on this device. The server couldn't be reached, so it still lists this device until the session expires. You can sign it out from another device under Devices.")
            case .passwordChanged:
                return String(localized: "Password changed. Your other devices were signed out.")
            }
        }

        /// Core writes its details in English, so they are shown only while the app speaks
        /// English; in another language the app's own words for the code stand in.
        static func fromServer(_ detail: String?) -> String? {
            Bundle.main.preferredLocalizations.first?.hasPrefix("en") == false ? nil : detail
        }

        /// A device's platform for the device list.
        public static func platformName(_ platform: String) -> String {
            switch platform {
            case "ios": "iPhone"
            case "ipados": "iPad"
            case "tvos": "Apple TV"
            case "web": String(localized: "Web browser")
            default: String(localized: "Other device")
            }
        }

        public static func roleName(_ role: Role) -> String {
            switch role {
            case .superadmin: String(localized: "Owner (superadmin)")
            case .admin: String(localized: "Administrator")
            case .user: String(localized: "Member")
            case .child: String(localized: "Child account")
            }
        }
    }
#endif
