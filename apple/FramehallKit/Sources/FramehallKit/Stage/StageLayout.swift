import Foundation

#if canImport(CoreGraphics)
    import CoreGraphics
#endif

/// Where everything in the hall scene sits for one screen size: the intro's last frame,
/// its doorway, the lockup and the profile tiles. TV and phone follow the motion spec's
/// tables exactly; iPad (and other wide windows) uses the TV composition scaled to fit,
/// and a three-column grid when the window is taller than wide.
public struct StageLayout: Sendable, Equatable {
    public enum Device: Sendable, Equatable {
        case tv
        /// iPhone, and any window narrower than 600 pt.
        case phone
        /// iPad windows 600 pt and wider.
        case pad

        /// The layout for a window on iPhone or iPad, from its size alone.
        public static func touch(for size: CGSize) -> Device {
            min(size.width, size.height) >= 600 ? .pad : .phone
        }
    }

    public enum Orientation: Sendable, Equatable {
        case landscape, portrait
    }

    /// One of the intro's last frames, with its doorway opening in image pixels.
    public struct Still: Sendable, Equatable {
        public var size: CGSize
        public var door: CGRect

        public static let landscape = Still(
            size: CGSize(width: 1920, height: 1080), door: CGRect(x: 968, y: 198, width: 186, height: 420))
        public static let portrait = Still(
            size: CGSize(width: 1080, height: 1920), door: CGRect(x: 548, y: 662, width: 186, height: 484))
    }

    /// Sizes in points, already scaled for the screen.
    public struct Metrics: Sendable, Equatable {
        public var tile: CGSize
        public var gap: Double
        public var left: Double
        public var headSize: Double
        public var headGap: Double
        public var nameGap: Double
        public var nameSize: Double
        public var nameLine: Double
        public var manageGap: Double
        public var manageSize: Double
        public var managePadding: (vertical: Double, horizontal: Double)
        public var columns: Int
        public var rowGap: Double
        public var radius: Double
        public var doorArm: Double
        public var tileArm: Double
        public var focusScale: Double
        public var stroke: Double
        public var doorPad: Double
        public var flyPad: Double
        public var tilePad: Double
        public var mark: Double
        public var markGap: Double
        public var word: Double
        public var tag: Double
        public var tagGap: Double
        public var lockLeft: Double
        /// Centre of the lockup from the top; nil centres it vertically.
        public var lockCentre: Double?

        public static func == (a: Metrics, b: Metrics) -> Bool {
            a.tile == b.tile && a.gap == b.gap && a.left == b.left && a.columns == b.columns && a.headSize == b.headSize
                && a.tileArm == b.tileArm && a.mark == b.mark && a.lockLeft == b.lockLeft
        }
    }

    public var size: CGSize
    public var device: Device
    public var orientation: Orientation
    public var still: Still
    /// Scale from the spec's reference screen.
    public var u: Double
    public var metrics: Metrics
    /// The still, aspect-filled and centred like the intro film.
    public var cover: CGRect
    /// The doorway in view coordinates before the hall pushes in.
    public var door: CGRect
    public var tiles: [CGRect]
    /// Top-left of each name.
    public var names: [CGPoint]
    /// Top-left of the heading.
    public var heading: CGPoint
    /// Bottom-right corner of the actions ("Manage profiles", "Sign out"), which sit in the
    /// screen's lower right corner, away from the profiles.
    public var actions: CGPoint
    /// Top-left of the lockup (mark, word, tagline) and its height.
    public var lockup: CGPoint
    public var lockupHeight: Double
    /// The mark's corners (14 to 50 of its 64-unit box) in view coordinates.
    public var mark: CGRect
    public var markArm: Double
    public var markStroke: Double
    /// Where the chosen profile waits while its PIN is entered, and the PIN entry beside it.
    public var pinSlot: CGRect
    public var pinPanel: CGRect

    public var doorCentre: CGPoint { CGPoint(x: door.midX, y: door.midY) }
    public var bounds: CGRect { CGRect(origin: .zero, size: size) }

