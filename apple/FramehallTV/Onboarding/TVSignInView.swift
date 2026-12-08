import FramehallKit
import FramehallUI
import SwiftUI

struct TVSignInView: View {
    let model: AppModel
    @State private var username = ""
    @State private var password = ""
    @State private var pending = false
    @State private var failure: String?

    var body: some View {
        TVPreShell(
            context: model.server?.name,
            title: String(localized: "Sign in"),
            lead: String(localized: "Use your FRAMEHALL account. You can type with an iPhone nearby: a notification offers its keyboard."),
            footer: model.server.map { "\($0.name) · \($0.address.description)" }
        ) {
            VStack(alignment: .leading, spacing: Space.s8) {
                if let notice = model.notice {
                    Notice(notice == .passwordChanged ? .success : .warning, message: Messages.text(for: notice))
                }
                if let failure { Notice(.danger, message: failure) }
                if model.server?.address.isEncrypted == false {
                    Notice(.warning, title: String(localized: "Unencrypted connection"), message: String(localized: "This server uses plain HTTP. Your password crosses your local network unencrypted."))
                }
                FormField(String(localized: "Username"), text: $username, kind: .verbatim)
                FormField(String(localized: "Password"), text: $password, kind: .password(new: false))
                    .onSubmit(signIn)
                HStack(spacing: Space.s6) {
                    PendingButton(String(localized: "Sign in"), size: .large, isPending: pending, pendingLabel: String(localized: "Signing in"), action: signIn)
                    Button("Use another server") { model.chooseAnotherServer() }.fhButton(.secondary, size: .large)
                }
            }
        }
        .onAppear { if username.isEmpty { username = model.server?.lastUsername ?? "" } }
    }

    private func signIn() {
        guard !pending, !username.isEmpty, !password.isEmpty else {
            if username.isEmpty || password.isEmpty { failure = String(localized: "Enter your username and password.") }
            return
        }
        failure = nil
        pending = true
        Task {
            defer { pending = false }
            do throws(FramehallError) {
                try await model.signIn(username: username, password: password)
            } catch {
                if error.code == "invalid_credentials" { password = "" }
                failure = Messages.text(for: error)
            }
        }
    }
}

struct TVPasswordChangeView: View {
    let model: AppModel
    @State private var current = ""
    @State private var new = ""
    @State private var confirmation = ""
    @State private var pending = false
    @State private var failure: String?

    var body: some View {
        TVPreShell(
            title: String(localized: "Choose your own password"),
            lead: String(
                localized:
                    "An administrator set your current password. Replace it with one only you know; your other devices will be signed out."
            )
        ) {
            VStack(alignment: .leading, spacing: Space.s8) {
                if let failure { Notice(.danger, message: failure) }
                FormField(String(localized: "Current password"), text: $current, kind: .password(new: false))
                FormField(
                    String(localized: "New password"), text: $new, kind: .password(new: true),
                    description: model.user?.isAdministrator == true
                        ? String(localized: "At least 15 characters.") : String(localized: "At least 12 characters."))
                FormField(String(localized: "Repeat new password"), text: $confirmation, kind: .password(new: true))
                HStack(spacing: Space.s6) {
                    PendingButton(String(localized: "Change password"), size: .large, isPending: pending, pendingLabel: String(localized: "Changing password"), action: change)
                    Button("Sign out") { Task { await model.signOut() } }.fhButton(.secondary, size: .large)
                }
            }
        }
    }

    private func change() {
        guard !pending else { return }
        guard !current.isEmpty, !new.isEmpty else { failure = String(localized: "Fill in both passwords."); return }
        guard new == confirmation else { failure = String(localized: "The new passwords don't match."); return }
        failure = nil
        pending = true
        Task {
            defer { pending = false }
            do throws(FramehallError) {
                try await model.changePassword(current: current, new: new)
            } catch {
                if error.code == "invalid_current_password" { current = "" }
                failure = Messages.text(for: error)
            }
        }
    }
}

struct TVUnavailableView: View {
    let model: AppModel
    let failure: NetworkFailure
    @State private var pending = false

    var body: some View {
        TVPreShell(
            title: model.server.map { String(localized: "\($0.name) can't be reached") }
                ?? String(localized: "Your server can't be reached"),
            lead: Messages.text(for: failure)
        ) {
            HStack(spacing: Space.s6) {
                PendingButton(String(localized: "Try again"), size: .large, isPending: pending, pendingLabel: String(localized: "Connecting")) {
                    pending = true
                    Task {
                        await model.resumeSession()
                        pending = false
                    }
                }
                Button("Use another server") { model.chooseAnotherServer() }.fhButton(.secondary, size: .large)
            }
        }
    }
}
