import FramehallKit
import FramehallUI
import SwiftUI

/// Downloads of the profile in use, or of `owner` when the server can't be reached. iPad
/// shows the list and the chosen download side by side.
struct DownloadsView: View {
    let model: AppModel
    var owner: OfflineOwner?
    var onClose: (() -> Void)?
    @Environment(DownloadCenter.self) private var downloads
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @State private var selection: String?
    @State private var usedBytes: Int64 = 0

    private var whose: OfflineOwner? { owner ?? downloads.currentOwner }
    private var items: [OfflineItem] {
        guard let whose else { return [] }
        return downloads.items.filter { whose.owns($0) }
    }
    private var online: Bool { owner == nil }

    var body: some View {
        NavigationSplitView {
            list
                .navigationTitle("Downloads")
                .toolbar {
                    if let onClose {
                        ToolbarItem(placement: .cancellationAction) { Button("Close", action: onClose) }
                    }
                }
        } detail: {
            if let id = selection, let item = items.first(where: { $0.id == id }) {
                DownloadDetailView(model: model, item: item, online: online) { selection = nil }
            } else {
                Text(items.isEmpty ? "" : "Choose a download")
                    .textStyle(.body)
                    .foregroundStyle(Color.fh.fgSubtle)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(Color.fh.canvas)
            }
        }
        .navigationSplitViewStyle(.balanced)
        .task(id: downloads.items.count) { usedBytes = await downloads.bytesOnDevice() }
    }

    @ViewBuilder private var list: some View {
        if items.isEmpty {
            ScrollView {
                StatePanel(
                    systemImage: "arrow.down.circle",
                    title: String(localized: "No downloads yet"),
                    message: online
                        ? String(
                            localized:
                                "Download a film or an episode from its page to watch it without a connection. Downloads stay on this \(deviceWord) and belong to this profile."
                        )
                        : String(localized: "This profile has no finished downloads on this \(deviceWord)."))
                    .padding(Space.s6)
            }
            .background(Color.fh.canvas)
        } else {
            List(selection: $selection) {
                let waiting = items.filter { !$0.isPlayable }
                let ready = items.filter(\.isPlayable)
                if !ready.isEmpty {
                    Section {
                        ForEach(ready) { item in row(item) }
                    } header: {
                        SectionTitle("Ready to watch")
                    }
                    .fhListSection()
                }
                if !waiting.isEmpty, online {
                    Section {
                        ForEach(waiting) { item in row(item) }
                    } header: {
                        SectionTitle("In progress")
                    }
                    .fhListSection()
                }
                Section {
                    EmptyView()
                } footer: {
                    Text("Downloads use \(DownloadText.bytes(usedBytes)) on this \(deviceWord).")
                        .textStyle(.caption)
                        .foregroundStyle(Color.fh.fgSubtle)
                }
                .fhListSection()
            }
            .listStyle(.plain)
            .scrollContentBackground(.hidden)
            .background(Color.fh.canvas)
        }
    }

    private func row(_ item: OfflineItem) -> some View {
        NavigationLink(value: item.id) {
            DownloadRow(item: item)
        }
        .swipeActions(edge: .trailing) {
            Button("Remove", role: .destructive) { Task { await downloads.remove(item.id) } }
            if online { pauseOrResume(item) }
        }
    }

    @ViewBuilder private func pauseOrResume(_ item: OfflineItem) -> some View {
        switch item.state {
        case .queued, .downloading, .preparing:
            Button("Pause") { Task { await downloads.pause(item.id) } }.tint(Color.fh.accentSolid)
        case .paused, .failed, .removedBySystem:
            Button("Resume") { Task { await downloads.resume(item.id) } }.tint(Color.fh.accentSolid)
        case .completed:
            EmptyView()
        }
    }

    private var deviceWord: String { UIDevice.current.userInterfaceIdiom == .pad ? "iPad" : "iPhone" }
}

/// Title, what happens now, and the progress while it downloads.
struct DownloadRow: View {
    let item: OfflineItem

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s2) {
            HStack(alignment: .firstTextBaseline, spacing: Space.s3) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(item.title).textStyle(.body, weight: 600).foregroundStyle(Color.fh.fg).lineLimit(1)
                    if let detail = item.detail {
                        Text(detail).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted).lineLimit(1)
                    }
                }
                Spacer(minLength: Space.s2)
                if item.isPlayable, let position = item.positionSeconds, position > 5 {
                    Text(DownloadText.position(position))
                        .textStyle(.caption)
                        .foregroundStyle(Color.fh.fgSubtle)
                        .monospacedDigit()
                        .accessibilityLabel(Text("Stopped at \(DownloadText.position(position))"))
                }
            }
            Text(DownloadText.status(item))
                .textStyle(.caption)
                .foregroundStyle(statusColour)
            if showsProgress {
                ProgressView(value: progress)
                    .tint(Color.fh.accentSolid)
                    .accessibilityHidden(true)
            }
        }
        .padding(.vertical, Space.s2)
        .accessibilityElement(children: .combine)
    }

    private var showsProgress: Bool {
        switch item.state {
        case .downloading, .paused, .queued: item.bytesReceived > 0
        case .preparing(let progress): progress != nil
        default: false
        }
    }

    private var progress: Double {
        if case .preparing(let value) = item.state { return value ?? 0 }
        return item.fraction
    }

    private var statusColour: Color {
        switch item.state {
        case .failed, .removedBySystem: Color.fh.warning
        default: Color.fh.fgMuted
        }
    }
}

