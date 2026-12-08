import Foundation

#if canImport(FoundationNetworking)
    import FoundationNetworking
#endif

/// Sends `Endpoint`s to one server and turns answers into values or `FramehallError`s.
/// It does not know about tokens beyond the one it is handed; `AuthenticatedClient` adds
/// refreshing.
public struct APIClient: Sendable {
    public let server: ServerAddress
    public let transport: any HTTPTransport
    /// Sent as `client_version` and in the user agent.
    public let clientVersion: String

    public init(server: ServerAddress, transport: any HTTPTransport, clientVersion: String) {
        self.server = server
        self.transport = transport
        self.clientVersion = clientVersion
    }

    public func send<Response>(_ endpoint: Endpoint<Response>, accessToken: String? = nil) async throws(FramehallError)
        -> Response
    {
        let request: URLRequest
        do {
            request = try makeRequest(endpoint, accessToken: accessToken)
        } catch {
            throw .invalidResponse("Could not encode the request")
        }

        let data: Data
        let response: HTTPURLResponse
        do {
            try Task.checkCancellation()
            (data, response) = try await transport.send(request)
        } catch let error as FramehallError {
            throw error
        } catch is CancellationError {
            throw .cancelled
        } catch {
            throw URLSessionTransport.classify(error)
        }
        return try Self.decode(Response.self, data: data, response: response)
    }

    /// A binary answer, such as artwork. `accept` names the media types wanted.
    public func data(path: String, query: [URLQueryItem] = [], accessToken: String?, accept: String = "image/*")
        async throws(FramehallError) -> Data
    {
        var request = URLRequest(url: server.url(forPath: path, query: query))
        request.setValue(accept, forHTTPHeaderField: "Accept")
        request.setValue("FRAMEHALL-Apple/\(clientVersion)", forHTTPHeaderField: "User-Agent")
        if let accessToken { request.setValue("Bearer \(accessToken)", forHTTPHeaderField: "Authorization") }
        let data: Data
        let response: HTTPURLResponse
        do {
            try Task.checkCancellation()
            (data, response) = try await transport.send(request)
        } catch let error as FramehallError {
            throw error
        } catch is CancellationError {
            throw .cancelled
        } catch {
            throw URLSessionTransport.classify(error)
        }
        guard (200..<300).contains(response.statusCode) else { throw Self.problem(data: data, response: response) }
        return data
    }

    func makeRequest<Response>(_ endpoint: Endpoint<Response>, accessToken: String?) throws -> URLRequest {
        var request = URLRequest(url: server.url(forPath: endpoint.path, query: endpoint.query))
        request.httpMethod = endpoint.method.rawValue
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("FRAMEHALL-Apple/\(clientVersion)", forHTTPHeaderField: "User-Agent")
        if let upload = endpoint.upload {
            request.httpBody = upload.data
            request.setValue(upload.contentType, forHTTPHeaderField: "Content-Type")
        } else if let body = endpoint.body {
            request.httpBody = try JSONCoding.encoder().encode(body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if endpoint.authenticated, let accessToken {
            request.setValue("Bearer \(accessToken)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    static func decode<Response>(_ type: Response.Type, data: Data, response: HTTPURLResponse) throws(FramehallError)
        -> Response where Response: Decodable
    {
        let status = response.statusCode
        guard (200..<300).contains(status) else {
            throw problem(data: data, response: response)
        }
        if Response.self == NoContent.self, let empty = NoContent() as? Response {
            return empty
        }
        do {
            return try JSONCoding.decoder().decode(Response.self, from: data)
        } catch {
            throw .invalidResponse("Unexpected answer from the server")
        }
    }

    static func problem(data: Data, response: HTTPURLResponse) -> FramehallError {
        let status = response.statusCode
        let retryAfter = response.value(forHTTPHeaderField: "Retry-After").flatMap { Int($0) }
        struct Body: Decodable {
            var code: String?
            var title: String?
            var detail: String?
            var errors: [Problem.FieldError]?
        }
        guard let body = try? JSONCoding.decoder().decode(Body.self, from: data), let code = body.code else {
            return .unexpectedStatus(status)
        }
        return .problem(
            Problem(
                status: status, code: code, title: body.title, detail: body.detail, errors: body.errors,
                retryAfter: retryAfter))
    }
}
