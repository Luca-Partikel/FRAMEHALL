#if canImport(SwiftUI) && canImport(AVFoundation) && canImport(UIKit)
    import AVFoundation
    import FramehallKit
    import SwiftUI
    import UIKit

    /// The intro and the profile picker as one scene (design/profile-transition, FINAL).
    ///
    /// At a cold start the hall film plays with the jingle, the lockup fades in, then the
    /// mark's corners fly onto the lit doorway and the profiles come out of it. The corners
    /// stay with the profile in focus; choosing one opens its door to the full screen. A
    /// profile with a PIN keeps the frame, the others step back, and the PIN entry appears
    /// beside it. When the app doesn't need the picker (one profile, a remembered profile,
    /// or no session) the scene fades out after the lockup instead.
    ///
    /// Everything is drawn from `StageTimeline.frame(at:)`, the same function the tests check.
    public struct HallScene: View {
        public struct Media {
            public var landscapeFilm: URL?
            public var portraitFilm: URL?
            public var landscapeStill: Image
            public var portraitStill: Image?
            public var jingle: URL?

            public init(
                landscapeFilm: URL?, portraitFilm: URL? = nil, landscapeStill: Image, portraitStill: Image? = nil,
                jingle: URL?
            ) {
                self.landscapeFilm = landscapeFilm
                self.portraitFilm = portraitFilm
                self.landscapeStill = landscapeStill
                self.portraitStill = portraitStill
                self.jingle = jingle
            }
        }

        let model: AppModel
        let entrance: StageTimeline.Entrance
        let media: Media
        /// Called when the scene is done: the intro gave way to another screen, or a profile
        /// was opened.
        let onFinish: () -> Void

        public init(model: AppModel, entrance: StageTimeline.Entrance, media: Media, onFinish: @escaping () -> Void) {
            self.model = model
            self.entrance = entrance
            self.media = media
            self.onFinish = onFinish
        }

        public var body: some View {
            GeometryReader { proxy in
                let size = CGSize(
                    width: proxy.size.width + proxy.safeAreaInsets.leading + proxy.safeAreaInsets.trailing,
                    height: proxy.size.height + proxy.safeAreaInsets.top + proxy.safeAreaInsets.bottom)
                HallStage(
                    model: model, entrance: entrance, media: media, size: size, safeArea: proxy.safeAreaInsets,
                    onFinish: onFinish)
            }
            .ignoresSafeArea()
        }
    }

    /// Scene time in milliseconds, with holds (waiting for the server at the end of the
    /// intro) and jumps (skipping the intro).
    struct SceneClock {
        var origin = Date()
        var start: Double
        var held: Double?

        func time(at date: Date) -> Double {
            held ?? start + date.timeIntervalSince(origin) * 1000
        }

        mutating func hold(at time: Double) {
            held = time
        }

        mutating func run(from time: Double, at date: Date = Date()) {
            held = nil
            start = time
            origin = date
        }
    }

    struct HallStage: View {
        let model: AppModel
        let entrance: StageTimeline.Entrance
        let media: HallScene.Media
        let size: CGSize
        let safeArea: EdgeInsets
        let onFinish: () -> Void

        @Environment(\.accessibilityReduceMotion) private var reduceMotion
        @State private var clock = SceneClock(start: 0)
        @State private var state = StageTimeline.State()
        @State private var film: AVPlayer?
        @State private var leaving = false
        @State private var pin = PinEntryModel()
        @State private var failure: String?
        @State private var showsManage = false
        @State private var confirmsSignOut = false
        /// Only iPhone and iPad keep downloads; the Apple TV has none to remove.
        @Environment(DownloadCenter.self) private var downloads: DownloadCenter?
        @State private var started = false
        /// Bumped to re-check `animating` once motion has settled.
        @State private var tick = 0
        @FocusState private var focusedTile: Int?
        /// Profile pictures by profile id, once loaded.
        @State private var pictures: [String: UIImage] = [:]
        /// The remote is on "Manage profiles" or "Sign out": the frame leaves the profiles.
        @FocusState private var focusedAction: String?

        private var device: StageLayout.Device {
            #if os(tvOS)
                .tv
            #else
                StageLayout.Device.touch(for: size)
            #endif
        }

        private var profiles: [Profile] { model.profiles }

        private var layout: StageLayout {
            StageLayout(
                size: size, count: profiles.count, device: device, safeTop: safeArea.top, safeBottom: safeArea.bottom,
                safeLeading: safeArea.leading)
        }

        private var timeline: StageTimeline {
            StageTimeline(layout: layout, entrance: entrance, reduceMotion: reduceMotion)
        }

        private var still: Image {
            layout.orientation == .portrait ? (media.portraitStill ?? media.landscapeStill) : media.landscapeStill
        }

        var body: some View {
            let timeline = timeline
            TimelineView(.animation(paused: !animating)) { context in
                let t = clock.time(at: context.date)
                let frame = timeline.frame(at: t, state: state)
                scene(frame, timeline: timeline, time: t)
            }
            .opacity(leaving ? 0 : 1)
            .background(Color.fh.canvas)
            .task { await run() }
            .task(id: profiles.map { $0.avatar ?? "" }) { await loadPictures() }
            .onChange(of: model.phase) { _, phase in phaseChanged(phase) }
            .onChange(of: focusedTile) { _, index in
                if let index { setFocus(index) }
            }
            .sheet(isPresented: $showsManage) { ManageProfilesSheet(model: model) { showsManage = false } }
            .confirmationDialog(
                model.server.map { Text("Sign out of \($0.name)?") } ?? Text("Sign out of this server?"),
                isPresented: $confirmsSignOut, titleVisibility: .visible
            ) {
                Button("Sign out", role: .destructive) { signOut() }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text(downloads == nil
                    ? "Everyone using this device is signed out. Profiles and history stay on the server."
                    : "This account's downloads are removed from this device. Profiles and history stay on the server.")
            }
        }

        /// The timeline needs frames while something moves; a settled picker is still.
        private var animating: Bool {
            _ = tick
            guard clock.held == nil else { return false }
            let t = clock.time(at: Date())
            if state.selection != nil { return true }
            if t < timeline.settledAt + 50 { return true }
            return t < max(state.focusAt, state.pinAt, state.pinClosedAt) + 500
        }

        // MARK: Drawing

        @ViewBuilder
        private func scene(_ frame: StageTimeline.Frame, timeline: StageTimeline, time t: Double) -> some View {
            let layout = timeline.layout
            ZStack(alignment: .topLeading) {
                hall(frame, layout: layout)
                if frame.showsFilm, let film {
                    IntroVideoLayer(player: film)
                        .frame(width: layout.cover.width, height: layout.cover.height)
                        .position(x: layout.cover.midX, y: layout.cover.midY)
                        .accessibilityHidden(true)
                }
                Color.fh.canvas.opacity(frame.scrim).allowsHitTesting(false)
                lockup(layout)
                    .opacity(frame.lockupOpacity)
                    .offset(x: frame.lockupShift)
                    .allowsHitTesting(false)
                heading(layout, frame: frame)
                ForEach(Array(profiles.enumerated()), id: \.element.id) { index, profile in
                    // The profiles that step back for a PIN leave the stage once out of sight:
                    // a disabled tile drawn over the keypad hides the keys under it from the
                    // remote, so left could not reach the first column from the second.
                    if index < frame.tiles.count, state.pin == nil || frame.tiles[index].opacity > 0 {
                        tile(index, profile: profile, frame: frame.tiles[index], layout: layout, interactive: frame.interactive)
                    }
                }
                ForEach(profiles.indices.map { ("name-" + profiles[$0].id, $0) }, id: \.0) { _, index in
                    if index < frame.names.count {
                        name(profiles[index], frame.names[index], layout: layout)
                    }
                }
                manageButton(layout, frame: frame)
                if let index = state.pin ?? state.pinClosed, index < profiles.count, frame.pinPanelOpacity > 0 {
                    pinPanel(profiles[index], layout: layout)
                        .opacity(frame.pinPanelOpacity)
                        .offset(y: frame.pinPanelRise)
                }
                CornerFrame(rect: frame.corners, arm: frame.cornerArm)
                    .stroke(Color.fh.accent, style: StrokeStyle(lineWidth: frame.cornerStroke, lineCap: .round, lineJoin: .round))
                    .opacity(frame.cornersOpacity * (focusedAction == nil ? 1 : 0))
                    .animation(reduceMotion ? nil : .fh(.base), value: focusedAction)
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
                if t < StageTimeline.T.t0, entrance == .intro {
                    skipCatcher
                }
                Color.fh.canvas.opacity(frame.fade).allowsHitTesting(false)
            }
            .frame(width: size.width, height: size.height, alignment: .topLeading)
        }

        /// The still, pushed in around the doorway, with the doorway's light going out.
        private func hall(_ frame: StageTimeline.Frame, layout: StageLayout) -> some View {
            let anchor = UnitPoint(
                x: (layout.door.midX - layout.cover.minX) / layout.cover.width,
                y: (layout.door.midY - layout.cover.minY) / layout.cover.height)
            return ZStack(alignment: .topLeading) {
                still.resizable().frame(width: layout.cover.width, height: layout.cover.height)
                Color(red: 0x14 / 255, green: 0x12 / 255, blue: 0x17 / 255)
                    .opacity(frame.doorDim)
                    .frame(width: layout.door.width, height: layout.door.height)
                    .offset(x: layout.door.minX - layout.cover.minX, y: layout.door.minY - layout.cover.minY)
            }
            .frame(width: layout.cover.width, height: layout.cover.height, alignment: .topLeading)
            .scaleEffect(frame.hallScale, anchor: anchor)
            .position(x: layout.cover.midX, y: layout.cover.midY)
            .allowsHitTesting(false)
            .accessibilityHidden(true)
        }

        /// Mark (the F; the corners are the frame), word and tagline, as in the approved intro.
        private func lockup(_ layout: StageLayout) -> some View {
            let m = layout.metrics
            let firstRow = max(m.mark, m.word)
            return VStack(alignment: .leading, spacing: m.tagGap) {
                HStack(alignment: .center, spacing: m.markGap) {
                    FrameMark(corners: 0, letter: 1)
                        .frame(width: m.mark, height: m.mark)
                    Text(verbatim: "FRAMEHALL")
                        .font(Self.mona(m.word, weight: 600, width: 125))
                        .tracking(m.word * 0.32)
                        .foregroundStyle(Color.fh.fg)
                        .fixedSize()
                }
                .frame(height: firstRow)
                Text("Your Personal Cinema.")
                    .font(Self.mona(m.tag, weight: 450))
                    .foregroundStyle(Color.fh.fgMuted)
                    .fixedSize()
                    .padding(.leading, m.mark + m.markGap)
            }
            .placed(at: layout.lockup)
            .accessibilityHidden(true)
        }

        @ViewBuilder
        private func heading(_ layout: StageLayout, frame: StageTimeline.Frame) -> some View {
            let m = layout.metrics
            Text("Who's watching?")
                .font(Self.mona(m.headSize, weight: 650, width: 125))
                .tracking(-0.02 * m.headSize)
                .foregroundStyle(Color.fh.fg)
                .lineLimit(1)
                .minimumScaleFactor(0.6)
                .frame(height: m.headSize, alignment: .leading)
                .accessibilityAddTraits(.isHeader)
                .opacity(frame.headingOpacity)
                .offset(y: frame.headingRise)
                .placed(at: layout.heading)
                .allowsHitTesting(false)
            if let failure {
                Text(failure)
                    .font(Self.mona(max(15, m.nameSize * 0.8), weight: 500))
                    .foregroundStyle(Color.fh.danger)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: min(720, size.width - 2 * m.left), alignment: .leading)
                    .placed(at: CGPoint(x: m.left, y: max(safeArea.top + 12, layout.heading.y - m.headSize * 0.9)))
                    .allowsHitTesting(false)
            }
        }

        private func tile(
            _ index: Int, profile: Profile, frame tile: StageTimeline.Tile, layout: StageLayout, interactive: Bool
        ) -> some View {
            Button {
                choose(index)
            } label: {
                StageTile(profile: profile, tile: tile, layout: layout, still: still, picture: pictures[profile.id])
            }
            .buttonStyle(StageTileButtonStyle())
            .frame(width: tile.rect.width, height: tile.rect.height)
            .opacity(tile.visible ? tile.opacity : 0)
            .disabled(!interactive || state.pin != nil || state.selection != nil)
            .focused($focusedTile, equals: index)
            #if os(tvOS)
                .focusEffectDisabled()
            #else
                .onHover { inside in if inside { setFocus(index) } }
            #endif
            .accessibilityLabel(Text(Self.label(for: profile)))
            .accessibilityHidden(!tile.visible || tile.opacity < 0.5)
            // Placed last: before the focus modifiers it would make the whole stage the tile's
            // focus and hit area.
            .position(x: tile.rect.midX, y: tile.rect.midY)
            .zIndex(tile.zIndex)
        }

        private func name(_ profile: Profile, _ frame: StageTimeline.Name, layout: StageLayout) -> some View {
            let m = layout.metrics
            return HStack(spacing: m.nameSize * 0.4) {
                Text(profile.displayName)
                    .font(Self.mona(m.nameSize, weight: 550))
                    .foregroundStyle(frame.focused ? Color.fh.fg : Color.fh.fgMuted)
                    .lineLimit(1)
                if profile.hasPin || profile.pinLocked {
                    LucideLock()
                        .stroke(Color.fh.fgSubtle, style: StrokeStyle(lineWidth: 2 * m.nameSize * 0.78 / 24, lineCap: .round, lineJoin: .round))
                        .frame(width: m.nameSize * 0.78, height: m.nameSize * 0.78)
                }
            }
            .frame(maxWidth: m.tile.width + m.gap * 0.8, alignment: .leading)
            .opacity(frame.opacity)
            .offset(y: frame.rise)
            .placed(at: frame.origin)
            .allowsHitTesting(false)
            .accessibilityHidden(true)
        }

        /// "Manage profiles" and "Sign out" in the lower right corner, away from the profiles.
        @ViewBuilder
        private func manageButton(_ layout: StageLayout, frame: StageTimeline.Frame) -> some View {
            let m = layout.metrics
            // Small on phones and TV: the TV's focus lift makes every button larger anyway.
            let size: ButtonSize = layout.device == .pad ? .medium : .small
            HStack(spacing: m.gap * 0.5) {
                Button("Manage profiles") { showsManage = true }
                    .fhButton(.ghost, size: size)
                    .focused($focusedAction, equals: "manage")
                // Two quiet text buttons of one kind: no icon, no filled box.
                Button("Sign out") { confirmsSignOut = true }
                    .fhButton(.ghost, size: size)
                    .focused($focusedAction, equals: "signOut")
            }
            .opacity(frame.manageOpacity)
            .disabled(!frame.interactive || state.pin != nil)
            .padding(.trailing, Double(layout.size.width) - Double(layout.actions.x))
            // A band across the whole width: down from any profile, also the leftmost,
            // lands on the buttons in the corner.
            .frame(maxWidth: .infinity, alignment: .trailing)
            #if os(tvOS)
                .focusSection()
            #endif
            .padding(.bottom, Double(layout.size.height) - Double(layout.actions.y))
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
        }

        private func signOut() {
            Task {
                if let downloads, let server = model.server, let user = model.user {
                    await downloads.removeAll(serverID: server.id, userID: user.id)
                }
                await model.signOut()
            }
        }

        private func pinPanel(_ profile: Profile, layout: StageLayout) -> some View {
            PinEntryPanel(
                model: model, profile: profile, entry: pin, layout: layout,
                onSuccess: { open(profileAt: state.pin ?? 0) },
                onCancel: closePin)
                .frame(width: layout.pinPanel.width, alignment: .topLeading)
                .placed(at: layout.pinPanel.origin)
        }

        /// During the intro any tap or remote press skips to the lockup.
        private var skipCatcher: some View {
            Color.clear
                .contentShape(Rectangle())
                .onTapGesture { skip() }
                #if os(tvOS)
                    .focusable()
                    .onMoveCommand { _ in skip() }
                    .onPlayPauseCommand { skip() }
                    .onExitCommand { skip() }
                #endif
                .accessibilityLabel(Text("FRAMEHALL"))
                .accessibilityAction { skip() }
        }

        // MARK: Timeline control

        private func run() async {
            guard !started else { return }
            started = true
            // A profile picked in the home screen's profile menu opens by itself.
            let requested = model.takeProfileRequest().flatMap { id in profiles.firstIndex { $0.id == id } }
            state = StageTimeline.State(focus: requested ?? profiles.firstIndex { $0.active } ?? 0)
            focusedTile = state.focus
            guard entrance == .intro else {
                clock.run(from: timeline.startTime)
                await settle()
                if let requested, !Task.isCancelled { choose(requested) }
                return
            }
            if IntroPreferences.playsSound, let jingle = media.jingle { JinglePlayer.shared.play(jingle) }
            let url = layout.orientation == .portrait ? (media.portraitFilm ?? media.landscapeFilm) : media.landscapeFilm
            if !reduceMotion, let url {
                let player = AVPlayer(url: url)
                player.isMuted = true
                player.preventsDisplaySleepDuringVideoPlayback = false
                film = player
                player.play()
            }
            clock.run(from: reduceMotion ? StageTimeline.T.lockIn : 0)
            await waitUntil(StageTimeline.T.t0 - 1)
            reachedHandOff()
            // Held for the server: `phaseChanged` continues.
            while clock.held != nil, !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(100))
            }
            await settle()
            // The profile linked to this Apple TV user arrives with the profiles, after the
            // intro started: with a PIN it opens its keypad by itself.
            if let id = model.takeProfileRequest(), let index = profiles.firstIndex(where: { $0.id == id }),
                !Task.isCancelled, model.phase == .chooseProfile
            {
                choose(index)
            }
        }

        /// Gives focus to the profiles once they take input and stops drawing when still.
        private func settle() async {
            await waitUntil(timeline.interactiveFrom)
            // A disabled tile refuses focus: wait for a frame that draws them enabled.
            try? await Task.sleep(for: .milliseconds(50))
            focusedTile = state.focus
            await waitUntil(timeline.settledAt + 60)
            tick &+= 1
        }

        private func refreshSoon() {
            Task {
                try? await Task.sleep(for: .milliseconds(560))
                tick &+= 1
            }
        }

        private func waitUntil(_ target: Double) async {
            while !Task.isCancelled {
                let now = clock.time(at: Date())
                if now >= target || clock.held != nil { return }
                try? await Task.sleep(for: .milliseconds(min(100, max(8, target - now))))
            }
        }

        /// The lockup is shown: open the picker, wait for the server, or make way.
        private func reachedHandOff() {
            guard entrance == .intro, !leaving else { return }
            switch model.phase {
            case .chooseProfile where !profiles.isEmpty:
                clock.run(from: max(clock.time(at: Date()), StageTimeline.T.t0))
                film?.pause()
            case .launching, .chooseProfile:
                clock.hold(at: StageTimeline.T.t0 - 1)
            default:
                leave()
            }
        }

        private func phaseChanged(_ phase: AppModel.Phase) {
            guard entrance == .intro, clock.held != nil else { return }
            if phase == .launching { return }
            if phase == .chooseProfile && profiles.isEmpty { return }
            if phase == .chooseProfile {
                clock.run(from: StageTimeline.T.t0)
            } else {
                leave()
            }
        }

        private func skip() {
            let now = clock.time(at: Date())
            guard entrance == .intro, now < StageTimeline.T.t0 - 1 else { return }
            JinglePlayer.shared.fadeOut(after: .zero)
            film?.pause()
            clock.run(from: StageTimeline.T.t0 - 1)
            reachedHandOff()
        }

        /// The intro gives way to a screen other than the picker.
        private func leave() {
            guard !leaving else { return }
            withAnimation(reduceMotion ? nil : .fh(.cinematic, .exit)) { leaving = true }
            Task {
                try? await Task.sleep(for: .milliseconds(reduceMotion ? 0 : 640))
                film?.pause()
                onFinish()
            }
        }

        // MARK: Choosing

        private func setFocus(_ index: Int) {
            let now = clock.time(at: Date())
            guard state.selection == nil, state.pin == nil, index != state.focus, now >= timeline.interactiveFrom else { return }
            state.previousFocus = state.focus
            state.focus = index
            state.focusAt = now
            refreshSoon()
        }

        private func choose(_ index: Int) {
            guard index < profiles.count, state.selection == nil, state.pin == nil else { return }
            let profile = profiles[index]
            setFocus(index)
            failure = nil
            let now = clock.time(at: Date())
            if profile.hasPin || profile.pinLocked {
                pin = PinEntryModel(locked: profile.pinLocked)
                state.pinClosed = nil
                state.pin = index
                state.pinAt = now
                refreshSoon()
                return
            }
            Task {
                do throws(FramehallError) {
                    try await model.select(profile, entersHome: false)
                    open(profileAt: index)
                } catch {
                    if error.code == "pin_required" {
                        pin = PinEntryModel(locked: false)
                        state.pin = index
                        state.pinAt = clock.time(at: Date())
                    } else {
                        failure = Messages.text(for: error)
                    }
                }
            }
        }

        private func closePin() {
            guard let index = state.pin else { return }
            state.pinClosed = index
            state.pinClosedAt = clock.time(at: Date())
            state.pin = nil
            focusedTile = index
            refreshSoon()
        }

        /// The door opens; then the app takes over.
        private func open(profileAt index: Int) {
            let now = clock.time(at: Date())
            state.focus = index
            state.previousFocus = index
            state.selection = index
            state.selectedAt = now
            JinglePlayer.shared.fadeOut(after: .zero)
            UIAccessibility.post(notification: .announcement, argument: String(localized: "\(profiles[index].displayName) selected"))
            Task {
                let wait = StageTimeline.openedAt(now) - now + (reduceMotion ? 0 : StageTimeline.selectFade * 0.5)
                try? await Task.sleep(for: .milliseconds(reduceMotion ? 0 : Int(wait)))
                // Home first, so the picker doesn't come back for a frame.
                model.enterHome()
                onFinish()
            }
        }

        // MARK: Helpers

        private func loadPictures() async {
            var loaded: [String: UIImage] = [:]
            for profile in profiles {
                if let picture = await ProfilePicture.load(model: model, path: profile.avatar) { loaded[profile.id] = picture }
            }
            guard !Task.isCancelled else { return }
            withAnimation(.easeOut(duration: 0.25)) { pictures = loaded }
        }

        static func mona(_ size: Double, weight: Double, width: Double = 100) -> Font {
            Font(MonaSans.uiFont(size: size, weight: weight, width: width) as CTFont)
        }

        static func label(for profile: Profile) -> String {
            if profile.pinLocked { return String(localized: "\(profile.displayName), locked") }
            return profile.hasPin ? String(localized: "\(profile.displayName), PIN protected") : profile.displayName
        }
    }

    // MARK: - Pieces

    /// A profile as a door: its tone with its picture or initial, carrying the doorway's light
    /// at first.
    struct StageTile: View {
        let profile: Profile
        let tile: StageTimeline.Tile
        let layout: StageLayout
        let still: Image
        let picture: UIImage?

        var body: some View {
            let rect = tile.rect
            let door = layout.still.door
            let sx = rect.width / door.width
            let sy = rect.height / door.height
            ZStack(alignment: .topLeading) {
                Color.fh.tone(ProfileIdentity.tone(for: profile.displayName))
                if tile.doorLight > 0 {
                    still.resizable()
                        .frame(width: layout.still.size.width * sx, height: layout.still.size.height * sy)
                        .offset(x: -door.minX * sx, y: -door.minY * sy)
                        .opacity(tile.doorLight)
                }
                if let picture {
                    Image(uiImage: picture)
                        .resizable()
                        .scaledToFill()
                        .frame(width: rect.width, height: rect.height)
                        .clipped()
                        .opacity(tile.initialOpacity)
                } else {
                    Text(ProfileIdentity.initials(for: profile.displayName).prefix(1))
                        .font(HallStage.mona(layout.metrics.tile.height * 0.4 * tile.initialScale, weight: 600, width: 125))
                        .foregroundStyle(Color.fh.fg)
                        .frame(width: rect.width, height: rect.height)
                        .opacity(tile.initialOpacity)
                }
                Color.fh.canvas.opacity(tile.shade)
            }
            .frame(width: rect.width, height: rect.height, alignment: .topLeading)
            .clipShape(RoundedRectangle(cornerRadius: tile.radius, style: .continuous))
            .shadow(
                color: .black.opacity(0.85 * tile.shadow), radius: 26 * layout.u * tile.shadow,
                y: 18 * layout.u * tile.shadow)
            .contentShape(Rectangle())
        }
    }

    /// No system focus or press effect: the scene draws focus with the corners and the scale.
    struct StageTileButtonStyle: ButtonStyle {
        func makeBody(configuration: Configuration) -> some View {
            configuration.label.opacity(configuration.isPressed ? 0.92 : 1)
        }
    }

    /// The four corners of the frame mark around `rect`.
    struct CornerFrame: Shape {
        var rect: CGRect
        var arm: Double

        var animatableData: AnimatablePair<AnimatablePair<Double, Double>, AnimatablePair<Double, Double>> {
            get { .init(.init(rect.minX, rect.minY), .init(rect.width, rect.height)) }
            set { rect = CGRect(x: newValue.first.first, y: newValue.first.second, width: newValue.second.first, height: newValue.second.second) }
        }

        func path(in _: CGRect) -> Path {
            let a = min(arm, rect.width / 2, rect.height / 2)
            var path = Path()
            let (x, y, w, h) = (rect.minX, rect.minY, rect.width, rect.height)
            path.move(to: CGPoint(x: x, y: y + a))
            path.addLine(to: CGPoint(x: x, y: y))
            path.addLine(to: CGPoint(x: x + a, y: y))
            path.move(to: CGPoint(x: x + w - a, y: y))
            path.addLine(to: CGPoint(x: x + w, y: y))
            path.addLine(to: CGPoint(x: x + w, y: y + a))
            path.move(to: CGPoint(x: x + w, y: y + h - a))
            path.addLine(to: CGPoint(x: x + w, y: y + h))
            path.addLine(to: CGPoint(x: x + w - a, y: y + h))
            path.move(to: CGPoint(x: x + a, y: y + h))
            path.addLine(to: CGPoint(x: x, y: y + h))
            path.addLine(to: CGPoint(x: x, y: y + h - a))
            return path
        }
    }

    /// Lucide `lock` (24-unit box, stroked).
    struct LucideLock: Shape {
        func path(in rect: CGRect) -> Path {
            let s = min(rect.width, rect.height) / 24
            var path = Path()
            path.addRoundedRect(
                in: CGRect(x: rect.minX + 3 * s, y: rect.minY + 11 * s, width: 18 * s, height: 11 * s),
                cornerSize: CGSize(width: 2 * s, height: 2 * s))
            path.move(to: CGPoint(x: rect.minX + 7 * s, y: rect.minY + 11 * s))
            path.addLine(to: CGPoint(x: rect.minX + 7 * s, y: rect.minY + 7 * s))
            path.addArc(
                center: CGPoint(x: rect.minX + 12 * s, y: rect.minY + 7 * s), radius: 5 * s, startAngle: .degrees(180),
                endAngle: .degrees(0), clockwise: false)
            path.addLine(to: CGPoint(x: rect.minX + 17 * s, y: rect.minY + 11 * s))
            return path
        }
    }

    extension View {
        /// Places the view's top-left corner at `point` inside a full-size parent.
        func placed(at point: CGPoint) -> some View {
            padding(EdgeInsets(top: point.y, leading: point.x, bottom: 0, trailing: 0))
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
    }

    /// Where profiles are added and changed (Studio).
    public struct ManageProfilesSheet: View {
        let model: AppModel
        let onDone: () -> Void
        #if os(iOS)
            @Environment(\.openURL) private var openURL
        #endif

        public init(model: AppModel, onDone: @escaping () -> Void) {
            self.model = model
            self.onDone = onDone
        }

        static var `where`: String {
            #if os(tvOS)
                String(localized: "Profiles are added, renamed and given PINs in Studio, in a browser on any computer.")
            #else
                String(
                    localized:
                        "Profiles are added, renamed and given PINs in Studio, in a browser on any computer. A profile's picture can also be chosen here, in Settings."
                )
            #endif
        }

        /// "Child profile, up to 12 · PIN": what sets a profile apart; nil for an adult
        /// profile without a PIN.
        static func line(_ profile: Profile) -> String? {
            var parts: [String] = []
            if profile.isChild {
                parts.append(
                    profile.maxAgeRating.map { String(localized: "Child profile, up to \($0)") }
                        ?? String(localized: "Child profile"))
            }
            if profile.hasPin { parts.append(String(localized: "PIN")) }
            return parts.isEmpty ? nil : parts.joined(separator: " · ")
        }

        public var body: some View {
            NavigationStack {
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.s8) {
                        if !model.profiles.isEmpty {
                            VStack(alignment: .leading, spacing: 0) {
                                ForEach(model.profiles) { profile in row(profile) }
                            }
                        }
                        studio
                    }
                    .padding(Space.s6)
                    .frame(maxWidth: 640, alignment: .leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .background(Color.fh.surfaceOverlay)
                .navigationTitle("Manage profiles")
                #if os(iOS)
                    .navigationBarTitleDisplayMode(.inline)
                #endif
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Done", action: onDone) }
                }
            }
        }

        private func row(_ profile: Profile) -> some View {
            HStack(spacing: Space.s4) {
                ProfileAvatar(model: model, profile: profile, size: .medium)
                VStack(alignment: .leading, spacing: 2) {
                    Text(profile.displayName)
                        .textStyle(.body, weight: 600)
                        .foregroundStyle(Color.fh.fg)
                        .lineLimit(1)
                    if let line = Self.line(profile) {
                        Text(line).textStyle(.bodySmall).foregroundStyle(Color.fh.fgMuted).lineLimit(1)
                    }
                }
                Spacer(minLength: Space.s3)
                if profile.id == model.activeProfile?.id {
                    Text("Watching now").textStyle(.caption, weight: 600).foregroundStyle(Color.fh.accent)
                }
            }
            .padding(.vertical, Space.s3)
            .overlay(alignment: .bottom) {
                Rectangle().fill(Color.fh.line).frame(height: 1)
            }
            .accessibilityElement(children: .combine)
        }

        @ViewBuilder private var studio: some View {
            VStack(alignment: .leading, spacing: Space.s4) {
                Text(Self.where)
                    .textStyle(.body)
                    .foregroundStyle(Color.fh.fgMuted)
                    .fixedSize(horizontal: false, vertical: true)
                if let server = model.server {
                    #if os(iOS)
                        Button {
                            openURL(server.address.url)
                        } label: {
                            Label("Open Studio", systemImage: "safari")
                        }
                        .fhButton(.secondary)
                    #endif
                    Text(server.address.url.absoluteString)
                        .textStyle(.bodySmall)
                        .foregroundStyle(Color.fh.fgSubtle)
                        .selectableText()
                }
            }
        }
    }
#endif
