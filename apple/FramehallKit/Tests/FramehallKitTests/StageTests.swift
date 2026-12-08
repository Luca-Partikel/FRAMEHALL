import Foundation
import Testing

@testable import FramehallKit

struct StageLayoutTests {
    @Test func tvMatchesTheSpecTable() {
        let layout = StageLayout(size: CGSize(width: 1920, height: 1080), count: 4, device: .tv)
        #expect(layout.tiles[0].size == CGSize(width: 250, height: 340))
        #expect(layout.tiles[0].minX == 160)
        #expect(abs(layout.tiles[1].minX - (160 + 250 + 48)) < 0.001)
        #expect(layout.door == CGRect(x: 968, y: 198, width: 186, height: 420))
        #expect(layout.metrics.tileArm == 32 && layout.metrics.tilePad == 14 && layout.metrics.focusScale == 1.08)
        #expect(layout.names[0].y == layout.tiles[0].maxY + 42)
    }

    @Test func phoneMatchesTheSpecTable() {
        let layout = StageLayout(size: CGSize(width: 390, height: 844), count: 4, device: .phone)
        #expect(layout.metrics.columns == 2)
        #expect(abs(layout.tiles[0].width - 160) < 0.001)
        #expect(abs(layout.tiles[0].height - 200) < 0.001)
        #expect(layout.tiles[2].minY > layout.tiles[0].maxY)
        #expect(layout.metrics.tileArm == 20 && layout.metrics.focusScale == 1.03)
    }

    @Test(arguments: [
        CGSize(width: 1376, height: 1032), CGSize(width: 1032, height: 1376), CGSize(width: 1210, height: 834),
        CGSize(width: 834, height: 1210), CGSize(width: 1180, height: 820), CGSize(width: 820, height: 1180),
    ])
    func iPadKeepsEveryProfileOnScreen(size: CGSize) {
        for count in 1...6 {
            let layout = StageLayout(size: size, count: count, device: .pad)
            for (tile, name) in zip(layout.tiles, layout.names) {
                #expect(tile.minX >= 0 && tile.maxX <= size.width, "\(size) \(count)")
                #expect(tile.minY >= 0 && name.y + layout.metrics.nameLine <= size.height, "\(size) \(count)")
            }
            #expect(layout.tiles[0].width >= 140, "iPad tiles stay large: \(size) \(count)")
            #expect(layout.pinPanel.width >= 300)
            #expect(layout.pinPanel.maxX <= size.width)
            // The whole keypad fits beside the profile, without running off the bottom.
            #expect(layout.pinPanel.minY >= 0 && layout.pinPanel.maxY <= size.height, "\(size) \(count)")
            #expect(Double(layout.pinPanel.height) >= StageLayout.pinContentHeight(device: .pad, metrics: layout.metrics))
            #expect(layout.pinPanel.minX > layout.pinSlot.maxX, "the keypad never covers the profile")
        }
    }

    @Test func theDoorwayFollowsTheStillLikeTheFilm() {
        // 4:3 iPad landscape: the 16:9 still fills by height and is cropped at the sides.
        let layout = StageLayout(size: CGSize(width: 1376, height: 1032), count: 3, device: .pad)
        #expect(layout.orientation == .landscape)
        #expect(abs(layout.cover.height - 1032) < 0.001)
        #expect(layout.door.midX > 1376 * 0.5 && layout.door.maxX < 1376)
        let portrait = StageLayout(size: CGSize(width: 1032, height: 1376), count: 3, device: .pad)
        #expect(portrait.still == .portrait)
        #expect(portrait.lockup.y + portrait.lockupHeight < portrait.door.minY, "the lockup sits above the doorway")
    }
}

struct StageTimelineTests {
    let layout = StageLayout(size: CGSize(width: 1920, height: 1080), count: 4, device: .tv)

    @Test func theCornersStartOnTheMarkFlyToTheDoorAndEndOnTheProfile() {
        let timeline = StageTimeline(layout: layout, entrance: .intro, reduceMotion: false)
        let state = StageTimeline.State()
        let t0 = StageTimeline.T.t0
        let start = timeline.frame(at: t0 - 1, state: state)
        #expect(start.corners == layout.mark)
        #expect(start.showsFilm == false && start.lockupOpacity == 1)
        let landed = timeline.frame(at: t0 + 800, state: state)
        #expect(abs(landed.corners.width - (layout.door.width + 36)) < 0.5)
        let settled = timeline.frame(at: t0 + 4000, state: state)
        #expect(settled.interactive)
        #expect(settled.hallScale == 1.12 && abs(settled.scrim - 0.9) < 1e-9)
        let focused = layout.tiles[0].scaledAroundCenter(1.08).inflated(by: 14)
        #expect(abs(settled.corners.minX - focused.minX) < 0.001 && abs(settled.corners.width - focused.width) < 0.001)
        #expect(settled.tiles.allSatisfy { $0.opacity == 1 && $0.doorLight < 1e-9 && $0.initialOpacity > 0.999 })
    }

    @Test func profilesComeOutOfTheDoorway() {
        let timeline = StageTimeline(layout: layout, entrance: .intro, reduceMotion: false)
        let leaving = timeline.frame(at: StageTimeline.T.t0 + 1150, state: .init())
        #expect(leaving.tiles[0].rect == timeline.door(at: StageTimeline.T.t0 + 1150))
        #expect(leaving.tiles[1].visible == false)
        #expect(leaving.tiles[0].doorLight == 1)
    }

    @Test func aPinEntryMovesTheProfileToTheFirstPlaceAndFadesTheOthers() {
        let timeline = StageTimeline(layout: layout, entrance: .picker, reduceMotion: false)
        var state = StageTimeline.State(focus: 2)
        state.pin = 2
        state.pinAt = 8000
        let open = timeline.frame(at: 9000, state: state)
        #expect(open.tiles[0].opacity == 0 && open.tiles[2].opacity == 1)
        let slot = layout.pinSlot.scaledAroundCenter(1.08)
        #expect(abs(open.tiles[2].rect.minX - slot.minX) < 0.001)
        #expect(open.pinPanelOpacity == 1 && open.headingOpacity == 0)
    }

    @Test func selectingOpensTheDoorToTheFullScreen() {
        let timeline = StageTimeline(layout: layout, entrance: .picker, reduceMotion: false)
        var state = StageTimeline.State(focus: 1)
        state.selection = 1
        state.selectedAt = 8000
        let opened = timeline.frame(at: StageTimeline.openedAt(8000), state: state)
        #expect(opened.tiles[1].rect == layout.bounds)
        #expect(opened.tiles[0].opacity == 0)
        #expect(opened.interactive == false)
        #expect(timeline.frame(at: StageTimeline.openedAt(8000) + 480, state: state).fade == 1)
    }

    @Test func reduceMotionCrossFadesWithoutTravel() {
        let timeline = StageTimeline(layout: layout, entrance: .picker, reduceMotion: true)
        let frame = timeline.frame(at: timeline.startTime + 400, state: .init())
        #expect(frame.hallScale == 1)
        #expect(frame.tiles.allSatisfy { $0.rect.size == layout.tiles[0].scaledAroundCenter(1.08).size || $0.rect.size == layout.tiles[0].size })
        #expect(frame.corners == frame.tiles[0].rect.inflated(by: 14))
    }
}
