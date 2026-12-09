#if canImport(AVKit) && os(iOS)
    import AVKit
    import FramehallKit
    import SwiftUI

    /// The player's own controls over the picture: close and title at the top, ±10 seconds
    /// and play in the middle, the time line, speed and the audio and subtitle lists at the
    /// bottom. A tap shows or hides them, and they hide by themselves after a few seconds of
    /// playing (never while paused, in use or with VoiceOver). A double tap on the left or
    /// right half jumps 10 seconds; pinching fills the screen or fits the picture again.
    struct PlayerChrome: View {
        let state: PlayerChromeState
        let subtitles: SubtitleLayerState
        let actions: PlayerActions
        @State private var visible = true
        @State private var panel: Panel?
        @State private var scrubbing: Double?
        /// Counts every use of the controls: the countdown to hiding starts again.
        @State private var activity = 0
        /// The jump a double tap just made, shown briefly on its side.
        @State private var flash: Flash?
        @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
        @Environment(\.accessibilityReduceMotion) private var reduceMotion

        enum Panel: Hashable { case languages, speed }

        struct Flash: Equatable {
            var forward: Bool
            var count: Int
        }

        /// What restarts the countdown to hiding.
        private struct Countdown: Hashable {
            var activity: Int
            var visible: Bool
            var hides: Bool
        }

        var body: some View {
            ZStack {
                TapArea(
                    tap: { toggle() },
                    doubleTap: { forward in jump(forward: forward) },
                    pinch: { fills in actions.fill(fills) })
                if controlsShown {
                    Color.fh.scrim.opacity(0.6)
                        .ignoresSafeArea()
                        .allowsHitTesting(false)
                        .transition(.opacity)
                }
                if !state.inPictureInPicture {
                    SubtitleLayer(state: subtitles, lift: controlsShown ? 104 : 0)
                        .ignoresSafeArea()
                }
                centre
                if state.inPictureInPicture {
                    pictureInPictureNotice
                } else if controlsShown {
                    controls.transition(.opacity)
                }
                if let panel {
                    PlayerPanel(panel: panel, state: state, actions: actions) { closePanel() }
                        .transition(.opacity)
                }
            }
            .fhAnimation(.fast, value: controlsShown)
            .fhAnimation(.fast, value: panel)
            .fhAnimation(.fast, value: flash)
            .task(id: Countdown(activity: activity, visible: visible, hides: hidesByThemselves)) {
                guard visible, hidesByThemselves else { return }
                try? await Task.sleep(for: .seconds(4))
                guard !Task.isCancelled else { return }
                withFHAnimation(.base, reduceMotion: reduceMotion) { visible = false }
            }
            .task(id: flash) {
                guard flash != nil else { return }
                try? await Task.sleep(for: .milliseconds(700))
                guard !Task.isCancelled else { return }
                flash = nil
            }
        }

        // MARK: State

        /// Paused, the controls stay; with VoiceOver they never hide.
        private var controlsShown: Bool {
            !state.inPictureInPicture && panel == nil && (visible || !state.isPlaying || voiceOver)
        }

        private var hidesByThemselves: Bool {
            PlayerClock.controlsHideByThemselves(
                playing: state.isPlaying, scrubbing: scrubbing != nil, choosing: panel != nil, voiceOver: voiceOver)
        }

        private func used() { activity += 1 }

        private func toggle() {
            withFHAnimation(.fast, reduceMotion: reduceMotion) { visible.toggle() }
            used()
        }

        private func jump(forward: Bool) {
            actions.skip(forward ? PlayerClock.skipSeconds : -PlayerClock.skipSeconds)
            flash = Flash(forward: forward, count: (flash?.count ?? 0) + 1)
            used()
        }

        private func open(_ panel: Panel) {
            self.panel = panel
            used()
        }

        private func closePanel() {
            panel = nil
            visible = true
            used()
        }

        // MARK: Controls

        private var controls: some View {
            VStack(spacing: 0) {
                topBar
                Spacer(minLength: Space.s4)
                centreButtons
                Spacer(minLength: Space.s4)
                bottomBar
            }
            .padding(.horizontal, Space.s6)
            .padding(.vertical, Space.s3)
        }

        private var topBar: some View {
            HStack(alignment: .center, spacing: Space.s3) {
                PlayerIconButton(systemImage: "xmark", label: "Close", action: actions.close)
                VStack(alignment: .leading, spacing: Space.s1) {
                    Text(state.title)
                        .textStyle(.title3, weight: 600)
                        .foregroundStyle(Color.fh.fg)
                        .lineLimit(1)
                        .accessibilityAddTraits(.isHeader)
                    if state.onOtherScreen {
                        Text("Playing on another screen")
                            .textStyle(.bodySmall, weight: 600)
                            .foregroundStyle(Color.fh.accent)
                            .lineLimit(1)
                    } else if let line = state.line, !line.isEmpty {
                        Text(line)
                            .textStyle(.bodySmall)
                            .foregroundStyle(Color.fh.fgMuted)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: Space.s4)
                if state.allowsAirPlay {
                    AirPlayButton()
                        .frame(width: 44, height: 44)
                }
                if state.canPictureInPicture {
                    PlayerIconButton(systemImage: "pip.enter", label: "Picture in picture") {
                        used()
                        actions.togglePictureInPicture()
                    }
                }
            }
        }

        private var centreButtons: some View {
            HStack(spacing: Space.s12) {
                PlayerIconButton(systemImage: "gobackward.10", label: "Back 10 seconds", size: 32) {
                    used()
                    actions.skip(-PlayerClock.skipSeconds)
                }
                Button {
                    used()
                    actions.togglePlay()
                } label: {
                    ZStack {
                        if state.isPlaying && state.isBuffering {
                            ProgressView()
                                .controlSize(.large)
                                .tint(Color.fh.fg)
                        } else {
                            Image(systemName: state.isPlaying ? "pause.fill" : "play.fill")
                                .font(.system(size: 46, weight: .regular))
                        }
                    }
                    .frame(width: 72, height: 72)
                    .contentShape(Rectangle())
                }
                .buttonStyle(PlayerButtonStyle())
                .accessibilityLabel(state.isPlaying ? Text("Pause") : Text("Play"))
                PlayerIconButton(systemImage: "goforward.10", label: "Forward 10 seconds", size: 32) {
                    used()
                    actions.skip(PlayerClock.skipSeconds)
                }
            }
        }

        private var bottomBar: some View {
            VStack(spacing: Space.s1) {
                PlayerTimeLine(
                    time: state.time, duration: state.duration, scrubbing: $scrubbing,
                    seek: { seconds in
                        used()
                        actions.seek(seconds)
                    },
                    skip: { seconds in
                        used()
                        actions.skip(seconds)
                    })
                HStack(spacing: Space.s6) {
                    Spacer(minLength: 0)
                    PlayerTextButton(
                        systemImage: "gauge.with.dots.needle.67percent",
                        title: String(localized: "Speed (\(PlayerText.speed(state.speed)))")
                    ) { open(.speed) }
                    if !state.menus.isEmpty {
                        PlayerTextButton(systemImage: "captions.bubble", title: String(localized: "Audio & subtitles")) {
                            open(.languages)
                        }
                    }
                }
            }
        }

        // MARK: Over the picture

        /// The spinner while the film loads with the controls hidden, the jump of a double
        /// tap, and the note that the film plays on another screen.
        @ViewBuilder private var centre: some View {
            if !controlsShown && !state.inPictureInPicture {
                if state.onOtherScreen {
                    PlayerNotice(systemImage: "airplayvideo", text: "Playing on another screen")
                        .allowsHitTesting(false)
                } else if state.isPlaying && state.isBuffering {
                    ProgressView()
                        .controlSize(.large)
                        .tint(Color.fh.fg)
                        .allowsHitTesting(false)
                }
            }
            if let flash {
                HStack {
                    if flash.forward { Spacer(minLength: 0) }
                    Image(systemName: flash.forward ? "goforward.10" : "gobackward.10")
                        .font(.system(size: 40, weight: .semibold))
                        .foregroundStyle(Color.fh.fg)
                    if !flash.forward { Spacer(minLength: 0) }
                }
                .padding(.horizontal, Space.s16)
                .allowsHitTesting(false)
                .accessibilityHidden(true)
                .transition(.opacity)
            }
        }

        /// The film plays in the small window: the screen behind it says so and leads back.
        private var pictureInPictureNotice: some View {
            ZStack(alignment: .topLeading) {
                VStack(spacing: Space.s4) {
                    PlayerNotice(systemImage: "pip", text: "Playing in picture in picture")
                    Button {
                        actions.togglePictureInPicture()
                    } label: {
                        Text("Back to full screen")
                    }
                    .fhButton(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                PlayerIconButton(systemImage: "xmark", label: "Close", action: actions.close)
                    .padding(.horizontal, Space.s6)
                    .padding(.vertical, Space.s3)
            }
        }
    }

    // MARK: - Pieces

    /// The whole picture as a place to tap, double tap and pinch.
    private struct TapArea: View {
        let tap: () -> Void
        let doubleTap: (_ forward: Bool) -> Void
        let pinch: (_ fills: Bool) -> Void

        var body: some View {
            GeometryReader { geometry in
                Color.clear
                    .contentShape(Rectangle())
                    .gesture(
                        SpatialTapGesture(count: 2)
                            .onEnded { value in doubleTap(value.location.x > geometry.size.width / 2) }
                            .exclusively(before: TapGesture().onEnded { tap() }))
                    .simultaneousGesture(
                        MagnifyGesture().onEnded { value in
                            if value.magnification > 1.15 {
                                pinch(true)
                            } else if value.magnification < 0.87 {
                                pinch(false)
                            }
                        })
            }
            .ignoresSafeArea()
            .accessibilityHidden(true)
        }
    }

    /// The time line: what has played in the accent colour and a handle to drag, between
    /// the time played and the time left. VoiceOver reads the position and adjusts it in
    /// steps of 10 seconds.
    struct PlayerTimeLine: View {
        let time: Double
        let duration: Double?
        @Binding var scrubbing: Double?
        let seek: (Double) -> Void
        let skip: (Double) -> Void

        private var shown: Double { scrubbing ?? time }

        var body: some View {
            HStack(spacing: Space.s3) {
                Text(PlayerClock.text(shown))
                    .monospacedDigit()
                GeometryReader { geometry in
                    let width = max(1, geometry.size.width)
                    let fraction = PlayerClock.fraction(shown, of: duration)
                    let handle: CGFloat = scrubbing == nil ? 14 : 22
                    ZStack(alignment: .leading) {
                        Capsule()
                            .fill(Color.fh.fg.opacity(0.3))
                            .frame(height: 4)
                        Capsule()
                            .fill(Color.fh.accent)
                            .frame(width: width * fraction, height: 4)
                        Circle()
                            .fill(Color.fh.accent)
                            .frame(width: handle, height: handle)
                            .offset(x: width * fraction - handle / 2)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .contentShape(Rectangle())
                    .gesture(
                        DragGesture(minimumDistance: 0)
                            .onChanged { value in
                                guard let duration else { return }
                                scrubbing = PlayerClock.position(fraction: value.location.x / width, of: duration)
                            }
                            .onEnded { _ in
                                if let target = scrubbing { seek(target) }
                                scrubbing = nil
                            })
                }
                .frame(height: 44)
                Text(duration.map { PlayerClock.remaining(shown, of: $0) } ?? "")
                    .monospacedDigit()
            }
            .textStyle(.bodySmall, weight: 600)
            .foregroundStyle(Color.fh.fg)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(Text("Playback position"))
            .accessibilityValue(Text(PlayerText.spokenPosition(shown, of: duration)))
            .accessibilityAdjustableAction { direction in
                switch direction {
                case .increment: skip(PlayerClock.skipSeconds)
                case .decrement: skip(-PlayerClock.skipSeconds)
                @unknown default: break
                }
            }
        }
    }

    /// The audio and subtitle lists side by side (one under the other on a narrow screen),
    /// or the speeds, over the picture.
    struct PlayerPanel: View {
        let panel: PlayerChrome.Panel
        let state: PlayerChromeState
        let actions: PlayerActions
        let close: () -> Void

        static let speeds: [Float] = [0.5, 0.75, 1, 1.25, 1.5]

        var body: some View {
            ZStack(alignment: .topTrailing) {
                Color.fh.canvas.opacity(0.94)
                    .ignoresSafeArea()
                    .accessibilityHidden(true)
                GeometryReader { geometry in
                    let wide = geometry.size.width >= 560
                    let layout =
                        wide
                        ? AnyLayout(HStackLayout(alignment: .top, spacing: Space.s16))
                        : AnyLayout(VStackLayout(alignment: .leading, spacing: Space.s8))
                    ScrollView {
                        layout {
                            sections
                        }
                        .padding(.horizontal, Space.s8)
                        .padding(.top, Space.s12)
                        .padding(.bottom, Space.s8)
                        .frame(maxWidth: .infinity, alignment: wide ? .top : .topLeading)
                    }
                }
                PlayerIconButton(systemImage: "xmark", label: "Close", action: close)
                    .padding(.horizontal, Space.s6)
                    .padding(.vertical, Space.s3)
            }
        }

        @ViewBuilder private var sections: some View {
            switch panel {
            case .languages:
                if !state.menus.audio.isEmpty {
                    PlayerList(title: "Audio", rows: rows(state.menus.audio))
                }
                if !state.menus.subtitles.isEmpty {
                    PlayerList(title: "Subtitles", rows: rows(state.menus.subtitles))
                }
            case .speed:
                PlayerList(
                    title: "Speed",
                    rows: Self.speeds.map { speed in
                        PlayerList.Row(id: AnyHashable(speed), label: PlayerText.speed(speed), selected: state.speed == speed) {
                            actions.setSpeed(speed)
                            close()
                        }
                    })
            }
        }

        private func rows(_ options: [PlayerOption]) -> [PlayerList.Row] {
            options.map { option in
                PlayerList.Row(id: AnyHashable(option.choice), label: option.label, selected: option.isSelected) {
                    actions.choose(option.choice)
                }
            }
        }
    }

    /// One list of the panel: a heading and rows with a check mark on the one in use.
    struct PlayerList: View {
        struct Row: Identifiable {
            let id: AnyHashable
            let label: String
            let selected: Bool
            let action: () -> Void
        }

        let title: LocalizedStringKey
        let rows: [Row]

        var body: some View {
            VStack(alignment: .leading, spacing: Space.s2) {
                Text(title)
                    .textStyle(.title3, weight: 600)
                    .foregroundStyle(Color.fh.fg)
                    .accessibilityAddTraits(.isHeader)
                    .padding(.bottom, Space.s1)
                ForEach(rows) { row in
                    Button(action: row.action) {
                        HStack(spacing: Space.s3) {
                            Image(systemName: "checkmark")
                                .font(.system(size: 17, weight: .semibold))
                                .foregroundStyle(Color.fh.accent)
                                .opacity(row.selected ? 1 : 0)
                            Text(row.label)
                                .textStyle(.bodyLarge, weight: row.selected ? 600 : 400)
                                .foregroundStyle(row.selected ? Color.fh.fg : Color.fh.fgMuted)
                                .multilineTextAlignment(.leading)
                            Spacer(minLength: 0)
                        }
                        .frame(minHeight: 44)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(PlayerButtonStyle())
                    .accessibilityAddTraits(row.selected ? .isSelected : [])
                }
            }
            .frame(minWidth: 220, alignment: .leading)
        }
    }

    /// A note in the middle of the screen, such as "Playing in picture in picture".
    struct PlayerNotice: View {
        let systemImage: String
        let text: LocalizedStringKey

        var body: some View {
            VStack(spacing: Space.s3) {
                Image(systemName: systemImage)
                    .font(.system(size: 40, weight: .regular))
                    .foregroundStyle(Color.fh.fgMuted)
                    .accessibilityHidden(true)
                Text(text)
                    .textStyle(.body, weight: 600)
                    .foregroundStyle(Color.fh.fg)
                    .multilineTextAlignment(.center)
            }
            .padding(Space.s6)
        }
    }

    /// An icon on the picture with a 44-point target.
    struct PlayerIconButton: View {
        let systemImage: String
        let label: LocalizedStringKey
        var size: CGFloat = 22
        let action: () -> Void

        var body: some View {
            Button(action: action) {
                Image(systemName: systemImage)
                    .font(.system(size: size, weight: .semibold))
                    .frame(width: 44, height: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(PlayerButtonStyle())
            .accessibilityLabel(Text(label))
        }
    }

    /// An icon with words on the picture, such as "Audio & subtitles".
    struct PlayerTextButton: View {
        let systemImage: String
        let title: String
        let action: () -> Void

        var body: some View {
            Button(action: action) {
                Label {
                    Text(title)
                        .textStyle(.bodySmall, weight: 600)
                } icon: {
                    Image(systemName: systemImage)
                        .font(.system(size: 17, weight: .semibold))
                }
                .labelStyle(.titleAndIcon)
                .frame(minHeight: 44)
                .contentShape(Rectangle())
            }
            .buttonStyle(PlayerButtonStyle())
        }
    }

    /// Plain controls on the picture: the light foreground, dimmed while pressed.
    struct PlayerButtonStyle: ButtonStyle {
        func makeBody(configuration: Configuration) -> some View {
            configuration.label
                .foregroundStyle(Color.fh.fg)
                .opacity(configuration.isPressed ? 0.6 : 1)
        }
    }

    /// The system's AirPlay button, which lists the screens and speakers nearby.
    struct AirPlayButton: UIViewRepresentable {
        func makeUIView(context: Context) -> AVRoutePickerView {
            let picker = AVRoutePickerView()
            picker.prioritizesVideoDevices = true
            picker.tintColor = UIColor(Color.fh.fg)
            picker.activeTintColor = UIColor(Color.fh.accent)
            return picker
        }

        func updateUIView(_ picker: AVRoutePickerView, context: Context) {}
    }
#endif