    /// - Parameters:
    ///   - count: number of profiles (at least one place is laid out).
    ///   - safeTop/safeBottom/safeLeading: the window's safe area, kept clear of content.
    public init(
        size: CGSize, count: Int, device: Device, safeTop: Double = 0, safeBottom: Double = 0, safeLeading: Double = 0
    ) {
        let width = Double(size.width)
        let height = Double(size.height)
        let n = max(1, count)
        self.size = size
        self.device = device
        orientation = height > width ? .portrait : .landscape
        still = orientation == .portrait ? .portrait : .landscape

        let scale = max(width / Double(still.size.width), height / Double(still.size.height))
        cover = CGRect(
            x: (width - Double(still.size.width) * scale) / 2, y: (height - Double(still.size.height) * scale) / 2,
            width: Double(still.size.width) * scale, height: Double(still.size.height) * scale)
        door = CGRect(
            x: Double(cover.minX) + Double(still.door.minX) * scale, y: Double(cover.minY) + Double(still.door.minY) * scale,
            width: Double(still.door.width) * scale, height: Double(still.door.height) * scale)

        var m: Metrics
        var topInset = safeTop
        var bottomInset = safeBottom
        switch (device, orientation) {
        case (.phone, .portrait):
            // The spec's phone table: two columns in a 390 pt column.
            u = min(width / 390, height / 844)
            let column = (width - 390 * u) / 2
            let gutter = 24 * u
            let gap = 22 * u
            let tileWidth = (390 * u - 2 * gutter - gap) / 2
            m = Metrics(
                tile: CGSize(width: tileWidth, height: tileWidth * 1.25), gap: gap, left: column + gutter,
                headSize: 36 * u, headGap: 30 * u, nameGap: 22 * u, nameSize: 17 * u, nameLine: 22 * u,
                manageGap: 30 * u, manageSize: 15 * u, managePadding: (12 * u, 18 * u), columns: 2, rowGap: 26 * u,
                radius: 6 * u, doorArm: 18 * u, tileArm: 20 * u, focusScale: 1.03, stroke: 3 * u, doorPad: 4 * u,
                flyPad: 10 * u, tilePad: 7 * u, mark: 32 * u, markGap: 9 * u, word: 20 * u, tag: 13 * u,
                tagGap: 9 * u, lockLeft: column + 28 * u, lockCentre: 0.12 * height)
            if safeTop == 0 && safeBottom == 0 {
                topInset = 59 * u
                bottomInset = 34 * u
            }
        case (.pad, .portrait):
            // Taller than wide on iPad: the TV composition in up to three columns.
            u = min(width / 1000, height / 1400)
            let columns = min(n, 3)
            let left = 88 * u
            let gap = 40 * u
            let tileWidth = min(250 * u, (width - 2 * left - Double(columns - 1) * gap) / Double(columns))
            m = Self.wide(u: u, tile: CGSize(width: tileWidth, height: tileWidth * 1.36), gap: gap, left: left)
            m.columns = columns
            m.rowGap = 48 * u
            m.focusScale = 1.04
            m.lockCentre = 0.16 * height
        default:
            // TV, iPad and phones held sideways: the spec's TV table, scaled.
            switch device {
            case .tv: u = min(width / 1920, height / 1080)
            case .pad: u = min(width / 1600, height / 1000)
            case .phone: u = min(width / 1300, height / 760)
            }
            m = Self.wide(u: u, tile: CGSize(width: 250 * u, height: 340 * u), gap: 48 * u, left: 160 * u)
            m.columns = n
            if device != .tv {
                m.focusScale = device == .pad ? 1.05 : 1.03
                m.left = max(m.left, safeLeading + 24 * u)
            }
            // Too many profiles for one row: narrow the tiles down to 72 %, then wrap.
            let room = width - m.left - 0.6 * m.left
            let needed = Double(n) * Double(m.tile.width) + Double(n - 1) * m.gap
            if needed > room {
                let shrink = max(0.72, (room - Double(n - 1) * m.gap * 0.72) / (Double(n) * Double(m.tile.width)))
                m.tile = CGSize(width: Double(m.tile.width) * shrink, height: Double(m.tile.height) * shrink)
                m.gap *= min(1, shrink)
                let perRow = Int((room + m.gap) / (Double(m.tile.width) + m.gap))
                m.columns = max(1, min(n, perRow))
                m.rowGap = 40 * u
            }
        }
        metrics = m

        // The block (heading, tiles, names) is left-aligned and centred vertically, clear of
        // the actions in the lower right corner.
        let rows = Int(ceil(Double(n) / Double(m.columns)))
        let rowHeight = Double(m.tile.height) + m.nameGap + m.nameLine
        let gridHeight = Double(rows) * rowHeight + Double(rows - 1) * m.rowGap
        let actionsHeight = m.manageSize * 1.2 + 2 * m.managePadding.vertical
        let actionsMargin = max(bottomInset, device == .tv ? 0 : 24 * u) + m.manageGap * 0.5
        let blockHeight = m.headSize + m.headGap + gridHeight
        let reserve = device == .phone ? actionsHeight + actionsMargin : 0
        let top = topInset + max(0, (height - topInset - bottomInset - reserve - blockHeight) / 2)
        let gridTop = top + m.headSize + m.headGap
        var tiles: [CGRect] = []
        var names: [CGPoint] = []
        for index in 0..<n {
            let column = index % m.columns
            let row = index / m.columns
            let x = m.left + Double(column) * (Double(m.tile.width) + m.gap)
            let y = gridTop + Double(row) * (rowHeight + m.rowGap)
            tiles.append(CGRect(x: x, y: y, width: m.tile.width, height: m.tile.height))
            names.append(CGPoint(x: x, y: y + Double(m.tile.height) + m.nameGap))
        }
        self.tiles = tiles
        self.names = names
        heading = CGPoint(x: m.left, y: top)
        let trailing = device == .phone ? m.left : max(m.left * 0.6, 24 * u)
        actions = CGPoint(x: width - trailing, y: height - actionsMargin)

        // The lockup: mark, then the word with the tagline under it (CSS grid in the spec).
        let firstRow = max(m.mark, m.word)
        let lockHeight = firstRow + m.tagGap + m.tag * 1.3
        lockupHeight = lockHeight
        let lockTop = m.lockCentre.map { $0 - lockHeight / 2 } ?? (height - lockHeight) / 2
        lockup = CGPoint(x: m.lockLeft, y: lockTop)
        let markTop = lockTop + (firstRow - m.mark) / 2
        mark = CGRect(x: m.lockLeft + m.mark * 14 / 64, y: markTop + m.mark * 14 / 64, width: m.mark * 36 / 64, height: m.mark * 36 / 64)
        markArm = m.mark * 10 / 64
        markStroke = m.mark * 4 / 64

        // PIN entry: the profile moves to the first place, the entry goes beside it when
        // there is room, else under it.
        pinSlot = tiles[0]
        let besideX = Double(pinSlot.maxX) + 2 * m.gap + m.tilePad
        let besideWidth = width - besideX - m.left * 0.6
        if besideWidth >= 300 {
            // Centred on the profile, moved up when the keypad would run past the bottom.
            let panelHeight = max(Double(pinSlot.height), Self.pinContentHeight(device: device, metrics: m))
            let lowest = height - bottomInset - 16 - panelHeight
            let panelTop = max(topInset + 16, min(Double(pinSlot.midY) - panelHeight / 2, lowest))
            pinPanel = CGRect(x: besideX, y: panelTop, width: min(besideWidth, 640 * max(u, 0.75)), height: panelHeight)
        } else {
            let panelTop = Double(pinSlot.maxY) + m.nameGap + m.nameLine + m.tilePad
            pinPanel = CGRect(
                x: m.left, y: panelTop, width: width - 2 * m.left, height: max(0, height - bottomInset - panelTop))
        }
    }

