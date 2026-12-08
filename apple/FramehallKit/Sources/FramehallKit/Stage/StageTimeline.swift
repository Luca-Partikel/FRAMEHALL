import Foundation

#if canImport(CoreGraphics)
    import CoreGraphics
#endif

/// The hall scene's timeline (design/profile-transition, FINAL): the intro, the frame
/// corners flying onto the doorway, the profiles coming out of it, focus, the PIN entry
/// beside the chosen profile, and the door opening on a selection. `frame(at:)` is pure, so
/// the views only draw what it returns, and tests check it without a screen.
public struct StageTimeline: Sendable {
    /// Milliseconds from the start of the intro film and jingle.
    public enum T {
        public static let videoEnd = 3833.0
        public static let lockIn = 3250.0
        public static let lockInDuration = 900.0
        public static let t0 = 5000.0
    }

    /// Milliseconds relative to t0.
    public struct R: Sendable {
        var wordOut = 0.0, wordOutDuration = 240.0
        var fly = 80.0, flyDuration = 720.0
        var lock = 800.0, lockDuration = 200.0
        var push = 1100.0, pushDuration = 1400.0
        var scrim = 1100.0, scrimDuration = 900.0
        var dim = 1150.0, dimDuration = 750.0
        var tiles = 1150.0, tileStagger = 70.0, tileDuration = 820.0
        var focusIn = 1800.0, focusInDuration = 300.0
        var heading = 1700.0, headingDuration = 400.0
        var names = 1850.0, nameStagger = 50.0, nameDuration = 360.0
        var manage = 2050.0, manageDuration = 360.0

        /// Reduce Motion: no flight, push or travel; one 360 ms cross-fade.
        static let reduced = R(
            wordOut: 0, wordOutDuration: 240, fly: 0, flyDuration: 1, lock: 1, lockDuration: 1, push: 0,
            pushDuration: 1, scrim: 0, scrimDuration: 360, dim: 0, dimDuration: 360, tiles: 0, tileStagger: 0,
            tileDuration: 1, focusIn: 0, focusInDuration: 1, heading: 0, headingDuration: 360, names: 0,
            nameStagger: 0, nameDuration: 360, manage: 0, manageDuration: 360)
    }

    public static let focusDuration = 260.0
    public static let selectZoom = 640.0
    public static let selectFade = 480.0
    public static let pinMove = 360.0

    /// How the scene starts.
    public enum Entrance: Sendable, Equatable {
        /// Cold start: the film, the lockup, then the picker at t0.
        case intro
        /// Back to the picker (switching profiles, back from playback): from t0 + 1150 with
        /// the hall already pushed in and dimmed.
        case picker
    }

    /// What the person did, in scene time.
    public struct State: Sendable, Equatable {
        public var focus = 0
        public var previousFocus = 0
        public var focusAt = -1e9
        public var selection: Int?
        public var selectedAt = 0.0
        /// The profile whose PIN is being entered, and when the entry opened or closed.
        public var pin: Int?
        public var pinAt = -1e9
        public var pinClosed: Int?
        public var pinClosedAt = -1e9

        public init(focus: Int = 0) {
            self.focus = focus
            previousFocus = focus
        }
    }

    public struct Tile: Sendable, Equatable {
        public var rect: CGRect
        public var radius: Double
        public var opacity: Double
        public var visible: Bool
        /// The doorway's light the tile carries out, before it turns into the profile's tone.
        public var doorLight: Double
        public var initialOpacity: Double
        /// The initial's size relative to the tile at rest.
        public var initialScale: Double
        public var shadow: Double
        /// Canvas over the tile as the door opens.
        public var shade: Double
        public var zIndex: Double
    }

    public struct Name: Sendable, Equatable {
        public var origin: CGPoint
        public var opacity: Double
        public var rise: Double
        public var focused: Bool
    }

    public struct Frame: Sendable, Equatable {
        public var showsFilm: Bool
        public var hallScale: Double
        public var scrim: Double
        public var doorDim: Double
        public var lockupOpacity: Double
        public var lockupShift: Double
        public var tiles: [Tile]
        public var names: [Name]
        public var headingOpacity: Double
        public var headingRise: Double
        public var manageOpacity: Double
        public var corners: CGRect
        public var cornerArm: Double
        public var cornerStroke: Double
        public var cornersOpacity: Double
        /// Canvas over everything once the door is open: the app fades in on it.
        public var fade: Double
        public var pinPanelOpacity: Double
        public var pinPanelRise: Double
        /// True once the entrance is over and the picker takes input.
        public var interactive: Bool
    }

    public let layout: StageLayout
    public let entrance: Entrance
    public let reduceMotion: Bool
    let r: R

    public init(layout: StageLayout, entrance: Entrance, reduceMotion: Bool) {
        self.layout = layout
        self.entrance = entrance
        self.reduceMotion = reduceMotion
        r = reduceMotion ? .reduced : R()
    }

