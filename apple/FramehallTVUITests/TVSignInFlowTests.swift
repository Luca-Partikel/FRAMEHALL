import XCTest

/// The Apple TV way in, driven with the remote against the in-process demo server.
final class TVSignInFlowTests: XCTestCase {
    private var app: XCUIApplication!
    @MainActor private var remote: XCUIRemote { .shared }

    @MainActor
    override func setUp() async throws {
        continueAfterFailure = false
        app = XCUIApplication()
        // English whatever the simulator speaks: the test finds controls by their English names.
        app.launchArguments = ["-demo-core", "-skip-intro", "-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        app.launch()
    }

    @MainActor
    func testSignInWithTheRemoteAndEnterAPIN() throws {
        let address = app.textFields["Server address"]
        XCTAssertTrue(address.waitForExistence(timeout: 10))
        attach("Connect")
        type("demo.framehall.test", into: address)
        focus(app.buttons["Continue"])
        remote.press(.select)

        let username = app.textFields["Username"]
        XCTAssertTrue(username.waitForExistence(timeout: 10))
        type("anna", into: username)
        type("amethyst-hall-2026", into: app.secureTextFields["Password"])
        attach("Sign in")
        focus(app.buttons["Sign in"])
        remote.press(.select)

        let kids = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Kids")).firstMatch
        XCTAssertTrue(kids.waitForExistence(timeout: 10), "Who's watching? lists the profiles")
        // The picker draws its own focus (the corners and a larger tile) and the system doesn't
        // report which tile has it, so step from the first profile once the tiles have come out
        // of the doorway: Anna, then Kids.
        XCTAssertTrue(app.staticTexts["Who's watching?"].waitForExistence(timeout: 5))
        Thread.sleep(forTimeInterval: 2)
        attach("Who's watching")
        remote.press(.right)
        remote.press(.select)

        let two = app.buttons["2"]
        XCTAssertTrue(two.waitForExistence(timeout: 5), "the PIN pad opens")
        XCTAssertTrue(app.staticTexts["PIN for Kids"].exists, "the PIN pad is for Kids")
        for digit in ["2", "4", "6", "8"] {
            focus(app.buttons[digit])
            remote.press(.select)
        }
        // The fourth digit checks the PIN; there is no OK key.
        attach("PIN pad")

        XCTAssertTrue(app.staticTexts["Next up"].waitForExistence(timeout: 10), "home shows the profile's rows")
        attach("Home")
    }

    /// Moves focus to `element` with the remote's arrows.
    @MainActor
    private func focus(_ element: XCUIElement, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertTrue(element.waitForExistence(timeout: 5), "\(element) exists", file: file, line: line)
        for _ in 0..<24 where !element.hasFocus {
            let target = element.frame
            guard let current = app.descendants(matching: .any).element(matching: NSPredicate(format: "hasFocus == true")).frameIfExists
            else {
                remote.press(.down)
                continue
            }
            if target.minY >= current.maxY - 1 {
                remote.press(.down)
            } else if target.maxY <= current.minY + 1 {
                remote.press(.up)
            } else if target.minX >= current.maxX - 1 {
                remote.press(.right)
            } else {
                remote.press(.left)
            }
        }
        XCTAssertTrue(element.hasFocus, "\(element.label) has focus", file: file, line: line)
    }

    @MainActor
    private func type(_ text: String, into field: XCUIElement) {
        focus(field)
        remote.press(.select)
        app.typeText(text)
        remote.press(.menu)
    }

    @MainActor
    private func attach(_ name: String) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}

extension XCUIElement {
    fileprivate var frameIfExists: CGRect? { exists ? frame : nil }
}
