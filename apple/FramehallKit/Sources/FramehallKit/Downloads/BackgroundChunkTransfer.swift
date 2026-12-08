#if canImport(Darwin)
    import Foundation
    import Synchronization

    /// Downloads with a background `URLSession`: transfers continue while the app is
    /// suspended, and the system relaunches the app to deliver what finished meanwhile.
    ///
    /// Each request is one range or one subtitle (`DownloadPart`), named in the task's
    /// description, so a result can be matched after a relaunch. Received files are moved into
    /// the download's folder before the delegate call returns, then reported as events.
    /// Server trust follows the same `ServerTrustPolicy` as every other request.
    public final class BackgroundChunkTransfer: NSObject, ChunkTransfer, URLSessionDownloadDelegate, Sendable {
        public static let sessionIdentifier = "de.framehall.downloads"

        public let events: AsyncStream<ChunkEvent>
        private let continuation: AsyncStream<ChunkEvent>.Continuation
        private let root: URL
        private let trust: ServerTrustPolicy
        private let sessionBox = Mutex<URLSession?>(nil)
        private let systemCompletion = Mutex<(@Sendable () -> Void)?>(nil)

        public init(
            root: URL = OfflineStore.defaultRoot(), trust: ServerTrustPolicy, identifier: String = sessionIdentifier
        ) {
            self.root = root
            self.trust = trust
            (events, continuation) = AsyncStream.makeStream(of: ChunkEvent.self)
            super.init()
            let configuration = URLSessionConfiguration.background(withIdentifier: identifier)
            configuration.sessionSendsLaunchEvents = true
            configuration.isDiscretionary = false
            configuration.httpShouldSetCookies = false
            configuration.httpCookieStorage = nil
            configuration.urlCache = nil
            configuration.httpMaximumConnectionsPerHost = 2
            // Each request says whether it may use mobile data.
            configuration.allowsCellularAccess = true
            let session = URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
            sessionBox.withLock { $0 = session }
        }

        private var session: URLSession? { sessionBox.withLock { $0 } }

        public func start(_ chunk: ChunkRequest) {
            guard let session else { return }
            let task = session.downloadTask(with: chunk.request)
            task.taskDescription = Self.describe(chunk.downloadID, chunk.part)
            task.resume()
        }

        public func cancel(downloadID: String) {
            session?.getAllTasks { tasks in
                for task in tasks where Self.parse(task.taskDescription)?.id == downloadID {
                    task.cancel()
                }
            }
        }

        public func activeDownloads() async -> Set<String> {
            guard let session else { return [] }
            let tasks = await session.allTasks
            return Set(
                tasks.filter { $0.state == .running || $0.state == .suspended }
                    .compactMap { Self.parse($0.taskDescription)?.id })
        }

        /// The handler from `application(_:handleEventsForBackgroundURLSession:completionHandler:)`;
        /// called once the session has delivered everything.
        public func setSystemCompletionHandler(_ handler: @escaping @Sendable () -> Void) {
            systemCompletion.withLock { $0 = handler }
        }

        static func describe(_ id: String, _ part: DownloadPart) -> String {
            switch part {
            case .media(let offset): "\(id)|m|\(offset)"
            case .subtitle(let index): "\(id)|s|\(index)"
            }
        }

        static func parse(_ text: String?) -> (id: String, part: DownloadPart)? {
            guard let parts = text?.split(separator: "|"), parts.count == 3 else { return nil }
            let id = String(parts[0])
            switch parts[1] {
            case "m": return Int64(parts[2]).map { (id, .media(offset: $0)) }
            case "s": return Int(parts[2]).map { (id, .subtitle(index: $0)) }
            default: return nil
            }
        }

        // MARK: URLSessionDownloadDelegate

        public func urlSession(
            _ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL
        ) {
            guard let (id, part) = Self.parse(downloadTask.taskDescription) else { return }
            guard let response = downloadTask.response as? HTTPURLResponse,
                let target = OfflineStore.stagingURL(root: root, id: id, part: part)
            else {
                continuation.yield(ChunkEvent(downloadID: id, part: part, outcome: .failed(.invalidResponse("no response"))))
                return
            }
            do {
                try? FileManager.default.removeItem(at: target)
                try FileManager.default.moveItem(at: location, to: target)
            } catch {
                continuation.yield(
                    ChunkEvent(downloadID: id, part: part, outcome: .failed(.invalidResponse("the data couldn't be kept"))))
                return
            }
            var headers: [String: String] = [:]
            for (key, value) in response.allHeaderFields {
                if let key = key as? String { headers[key] = "\(value)" }
            }
            continuation.yield(
                ChunkEvent(
                    downloadID: id, part: part,
                    outcome: .received(status: response.statusCode, headers: headers, file: target)))
        }

        public func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: (any Error)?) {
            guard let error, let (id, part) = Self.parse(task.taskDescription) else { return }
            var failure: FramehallError
            if (error as? URLError)?.code == .cancelled {
                failure = .cancelled
            } else {
                failure = URLSessionTransport.classify(error)
            }
            if let url = task.originalRequest?.url, let rejection = trust.takeRejection(for: url) {
                failure = .untrustedCertificate(rejection.certificate, pinned: rejection.pinned)
            }
            continuation.yield(ChunkEvent(downloadID: id, part: part, outcome: .failed(failure)))
        }

        public func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
            let handler = systemCompletion.withLock { handler in
                defer { handler = nil }
                return handler
            }
            if let handler {
                DispatchQueue.main.async { handler() }
            }
        }

        public func urlSession(
            _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void
        ) {
            // AP-5: chunk requests carry the bearer token, and download answers never
            // redirect. The 3xx answer itself arrives as the result and fails the chunk.
            completionHandler(nil)
        }

        public func urlSession(
            _ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
            completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
        ) {
            let space = challenge.protectionSpace
            guard space.authenticationMethod == NSURLAuthenticationMethodServerTrust, let serverTrust = space.serverTrust
            else {
                completionHandler(.performDefaultHandling, nil)
                return
            }
            if trust.accepts(serverTrust, host: space.host, port: space.port) {
                completionHandler(.useCredential, URLCredential(trust: serverTrust))
            } else {
                completionHandler(.cancelAuthenticationChallenge, nil)
            }
        }
    }
#endif
