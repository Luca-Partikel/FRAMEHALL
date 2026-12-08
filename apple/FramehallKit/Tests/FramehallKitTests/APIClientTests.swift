import Foundation
import Testing
@testable import FramehallKit

struct APIClientTests {
    @Test func decodesTheDocumentedLoginAnswer() async throws {
        let transport = ScriptedTransport { _ in (200, tokenJSON(access: "fha_a", refresh: "fhr_a"), [:]) }
        let api = APIClient(server: testServer, transport: transport, clientVersion: "1.0")
        let response = try await api.send(
            API.login(LoginRequest(username: "anna", password: "pw", deviceName: "iPhone", platform: .ios)))
        #expect(response.accessToken == "fha_a")
        #expect(response.user.role == .user)
        #expect(response.session.ipAddress == "192.0.2.10")
        #expect(Credentials(response)?.sessionExpiresAt == RFC3339.date(from: "2027-12-08T09:30:00Z"))

        let request = try #require(transport.requests.first)
        #expect(request.httpMethod == "POST")
        #expect(request.url?.absoluteString == "https://media.example.com/api/v1/auth/login")
        #expect(request.value(forHTTPHeaderField: "Authorization") == nil)
        let body = try #require(request.httpBody)
        let json = try #require(try JSONSerialization.jsonObject(with: body) as? [String: String])
        #expect(json == ["username": "anna", "password": "pw", "device_name": "iPhone", "platform": "ios"])
    }

    @Test func sendsTheBearerTokenOnlyToAuthenticatedEndpoints() async throws {
        let transport = ScriptedTransport { request in
            request.url?.path == "/api/v1/auth/logout" ? (204, "", [:])
                : (200, #"{"product":"FRAMEHALL","version":"0.1.0","api_version":"v1","server_name":"Hall"}"#, [:])
        }
        let api = APIClient(server: testServer, transport: transport, clientVersion: "1.0")
        _ = try await api.send(API.systemInfo(), accessToken: "fha_x")
        let empty = try await api.send(API.logout(), accessToken: "fha_x")
        #expect(empty == NoContent())
        #expect(transport.requests[0].value(forHTTPHeaderField: "Authorization") == nil)
        #expect(transport.requests[1].value(forHTTPHeaderField: "Authorization") == "Bearer fha_x")
    }

    @Test func turnsProblemDocumentsIntoErrorsWithFieldsAndRetryAfter() async throws {
        let transport = ScriptedTransport { _ in
            (422, #"""
                {"type":"x","title":"Weak","status":422,"code":"weak_password","detail":"Too common.",
                 "errors":[{"field":"body.new_password","message":"Too common"}]}
                """#, ["Content-Type": "application/problem+json", "Retry-After": "7"])
        }
        let api = APIClient(server: testServer, transport: transport, clientVersion: "1.0")
        let error = await #expect(throws: FramehallError.self) {
            try await api.send(API.changePassword(current: "a", new: "b"), accessToken: "t")
        }
        let problem = try #require(error?.problem)
        #expect(problem.code == "weak_password")
        #expect(problem.detail == "Too common.")
        #expect(problem.retryAfter == 7)
        #expect(problem.message(forField: "new_password") == "Too common")
        #expect(problem.message(forField: "password") == nil)
    }

    @Test func classifiesAnswersWithoutProblemDocuments() async throws {
        let transport = ScriptedTransport { _ in (502, "<html>Bad gateway</html>", [:]) }
        let api = APIClient(server: testServer, transport: transport, clientVersion: "1.0")
        await #expect(throws: FramehallError.unexpectedStatus(502)) { try await api.send(API.systemInfo()) }

        let garbage = ScriptedTransport { _ in (200, "not json", [:]) }
        let api2 = APIClient(server: testServer, transport: garbage, clientVersion: "1.0")
        await #expect(throws: FramehallError.invalidResponse("Unexpected answer from the server")) {
            try await api2.send(API.systemInfo())
        }
    }

    @Test func escapesIdsInPaths() {
        #expect(API.deleteSession(id: "../users/1").path == "/api/v1/auth/sessions/..%2Fusers%2F1")
        #expect(API.selectProfile(id: "a b", pin: nil).path == "/api/v1/profiles/a%20b/select")
    }

    @Test func unknownRolesDecodeAsUser() throws {
        let json = Data(#"{"id":"1","username":"x","role":"owner","password_change_required":false}"#.utf8)
        #expect(try JSONCoding.decoder().decode(User.self, from: json).role == .user)
    }
}
