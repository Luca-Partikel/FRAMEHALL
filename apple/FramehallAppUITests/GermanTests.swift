import XCTest

/// The app on a device set to German: the screens speak German (with "du"), and numbers,
/// dates and durations are written the German way.
final class GermanTests: XCTestCase {
    private var app: XCUIApplication!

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
        let anna = app.buttons.matching(NSPredicate(format: "label == %@", "Anna")).firstMatch
        XCTAssertTrue(anna.waitForExistence(timeout: 10))
        Thread.sleep(forTimeInterval: 1.5)
        attach("Wer schaut gerade")
        anna.tap()

        XCTAssertTrue(app.buttons["Profil: Anna"].waitForExistence(timeout: 10), "the top bar names the profile")
        XCTAssertTrue(app.staticTexts["Weiterschauen"].waitForExistence(timeout: 10), "the rows have German titles")
        attach("Startseite")

        tab("Downloads").tap()
        attach("Downloads")

        tab("Bibliothek").tap()
        attach("Bibliothek")

        tab("Start").tap()
        app.buttons["Profil: Anna"].tap()
        let settings = app.buttons["Einstellungen"].firstMatch
        XCTAssertTrue(settings.waitForExistence(timeout: 5), "the profile menu opens the settings")
        settings.tap()
        XCTAssertTrue(app.staticTexts["Wiedergabe"].waitForExistence(timeout: 5), "the settings are German")
        attach("Einstellungen")
        app.buttons["Fertig"].firstMatch.tap()

        // A cover in the library opens the title's page, on iPhone and iPad alike.
        tab("Bibliothek").tap()
        let cover = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "The Quiet Archive")).firstMatch
        XCTAssertTrue(cover.waitForExistence(timeout: 10), "the library shows the demo title")
        var swipes = 0
        while !cover.isHittable, swipes < 4 {
            app.swipeUp()
            swipes += 1
        }
        cover.tap()
        let facts = NSPredicate(format: "label CONTAINS %@ OR label CONTAINS %@ OR label CONTAINS %@", "FSK", " Min.", "Staffel")
        XCTAssertTrue(
            app.staticTexts.matching(facts).firstMatch.waitForExistence(timeout: 10),
            "ratings, lengths and seasons are written the German way")
        attach("Titelseite")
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