    /// Height of the PIN entry (title, hint, dots, four rows of keys, "Back to profiles"),
    /// with the sizes `PinEntryPanel` uses.
    static func pinContentHeight(device: Device, metrics m: Metrics) -> Double {
        let key: Double = switch device {
        case .tv: 84
        case .pad: 64
        case .phone: 50
        }
        let spacing = device == .phone ? 8 : max(12, m.gap * 0.4)
        let stack = device == .phone ? 14 : max(18, m.gap * 0.5)
        let title = max(22, m.headSize * 0.62) * 1.3
        let hint = max(15, m.nameSize * 0.82) * 1.4
        let dots = (device == .tv ? 26.0 : (device == .pad ? 18.0 : 16.0)) * 1.6
        let keys = 4 * key + 3 * spacing
        return title + 6 + hint + stack + dots + 1.5 * spacing + keys + 1.5 * spacing + 0.8 * key
    }

    /// The spec's TV table scaled by `u`, with the tile and spacing given.
    static func wide(u: Double, tile: CGSize, gap: Double, left: Double) -> Metrics {
        Metrics(
            tile: tile, gap: gap, left: left, headSize: 72 * u, headGap: 60 * u, nameGap: 42 * u * Double(tile.height) / (340 * u),
            nameSize: 30 * u, nameLine: 36 * u, manageGap: 68 * u, manageSize: 22 * u, managePadding: (13 * u, 22 * u),
            columns: Int.max, rowGap: 0, radius: 6 * u, doorArm: 34 * u, tileArm: 32 * u, focusScale: 1.08, stroke: 4 * u,
            doorPad: 6 * u, flyPad: 18 * u, tilePad: 14 * u, mark: 84 * u, markGap: 23 * u, word: 52 * u, tag: 30 * u,
            tagGap: 24 * u, lockLeft: 134 * u, lockCentre: nil)
    }
}
