import Foundation
import Testing

@testable import FramehallKit

struct WordsTests {
    @Test func valuesFillTheirPlaces() {
        #expect(Words.fill("Same director: %@", ["Ilse Marten"]) == "Same director: Ilse Marten")
        #expect(Words.fill("%@%@ has another title here.", ["Heat", " (1995)"]) == "Heat (1995) has another title here.")
    }

    @Test func aTranslationCanReorderValues() {
        #expect(Words.fill("%2$@ vor %1$@", ["eins", "zwei"]) == "zwei vor eins")
        #expect(Words.fill("„%1$@“ (%2$@)", ["Heat", "1995"]) == "„Heat“ (1995)")
    }

    @Test func onlyValuePlaceholdersAreReplaced() {
        #expect(Words.fill("100 %% sure, %d %@", ["really"]) == "100 % sure, %d really")
        #expect(Words.fill("Ends in %", []) == "Ends in %")
        #expect(Words.fill("%@ and %@", ["one"]) == "one and ")
    }

    @Test func withoutATranslationTheEnglishTextIsUsed() {
        #expect(Words.text("Did you mean") == "Did you mean")
        #expect(Words.text("From the %@s", "1990") == "From the 1990s")
    }
}
