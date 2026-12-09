import FramehallKit
import FramehallUI
import SwiftUI

/// A film, series, season or episode: the picture, title and facts, Play or Resume,
/// "My List", download, watched, the description, and for a series its seasons and episodes.
struct ItemDetailView: View {
    let model: AppModel
    let item: MediaItem
    @Environment(HomeFeed.self) private var feed
    @Environment(DownloadCenter.self) private var downloads
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @State private var detail: MediaItemDetail?
    @State private var seasons: [MediaItem] = []
    @State private var season: String?
    @State private var episodes: [MediaItem] = []
    @State private var failure: String?
    @State private var actionFailure: String?
    @State private var playing: PlayRequest?
    @State private var opened: MediaItem?
    @State private var person: PersonMatch?
    @State private var castNote: String?
    /// The title has scrolled up under the navigation bar: the bar gets the canvas and the
    /// title, so the back button never sits on top of text.
    @State private var titleUnderBar = false

    private var current: MediaItem { detail?.item ?? item }

    /// The status bar and the navigation bar over the picture: the title starts below them
    /// and counts as under the bar once it scrolls up into them.
    nonisolated private static let barClearance: CGFloat = 120

    var body: some View {
        GeometryReader { proxy in
            let regular = horizontalSizeClass == .regular && proxy.size.width >= 700
            let gutter = regular ? max(Space.s10, proxy.size.width * 0.05) : Space.s4 + Space.s1
            ScrollView {
                VStack(alignment: .leading, spacing: Space.s8) {
                    header(regular: regular, gutter: gutter, size: proxy.size)
                    if let failure {
                        Notice(.danger, message: failure).padding(.horizontal, gutter)
                    }
                    if current.kind == .show || current.kind == .season {
                        episodeList(regular: regular, gutter: gutter)
                    }
                    if let detail, !detail.people.isEmpty {
                        castRow(detail, regular: regular, gutter: gutter)
                    }
                    if let detail { about(detail, gutter: gutter) }
                }
                .padding(.bottom, Space.s12)
            }
            .scrollIndicators(.hidden)
        }
        .ignoresSafeArea(edges: .top)
        .background(Color.fh.canvas)
        .toolbarBackground(Color.fh.canvas, for: .navigationBar)
        .toolbarBackground(titleUnderBar ? .visible : .hidden, for: .navigationBar)
        .navigationTitle(titleUnderBar ? current.title : "")
        .navigationBarTitleDisplayMode(.inline)
        .animation(.fh(.fast), value: titleUnderBar)
        .task(id: item.id) { await load() }
        .refreshable { await load() }
        .navigationDestination(item: $opened) { child in
            ItemDetailView(model: model, item: child)
        }
        .navigationDestination(item: $person) { person in
            PersonView(model: model, person: person)
        }
        .fullScreenCover(item: $playing, onDismiss: { Task { await load() } }) { request in
            StreamPlayback(model: model, item: request.item, title: request.title, startAt: request.startAt) {
                playing = nil
            }
        }
    }

    // MARK: Header

