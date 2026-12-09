import XCTest

/// The film player on iPhone and iPad: the app's own player fills the screen with one close
/// button, ±10 seconds and the time line, stays open when the device turns, and the close
/// button brings back the title's page.
final class PlayerTests: XCTestCase {
    private var app: XCUIApplication!

    @MainActor
    override func setUp() async throws {
        continueAfterFailure = false
        XCUIDevice.shared.orientation = .portrait
        app = XCUIApplication()
        app.launchArguments = ["-demo-signed-in", "-skip-intro", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launch()
    }

    @MainActor
    override func tearDown() async throws {
        XCUIDevice.shared.orientation = .portrait
    }

    @MainActor
    func testThePlayerStaysOpenWhenTheDeviceTurnsAndClosesWithOneButton() throws {
        let anna = app.buttons.matching(NSPredicate(format: "label == %@", "Anna")).firstMatch
        XCTAssertTrue(anna.waitForExistence(timeout: 10))
        Thread.sleep(forTimeInterval: 1.5)
        anna.tap()

        tab("Library").tap()
        let cover = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "The Quiet Archive")).firstMatch
        XCTAssertTrue(cover.waitForExistence(timeout: 10), "the library shows the demo title")
        var swipes = 0
        while !cover.isHittable, swipes < 4 {
            app.swipeUp()
            swipes += 1
        }
        cover.tap()
        // The demo profile has started this title before, so its page may offer Resume.
        let play = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@ OR label BEGINSWITH %@", "Play", "Resume"))
            .firstMatch
        XCTAssertTrue(play.waitForExistence(timeout: 10), "the title's page offers Play or Resume")
        attach("Title page")
        play.tap()

        XCTAssertTrue(closeButton().waitForExistence(timeout: 20), "the player shows its close button")
        showControls()
        attach("Player")
        XCTAssertEqual(closeButtons().count, 1, "one close button")
        XCTAssertTrue(app.buttons["Back 10 seconds"].exists, "the player jumps back 10 seconds")
        XCTAssertTrue(app.buttons["Forward 10 seconds"].exists, "the player jumps forward 10 seconds")
        XCTAssertTrue(app.descendants(matching: .any)["Playback position"].exists, "the player shows its time line")

        XCUIDevice.shared.orientation = .landscapeLeft
        Thread.sleep(forTimeInterval: 2)
        XCTAssertTrue(closeButton().waitForExistence(timeout: 10), "the player is still open after turning")
        attach("Player, turned")

        closeButton().tap()
        XCTAssertTrue(play.waitForExistence(timeout: 10), "closing the player brings back the title's page")
        attach("Title page again")
    }

    /// The controls hide by themselves while the film plays; a tap shows them again.
    @MainActor
    private func showControls() {
        let forward = app.buttons["Forward 10 seconds"]
        if !forward.exists {
            app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        }
        XCTAssertTrue(forward.waitForExistence(timeout: 3), "a tap shows the player's controls")
    }

    /// The close button shows with the controls; if it is hidden, a tap shows them.
    @MainActor
    private func closeButton() -> XCUIElement {
        let button = closeButtons().firstMatch
        if !button.exists {
            app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        }
        return button
    }

    @MainActor
    private func closeButtons() -> XCUIElementQuery {
        app.buttons.matching(NSPredicate(format: "label == %@ OR label == %@", "Close", "Done"))
    }

    @MainActor
    private func tab(_ name: String) -> XCUIElement {
        let button = app.buttons.matching(NSPredicate(format: "label == %@ OR label ENDSWITH %@", name, ", \(name)")).firstMatch
        XCTAssertTrue(button.waitForExistence(timeout: 5), "the \(name) tab exists")
        return button
    }

    @MainActor
    private func attach(_ name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}