    /// Scene time at which the timeline starts for this entrance.
    public var startTime: Double { entrance == .intro ? 0 : T.t0 + 1150 }
    /// From here the picker takes input.
    public var interactiveFrom: Double { T.t0 + r.tiles }
    /// When the entrance has settled completely.
    public var settledAt: Double { T.t0 + r.manage + r.manageDuration }
    /// When the app should take over after a selection at `selectedAt`.
    public static func openedAt(_ selectedAt: Double) -> Double { selectedAt + 40 + selectZoom }

    private func progress(_ t: Double, _ start: Double, _ duration: Double, _ curve: StageEase.Curve = StageEase.standard)
        -> Double
    {
        StageEase.progress(t, start, duration, curve)
    }

    private func hallScale(_ t: Double) -> Double {
        if reduceMotion { return 1 }
        if entrance == .picker { return 1.12 }
        return lerp(1, 1.12, progress(t, T.t0 + r.push, r.pushDuration))
    }

    /// The doorway as the hall pushes in around its centre.
    func door(at t: Double) -> CGRect {
        let k = hallScale(t)
        let c = layout.doorCentre
        let d = layout.door
        return CGRect(
            x: Double(c.x) + (Double(d.minX) - Double(c.x)) * k, y: Double(c.y) + (Double(d.minY) - Double(c.y)) * k,
            width: Double(d.width) * k, height: Double(d.height) * k)
    }

    private func tileBase(_ index: Int, _ t: Double) -> (rect: CGRect, progress: Double) {
        let departure = T.t0 + r.tiles + Double(index) * r.tileStagger
        guard index < layout.tiles.count else { return (layout.tiles.last ?? .zero, 1) }
        if t < departure { return (door(at: departure), 0) }
        let p = progress(t, departure, r.tileDuration, StageEase.enter)
        return (door(at: departure).lerp(to: layout.tiles[index], p), p)
    }

    private func focusAmount(_ index: Int, _ t: Double, _ s: State) -> Double {
        let p = progress(t, s.focusAt, Self.focusDuration)
        let amount: Double
        if index == s.focus {
            amount = s.focus == s.previousFocus ? 1 : p
        } else if index == s.previousFocus {
            amount = 1 - p
        } else {
            amount = 0
        }
        return amount * progress(t, T.t0 + r.focusIn, r.focusInDuration)
    }

    /// 0 to 1 while the PIN entry opens for `pin`, 1 to 0 while it closes.
    private func pinAmount(_ index: Int, _ t: Double, _ s: State) -> Double {
        if s.pin == index { return progress(t, s.pinAt, Self.pinMove) }
        if s.pinClosed == index { return 1 - progress(t, s.pinClosedAt, Self.pinMove) }
        return 0
    }

    /// How far the other profiles have stepped back: for a PIN entry or a selection.
    private func othersOut(_ t: Double, _ s: State) -> Double {
        var out = 0.0
        if s.pin != nil { out = progress(t, s.pinAt, 140, StageEase.exit) }
        if s.pinClosed != nil, s.pin == nil { out = 1 - progress(t, s.pinClosedAt, 240) }
        if s.selection != nil { out = max(out, progress(t, s.selectedAt, 140, StageEase.exit)) }
        return out
    }