    private func header(regular: Bool, gutter: CGFloat, size: CGSize) -> some View {
        ZStack(alignment: .bottomLeading) {
            ArtworkBackdrop(model: model, item: current, pixelWidth: regular ? 2400 : 1200) {
                HallBackdrop(Image("IntroLandscapeLast"), still: .landscape, door: UnitPoint(x: 0.7, y: 0.42), scrim: .none)
            }
            // The logo, the text and the bars sit on the picture, which may be bright (a sky,
            // a white poster): the scrim never drops below half, and darkens again at the top.
            LinearGradient(
                stops: [
                    .init(color: Color.fh.canvas, location: 0),
                    .init(color: Color.fh.canvas.opacity(0.82), location: 0.3),
                    .init(color: Color.fh.canvas.opacity(0.5), location: 0.65),
                    .init(color: Color.fh.canvas.opacity(0.6), location: 1),
                ], startPoint: .bottom, endPoint: .top)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: Space.s3) {
                if let show = feed.showTitle(for: current), current.kind != .show {
                    Text(show).textStyle(.body, weight: 600).foregroundStyle(Color.fh.fgMuted)
                }
                ItemLogo(
                    model: model, item: current, pixelWidth: regular ? 1500 : 900,
                    maxWidth: regular ? 460 : 280, maxHeight: regular ? 150 : 96
                ) {
                    Text(current.title)
                        .font(Font(MonaSans.uiFont(size: regular ? 56 : 34, weight: 650, width: 125) as CTFont))
                        .foregroundStyle(Color.fh.fg)
                        .lineLimit(3)
                        .minimumScaleFactor(0.6)
                        .accessibilityAddTraits(.isHeader)
                }
                .onGeometryChange(for: Bool.self) { proxy in
                    proxy.frame(in: .global).minY < Self.barClearance
                } action: { under in
                    titleUnderBar = under
                }
                Text(facts)
                    .textStyle(.bodySmall, weight: 500)
                    .foregroundStyle(Color.fh.fgMuted)
                if let ratings = detail?.ratings, let text = MetadataText.ratings(ratings) {
                    Text(text)
                        .textStyle(.bodySmall)
                        .foregroundStyle(Color.fh.fgMuted)
                        .accessibilityLabel(Text(MetadataText.ratingsLabel(ratings)))
                }
                if let fraction = current.progressFraction, let left = MediaText.remaining(current) {
                    HStack(spacing: Space.s3) {
                        ProgressLine(fraction: fraction).frame(maxWidth: 160)
                        Text(left).textStyle(.caption).foregroundStyle(Color.fh.fgMuted)
                    }
                }
                actions(regular: regular)
                    .padding(.top, Space.s2)
                if let actionFailure {
                    Text(actionFailure).textStyle(.caption).foregroundStyle(Color.fh.danger)
                }
                if let tagline = detail?.tagline, !tagline.isEmpty {
                    Text(tagline)
                        .textStyle(.body, weight: 600)
                        .foregroundStyle(Color.fh.fg)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, Space.s2)
                }
                if let overview = detail?.overview, !overview.isEmpty {
                    Text(overview)
                        .textStyle(.body)
                        .foregroundStyle(Color.fh.fg)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, detail?.tagline?.isEmpty == false ? 0 : Space.s2)
                }
                if let detail, let credits = MetadataText.credits(detail) {
                    Text(credits)
                        .textStyle(.bodySmall)
                        .foregroundStyle(Color.fh.fgMuted)
                }
            }
            .frame(maxWidth: regular ? 680 : .infinity, alignment: .leading)
            .padding(.horizontal, gutter)
            .padding(.bottom, Space.s4)
            // A long overview makes the header taller than its minimum: the title still
            // starts below the bars instead of above the top of the screen.
            .padding(.top, Self.barClearance + Space.s2)
        }
        .frame(minHeight: regular ? max(520, size.height * 0.62) : max(520, size.height * 0.72), alignment: .bottom)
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

    /// Play, My List and more in one row; where that row doesn't fit, as with the longer
    /// German labels on a phone, play gets a row of its own.
    private func actions(regular: Bool) -> some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: Space.s3) {
                playButton(regular: regular, fullWidth: false)
                listButton(regular: regular)
                more
            }
            VStack(alignment: .leading, spacing: Space.s3) {
                playButton(regular: regular, fullWidth: true)
                HStack(spacing: Space.s3) {
                    listButton(regular: regular)
                    more
                }
            }
        }
    }

    private func playButton(regular: Bool, fullWidth: Bool) -> some View {
        Button {
            play(current)
        } label: {
            Label(playLabel, systemImage: "play.fill")
        }
        .fhButton(.primary, size: regular ? .large : .medium, fullWidth: fullWidth)
    }

    @ViewBuilder private func listButton(regular: Bool) -> some View {
        if current.isListable {
            let listed = feed.isListed(current)
            Button {
                toggleList()
            } label: {
                Label(listed ? "On My List" : "My List", systemImage: listed ? "checkmark" : "plus")
            }
            .fhButton(.secondary, size: regular ? .large : .medium)
        }
    }

    private var playLabel: String {
        if current.resumeSeconds != nil { return String(localized: "Resume") }
        if !current.kind.isPlayable, episodes.contains(where: { $0.progress != nil }) { return String(localized: "Continue") }
        return String(localized: "Play")
    }

    /// Download and watched state in one menu, so the header keeps two clear buttons.
    private var more: some View {
        Menu {
            if current.kind.isPlayable {
                if let offline = downloads.item(forItemID: current.id) {
                    Label(DownloadText.status(offline), systemImage: "arrow.down.circle")
                } else {
                    Menu {
                        ForEach([DownloadQuality.original, .high, .medium, .low], id: \.self) { quality in
                            Button(DownloadText.quality(quality)) { download(quality) }
                        }
                    } label: {
                        Label("Download", systemImage: "arrow.down.circle")
                    }
                }
            }
            if current.isWatched || (current.unwatchedCount == 0 && !current.kind.isPlayable) {
                Button { setWatched(false) } label: { Label("Mark as unwatched", systemImage: "eye.slash") }
            } else {
                Button { setWatched(true) } label: { Label("Mark as watched", systemImage: "eye") }
            }
        } label: {
            Image(systemName: "ellipsis")
                .frame(width: 20)
                .accessibilityLabel(Text("More"))
        }
        .fhButton(.ghost, size: horizontalSizeClass == .regular ? .large : .medium)
    }

    // MARK: Episodes

    @ViewBuilder
    private func episodeList(regular: Bool, gutter: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: Space.s4) {
            HStack(alignment: .firstTextBaseline) {
                Text("Episodes")
                    .textStyle(.title3, weight: 600)
                    .foregroundStyle(Color.fh.fg)
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                if seasons.count > 1 {
                    Picker("Season", selection: $season) {
                        ForEach(seasons) { season in
                            Text(season.title).tag(Optional(season.id))
                        }
                    }
                    .pickerStyle(.menu)
                    .tint(Color.fh.fg)
                }
            }
            LazyVGrid(
                columns: regular ? [GridItem(.adaptive(minimum: 440), spacing: Space.s8)] : [GridItem(.flexible())],
                alignment: .leading, spacing: Space.s4
            ) {
                ForEach(episodes) { episode in
                    Button {
                        play(episode)
                    } label: {
                        EpisodeRow(model: model, episode: episode, thumbnailWidth: regular ? 200 : 140)
                    }
                    .buttonStyle(MediaCardButtonStyle())
                    .contextMenu {
                        Button { opened = episode } label: { Label("Details", systemImage: "info.circle") }
                    }
                }
            }
        }
        .padding(.horizontal, gutter)
        .onChange(of: season) { _, id in
            guard let id else { return }
            Task { await loadEpisodes(of: id) }
        }
    }

    // MARK: Cast

    /// The people in it, photos first; a tap opens what else they're in on this server.
    private func castRow(_ detail: MediaItemDetail, regular: Bool, gutter: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: Space.s4) {
            Text("Cast and crew")
                .textStyle(.title3, weight: 600)
                .foregroundStyle(Color.fh.fg)
                .accessibilityAddTraits(.isHeader)
                .padding(.horizontal, gutter)
            ScrollView(.horizontal) {
                HStack(alignment: .top, spacing: regular ? Space.s6 : Space.s4) {
                    ForEach(MetadataText.people(detail)) { credit in
                        Button {
                            open(credit)
                        } label: {
                            CreditCard(model: model, credit: credit, size: regular ? 96 : 72)
                        }
                        .buttonStyle(MediaCardButtonStyle())
                        .accessibilityHint(Text("Shows what else they're in on this server"))
                    }
                }
                .padding(.horizontal, gutter)
            }
            .scrollIndicators(.hidden)
            if let castNote {
                Text(castNote).textStyle(.caption).foregroundStyle(Color.fh.fgMuted).padding(.horizontal, gutter)
            }
        }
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

    private func about(_ detail: MediaItemDetail, gutter: CGFloat) -> some View {
        let facts: [(String, String)] = [
            (String(localized: "Original title"), detail.originalTitle ?? ""),
            (String(localized: "Studios"), detail.studios.formatted(.list(type: .and))),
            (String(localized: "Released"), detail.releaseDate.map(MediaText.date) ?? ""),
            (String(localized: "Audio"), detail.versions.first.map { $0.audio.map { DownloadText.language($0.language, forced: false) }.joined(separator: ", ") } ?? ""),
            (String(localized: "Subtitles"), detail.versions.first.map { $0.subtitles.map { DownloadText.language($0.language, forced: $0.forced) }.joined(separator: ", ") } ?? ""),
        ].filter { !$0.1.isEmpty && $0.1 != detail.item.title }
        let links = detail.links.filter { $0.openableURL != nil }
        return VStack(alignment: .leading, spacing: Space.s4) {
            if !facts.isEmpty {
                Grid(alignment: .leadingFirstTextBaseline, horizontalSpacing: Space.s6, verticalSpacing: Space.s2) {
                    ForEach(facts, id: \.0) { fact in
                        GridRow {
                            Text(fact.0).textStyle(.bodySmall).foregroundStyle(Color.fh.fgSubtle)
                            Text(fact.1).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted)
                        }
                    }
                }
            }
            if !links.isEmpty {
                HStack(spacing: Space.s4) {
                    ForEach(links, id: \.url) { link in
                        if let url = link.openableURL {
                            Link(destination: url) {
                                Label(link.name, systemImage: "arrow.up.right")
                                    .labelStyle(.titleAndIcon)
                                    .textStyle(.bodySmall, weight: 600)
                            }
                            .foregroundStyle(Color.fh.accent)
                            .accessibilityLabel(Text("\(detail.item.title) on \(link.name)"))
                        }
                    }
                }
            }
            if detail.ratings.contains(where: \.isIMDb) {
                Text(Rating.imdbCredit).textStyle(.caption).foregroundStyle(Color.fh.fgSubtle)
            }
        }
        .frame(maxWidth: 720, alignment: .leading)
        .padding(.horizontal, gutter)
    }

    // MARK: Loading and actions

    private func load() async {
        do throws(FramehallError) {
            detail = try await model.loadItem(item.id)
            failure = nil
            switch current.kind {
            case .show:
                seasons = try await model.loadChildren(of: current.id).filter { $0.kind == .season }
                let target = try? await model.episodeToPlay(in: current.id)
                let chosen = season.flatMap { id in seasons.first { $0.id == id } }
                    ?? seasons.first { $0.id == target?.parentId } ?? seasons.first
                if season != chosen?.id {
                    season = chosen?.id
                } else if let chosen {
                    await loadEpisodes(of: chosen.id)
                }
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
        do throws(FramehallError) {
            episodes = try await model.loadChildren(of: id).filter { $0.kind == .episode }
        } catch {
            failure = Messages.text(for: error)
        }
    }

    private func play(_ target: MediaItem) {
        actionFailure = nil
        Task {
            do throws(FramehallError) {
                let show = current.kind == .show ? current.title : feed.showTitle(for: target)
                playing = try await PlayRequest.make(model: model, for: target, showTitle: show)
            } catch {
                actionFailure = Messages.text(for: error)
            }
        }
    }

    private func toggleList() {
        actionFailure = nil
        Task {
            do throws(FramehallError) {
                try await feed.toggleListed(current)
            } catch {
                actionFailure = Messages.text(for: error)
            }
        }
    }

    private func setWatched(_ watched: Bool) {
        actionFailure = nil
        Task {
            do throws(FramehallError) {
                if watched { try await model.markWatched(current.id) } else { try await model.markUnwatched(current.id) }
                await load()
                await feed.refresh()
            } catch {
                actionFailure = Messages.text(for: error)
            }
        }
    }

    private func download(_ quality: DownloadQuality) {
        actionFailure = nil
        Task {
            do throws(FramehallError) {
                let show = feed.showTitle(for: current)
                // The line under the title in Downloads and on the lock screen.
                let line: String? = current.kind == .episode
                    ? [show, MediaText.episodeCode(current)].compactMap { $0 }.joined(separator: " · ")
                    : current.year.map(String.init)
                let created = try await downloads.download(
                    itemID: current.id, title: current.title, detail: line, quality: quality)
                await DownloadPoster.keep(model: model, downloads: downloads, downloadID: created.id, artwork: current.artwork)
            } catch {
                actionFailure = Messages.text(for: error)
            }
        }
    }
}

/// An episode in a season: its still (or its title set in type), number, title and length.
struct EpisodeRow: View {
    let model: AppModel
    let episode: MediaItem
    let thumbnailWidth: CGFloat

    var body: some View {
        HStack(alignment: .center, spacing: Space.s4) {
            ArtworkImage(model: model, item: episode, shape: .wide, pixelWidth: Int(thumbnailWidth * 3))
                .frame(width: thumbnailWidth)
                .overlay(alignment: .bottom) {
                    if let fraction = episode.progressFraction {
                        ProgressLine(fraction: fraction).padding(Space.s2)
                    }
                }
                .overlay(alignment: .topTrailing) {
                    if episode.isWatched {
                        Image(systemName: "checkmark.circle.fill")
                            .foregroundStyle(Color.fh.fg, Color.fh.accentSolid)
                            .padding(Space.s2)
                            .accessibilityHidden(true)
                    }
                }
            VStack(alignment: .leading, spacing: Space.s1) {
                Text(episode.episodeNumber.map { "\($0). \(episode.title)" } ?? episode.title)
                    .textStyle(.body, weight: 600)
                    .foregroundStyle(Color.fh.fg)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)
                Text(MediaText.remaining(episode) ?? MediaText.duration(episode.durationSeconds) ?? "")
                    .textStyle(.caption)
                    .foregroundStyle(Color.fh.fgMuted)
            }
            Spacer(minLength: 0)
        }
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Text([
            episode.episodeNumber.map { String(localized: "Episode \($0)") }, episode.title,
            MediaText.remaining(episode) ?? MediaText.duration(episode.durationSeconds),
            episode.isWatched ? String(localized: "Watched") : nil,
        ].compactMap { $0 }.joined(separator: ", ")))
    }
}
