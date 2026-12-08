import Foundation
import Synchronization
import Testing

@testable import FramehallKit

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif
#if canImport(ImageIO)
    import CoreGraphics
    import ImageIO
    import UniformTypeIdentifiers
#endif

/// Profile pictures: `avatar` on profiles, `PUT`, `GET` and `DELETE /profiles/{id}/avatar`.
@MainActor
struct AvatarTests {
    typealias Contract = ContractTests

    /// The demo server, with every request kept for the checks.
    final class Recorder: HTTPTransport {
        let demo = DemoTransport(core: DemoCore(), latency: .zero)
        private let log = Mutex<[URLRequest]>([])
        var requests: [URLRequest] { log.withLock { $0 } }

        func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
            log.withLock { $0.append(request) }
            return try await demo.send(request)
        }
    }

    /// A JPEG's first bytes are enough for the demo, which keeps what it gets.
    static let jpeg = Data([0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10]) + Data("JFIF".utf8) + Data(repeating: 7, count: 64)

    func signedIn(_ name: String, pin: String? = nil, transport: Recorder = Recorder()) async throws -> AppModel {
        let model = AppModel(environment: AppEnvironment(
            client: ClientInfo(deviceName: "iPhone", platform: .ios, version: "1.0"),
            credentials: InMemoryCredentialStore(), servers: InMemoryServerStore(),
            makeTransport: { _ in transport }))
        await model.start()
        try await model.connect(to: "demo.framehall.test")
        try await model.signIn(username: "anna", password: "amethyst-hall-2026")
        try await model.select(#require(model.profiles.first { $0.displayName == name }), pin: pin)
        return model
    }

    @Test func profilesReadTheirPicture() throws {
        let json = #"""
            {"id": "p1", "user_id": "u1", "display_name": "Anna", "is_child": false, "max_age_rating": null,
             "language": null, "has_pin": false, "pin_locked": false, "active": true,
             "created_at": "2026-12-08T08:00:00Z", "updated_at": "2026-12-08T08:00:00Z",
             "avatar": "/api/v1/profiles/p1/avatar?v=3"}
            """#
        let profile = try JSONCoding.decoder().decode(Profile.self, from: Data(json.utf8))
        #expect(profile.avatar == "/api/v1/profiles/p1/avatar?v=3")
        let without = json.replacingOccurrences(of: #""/api/v1/profiles/p1/avatar?v=3""#, with: "null")
        #expect(try JSONCoding.decoder().decode(Profile.self, from: Data(without.utf8)).avatar == nil)
    }

    @Test func onlyThePicturePathOfAProfileIsFetched() {
        let allowed = ["/api/v1/profiles/0193a1b2-0000-7000-8000-0000000000a1/avatar?v=3", "/api/v1/profiles/p1/avatar"]
        let refused = [
            "/api/v1/profiles/p1/pin", "/api/v1/profiles/p1/avatar/x", "/api/v1/profiles/../avatar",
            "/api/v1/profiles/%2E%2E/avatar", "https://evil.example/api/v1/profiles/p1/avatar", "/api/v1/profiles/avatar",
        ]
        for path in allowed { #expect(URLComponents(string: path).map(AppModel.isImagePath) == true, "\(path)") }
        for path in refused { #expect(URLComponents(string: path).map(AppModel.isImagePath) != true, "\(path)") }
    }

    /// The bytes go as they are with their type; the answer's `avatar` reaches the list and the
    /// active profile; the picture is fetched by its versioned path without a width.
    @Test func aPictureIsSentAsItsBytesAndShownEverywhere() async throws {
        let transport = Recorder()
        let model = try await signedIn("Anna", transport: transport)
        let anna = try #require(model.activeProfile)
        #expect(anna.avatar == nil)

        try await model.setPicture(Upload(data: Self.jpeg, contentType: "image/jpeg"), for: anna)
        let put = try #require(transport.requests.last)
        #expect(put.httpMethod == "PUT")
        #expect(put.url?.path == "/api/v1/profiles/\(anna.id)/avatar")
        #expect(put.value(forHTTPHeaderField: "Content-Type") == "image/jpeg")
        #expect(put.value(forHTTPHeaderField: "Authorization")?.hasPrefix("Bearer ") == true)
        #expect(put.httpBody == Self.jpeg)

        let path = try #require(model.activeProfile?.avatar)
        #expect(path == "/api/v1/profiles/\(anna.id)/avatar?v=1")
        #expect(model.activeProfile?.active == true)
        #expect(model.profiles.first { $0.id == anna.id }?.avatar == path)

        #expect(try await model.artwork(path, width: 240) == Self.jpeg)
        let get = try #require(transport.requests.last)
        let query = URLComponents(url: try #require(get.url), resolvingAgainstBaseURL: false)?.queryItems ?? []
        #expect(query == [URLQueryItem(name: "v", value: "1")])

        try await model.setPicture(Upload(data: Self.jpeg + Data([1]), contentType: "image/jpeg"), for: anna)
        #expect(model.activeProfile?.avatar == "/api/v1/profiles/\(anna.id)/avatar?v=2")

        try await model.removePicture(for: anna)
        #expect(transport.requests.last?.httpMethod == "DELETE")
        #expect(model.activeProfile?.avatar == nil)
        #expect(model.profiles.first { $0.id == anna.id }?.avatar == nil)
        await #expect(throws: FramehallError.self) { _ = try await model.artwork(path, width: 240) }
    }

    /// Another profile of the account keeps the active one as it is.
    @Test func changingAnotherProfileLeavesTheActiveOne() async throws {
        let model = try await signedIn("Anna")
        let max = try #require(model.profiles.first { $0.displayName == "Max" })
        try await model.setPicture(Upload(data: Self.jpeg, contentType: "image/png"), for: max)
        #expect(model.profiles.first { $0.id == max.id }?.avatar?.hasPrefix("/api/v1/profiles/\(max.id)/avatar?v=") == true)
        #expect(model.profiles.first { $0.id == max.id }?.active == false)
        #expect(model.activeProfile?.displayName == "Anna" && model.activeProfile?.avatar == nil)
    }

    @Test func theServerRefusalsReachTheApp() async throws {
        let model = try await signedIn("Anna")
        let anna = try #require(model.activeProfile)
        var refused: FramehallError?
        do { try await model.setPicture(Upload(data: Data("hello".utf8), contentType: "image/jpeg"), for: anna) } catch { refused = error }
        #expect(refused?.code == "invalid_avatar")
        refused = nil
        do { try await model.setPicture(Upload(data: Self.jpeg, contentType: "image/heic"), for: anna) } catch { refused = error }
        #expect(refused?.code == "avatar_type_unsupported")
        refused = nil
        let huge = Self.jpeg + Data(count: 10 * 1024 * 1024)
        do { try await model.setPicture(Upload(data: huge, contentType: "image/jpeg"), for: anna) } catch { refused = error }
        #expect(refused?.code == "avatar_too_large")
        #expect(model.activeProfile?.avatar == nil)
    }

    /// Core answers 403 while a child profile is active; the apps hide the controls then.
    @Test func aChildProfileCantChangePictures() async throws {
        let model = try await signedIn("Kids", pin: "2468")
        let kids = try #require(model.activeProfile)
        var refused: FramehallError?
        do { try await model.setPicture(Upload(data: Self.jpeg, contentType: "image/jpeg"), for: kids) } catch { refused = error }
        #expect(refused?.code == "child_profile_active")
        refused = nil
        do { try await model.removePicture(for: kids) } catch { refused = error }
        #expect(refused?.code == "child_profile_active")
    }

    /// The paths and the field exist in core/openapi.json once the server has profile pictures.
    @Test func picturesMatchTheContract() throws {
        let operations = try #require(Contract.paths["/api/v1/profiles/{profile_id}/avatar"])
        for method in ["get", "put", "delete"] { #expect(operations[method] != nil, "\(method)") }
        let put = try #require(operations["put"] as? [String: Any])
        let answer = (put["responses"] as? [String: Any])?["200"] as? [String: Any]
        let schema = ((answer?["content"] as? [String: Any])?["application/json"] as? [String: Any])?["schema"] as? [String: Any]
        #expect(schema?["$ref"] as? String == "#/components/schemas/ProfileOut")
        let profile = try #require(Contract.schemas["ProfileOut"]?["properties"] as? [String: Any])
        #expect(profile["avatar"] != nil)
        #expect(API.setAvatar(profileID: "x", upload: Upload(data: Data(), contentType: "image/jpeg")).method == .put)
        #expect(API.removeAvatar(profileID: "x").method == .delete)
    }
}

#if canImport(ImageIO)
    /// Photos become a square JPEG without their metadata before they are sent.
    struct PictureEncoderTests {
        /// A `width` x `height` picture, left half red and right half blue, with a place in it.
        static func photo(width: Int, height: Int, type: UTType) throws -> Data {
            let space = try #require(CGColorSpace(name: CGColorSpace.sRGB))
            let context = try #require(CGContext(
                data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0, space: space,
                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
            context.setFillColor(red: 1, green: 0, blue: 0, alpha: 1)
            context.fill(CGRect(x: 0, y: 0, width: width / 2, height: height))
            context.setFillColor(red: 0, green: 0, blue: 1, alpha: 1)
            context.fill(CGRect(x: width / 2, y: 0, width: width - width / 2, height: height))
            let image = try #require(context.makeImage())
            let data = NSMutableData()
            let destination = try #require(CGImageDestinationCreateWithData(data, type.identifier as CFString, 1, nil))
            let gps: [CFString: Any] = [kCGImagePropertyGPSLatitude: 52.52, kCGImagePropertyGPSLatitudeRef: "N",
                                        kCGImagePropertyGPSLongitude: 13.40, kCGImagePropertyGPSLongitudeRef: "E"]
            CGImageDestinationAddImage(destination, image, [kCGImagePropertyGPSDictionary: gps] as CFDictionary)
            #expect(CGImageDestinationFinalize(destination))
            return data as Data
        }

        static func properties(_ data: Data) throws -> [CFString: Any] {
            let source = try #require(CGImageSourceCreateWithData(data as CFData, nil))
            return try #require(CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any])
        }

        @Test func aWidePhotoBecomesItsCentreSquare() async throws {
            let upload = try #require(await PictureEncoder.squareJPEG(from: Self.photo(width: 3000, height: 2000, type: .jpeg)))
            #expect(upload.contentType == "image/jpeg")
            #expect(upload.data.starts(with: [0xFF, 0xD8, 0xFF]))
            let properties = try Self.properties(upload.data)
            #expect(properties[kCGImagePropertyPixelWidth] as? Int == 1024)
            #expect(properties[kCGImagePropertyPixelHeight] as? Int == 1024)
            #expect(properties[kCGImagePropertyGPSDictionary] == nil)
            #expect(try Self.properties(Self.photo(width: 30, height: 20, type: .jpeg))[kCGImagePropertyGPSDictionary] != nil)
        }

        @Test func aSmallPictureIsNotEnlarged() async throws {
            let upload = try #require(await PictureEncoder.squareJPEG(from: Self.photo(width: 300, height: 200, type: .png)))
            let properties = try Self.properties(upload.data)
            #expect(properties[kCGImagePropertyPixelWidth] as? Int == 200)
            #expect(properties[kCGImagePropertyPixelHeight] as? Int == 200)
        }

        @Test func whatIsntAPhotoIsRefused() async throws {
            #expect(await PictureEncoder.squareJPEG(from: Data("hello".utf8)) == nil)
            #expect(await PictureEncoder.squareJPEG(from: Data()) == nil)
            // A readable picture in a format photos don't come in (Security AA-1).
            #expect(try await PictureEncoder.squareJPEG(from: Self.photo(width: 40, height: 40, type: .gif)) == nil)
            #expect(try await PictureEncoder.squareJPEG(from: Self.photo(width: 40, height: 40, type: .tiff)) != nil)
        }
    }
#endif
