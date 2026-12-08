#if canImport(Network) && canImport(Security)
    import Foundation
    import Network
    import Security

    /// Lets the system player reach a server whose certificate the user pinned (TR-3).
    ///
    /// AVPlayer checks certificates against the system's trust store only, so a stream from
    /// a FRAMEHALL server with its own certificate authority would fail. For one playback
    /// session this proxy listens on 127.0.0.1 only and forwards the player's requests over a
    /// URLSession that applies the pin, exactly like every other request of the app.
    ///
    /// - Only `GET` and `HEAD` below `/<secret>/api/v1/stream/<session>/` are forwarded
    ///   (`ProxyRequest`). The secret is 32 random bytes per session, so other apps on the
    ///   device can't use the port. Anything else gets `404`.
    /// - The secret is compared in constant time; queries are dropped (stream URLs need none).
    /// - A connection that hasn't sent a complete request head within `headTimeout` is
    ///   closed, and at most `maximumConnections` are open at once, so idle connections from
    ///   another app can't use up this app's descriptors (AP-3).
    /// - No cookies, no bearer token: stream URLs carry their own token (contract section 4).
    /// - Nothing is logged and nothing is cached on disk.
    /// - The player's URL points at the loopback address, so AirPlay can't hand it to a
    ///   receiver; the player turns external playback off while proxied.
    public final class StreamProxy: NSObject, URLSessionDataDelegate, @unchecked Sendable {
        private final class Exchange {
            let connection: NWConnection
            let method: String
            var task: URLSessionDataTask?
            var sentHead = false
            var pendingBytes = 0
            var suspended = false

            init(connection: NWConnection, method: String) {
                self.connection = connection
                self.method = method
            }
        }

        /// Upstream bytes in flight to the player before the download pauses.
        private static let highWater = 8 << 20
        private static let lowWater = 2 << 20

        private let queue = DispatchQueue(label: "de.framehall.stream-proxy")
        private let upstream: URL
        private let allowedPrefix: String
        private let secret: String
        private let trust: ServerTrustPolicy
        private var listener: NWListener?
        private var session: URLSession?
        private var exchanges: [Int: Exchange] = [:]
        private var connections: [ObjectIdentifier: NWConnection] = [:]
        /// Connections that haven't sent a complete request head yet.
        private var awaitingHead: Set<ObjectIdentifier> = []
        private let headTimeout: TimeInterval
        private let maximumConnections: Int
        private var stopped = false
        public private(set) var port: UInt16 = 0

        /// `upstream` is the server's base URL; only `sessionID`'s stream paths pass.
        public init(
            upstream: URL, sessionID: String, trust: ServerTrustPolicy, headTimeout: TimeInterval = 10,
            maximumConnections: Int = 16
        ) {
            self.upstream = upstream
            self.headTimeout = headTimeout
            self.maximumConnections = maximumConnections
            self.allowedPrefix = "/api/v1/stream/\(sessionID)/"
            self.trust = trust
            var bytes = [UInt8](repeating: 0, count: 32)
            if SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) != errSecSuccess {
                bytes = (0..<32).map { _ in UInt8.random(in: .min ... .max) }
            }
            secret = bytes.map { String(format: "%02x", $0) }.joined()
            super.init()
            let configuration = URLSessionConfiguration.ephemeral
            configuration.urlCache = nil
            configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
            configuration.httpCookieStorage = nil
            configuration.httpShouldSetCookies = false
            configuration.timeoutIntervalForRequest = 60
            let delegateQueue = OperationQueue()
            delegateQueue.underlyingQueue = queue
            delegateQueue.maxConcurrentOperationCount = 1
            session = URLSession(configuration: configuration, delegate: self, delegateQueue: delegateQueue)
        }

        /// Starts listening on a free loopback port.
        public func start() async throws {
            let parameters = NWParameters.tcp
            parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: .any)
            parameters.acceptLocalOnly = true
            parameters.allowLocalEndpointReuse = true
            let listener = try NWListener(using: parameters)
            self.listener = listener
            listener.newConnectionHandler = { [weak self] connection in self?.accept(connection) }
            let port: UInt16 = try await withCheckedThrowingContinuation { continuation in
                let resumed = Box(false)
                listener.stateUpdateHandler = { state in
                    guard !resumed.value else { return }
                    switch state {
                    case .ready:
                        resumed.value = true
                        continuation.resume(returning: listener.port?.rawValue ?? 0)
                    case .failed(let error):
                        resumed.value = true
                        continuation.resume(throwing: error)
                    case .cancelled:
                        resumed.value = true
                        continuation.resume(throwing: CancellationError())
                    default:
                        break
                    }
                }
                listener.start(queue: queue)
            }
            self.port = port
        }

        /// The loopback URL the player opens for a stream URL of this session.
        public func localURL(for streamURL: URL) -> URL? {
            guard port != 0, let components = URLComponents(url: streamURL, resolvingAgainstBaseURL: true),
                components.path.hasPrefix(allowedPrefix)
            else { return nil }
            var local = URLComponents()
            local.scheme = "http"
            local.host = "127.0.0.1"
            local.port = Int(port)
            local.percentEncodedPath = "/\(secret)" + components.percentEncodedPath
            return local.url
        }

        /// Stops listening and drops every open request.
        public func stop() {
            queue.async { [self] in
                stopped = true
                listener?.cancel()
                listener = nil
                for exchange in exchanges.values { exchange.task?.cancel() }
                exchanges.removeAll()
                for connection in connections.values { connection.cancel() }
                connections.removeAll()
                awaitingHead.removeAll()
                session?.invalidateAndCancel()
                session = nil
            }
        }

        // MARK: Connections (on `queue`)

        private func accept(_ connection: NWConnection) {
            guard !stopped, connections.count < maximumConnections else {
                connection.cancel()
                return
            }
            let id = ObjectIdentifier(connection)
            connections[id] = connection
            awaitingHead.insert(id)
            queue.asyncAfter(deadline: .now() + headTimeout) { [weak self] in
                guard let self, self.awaitingHead.contains(id), self.connections[id] === connection else { return }
                connection.cancel()
            }
            connection.stateUpdateHandler = { [weak self] state in
                switch state {
                case .failed, .cancelled:
                    self?.dropped(connection)
                default:
                    break
                }
            }
            connection.start(queue: queue)
            readHead(connection, buffer: Data())
        }

        private func readHead(_ connection: NWConnection, buffer: Data) {
            connection.receive(minimumIncompleteLength: 1, maximumLength: ProxyRequest.maximumHeadBytes) {
                [weak self] data, _, isComplete, error in
                guard let self else {
                    connection.cancel()
                    return
                }
                var buffer = buffer
                if let data { buffer.append(data) }
                if let end = buffer.range(of: Data("\r\n\r\n".utf8)) {
                    self.forward(head: buffer[buffer.startIndex..<end.lowerBound], connection: connection)
                } else if buffer.count > ProxyRequest.maximumHeadBytes || isComplete || error != nil {
                    self.refuse(connection, status: 400)
                } else {
                    self.readHead(connection, buffer: buffer)
                }
            }
        }

        private func forward(head: Data, connection: NWConnection) {
            awaitingHead.remove(ObjectIdentifier(connection))
            guard let request = ProxyRequest.parse(head: Data(head), secret: secret, allowedPrefix: allowedPrefix),
                let url = URL(string: request.target, relativeTo: upstream)?.absoluteURL,
                url.host == upstream.host, url.port == upstream.port, url.scheme == upstream.scheme,
                let session
            else {
                refuse(connection, status: 404)
                return
            }
            var outgoing = URLRequest(url: url)
            outgoing.httpMethod = request.method
            for (name, value) in request.headers { outgoing.setValue(value, forHTTPHeaderField: name) }
            // Lengths and ranges must match the bytes the player gets: no transfer compression.
            outgoing.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
            let exchange = Exchange(connection: connection, method: request.method)
            let task = session.dataTask(with: outgoing)
            exchange.task = task
            exchanges[task.taskIdentifier] = exchange
            task.resume()
        }

        private func refuse(_ connection: NWConnection, status: Int) {
            let head = ProxyRequest.responseHead(status: status, headers: ["Content-Length": "0"])
            connection.send(content: head, contentContext: .finalMessage, isComplete: true, completion: .contentProcessed { _ in
                connection.cancel()
            })
        }

        private func dropped(_ connection: NWConnection) {
            connections[ObjectIdentifier(connection)] = nil
            awaitingHead.remove(ObjectIdentifier(connection))
            for (id, exchange) in exchanges where exchange.connection === connection {
                exchange.task?.cancel()
                exchanges[id] = nil
            }
        }

        private func finish(_ exchange: Exchange, taskID: Int) {
            exchanges[taskID] = nil
            exchange.connection.send(
                content: nil, contentContext: .finalMessage, isComplete: true,
                completion: .contentProcessed { _ in exchange.connection.cancel() })
        }

        // MARK: URLSession (delegate queue is `queue`)

        public func urlSession(
            _ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
            completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
        ) {
            let space = challenge.protectionSpace
            guard space.authenticationMethod == NSURLAuthenticationMethodServerTrust, let serverTrust = space.serverTrust else {
                completionHandler(.performDefaultHandling, nil)
                return
            }
            if trust.accepts(serverTrust, host: space.host, port: space.port) {
                completionHandler(.useCredential, URLCredential(trust: serverTrust))
            } else {
                completionHandler(.cancelAuthenticationChallenge, nil)
            }
        }

        public func urlSession(
            _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void
        ) {
            // Stream answers never redirect; following one could leave the server.
            completionHandler(nil)
        }

        public func urlSession(
            _ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
            completionHandler: @escaping @Sendable (URLSession.ResponseDisposition) -> Void
        ) {
            guard let exchange = exchanges[dataTask.taskIdentifier], let http = response as? HTTPURLResponse else {
                completionHandler(.cancel)
                return
            }
            exchange.sentHead = true
            let head = ProxyRequest.responseHead(status: http.statusCode, headers: http.allHeaderFields)
            if exchange.method == "HEAD" {
                exchanges[dataTask.taskIdentifier] = nil
                exchange.connection.send(content: head, contentContext: .finalMessage, isComplete: true, completion: .contentProcessed { _ in
                    exchange.connection.cancel()
                })
                completionHandler(.cancel)
                return
            }
            exchange.connection.send(content: head, completion: .contentProcessed { _ in })
            completionHandler(.allow)
        }

        public func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
            guard let exchange = exchanges[dataTask.taskIdentifier] else { return }
            exchange.pendingBytes += data.count
            if exchange.pendingBytes > Self.highWater, !exchange.suspended {
                exchange.suspended = true
                dataTask.suspend()
            }
            let count = data.count
            exchange.connection.send(content: data, completion: .contentProcessed { [weak self] error in
                guard let self else { return }
                self.queue.async {
                    exchange.pendingBytes -= count
                    if error != nil {
                        exchange.task?.cancel()
                    } else if exchange.suspended, exchange.pendingBytes < Self.lowWater {
                        exchange.suspended = false
                        exchange.task?.resume()
                    }
                }
            })
        }

        public func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: (any Error)?) {
            guard let exchange = exchanges[task.taskIdentifier] else { return }
            if exchange.sentHead {
                if error == nil {
                    finish(exchange, taskID: task.taskIdentifier)
                } else {
                    exchanges[task.taskIdentifier] = nil
                    exchange.connection.cancel()
                }
            } else {
                exchanges[task.taskIdentifier] = nil
                refuse(exchange.connection, status: 502)
            }
        }
    }

    private final class Box<Value>: @unchecked Sendable {
        var value: Value
        init(_ value: Value) { self.value = value }
    }
#endif
