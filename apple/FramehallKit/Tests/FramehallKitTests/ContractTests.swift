import Foundation
import Testing
@testable import FramehallKit

/// Checks the Swift client against `core/openapi.json`, the authoritative API contract
/// (docs/API.md). Fails when Core renames, removes or retypes something the apps use.
struct ContractTests {
    nonisolated(unsafe) static let document: [String: Any] = {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("core/openapi.json")
        let data = try! Data(contentsOf: url)
        return try! JSONSerialization.jsonObject(with: data) as! [String: Any]
    }()

    static var paths: [String: [String: Any]] { document["paths"] as! [String: [String: Any]] }
    static var schemas: [String: [String: Any]] {
        (document["components"] as! [String: Any])["schemas"] as! [String: [String: Any]]
    }

    static let endpoints: [(HTTPMethod, String, String)] = [
        (API.systemInfo().method, API.systemInfo().path, "SystemInfo"),
        (API.setupStatus().method, API.setupStatus().path, "SetupStatus"),
        (API.login(LoginRequest(username: "", password: "", deviceName: "", platform: .ios)).method,
         "/api/v1/auth/login", "TokenResponse"),
        (API.refresh("").method, API.refresh("").path, "TokenResponse"),
        (API.logout().method, API.logout().path, ""),
        (API.me().method, API.me().path, "MeResponse"),
        (API.changePassword(current: "", new: "").method, API.changePassword(current: "", new: "").path, ""),
        (API.reauthenticate(password: "").method, API.reauthenticate(password: "").path, ""),
        (API.sessions().method, API.sessions().path, "Page_SessionInfo_"),
        (API.deleteSession(id: "{session_id}").method, "/api/v1/auth/sessions/{session_id}", ""),
        (API.profiles().method, API.profiles().path, "Page_ProfileOut_"),
        (API.createProfile(displayName: "").method, API.createProfile(displayName: "").path, "ProfileOut"),
        (API.selectProfile(id: "x", pin: nil).method, "/api/v1/profiles/{profile_id}/select", "ProfileOut"),
        (API.setPin(profileID: "x", pin: "").method, "/api/v1/profiles/{profile_id}/pin", ""),
        (API.removePin(profileID: "x").method, "/api/v1/profiles/{profile_id}/pin", ""),
    ]

    @Test func everyEndpointExistsWithItsMethodAndResponse() throws {
        for (method, path, schema) in Self.endpoints {
            let operation = try #require(
                Self.paths[path]?[method.rawValue.lowercased()] as? [String: Any], "\(method.rawValue) \(path)")
            guard !schema.isEmpty else { continue }
            let responses = try #require(operation["responses"] as? [String: Any])
            let success = try #require(
                responses.first { $0.key.hasPrefix("2") }?.value as? [String: Any], "\(path)")
            let ref = ((success["content"] as? [String: Any])?["application/json"] as? [String: Any])?["schema"]
                as? [String: Any]
            #expect(ref?["$ref"] as? String == "#/components/schemas/\(schema)", "\(path)")
        }
    }

    @Test func requestBodiesUseOnlyKnownFields() throws {
        let bodies: [(any Encodable, String)] = [
            (LoginRequest(username: "a", password: "b", deviceName: "c", platform: .ios, clientVersion: "1"), "LoginRequest"),
            (RefreshRequest(refreshToken: "x"), "RefreshRequest"),
            (PasswordChangeRequest(currentPassword: "a", newPassword: "b"), "PasswordChangeRequest"),
            (ReauthenticateRequest(password: "a"), "ReauthenticateRequest"),
            (SelectProfileRequest(pin: "1234"), "SelectBody"),
            (NewProfileRequest(displayName: "a", language: "de"), "ProfileCreate"),
            (SetPinRequest(pin: "1234"), "PinBody"),
        ]
        for (body, schema) in bodies {
            let data = try JSONCoding.encoder().encode(body)
            let object = try JSONSerialization.jsonObject(with: data) as? [String: Any]
            let keys = try #require(object).keys
            let properties = try #require(Self.schemas[schema]?["properties"] as? [String: Any], "\(schema)")
            for key in keys { #expect(properties[key] != nil, "\(schema).\(key)") }
            for required in Self.schemas[schema]?["required"] as? [String] ?? [] {
                #expect(keys.contains(required), "\(schema) misses required \(required)")
            }
        }
        let platforms = try #require(Self.schemas["ClientPlatform"]?["enum"] as? [String])
        for platform in [ClientPlatform.ios, .ipados, .tvos, .other] {
            #expect(platforms.contains(platform.rawValue))
        }
        let roles = try #require(Self.schemas["UserRole"]?["enum"] as? [String])
        #expect(Set(roles) == Set(Role.allCases.map(\.rawValue)))
    }

    /// Builds an instance of `schema` from the OpenAPI document and decodes it with the Swift
    /// model, once with every optional field present and once with every nullable field null.
    @Test(arguments: [false, true])
    func responseModelsDecodeWhatTheSchemaDescribes(nullsEverywhere: Bool) throws {
        func sample(_ schema: [String: Any], name: String) -> Any {
            if let ref = schema["$ref"] as? String {
                let target = String(ref.split(separator: "/").last!)
                return sample(Self.schemas[target]!, name: name)
            }
            if let options = schema["anyOf"] as? [[String: Any]] {
                if nullsEverywhere, options.contains(where: { $0["type"] as? String == "null" }) { return NSNull() }
                return sample(options.first { $0["type"] as? String != "null" }!, name: name)
            }
            if let values = schema["enum"] as? [Any] { return values[0] }
            switch schema["type"] as? String {
            case "object":
                var object: [String: Any] = [:]
                for (key, value) in schema["properties"] as? [String: [String: Any]] ?? [:] {
                    object[key] = sample(value, name: key)
                }
                return object
            case "array":
                return [sample(schema["items"] as! [String: Any], name: name)]
            case "integer": return 6
            case "number": return 1.5
            case "boolean": return true
            default:
                if name.hasSuffix("_at") || schema["format"] as? String == "date-time" {
                    return "2026-12-08T09:30:00.123456Z"
                }
                return "value"
            }
        }
        func decode<T: Decodable>(_ type: T.Type, _ schema: String) throws {
            let object = sample(Self.schemas[schema]!, name: schema)
            let data = try JSONSerialization.data(withJSONObject: object)
            #expect(throws: Never.self, "\(schema)") { _ = try JSONCoding.decoder().decode(T.self, from: data) }
        }
        try decode(SystemInfo.self, "SystemInfo")
        try decode(SetupStatus.self, "SetupStatus")
        try decode(TokenResponse.self, "TokenResponse")
        try decode(Me.self, "MeResponse")
        try decode(Profile.self, "ProfileOut")
        try decode(Page<Profile>.self, "Page_ProfileOut_")
        try decode(Page<DeviceSession>.self, "Page_SessionInfo_")
        try decode(Problem.FieldError.self, "FieldError")
    }
}
