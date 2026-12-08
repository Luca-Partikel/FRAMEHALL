import Foundation

public enum HTTPMethod: String, Sendable {
    case get = "GET"
    case post = "POST"
    case put = "PUT"
    case patch = "PATCH"
    case delete = "DELETE"
}

/// An answer without a body (`204 No Content`).
public struct NoContent: Decodable, Sendable, Equatable {
    public init() {}
}

/// One Core endpoint with its response type. Bodies are encoded by `APIClient`.
public struct Endpoint<Response: Decodable & Sendable>: Sendable {
    public var method: HTTPMethod
    public var path: String
    public var query: [URLQueryItem]
    public var body: (any Encodable & Sendable)?
    /// Bytes sent as they are, with their content type (profile pictures).
    public var upload: Upload?
    /// Sends the bearer token. Public endpoints (system info, setup status, login, refresh)
    /// never do.
    public var authenticated: Bool

    public init(
        _ method: HTTPMethod, _ path: String, query: [URLQueryItem] = [],
        body: (any Encodable & Sendable)? = nil, authenticated: Bool = true
    ) {
        self.method = method
        self.path = path
        self.query = query
        self.body = body
        self.authenticated = authenticated
    }
}

/// A request body that isn't JSON.
public struct Upload: Sendable, Equatable {
    public var data: Data
    public var contentType: String

    public init(data: Data, contentType: String) {
        self.data = data
        self.contentType = contentType
    }
}
