import XCTest

/// The Apple TV app on an Apple TV set to German.
final class TVGermanTests: XCTestCase {
    private var app: XCUIApplication!
    @MainActor private var remote: XCUIRemote { .shared }

    @MainActor
    override func setUp() async throws {
        continueAfterFailure = false
        app = XCUIApplication()
        app.launchArguments = ["-demo-signed-in", "-skip-intro", "-AppleLanguages", "(de)", "-AppleLocale", "de_DE"]
        app.launch()
    }

    @MainActor
    func testTheScreensSpeakGerman() throws {
        XCTAssertTrue(app.staticTexts["Wer schaut gerade?"].waitForExistence(timeout: 10), "the hall asks who is watching")
        // Focus starts on the first profile, Anna, once the tiles have come out of the doorway.
        Thread.sleep(forTimeInterval: 2)
        attach("Wer schaut gerade")
        remote.press(.select)

        XCTAssertTrue(app.staticTexts["Weiterschauen"].waitForExistence(timeout: 10), "the rows have German titles")
        attach("Startseite")
    }

    @MainActor
    private func attach(_ name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}
