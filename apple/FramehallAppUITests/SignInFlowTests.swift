import XCTest

/// The way into the app, end to end against the in-process demo server (debug builds only):
/// connect, sign in, choose a profile with a PIN, sign out again.
final class SignInFlowTests: XCTestCase {
    private var app: XCUIApplication!

    @MainActor
    override func setUp() async throws {
        continueAfterFailure = false
        app = XCUIApplication()
        // English whatever the simulator speaks: the test finds controls by their English names.
        app.launchArguments = ["-demo-core", "-skip-intro", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launch()
    }

    @MainActor
    func testSignInAndOpenAProfileWithItsPIN() throws {
        connectAndSignIn()

        let kids = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Kids")).firstMatch
        XCTAssertTrue(kids.waitForExistence(timeout: 10), "profile picker shows the account's profiles")
        attach("Profiles")
        kids.tap()

        XCTAssertTrue(app.buttons["2"].waitForExistence(timeout: 5), "the PIN entry opens beside the profile")
        // The fourth digit checks the PIN; there is no OK key.
        enterPIN("2468")

        XCTAssertTrue(app.buttons["Profile: Kids"].waitForExistence(timeout: 10), "the top bar shows the profile")
        XCTAssertTrue(app.staticTexts["Next up"].waitForExistence(timeout: 10), "home shows the profile's rows")
        attach("Home")
    }

    @MainActor
    func testAWrongPINKeepsTheProfileClosed() throws {
        connectAndSignIn()

        let max = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Max")).firstMatch
        XCTAssertTrue(max.waitForExistence(timeout: 10))
        max.tap()
        XCTAssertTrue(app.buttons["0"].waitForExistence(timeout: 5))
        enterPIN("0000")

        XCTAssertTrue(app.staticTexts["That PIN isn't right. Try again."].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Profile: Max"].exists)
        attach("Wrong PIN")
    }

    @MainActor
    func testSignOutReturnsToSignIn() throws {
        connectAndSignIn()

        let anna = app.buttons.matching(NSPredicate(format: "label == %@", "Anna")).firstMatch
        XCTAssertTrue(anna.waitForExistence(timeout: 10))
        anna.tap()
        let profile = app.buttons["Profile: Anna"]
        XCTAssertTrue(profile.waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["Continue watching"].waitForExistence(timeout: 10))
        attach("Home")

        // Settings sit behind the profile picture.
        profile.tap()
        app.buttons["Settings"].firstMatch.tap()
        // Sign out is the last row of Settings: on a phone the list builds it once it scrolls in.
        let settings = app.collectionViews.firstMatch
        XCTAssertTrue(settings.waitForExistence(timeout: 5))
        let signOut = app.buttons["Sign out"].firstMatch
        for _ in 0..<5 where !signOut.isHittable {
            settings.swipeUp()
        }
        XCTAssertTrue(signOut.waitForExistence(timeout: 5))
        attach("Settings")
        signOut.tap()
        let confirm = app.sheets.buttons["Sign out"].exists ? app.sheets.buttons["Sign out"] : app.buttons.matching(identifier: "Sign out").element(boundBy: 1)
        confirm.tap()

        XCTAssertTrue(app.secureTextFields["Password"].waitForExistence(timeout: 10), "back on the sign-in screen")
    }

    @MainActor
    private func connectAndSignIn() {
        let address = app.textFields["Server address"]
        XCTAssertTrue(address.waitForExistence(timeout: 10), "first launch asks for a server")
        attach("Connect")
        address.tap()
        waitForKeyboard()
        address.typeText("demo.framehall.test")
        tapWhenSettled(app.buttons["Continue"])

        let username = app.textFields["Username"]
        XCTAssertTrue(username.waitForExistence(timeout: 10), "a FRAMEHALL server leads to sign-in")
        username.tap()
        waitForKeyboard()
        username.typeText("anna")
        let password = app.secureTextFields["Password"]
        tapWhenSettled(password)
        password.typeText("amethyst-hall-2026")
        attach("Sign in")
        tapWhenSettled(app.buttons["Sign in"])
        dismissSavePasswordPrompt()
    }

    /// On iPad the keyboard is still sliding in right after the tap; typing into it then
    /// hides and shows it again, which moves the form under the next tap.
    @MainActor
    private func waitForKeyboard() {
        _ = app.keyboards.firstMatch.waitForExistence(timeout: 3)
        Thread.sleep(forTimeInterval: 0.6)
    }

    /// On iPad the keyboard can also hide and come back right after typing, moving the form:
    /// tap once the element has stayed in place for a moment.
    @MainActor
    private func tapWhenSettled(_ element: XCUIElement) {
        XCTAssertTrue(element.waitForExistence(timeout: 5))
        var last = element.frame
        var still = 0
        for _ in 0..<16 where still < 2 {
            Thread.sleep(forTimeInterval: 0.25)
            let now = element.frame
            still = now == last ? still + 1 : 0
            last = now
        }
        element.tap()
    }

    /// A few seconds after a sign-in the system offers to save the password, over whatever is
    /// on screen, and swallows taps until it is answered. The tests don't keep the password.
    @MainActor
    private func dismissSavePasswordPrompt() {
        let notNow = app.buttons["Not Now"]
        guard notNow.waitForExistence(timeout: 12) else { return }
        // It can still be sliding in when it first appears: tap until it has gone.
        for _ in 0..<3 where notNow.exists {
            notNow.tap()
            _ = notNow.waitForNonExistence(timeout: 2)
        }
        XCTAssertFalse(notNow.exists, "the save-password prompt closes")
    }

    @MainActor
    private func enterPIN(_ digits: String) {
        for digit in digits {
            app.buttons[String(digit)].tap()
        }
    }

    @MainActor
    private func attach(_ name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}