/// One download: play it, choose subtitles, pause, resume or remove it.
struct DownloadDetailView: View {
    let model: AppModel
    let item: OfflineItem
    let online: Bool
    let onRemoved: () -> Void
    @Environment(DownloadCenter.self) private var downloads
    @State private var playing = false
    @State private var confirmsRemoval = false
    @State private var subtitle: Int = -1

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.s8) {
                VStack(alignment: .leading, spacing: Space.s2) {
                    Text(item.title)
                        .textStyle(.display3)
                        .foregroundStyle(Color.fh.fg)
                        .accessibilityAddTraits(.isHeader)
                    if let detail = item.detail {
                        Text(detail).textStyle(.bodyLarge).foregroundStyle(Color.fh.fgMuted)
                    }
                }
                status
                actions
                if item.isPlayable && !downloadedSubtitles.isEmpty {
                    subtitlePicker
                }
                facts
                Button("Remove download", role: .destructive) { confirmsRemoval = true }
                    .fhButton(.ghost)
            }
            .padding(Space.s8)
            .frame(maxWidth: 720, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(Color.fh.canvas)
        .navigationBarTitleDisplayMode(.inline)
        .confirmationDialog("Remove \(item.title) from this device?", isPresented: $confirmsRemoval, titleVisibility: .visible) {
            Button("Remove", role: .destructive) {
                Task {
                    await downloads.remove(item.id)
                    onRemoved()
                }
            }
        } message: {
            Text("You can download it again while the server is reachable.")
        }
        .fullScreenCover(isPresented: $playing) {
            OfflinePlayback(item: item, subtitleIndex: subtitle >= 0 ? subtitle : nil) { playing = false }
                // A download has no server session to end it: the app closes the player (and
                // its picture in picture) when another profile, account or server takes over.
                .onChange(of: model.playbackOwner) { playing = false }
        }
    }

    private var downloadedSubtitles: [OfflineSubtitle] { item.subtitles.filter(\.downloaded) }

    @ViewBuilder private var status: some View {
        if !item.isPlayable {
            VStack(alignment: .leading, spacing: Space.s2) {
                Text(DownloadText.status(item)).textStyle(.body).foregroundStyle(Color.fh.fgMuted)
                if case .downloading = item.state {
                    ProgressView(value: item.fraction).tint(Color.fh.accentSolid)
                }
                if !online {
                    Text("Continues when the server is reachable again.")
                        .textStyle(.bodySmall).foregroundStyle(Color.fh.fgSubtle)
                }
            }
        }
    }

    @ViewBuilder private var actions: some View {
        if item.isPlayable {
            Button {
                playing = true
            } label: {
                Label(playLabel, systemImage: "play.fill")
            }
            .fhButton(.primary, size: .large)
        } else if online {
            switch item.state {
            case .queued, .downloading, .preparing:
                Button("Pause") { Task { await downloads.pause(item.id) } }.fhButton(.secondary)
            case .paused, .failed, .removedBySystem:
                Button(item.state == .removedBySystem ? "Download again" : "Resume") {
                    Task { await downloads.resume(item.id) }
                }
                .fhButton(.primary)
            case .completed:
                EmptyView()
            }
        }
    }

    private var playLabel: String {
        if let position = item.positionSeconds, position > 5 { return String(localized: "Continue at \(DownloadText.position(position))") }
        return String(localized: "Play")
    }

    private var subtitlePicker: some View {
        Picker(selection: $subtitle) {
            Text("Off").tag(-1)
            ForEach(downloadedSubtitles, id: \.index) { subtitle in
                Text(DownloadText.language(subtitle.language, forced: subtitle.forced)).tag(subtitle.index)
            }
        } label: {
            Text("Subtitles").textStyle(.body).foregroundStyle(Color.fh.fg)
        }
        .pickerStyle(.menu)
        .onAppear {
            if subtitle == -1, let forced = downloadedSubtitles.first(where: \.forced) { subtitle = forced.index }
        }
    }

    private var facts: some View {
        Grid(alignment: .leading, horizontalSpacing: Space.s8, verticalSpacing: Space.s3) {
            fact("Quality", DownloadText.quality(item.quality))
            fact("Size", DownloadText.bytes(item.sizeBytes))
            if let completed = item.completedAt {
                fact("Downloaded", completed.formatted(date: .abbreviated, time: .shortened))
            }
            if let expires = item.serverExpiresAt {
                fact("Server keeps the copy until", expires.formatted(date: .abbreviated, time: .omitted))
            }
        }
    }

    private func fact(_ label: LocalizedStringKey, _ value: String) -> some View {
        GridRow {
            Text(label).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
            Text(value).textStyle(.bodySmall, weight: 500).foregroundStyle(Color.fh.fg)
        }
    }
}
