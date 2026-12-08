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
            title: "Sign in",
            lead: "Use your FRAMEHALL account. You can type with an iPhone nearby: a notification offers its keyboard.",
            footer: model.server.map { "\($0.name) · \($0.address.description)" }
        ) {
            VStack(alignment: .leading, spacing: Space.s8) {
                if let notice = model.notice {
                    Notice(notice == .passwordChanged ? .success : .warning, message: Messages.text(for: notice))
                }
                if let failure { Notice(.danger, message: failure) }
                if model.server?.address.isEncrypted == false {
                    Notice(.warning, title: "Unencrypted connection", message: "This server uses plain HTTP. Your password crosses your local network unencrypted.")
                }
                FormField("Username", text: $username, kind: .verbatim)
                FormField("Password", text: $password, kind: .password(new: false))
                    .onSubmit(signIn)
                HStack(spacing: Space.s6) {
                    PendingButton("Sign in", size: .large, isPending: pending, pendingLabel: "Signing in", action: signIn)
                    Button("Use another server") { model.chooseAnotherServer() }.fhButton(.secondary, size: .large)
                }
            }
        }
        .onAppear { if username.isEmpty { username = model.server?.lastUsername ?? "" } }
    }

    private func signIn() {
        guard !pending, !username.isEmpty, !password.isEmpty else {
            if username.isEmpty || password.isEmpty { failure = "Enter your username and password." }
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
            title: "Choose your own password",
            lead: "An administrator set your current password. Replace it with one only you know; your other devices will be signed out."
        ) {
            VStack(alignment: .leading, spacing: Space.s8) {
                if let failure { Notice(.danger, message: failure) }
                FormField("Current password", text: $current, kind: .password(new: false))
                FormField(
                    "New password", text: $new, kind: .password(new: true),
                    description: model.user?.isAdministrator == true ? "At least 15 characters." : "At least 12 characters.")
                FormField("Repeat new password", text: $confirmation, kind: .password(new: true))
                HStack(spacing: Space.s6) {
                    PendingButton("Change password", size: .large, isPending: pending, pendingLabel: "Changing password", action: change)
                    Button("Sign out") { Task { await model.signOut() } }.fhButton(.secondary, size: .large)
                }
            }
        }
    }

    private func change() {
        guard !pending else { return }
        guard !current.isEmpty, !new.isEmpty else { failure = "Fill in both passwords."; return }
        guard new == confirmation else { failure = "The new passwords don't match."; return }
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
            title: "\(model.server?.name ?? "Your server") can't be reached",
            lead: Messages.text(for: failure)
        ) {
            HStack(spacing: Space.s6) {
                PendingButton("Try again", size: .large, isPending: pending, pendingLabel: "Connecting") {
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
