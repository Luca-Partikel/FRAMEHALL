import XCTest

/// Profile pictures against the demo server, where Anna and Max start with one.
final class ProfilePictureTests: XCTestCase {
    private var app: XCUIApplication!

    @MainActor
    override func setUp() async throws {
        continueAfterFailure = false
        app = XCUIApplication()
        // English whatever the simulator speaks: the test finds controls by their English names.
        app.launchArguments = ["-demo-signed-in", "-demo-pictures", "-skip-intro", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launch()
    }

    @MainActor
    func testAPictureShowsAndCanBeRemovedInSettings() throws {
        let anna = app.buttons.matching(NSPredicate(format: "label == %@", "Anna")).firstMatch
        XCTAssertTrue(anna.waitForExistence(timeout: 10), "profile picker shows the account's profiles")
        Thread.sleep(forTimeInterval: 1.5)
        attach("Profiles with pictures")
        anna.tap()

        let profile = app.buttons["Profile: Anna"]
        XCTAssertTrue(profile.waitForExistence(timeout: 10))
        profile.tap()
        app.buttons["Settings"].firstMatch.tap()

        let change = app.buttons["Change picture"].firstMatch
        XCTAssertTrue(change.waitForExistence(timeout: 5), "a profile with a picture offers to change it")
        let remove = app.buttons["Remove picture"].firstMatch
        XCTAssertTrue(remove.exists)
        attach("Settings with picture")

        remove.tap()
        XCTAssertTrue(app.buttons["Choose picture"].firstMatch.waitForExistence(timeout: 5), "without one, it offers to choose one")
        XCTAssertFalse(app.buttons["Remove picture"].exists)
        attach("Settings without picture")
    }

    @MainActor
    private func attach(_ name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}
