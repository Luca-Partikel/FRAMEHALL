import Foundation
import Testing
@testable import FramehallKit

struct RFC3339Tests {
    @Test func parsesUTCWithAndWithoutFraction() throws {
        let plain = try #require(RFC3339.date(from: "2026-12-08T09:30:00Z"))
        #expect(plain.timeIntervalSince1970 == 1_796_722_200)
        let micro = try #require(RFC3339.date(from: "2026-12-08T09:30:00.123456Z"))
        #expect(abs(micro.timeIntervalSince(plain) - 0.123456) < 0.000_001)
    }

    @Test func appliesNumericOffsets() throws {
        let berlin = try #require(RFC3339.date(from: "2026-12-08T10:30:00+01:00"))
        let utc = try #require(RFC3339.date(from: "2026-12-08T09:30:00+00:00"))
        #expect(berlin == utc)
    }

    @Test(arguments: [
        "", "2026-12-08", "2026-12-08T09:30:00", "2026-13-01T00:00:00Z", "2026-02-30T00:00:00Z",
        "2026-12-08T09:30:00.Z", "2026-12-08T09:30:00Zjunk", "2026-12-08T09:30:00+0100",
    ])
    func rejectsMalformedTimestamps(_ text: String) {
        #expect(RFC3339.date(from: text) == nil)
    }

    @Test func formatsInUTC() throws {
        let date = try #require(RFC3339.date(from: "2026-12-08T10:30:05+01:00"))
        #expect(RFC3339.string(from: date) == "2026-12-08T09:30:05Z")
    }
}
