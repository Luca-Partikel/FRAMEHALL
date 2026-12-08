import FramehallKit
import FramehallUI
import SwiftUI

struct SignInView: View {
    let model: AppModel
    @State private var username = ""
    @State private var password = ""
    @State private var pending = false
    @State private var failure: String?
    @State private var usernameError: String?
    @State private var passwordError: String?
    @State private var focus: Field?

    enum Field { case username, password }

    private func focusBinding(_ field: Field) -> Binding<Bool> {
        Binding(get: { focus == field }, set: { focused in
            if focused { focus = field } else if focus == field { focus = nil }
        })
    }

    var body: some View {
        PreShell(
            context: model.server?.name,
            title: String(localized: "Sign in"),
            lead: model.server.map { String(localized: "to \($0.name)") },
            footer: model.server?.footerText
        ) {
            VStack(alignment: .leading, spacing: Space.s6) {
                if let notice = model.notice {
                    Notice(notice == .passwordChanged ? .success : .warning, message: Messages.text(for: notice))
                }
                if let failure {
                    Notice(.danger, message: failure)
                }
                if model.server?.address.isEncrypted == false {
                    Notice(
                        .warning, title: String(localized: "Unencrypted connection"),
                        message: String(localized: "This server uses plain HTTP. Your password crosses your local network unencrypted.")
                    )
                }
                FormField(
                    String(localized: "Username"), text: $username, kind: .verbatim, error: usernameError,
                    isFocused: focusBinding(.username)
                )
                .submitLabel(.next)
                .onSubmit { focus = .password }
                FormField(
                    String(localized: "Password"), text: $password, kind: .password(new: false), error: passwordError,
                    isFocused: focusBinding(.password)
                )
                .submitLabel(.go)
                .onSubmit(signIn)
                PendingButton(
                    String(localized: "Sign in"), fullWidth: true, isPending: pending, pendingLabel: String(localized: "Signing in"), action: signIn)
                Button("Use another server") { model.chooseAnotherServer() }
                    .fhButton(.ghost)
            }
        }
        .onAppear {
            if username.isEmpty { username = model.server?.lastUsername ?? "" }
            focus = username.isEmpty ? .username : .password
        }
    }

    private func signIn() {
        guard !pending else { return }
        usernameError = username.trimmingCharacters(in: .whitespaces).isEmpty ? String(localized: "Enter your username.") : nil
        passwordError = password.isEmpty ? String(localized: "Enter your password.") : nil
        guard usernameError == nil, passwordError == nil else { return }
        failure = nil
        pending = true
        Task {
            defer { pending = false }
            do throws(FramehallError) {
                try await model.signIn(username: username, password: password)
            } catch {
                if error.code == "invalid_credentials" {
                    password = ""
                    focus = .password
                }
                if let field = error.problem?.message(forField: "username") {
                    usernameError = field
                } else {
                    failure = Messages.text(for: error)
                }
            }
        }
    }
}

struct PasswordChangeView: View {
    let model: AppModel
    @State private var current = ""
    @State private var new = ""
    @State private var confirmation = ""
    @State private var pending = false
    @State private var failure: String?
    @State private var currentError: String?
    @State private var newError: String?
    @State private var confirmationError: String?

    var body: some View {
        PreShell(
            title: String(localized: "Choose your own password"),
            lead: String(
                localized:
                    "An administrator set your current password. Replace it with one only you know; your other devices will be signed out."
            ),
            footer: model.server?.footerText
        ) {
            VStack(alignment: .leading, spacing: Space.s6) {
                if let failure { Notice(.danger, message: failure) }
                FormField(String(localized: "Current password"), text: $current, kind: .password(new: false), error: currentError)
                FormField(
                    String(localized: "New password"), text: $new, kind: .password(new: true),
                    description: model.user?.isAdministrator == true
                        ? String(localized: "At least 15 characters. Not a common password, your username or the server's name.")
                        : String(localized: "At least 12 characters. Not a common password, your username or the server's name."),
                    error: newError)
                FormField(String(localized: "Repeat new password"), text: $confirmation, kind: .password(new: true), error: confirmationError)
                    .onSubmit(change)
                PendingButton(
                    String(localized: "Change password"), fullWidth: true, isPending: pending, pendingLabel: String(localized: "Changing password"),
                    action: change)
                Button("Sign out") { Task { await model.signOut() } }
                    .fhButton(.ghost)
            }
        }
    }

    private func change() {
        guard !pending else { return }
        failure = nil
        currentError = current.isEmpty ? String(localized: "Enter the password you signed in with.") : nil
        newError = new.isEmpty ? String(localized: "Choose a new password.") : nil
        confirmationError = confirmation != new ? String(localized: "The passwords don't match.") : nil
        guard currentError == nil, newError == nil, confirmationError == nil else { return }
        pending = true
        Task {
            defer { pending = false }
            do throws(FramehallError) {
                try await model.changePassword(current: current, new: new)
            } catch {
                switch error.code {
                case "invalid_current_password":
                    current = ""
                    currentError = Messages.text(for: error)
                case "weak_password":
                    newError = Messages.text(for: error)
                default:
                    failure = Messages.text(for: error)
                }
            }
        }
    }
}

struct UnavailableView: View {
    let model: AppModel
    let failure: NetworkFailure
    @State private var pending = false
    @State private var offlineOwner: OfflineOwner?
    @Environment(DownloadCenter.self) private var downloads

    /// This server's last profile with finished downloads (the phone keeps its profile).
    private var owner: OfflineOwner? {
        downloads.offlineOwners(sharedDevice: false)
            .first { $0.owner.serverID == model.server?.id && $0.owner.username == model.server?.lastUsername }?
            .owner
    }

    var body: some View {
        PreShell(
            title: model.server.map { String(localized: "\($0.name) can't be reached") }
                ?? String(localized: "Your server can't be reached"),
            lead: Messages.text(for: failure),
            footer: model.server?.footerText
        ) {
            VStack(alignment: .leading, spacing: Space.s4) {
                Text("You're still signed in. As soon as the server answers again, FRAMEHALL continues where you left off.")
                    .textStyle(.body)
                    .foregroundStyle(Color.fh.fgMuted)
                PendingButton(String(localized: "Try again"), fullWidth: true, isPending: pending, pendingLabel: String(localized: "Connecting")) {
                    pending = true
                    Task {
                        await model.resumeSession()
                        pending = false
                    }
                }
                if let owner {
                    Button {
                        offlineOwner = owner
                    } label: {
                        Label("Watch downloads", systemImage: "arrow.down.circle")
                    }
                    .fhButton(.secondary, fullWidth: true)
                }
                Button("Use another server") { model.chooseAnotherServer() }
                    .fhButton(.ghost)
            }
        }
        .fullScreenCover(item: $offlineOwner) { owner in
            DownloadsView(model: model, owner: owner) { offlineOwner = nil }
        }
    }
}
