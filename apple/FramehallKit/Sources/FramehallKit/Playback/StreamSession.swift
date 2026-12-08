import Foundation
import Observation

/// One online playback, from asking the server for a session to stopping it (contract
/// section 4): waits while the server prepares or is busy, gives the player its URL (through
/// `StreamProxy` for a pinned certificate), reports progress every 10 seconds and stops the
/// session when the player closes.
@MainActor
@Observable
public final class StreamSession {
    public enum State: Equatable, Sendable {
        case starting
        /// The server asked to wait (`playback_preparing`, `transcode_capacity`).
        case waiting(code: String, seconds: Int)
        case ready
        /// The session ended on the server (another profile, sign-out, limit): `410`.
        case ended
        case failed(FramehallError)
    }

    /// Seconds between progress reports (contract: every 10 s).
    public static let reportInterval: Double = 10
    /// How long the app keeps waiting for a busy or preparing server.
    static let maximumWait: Int = 180

    public private(set) var state: State = .starting
    public private(set) var playback: PlaybackSession?
    /// The URL the system player opens. Never shown, stored or logged.
    public private(set) var playerURL: URL?
    /// True when playing through the loopback proxy (AirPlay is off then).
    public private(set) var isProxied = false

    private let model: AppModel
    private var cueCache: [Int: [SubtitleCue]] = [:]
    private var stopped = false
    #if canImport(Network) && canImport(Security)
        private var proxy: StreamProxy?
    #endif
    private let sleep: @Sendable (Int) async -> Void

    public init(model: AppModel) {
        self.model = model
        self.sleep = { seconds in try? await Task.sleep(for: .seconds(seconds)) }
    }

    init(model: AppModel, sleep: @escaping @Sendable (Int) async -> Void) {
        self.model = model
        self.sleep = sleep
    }

    /// Asks the server for a session and prepares the player's URL.
    public func start(
        itemID: String, versionID: String? = nil, from seconds: Double = 0, capabilities: ClientCapabilities,
        choices: PlaybackChoices = PlaybackChoices(), replacing previous: String? = nil
    ) async {
        state = .starting
        var waited = 0
        while !Task.isCancelled, !stopped {
            do {
                let session = try await model.startPlayback(PlaybackSessionRequest(
                    itemId: itemID, versionId: versionID, startSeconds: seconds, capabilities: capabilities,
                    request: choices, replaces: previous))
                playback = session
                try await preparePlayer(for: session)
                state = .ready
                return
            } catch let error {
                guard let code = error.code, ["playback_preparing", "transcode_capacity"].contains(code),
                    waited < Self.maximumWait
                else {
                    state = .failed(error)
                    return
                }
                let wait = max(1, min(60, error.problem?.retryAfter ?? (code == "transcode_capacity" ? 30 : 5)))
                state = .waiting(code: code, seconds: wait)
                await sleep(wait)
                waited += wait
            }
        }
    }

    private func preparePlayer(for session: PlaybackSession) async throws(FramehallError) {
        if let demo = model.environment.demoMedia {
            playerURL = demo
            return
        }
        guard let url = model.streamURL(session.url) else { throw .invalidResponse("Unexpected stream path") }
        #if canImport(Network) && canImport(Security)
            if model.serverUsesPinnedCertificate, let base = model.server?.address.url {
                let proxy = StreamProxy(upstream: base, sessionID: session.id, trust: model.environment.trust)
                do {
                    try await proxy.start()
                } catch {
                    throw .invalidResponse("The player couldn't be prepared")
                }
                guard let local = proxy.localURL(for: url) else {
                    proxy.stop()
                    throw .invalidResponse("Unexpected stream path")
                }
                self.proxy = proxy
                isProxied = true
                playerURL = local
                return
            }
        #endif
        playerURL = url
    }

    /// The subtitle's cues, loaded once. Empty when it can't be loaded.
    public func cues(for subtitle: PlaybackSubtitle) async -> [SubtitleCue] {
        if let cached = cueCache[subtitle.index] { return cached }
        var waited = 0
        while !stopped && !Task.isCancelled {
            do throws(FramehallError) {
                let data = try await model.streamData(subtitle.url)
                guard let text = String(data: data, encoding: .utf8) else { return [] }
                let cues = WebVTT.parse(text)
                cueCache[subtitle.index] = cues
                return cues
            } catch {
                // The server converts a text track on its first request and answers 503
                // (Retry-After 2) for up to 30 seconds meanwhile.
                guard let seconds = Self.retryDelay(after: error), waited + seconds <= Self.subtitleWait else { return [] }
                await sleep(seconds)
                waited += seconds
            }
        }
        return []
    }

    /// How long the app waits for a subtitle the server is still converting.
    static let subtitleWait = 40

    static func retryDelay(after error: FramehallError) -> Int? {
        if case .problem(let problem) = error, problem.status == 503 { return min(10, max(1, problem.retryAfter ?? 2)) }
        if error == .unexpectedStatus(503) { return 2 }
        return nil
    }

    /// Reports the playhead; a `410` means the server ended the session.
    public func report(seconds: Double, state playerState: PlaybackReport.State) async {
        guard let playback, state == .ready, seconds.isFinite else { return }
        do {
            try await model.reportPlayback(sessionID: playback.id, PlaybackReport(positionSeconds: max(0, seconds), state: playerState))
        } catch let error {
            if case .problem(let problem) = error, problem.status == 410 {
                state = .ended
                closeProxy()
            }
        }
    }

    /// Stops the session on the server and the proxy on the device. The last position is
    /// reported first, so "continue watching" starts where the player stopped.
    public func stop(at seconds: Double?) async {
        guard !stopped else { return }
        stopped = true
        if let seconds { await report(seconds: seconds, state: .paused) }
        closeProxy()
        if let playback { await model.stopPlayback(sessionID: playback.id) }
        playerURL = nil
    }

    private func closeProxy() {
        #if canImport(Network) && canImport(Security)
            proxy?.stop()
            proxy = nil
        #endif
    }
}