    public func frame(at t: Double, state s: State) -> Frame {
        let m = layout.metrics
        let t0 = T.t0
        let count = layout.tiles.count
        let fullScreen = layout.bounds

        let lockIn = entrance == .intro ? progress(t, T.lockIn, T.lockInDuration) : 0
        let lockOut = progress(t, t0 + r.wordOut, r.wordOutDuration, StageEase.exit)
        let picker = entrance == .picker
        let scrim = picker ? 0.9 : 0.9 * progress(t, t0 + r.scrim, r.scrimDuration)
        let doorDim = picker ? 0.94 : 0.94 * progress(t, t0 + r.dim, r.dimDuration)

        let selected = s.selection
        let out = othersOut(t, s)
        let zoom = selected == nil ? 0 : progress(t, s.selectedAt + 40, Self.selectZoom, StageEase.zoom)

        var rects: [CGRect] = []
        var tiles: [Tile] = []
        for index in 0..<count {
            let (base, p) = tileBase(index, t)
            let departure = t0 + r.tiles + Double(index) * r.tileStagger
            let pinP = pinAmount(index, t, s)
            let placed = base.lerp(to: layout.pinSlot, StageEase.standard(pinP))
            let focus = focusAmount(index, t, s)
            var rect = placed.scaledAroundCenter(1 + (m.focusScale - 1) * focus)
            var radius = m.radius
            if selected == index {
                rect = rect.lerp(to: fullScreen, zoom)
                radius = lerp(m.radius, 0, zoom)
            }
            rects.append(rect)
            let visible = t >= departure
            let isActive = selected == index || s.pin == index || (s.pinClosed == index && s.pin == nil)
            let opacity = (visible ? 1 : 0) * (isActive ? 1 : 1 - out)
            let doorLight = reduceMotion ? 0 : 1 - clamp01((p - 0.3) / 0.55)
            let initialFade = selected == index ? 1 - progress(t, s.selectedAt + 40, 220, StageEase.exit) : 1
            let heightRatio = Double(rect.height) / Double(m.tile.height)
            tiles.append(
                Tile(
                    rect: rect, radius: radius, opacity: opacity, visible: visible, doorLight: doorLight,
                    initialOpacity: clamp01((p - 0.55) / 0.45) * initialFade,
                    initialScale: heightRatio > 1.5 ? 1 : heightRatio, shadow: focus * (1 - zoom),
                    shade: selected == index ? clamp01((zoom - 0.15) / 0.6) : 0,
                    zIndex: selected == index ? 5 : (index == s.focus ? 3 : 2)))
        }

        var names: [Name] = []
        for index in 0..<count {
            let p = progress(t, t0 + r.names + Double(index) * r.nameStagger, r.nameDuration, StageEase.enter)
            names.append(
                Name(
                    origin: layout.names[index], opacity: p * (1 - out), rise: 8 * layout.u * (1 - p),
                    focused: focusAmount(index, t, s) > 0.5))
        }
        let headingP = progress(t, t0 + r.heading, r.headingDuration, StageEase.enter)
        let manageP = progress(t, t0 + r.manage, r.manageDuration, StageEase.enter)

        // The frame: the logo's corners, then the doorway, then the profile in focus.
        var corners: CGRect
        var arm: Double
        var stroke: Double
        var cornersOpacity = 1.0
        let doorLock = door(at: t0 + r.lock).inflated(by: m.doorPad)
        let doorFly = door(at: t0 + r.lock).inflated(by: m.flyPad)
        if entrance == .intro && t < t0 + r.fly {
            corners = layout.mark
            arm = layout.markArm
            stroke = layout.markStroke
            cornersOpacity = lockIn
        } else if entrance == .intro && t < t0 + r.lock {
            let p = progress(t, t0 + r.fly, r.flyDuration, StageEase.travel)
            corners = layout.mark.lerp(to: doorFly, p)
            arm = lerp(layout.markArm, m.doorArm, p)
            stroke = lerp(layout.markStroke, m.stroke, p)
        } else if t < t0 + r.tiles {
            let p = progress(t, t0 + r.lock, r.lockDuration)
            corners = doorFly.lerp(to: door(at: t).inflated(by: m.doorPad), p)
            if picker { corners = doorLock }
            arm = m.doorArm
            stroke = m.stroke
        } else {
            let p = progress(t, t0 + r.tiles, r.tileDuration, StageEase.enter)
            let pad = lerp(m.doorPad, m.tilePad, p)
            let focusP = progress(t, s.focusAt, Self.focusDuration)
            let focus = min(s.focus, count - 1)
            let previous = min(s.previousFocus, count - 1)
            let target = rects[focus].inflated(by: pad)
            let from = rects[previous].inflated(by: pad)
            corners = s.focus == s.previousFocus ? target : from.lerp(to: target, focusP)
            arm = lerp(m.doorArm, m.tileArm, p)
            stroke = m.stroke
            if let selected {
                corners = rects[selected].inflated(by: pad).lerp(to: fullScreen.inflated(by: -24 * layout.u), zoom)
                cornersOpacity = 1 - progress(t, s.selectedAt + 40, 420, StageEase.exit)
            }
        }
        if reduceMotion && t >= t0 && count > 0 {
            let focus = min(s.focus, count - 1)
            corners = rects[selected ?? focus].inflated(by: m.tilePad)
            arm = m.tileArm
            stroke = m.stroke
        }

        let pinOpen = s.pin.map { _ in progress(t, s.pinAt + 120, 360, StageEase.enter) } ?? 0
        let pinClosing = s.pin == nil && s.pinClosed != nil ? 1 - progress(t, s.pinClosedAt, 160, StageEase.exit) : 0
        let panel = selected == nil ? max(pinOpen, pinClosing) : max(pinOpen, pinClosing) * (1 - out)

        return Frame(
            showsFilm: entrance == .intro && t < T.videoEnd,
            hallScale: hallScale(t), scrim: scrim, doorDim: doorDim,
            lockupOpacity: lockIn * (1 - lockOut), lockupShift: -12 * layout.u * lockOut,
            tiles: tiles, names: names,
            headingOpacity: headingP * (1 - out), headingRise: 16 * layout.u * (1 - headingP),
            manageOpacity: manageP * (1 - out),
            corners: corners, cornerArm: arm, cornerStroke: stroke, cornersOpacity: cornersOpacity,
            fade: selected == nil ? 0 : progress(t, Self.openedAt(s.selectedAt), Self.selectFade),
            pinPanelOpacity: panel, pinPanelRise: 12 * layout.u * (1 - pinOpen),
            interactive: t >= interactiveFrom && selected == nil)
    }
}
