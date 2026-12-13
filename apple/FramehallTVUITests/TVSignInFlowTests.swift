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
        openThePIN(of: "Kids")
        for digit in ["2", "4", "6", "8"] {
            focus(app.buttons[digit])
            remote.press(.select)
        }
        // The fourth digit checks the PIN; there is no OK key.
        attach("PIN pad")

        XCTAssertTrue(app.staticTexts["Next up"].waitForExistence(timeout: 10), "home shows the profile's rows")
        attach("Home")
    }

    /// Left and right reach every column of the keypad, the first one (1, 4, 7) included,
    /// from the middle and from the last column.
    @MainActor
    func testTheRemoteReachesEveryColumnOfThePINPad() throws {
        openThePIN(of: "Kids")
        walkEveryColumn()
    }

    /// The same with a profile beside the keypad: Max's PIN leaves Kids in the second place,
    /// under the keypad's first column, as on an Apple TV whose first profile has a PIN.
    @MainActor
    func testTheRemoteReachesEveryColumnOfThePINPadBesideAnotherProfile() throws {
        openThePIN(of: "Max")
        walkEveryColumn()
    }

    /// Walks the keypad with the remote and checks where each press lands.
    @MainActor
    private func walkEveryColumn() {
        continueAfterFailure = true
        XCTAssertEqual(focusedLabel, "1", "the PIN pad starts on 1")
        let steps: [(XCUIRemote.Button, String)] = [
            (.right, "2"), (.left, "1"), (.right, "2"), (.right, "3"), (.left, "2"), (.left, "1"),
            (.down, "4"), (.right, "5"), (.left, "4"), (.right, "5"), (.right, "6"), (.left, "5"), (.left, "4"),
            (.down, "7"), (.right, "8"), (.left, "7"), (.right, "8"), (.right, "9"), (.left, "8"), (.left, "7"),
            (.up, "4"), (.up, "1"),
        ]
        for (number, (press, expected)) in steps.enumerated() {
            remote.press(press)
            Thread.sleep(forTimeInterval: 0.5)
            let landed = focusedLabel
            if landed != expected { attach("Step \(number + 1) lands on \(landed ?? "nothing")") }
            XCTAssertEqual(landed, expected, "step \(number + 1): \(press) should land on \(expected)")
        }
    }

    /// Signs in to the demo server and opens the PIN pad of `profile`: Kids (PIN 2468) or Max.
    @MainActor
    private func openThePIN(of profile: String) {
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

        let order = ["Anna", "Kids", "Max"]
        let tile = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", profile)).firstMatch
        XCTAssertTrue(tile.waitForExistence(timeout: 10), "Who's watching? lists the profiles")
        // The picker draws its own focus (the corners and a larger tile) and the system doesn't
        // report which tile has it, so step from the first profile once the tiles have come out
        // of the doorway: Anna, Kids, Max.
        XCTAssertTrue(app.staticTexts["Who's watching?"].waitForExistence(timeout: 5))
        Thread.sleep(forTimeInterval: 2)
        attach("Who's watching")
        for _ in 0..<(order.firstIndex(of: profile) ?? 0) {
            remote.press(.right)
            Thread.sleep(forTimeInterval: 0.3)
        }
        remote.press(.select)

        let two = app.buttons["2"]
        XCTAssertTrue(two.waitForExistence(timeout: 5), "the PIN pad opens")
        XCTAssertTrue(app.staticTexts["PIN for \(profile)"].exists, "the PIN pad is for \(profile)")
        // The panel slides in beside the profile.
        Thread.sleep(forTimeInterval: 1)
    }

    /// The label of the element with focus, nil when none has it.
    @MainActor
    private var focusedLabel: String? {
        let focused = app.descendants(matching: .any).element(matching: NSPredicate(format: "hasFocus == true"))
        return focused.exists ? focused.label : nil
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
