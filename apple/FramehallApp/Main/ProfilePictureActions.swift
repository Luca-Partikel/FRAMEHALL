import FramehallKit
import FramehallUI
import PhotosUI
import SwiftUI

/// Choose, change or remove the active profile's picture. The photo becomes a square JPEG
/// on this device before it is sent (Core keeps a 512 x 512 copy). The photo picker runs
/// outside the app, so no access to the photo library is asked for.
struct ProfilePictureActions: View {
    enum Look {
        /// Rows of the settings list (iPhone).
        case rows
        /// Buttons under the picture (iPad's left column).
        case buttons
    }

    let model: AppModel
    let profile: Profile
    let look: Look
    @State private var choosing = false
    @State private var item: PhotosPickerItem?
    @State private var working = false
    @State private var failure: String?

    /// Core refuses picture changes while a child profile is active and for child accounts.
    static func isAvailable(model: AppModel, profile: Profile) -> Bool {
        !profile.isChild && model.user.map { $0.role != .child } == true
    }

    private var chooseTitle: String { profile.avatar == nil ? String(localized: "Choose picture") : String(localized: "Change picture") }

    var body: some View {
        switch look {
        case .rows:
            choose
                .foregroundStyle(Color.fh.accent)
            if profile.avatar != nil {
                Button("Remove picture", role: .destructive) { Task { await remove() } }
                    .foregroundStyle(Color.fh.danger)
                    .disabled(working)
            }
            failureText
        case .buttons:
            VStack(alignment: .leading, spacing: Space.s3) {
                HStack(spacing: Space.s3) {
                    choose.fhButton(.ghost)
                    if profile.avatar != nil {
                        Button("Remove", role: .destructive) { Task { await remove() } }
                            .fhButton(.ghost)
                            .disabled(working)
                            .accessibilityLabel(Text("Remove picture"))
                    }
                }
                failureText
            }
        }
    }

    private var choose: some View {
        Button {
            failure = nil
            choosing = true
        } label: {
            HStack(spacing: Space.s2) {
                Text(chooseTitle)
                if working { ProgressView().controlSize(.small) }
            }
        }
        .disabled(working)
        // `.compatible` hands over a format the encoder reads, also for RAW photos.
        .photosPicker(isPresented: $choosing, selection: $item, matching: .images, preferredItemEncoding: .compatible)
        .onChange(of: item) { _, chosen in
            guard let chosen else { return }
            item = nil
            Task { await upload(chosen) }
        }
    }

    @ViewBuilder private var failureText: some View {
        if let failure {
            Text(failure)
                .textStyle(.bodySmall)
                .foregroundStyle(Color.fh.danger)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func upload(_ chosen: PhotosPickerItem) async {
        working = true
        defer { working = false }
        guard let data = try? await chosen.loadTransferable(type: Data.self),
            let upload = await PictureEncoder.squareJPEG(from: data)
        else {
            failure = String(localized: "This picture can't be used. Choose another photo.")
            return
        }
        do {
            try await model.setPicture(upload, for: profile)
            failure = nil
            UIAccessibility.post(notification: .announcement, argument: String(localized: "Picture changed"))
        } catch {
            failure = Messages.text(for: error)
        }
    }

    private func remove() async {
        working = true
        defer { working = false }
        do {
            try await model.removePicture(for: profile)
            failure = nil
            UIAccessibility.post(notification: .announcement, argument: String(localized: "Picture removed"))
        } catch {
            failure = Messages.text(for: error)
        }
    }
}
