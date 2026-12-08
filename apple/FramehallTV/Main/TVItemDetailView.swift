import FramehallKit
import FramehallUI
import SwiftUI

/// A film, series, season or episode on the TV: the picture fills the screen, title, facts,
/// description and actions on the left; for a series its seasons and episodes below.
struct TVItemDetailView: View {
    let model: AppModel
    let item: MediaItem
    @Environment(HomeFeed.self) private var feed
    @State private var detail: MediaItemDetail?
    @State private var seasons: [MediaItem] = []
    @State private var season: String?
    @State private var episodes: [MediaItem] = []
    @State private var failure: String?
    @State private var playing: PlayRequest?
    @State private var opened: MediaItem?
    @State private var person: PersonMatch?
    @State private var castNote: String?
    /// Play takes the focus when the page opens, also when a Top Shelf link opened it while
    /// the focus was in the tab bar.
    @FocusState private var playFocused: Bool
    @State private var focusedOnce = false

    private var current: MediaItem { detail?.item ?? item }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.s12) {
                header
                if current.kind == .show || current.kind == .season {
                    episodeSection
                }
                if let detail, !detail.people.isEmpty {
                    castSection(detail)
                }
                if let detail, detail.ratings.contains(where: \.isIMDb) {
                    Text(Rating.imdbCredit)
                        .textStyle(.caption)
                        .foregroundStyle(Color.fh.fgSubtle)
                        .padding(.horizontal, Space.s24)
                }
            }
            // The full width, so the picture behind it does too.
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.bottom, Space.s16)
        }
        .scrollClipDisabled()
        .ignoresSafeArea(edges: [.top, .horizontal])
        .background(alignment: .top) {
            ZStack {
                ArtworkBackdrop(model: model, item: current, pixelWidth: 3840) {
                    HallBackdrop(Image("IntroLandscapeLast"), still: .landscape, door: UnitPoint(x: 0.74, y: 0.42), scrim: .none)
                }
                LinearGradient(
                    stops: [
                        .init(color: Color.fh.canvas.opacity(0.92), location: 0),
                        .init(color: Color.fh.canvas.opacity(0.55), location: 0.45),
                        .init(color: Color.fh.canvas.opacity(0.1), location: 0.75),
                    ], startPoint: .leading, endPoint: .trailing)
                LinearGradient(
                    stops: [
                        .init(color: Color.fh.canvas, location: 0),
                        .init(color: Color.fh.canvas.opacity(0), location: 0.45),
                    ], startPoint: .bottom, endPoint: .top)
            }
            .frame(maxWidth: .infinity)
            .frame(height: 1080)
            .clipped()
            .ignoresSafeArea()
        }
        .background(Color.fh.canvas.ignoresSafeArea())
        .task(id: item.id) { await load() }
        .navigationDestination(item: $opened) { child in
            TVItemDetailView(model: model, item: child)
        }
        .navigationDestination(item: $person) { person in
            TVPersonView(model: model, person: person)
        }
        .task {
            guard !focusedOnce else { return }
            focusedOnce = true
            // After the push has settled, or the focus engine ignores the request.
            try? await Task.sleep(for: .milliseconds(150))
            playFocused = true
        }
        .fullScreenCover(item: $playing, onDismiss: { Task { await load() } }) { request in
            StreamPlayback(model: model, item: request.item, title: request.title, startAt: request.startAt) {
                playing = nil
            }
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: Space.s4) {
            if let show = feed.showTitle(for: current), current.kind != .show {
                Text(show).textStyle(.title3, weight: 600).foregroundStyle(Color.fh.fgMuted)
            }
            ItemLogo(model: model, item: current, pixelWidth: 1600, maxWidth: 760, maxHeight: 220) {
                Text(current.title)
                    .font(Font(MonaSans.uiFont(size: 84, weight: 650, width: 125) as CTFont))
                    .foregroundStyle(Color.fh.fg)
                    .lineLimit(2)
                    .minimumScaleFactor(0.6)
            }
            Text(facts).textStyle(.body, weight: 500).foregroundStyle(Color.fh.fgMuted)
            if let ratings = detail?.ratings, let text = MetadataText.ratings(ratings) {
                Text(text)
                    .textStyle(.bodySmall)
                    .foregroundStyle(Color.fh.fgMuted)
                    .accessibilityLabel(Text(MetadataText.ratingsLabel(ratings)))
            }
            if let fraction = current.progressFraction, let left = MediaText.remaining(current) {
                HStack(spacing: Space.s4) {
                    ProgressLine(fraction: fraction).frame(width: 280)
                    Text(left).textStyle(.caption).foregroundStyle(Color.fh.fgMuted)
                }
            }
            if let tagline = detail?.tagline, !tagline.isEmpty {
                Text(tagline)
                    .textStyle(.body, weight: 600)
                    .foregroundStyle(Color.fh.fg)
                    .lineLimit(2)
                    .frame(maxWidth: 1000, alignment: .leading)
            }
            if let overview = detail?.overview, !overview.isEmpty {
                Text(overview)
                    .textStyle(.body)
                    .foregroundStyle(Color.fh.fg)
                    .lineLimit(5)
                    .frame(maxWidth: 1000, alignment: .leading)
            }
            if let detail, let credits = MetadataText.credits(detail) {
                Text(credits).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
            }
            actions.padding(.top, Space.s4)
            if let failure {
                Text(failure).textStyle(.caption).foregroundStyle(Color.fh.danger)
            }
        }
        .padding(.horizontal, Space.s24)
        .padding(.top, 260)
    }

    private var facts: String {
        var parts: [String] = []
        if let code = MediaText.episodeCode(current) { parts.append(code) }
        if let year = current.year, current.kind != .episode { parts.append(String(year)) }
        if current.kind == .show, let seasons = current.childCount {
            parts.append(MediaText.seasons(seasons))
        }
        if let length = MediaText.duration(current.durationSeconds ?? runtime) { parts.append(length) }
        if let rating = MetadataText.age(current, certification: detail?.certification) { parts.append(rating) }
        if let genres = detail?.genres, !genres.isEmpty { parts.append(genres.prefix(3).joined(separator: ", ")) }
        if let quality = detail.flatMap(MediaText.quality) { parts.append(quality) }
        if current.isWatched { parts.append(String(localized: "Watched")) }
        return parts.joined(separator: " · ")
    }

    /// The provider's runtime for a film whose file doesn't say.
    private var runtime: Double? {
        guard current.kind == .movie, let minutes = detail?.runtimeMinutes, minutes > 0 else { return nil }
        return Double(minutes * 60)
    }

    private var actions: some View {
        let listed = feed.isListed(current)
        let watched = current.isWatched || (current.unwatchedCount == 0 && !current.kind.isPlayable)
        return HStack(spacing: Space.s6) {
            Button {
                play(current)
            } label: {
                Label(current.resumeSeconds != nil ? "Resume" : "Play", systemImage: "play.fill")
            }
            .fhButton(.primary)
            .focused($playFocused)
            if current.isListable {
                Button {
                    run { () async throws(FramehallError) in try await feed.toggleListed(current) }
                } label: {
                    Label(listed ? "On My List" : "My List", systemImage: listed ? "checkmark" : "plus")
                }
                .fhButton(.secondary)
            }
            Button {
                run { () async throws(FramehallError) in
                    if watched { try await model.markUnwatched(current.id) } else { try await model.markWatched(current.id) }
                    await load()
                    await feed.refresh()
                }
            } label: {
                Label(watched ? "Unwatched" : "Watched", systemImage: watched ? "eye.slash" : "eye")
            }
            .fhButton(.ghost)
        }
        .focusSection()
    }

    private var episodeSection: some View {
        VStack(alignment: .leading, spacing: Space.s6) {
            if seasons.count > 1 {
                ScrollView(.horizontal) {
                    HStack(spacing: Space.s4) {
                        ForEach(seasons) { entry in
                            Button(entry.title) {
                                season = entry.id
                                Task { await loadEpisodes(of: entry.id) }
                            }
                            .fhButton(entry.id == season ? .primary : .ghost, size: .small)
                        }
                    }
                    .padding(.horizontal, Space.s24)
                    .padding(.vertical, Space.s4)
                }
                .scrollClipDisabled()
                .focusSection()
            }
            MediaRow(
                String(localized: "Episodes"), items: episodes, model: model, shape: .wide, cardWidth: 460, leading: Space.s24,
                showTitle: { _ in nil }, onOpen: { opened = $0 }, onPlay: { play($0) })
        }
    }

    /// The people in it; selecting one opens what else they're in on this server.
    private func castSection(_ detail: MediaItemDetail) -> some View {
        VStack(alignment: .leading, spacing: Space.s6) {
            Text("Cast and crew").textStyle(.title3, weight: 600).foregroundStyle(Color.fh.fg)
                .padding(.horizontal, Space.s24)
            ScrollView(.horizontal) {
                HStack(alignment: .top, spacing: Space.s10) {
                    ForEach(MetadataText.people(detail)) { credit in
                        Button {
                            open(credit)
                        } label: {
                            CreditCard(model: model, credit: credit, size: 180)
                        }
                        .buttonStyle(MediaCardButtonStyle())
                    }
                }
                .padding(.horizontal, Space.s24)
                .padding(.vertical, Space.s4)
            }
            .scrollClipDisabled()
            if let castNote {
                Text(castNote).textStyle(.caption).foregroundStyle(Color.fh.fgMuted).padding(.horizontal, Space.s24)
            }
        }
        .focusSection()
    }

    private func open(_ credit: Credit) {
        castNote = nil
        Task {
            do throws(FramehallError) {
                if let match = try await model.person(for: credit) {
                    person = match
                } else {
                    castNote = model.searchSuggests
                        ? String(localized: "\(credit.name) isn't in anything else on this server.")
                        : String(localized: "This server can't look up people yet.")
                }
            } catch {
                castNote = Messages.text(for: error)
            }
        }
    }

    private func load() async {
        do throws(FramehallError) {
            detail = try await model.loadItem(item.id)
            switch current.kind {
            case .show:
                seasons = try await model.loadChildren(of: current.id).filter { $0.kind == .season }
                let target = try? await model.episodeToPlay(in: current.id)
                let chosen = season.flatMap { id in seasons.first { $0.id == id } }
                    ?? seasons.first { $0.id == target?.parentId } ?? seasons.first
                season = chosen?.id
                if let chosen { await loadEpisodes(of: chosen.id) }
            case .season:
                await loadEpisodes(of: current.id)
            default:
                break
            }
        } catch {
            failure = Messages.text(for: error)
        }
    }

    private func loadEpisodes(of id: String) async {
        episodes = (try? await model.loadChildren(of: id).filter { $0.kind == .episode }) ?? []
    }

    private func play(_ target: MediaItem) {
        run { () async throws(FramehallError) in
            let show = current.kind == .show ? current.title : feed.showTitle(for: target)
            playing = try await PlayRequest.make(model: model, for: target, showTitle: show)
        }
    }

    private func run(_ action: @escaping @MainActor () async throws(FramehallError) -> Void) {
        failure = nil
        Task {
            do throws(FramehallError) {
                try await action()
            } catch {
                failure = Messages.text(for: error)
            }
        }
    }
}
