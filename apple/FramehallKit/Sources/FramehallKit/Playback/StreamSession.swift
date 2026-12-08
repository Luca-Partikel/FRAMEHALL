import Foundation
import Observation

/// One online playback, from asking the server for a session to stopping it (contract
/// section 4): waits while the server prepares or is busy, gives the player its URL (through
/// `StreamProxy` for a pinned certificate), reports progress every 10 seconds and stops the
/// session when the player closes. A different audio track or burned-in subtitle starts a
/// new session that replaces the playing one, at the same position.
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

    /// A change of audio track or burned-in subtitle while the film plays. The player keeps
    /// the old stream until the new one is ready.
    public enum TrackChange: Equatable, Sendable {
        case idle
        case changing
        /// The server asked to wait (`playback_preparing`, `transcode_capacity`).
        case waiting(code: String, seconds: Int)
        /// The new session couldn't start; the old one plays on.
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
    public private(set) var trackChange: TrackChange = .idle
    /// What the playing session asked for (audio track, burned-in subtitle).
    public private(set) var choices = PlaybackChoices()

    private let model: AppModel
    private var cueCache: [Int: [SubtitleCue]] = [:]
    private var stopped = false
    private var capabilities: ClientCapabilities?
    private var changing = false
    /// Where the player stopped, for a session a track change started after it closed.
    private var finalPosition: Double?
    #if canImport(Network) && canImport(Security)
        private var proxy: StreamProxy?
    #endif
    private let sleep: @Sendable (Int) async -> Void
    /// Runs after the player's URL is prepared and before it is used: tests close the player there.
    var afterPrepare: (@MainActor () async -> Void)?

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
        self.capabilities = capabilities
        self.choices = choices
        let request = PlaybackSessionRequest(
            itemId: itemID, versionId: versionID, startSeconds: seconds, capabilities: capabilities,
            request: choices, replaces: previous)
        switch await requestSession(request, waiting: { code, wait in state = .waiting(code: code, seconds: wait) }) {
        case .none:
            return
        case .failure(let error):
            state = .failed(error)
        case .success(let session):
            playback = session
            do throws(FramehallError) {
                let prepared = try await preparePlayer(for: session)
                await afterPrepare?()
                // Closed meanwhile: stop() already ended the session on the server.
                guard !stopped else {
                    discard(prepared)
                    return
                }
                apply(prepared)
                state = .ready
            } catch {
                state = .failed(error)
            }
        }
    }

    /// Plays another audio track or burned-in subtitle from `seconds`: asks for a session
    /// that replaces the playing one and, once it is ready, gives the player its new URL.
    /// Until then the old stream plays on; when the new session can't start, it stays.
    /// Returns true when `playerURL` changed.
    public func change(to choices: PlaybackChoices, at seconds: Double) async -> Bool {
        guard let current = playback, let capabilities, state == .ready, !changing, !stopped else { return false }
        changing = true
        defer { changing = false }
        trackChange = .changing
        let request = PlaybackSessionRequest(
            itemId: current.itemId, versionId: current.versionId, startSeconds: max(0, seconds.isFinite ? seconds : 0),
            capabilities: capabilities, request: choices, replaces: current.id)
        let result = await requestSession(request, waiting: { code, wait in
            trackChange = .waiting(code: code, seconds: wait)
        })
        switch result {
        case .none:
            trackChange = .idle
            return false
        case .failure(let error):
            trackChange = .failed(error)
            return false
        case .success(let session):
            guard !stopped else {
                // The player closed meanwhile: the new session isn't needed.
                await endUnused(session)
                trackChange = .idle
                return false
            }
            do throws(FramehallError) {
                let prepared = try await preparePlayer(for: session)
                await afterPrepare?()
                guard !stopped else {
                    // The player closed while the new stream was prepared.
                    discard(prepared)
                    await endUnused(session)
                    trackChange = .idle
                    return false
                }
                playback = session
                self.choices = choices
                apply(prepared)
                trackChange = .idle
                return true
            } catch {
                trackChange = .idle
                guard !stopped else {
                    await endUnused(session)
                    return false
                }
                // The server already ended the old session for the new one.
                playback = session
                state = .failed(error)
                return false
            }
        }
    }

    /// Asks for a session, waiting while the server prepares the file or is busy. Nil when
    /// the player closed meanwhile.
    private func requestSession(
        _ request: PlaybackSessionRequest, waiting: (String, Int) -> Void
    ) async -> Result<PlaybackSession, FramehallError>? {
        var waited = 0
        while !Task.isCancelled, !stopped {
            do throws(FramehallError) {
                return .success(try await model.startPlayback(request))
            } catch {
                guard let code = error.code, ["playback_preparing", "transcode_capacity"].contains(code),
                    waited < Self.maximumWait
                else { return .failure(error) }
                let wait = max(1, min(60, error.problem?.retryAfter ?? (code == "transcode_capacity" ? 30 : 5)))
                waiting(code, wait)
                await sleep(wait)
                waited += wait
            }
        }
        return nil
    }

    /// The player's URL for a session and, for a pinned certificate, the proxy behind it.
    private struct PreparedPlayer {
        var url: URL
        #if canImport(Network) && canImport(Security)
            var proxy: StreamProxy?
        #endif
    }

    private func preparePlayer(for session: PlaybackSession) async throws(FramehallError) -> PreparedPlayer {
        if let demo = model.environment.demoMedia {
            return PreparedPlayer(url: demo)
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
                return PreparedPlayer(url: local, proxy: proxy)
            }
        #endif
        return PreparedPlayer(url: url)
    }

    /// Ends a session a track change started after the player closed. It replaced the old
    /// one, so it takes the position where the player stopped.
    private func endUnused(_ session: PlaybackSession) async {
        if let finalPosition, finalPosition.isFinite {
            try? await model.reportPlayback(sessionID: session.id, PlaybackReport(positionSeconds: max(0, finalPosition), state: .paused))
        }
        await model.stopPlayback(sessionID: session.id)
    }

    private func discard(_ prepared: PreparedPlayer) {
        #if canImport(Network) && canImport(Security)
            prepared.proxy?.stop()
        #endif
    }

    private func apply(_ prepared: PreparedPlayer) {
        closeProxy()
        #if canImport(Network) && canImport(Security)
            proxy = prepared.proxy
            isProxied = prepared.proxy != nil
        #endif
        playerURL = prepared.url
    }

    /// The subtitle's cues, loaded once. Empty when it can't be loaded.
    public func cues(for subtitle: PlaybackSubtitle) async -> [SubtitleCue] {
        if let cached = cueCache[subtitle.index] { return cached }
        var waited = 0
        while !stopped && !Task.isCancelled {
            do throws(FramehallError) {
                // A new session (another audio track) has new subtitle URLs; the old ones end.
                let path = playback?.subtitles.first { $0.index == subtitle.index }?.url ?? subtitle.url
                let data = try await model.streamData(path)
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

    /// Reports the playhead; a `410` means the server ended the session. Nothing is reported
    /// while a track change replaces the session, except the last position when the player
    /// closes.
    public func report(seconds: Double, state playerState: PlaybackReport.State) async {
        guard let playback, state == .ready, !changing || stopped, seconds.isFinite else { return }
        do {
            try await model.reportPlayback(sessionID: playback.id, PlaybackReport(positionSeconds: max(0, seconds), state: playerState))
        } catch let error {
            // A session replaced meanwhile (another audio track) ended on purpose.
            if case .problem(let problem) = error, problem.status == 410, self.playback?.id == playback.id, !changing {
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
        finalPosition = seconds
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
