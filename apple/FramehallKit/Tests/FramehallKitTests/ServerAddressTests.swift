import Foundation
import Testing
@testable import FramehallKit

struct ServerAddressTests {
    @Test(arguments: [
        ("media.example.com", "https://media.example.com"),
        ("  Media.Example.com/  ", "https://media.example.com"),
        ("https://media.example.com:443/", "https://media.example.com"),
        ("https://media.example.com:8443", "https://media.example.com:8443"),
        ("https://example.com/framehall/", "https://example.com/framehall"),
        ("https://media.example.com/api/v1/", "https://media.example.com"),
        ("http://192.168.1.20:8000", "http://192.168.1.20:8000"),
        ("http://nas.local", "http://nas.local"),
        ("http://nas", "http://nas"),
        ("http://[fd12::1]:8000", "http://[fd12::1]:8000"),
        ("http://100.101.102.103", "http://100.101.102.103"),
        ("192.168.1.20", "https://192.168.1.20"),
    ])
    func normalises(_ input: String, _ expected: String) throws {
        #expect(try ServerAddress.parse(input).url.absoluteString == expected)
    }

    @Test(arguments: [
        ("", ServerAddress.ParseError.empty),
        ("ftp://media.example.com", .unsupportedScheme),
        ("https://anna:secret@media.example.com", .containsCredentials),
        ("https://media.example.com/?token=1", .containsQuery),
        ("http://media.example.com", .insecureOutsideLocalNetwork),
        ("http://8.8.8.8", .insecureOutsideLocalNetwork),
        ("http://172.32.0.1", .insecureOutsideLocalNetwork),
        ("http://[2001:db8::1]", .insecureOutsideLocalNetwork),
        ("http://media.home.arpa", .insecureOutsideLocalNetwork),
        ("https://300.1.1.1", .invalid),
        ("https://010.1.1.1", .invalid),
        ("media example.com", .invalid),
        ("https://-bad-.example.com", .invalid),
        ("https://media.example.com:70000", .invalid),
    ])
    func refuses(_ input: String, _ expected: ServerAddress.ParseError) {
        #expect(throws: expected) { try ServerAddress.parse(input) }
    }

    @Test func classifiesLocalNetworkHosts() {
        for host in ["10.0.0.5", "172.16.4.4", "172.31.255.255", "192.168.0.1", "169.254.1.1", "127.0.0.1",
            "100.64.0.1", "::1", "fe80::1", "fd00::5", "nas.local", "localhost", "nas"]
        {
            #expect(ServerAddress.isLocalNetworkHost(host), "\(host)")
        }
        for host in ["8.8.8.8", "172.15.0.1", "100.128.0.1", "2001:db8::1", "media.example.com", "nas.lan"] {
            #expect(!ServerAddress.isLocalNetworkHost(host), "\(host)")
        }
    }

    @Test func showsHTTPSWithoutSchemeAndKeepsHTTPVisible() throws {
        #expect(try ServerAddress.parse("media.example.com").description == "media.example.com")
        #expect(try ServerAddress.parse("http://192.168.1.2").description == "http://192.168.1.2")
    }

    @Test func buildsAPIURLsUnderThePathPrefix() throws {
        let address = try ServerAddress.parse("https://example.com/framehall")
        let url = address.url(forPath: "/api/v1/auth/sessions", query: [URLQueryItem(name: "limit", value: "50")])
        #expect(url.absoluteString == "https://example.com/framehall/api/v1/auth/sessions?limit=50")
    }

    @Test func trustKeysUseDefaultPorts() {
        #expect(ServerTrustPolicy.hostKey(for: URL(string: "https://Media.example.com")!) == "media.example.com:443")
        #expect(ServerTrustPolicy.hostKey(for: URL(string: "http://[fd12::1]:8000")!) == "fd12::1:8000")
        #expect(ServerTrustPolicy.formatFingerprint([0x0A, 0xFF, 0x10]) == "0A:FF:10")
    }
}
