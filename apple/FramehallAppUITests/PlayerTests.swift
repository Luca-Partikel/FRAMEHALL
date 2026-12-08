import XCTest

/// The film player on iPhone and iPad: the system player opens full screen with its own
/// close button (and no second one of the app's), stays open when the device turns, and its
/// close button brings back the title's page.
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
    func testThePlayerStaysOpenWhenTheDeviceTurnsAndClosesWithItsOwnButton() throws {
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
        let play = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Play")).firstMatch
        XCTAssertTrue(play.waitForExistence(timeout: 10), "the title's page offers Play")
        attach("Title page")
        play.tap()

        XCTAssertTrue(closeButton().waitForExistence(timeout: 20), "the system player shows its close button")
        Thread.sleep(forTimeInterval: 1)
        attach("Player")
        XCTAssertEqual(closeButtons().count, 1, "one close button: the system player's")
        XCTAssertFalse(app.buttons["Audio"].exists, "no audio button of the app's beside the system menu")

        XCUIDevice.shared.orientation = .landscapeLeft
        Thread.sleep(forTimeInterval: 2)
        XCTAssertTrue(closeButton().waitForExistence(timeout: 10), "the player is still open after turning")
        attach("Player, turned")

        closeButton().tap()
        XCTAssertTrue(play.waitForExistence(timeout: 10), "closing the player brings back the title's page")
        attach("Title page again")
    }

    /// The system player hides its controls while a film plays: a tap shows them.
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
