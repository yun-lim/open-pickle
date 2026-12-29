import Foundation
import Testing
@testable import OpenPickleKit

/// 폰 앱의 ConnectionSettingsTest.kt, ChatReconnectTest.kt 와 V1ChatPresentationTest.kt 의 오류와 같은 경우들.

private func failure(_ status: Int, _ body: String = "") -> HTTPFailure { HTTPFailure(status: status, body: Data(body.utf8)) }

@Suite struct ConnectionTests {
    @Test func 쓸_수_있는_주소만_정리해_받는다() {
        #expect(normalizeServerURL(" https://pickle.example.com/ ") == "https://pickle.example.com")
        #expect(normalizeServerURL("https://example.com/pickle/") == "https://example.com/pickle")
        #expect(normalizeServerURL("http://host.tail1234.ts.net:8000") == "http://host.tail1234.ts.net:8000")
        #expect(normalizeServerURL("http://127.0.0.1:8000") == "http://127.0.0.1:8000")
        for bad in [
            "", "pickle.example.com", "ws://pickle.example.com", "http://pickle.example.com", "http://ts.net.example.com",
            "https://user:pass@example.com", "https://example.com?token=abc",
        ] { #expect(normalizeServerURL(bad) == nil, "\(bad)") }
    }

    @Test func 헤더에_넣을_수_없는_토큰은_받지_않고_글로도_내보이지_않는다() {
        #expect(isValidToken("abc_DEF-123"))
        for bad in ["", "한글토큰", "two words", "a\nb"] { #expect(!isValidToken(bad)) }
        #expect(!"\(ServerSettings(url: "https://example.com", token: "secret"))".contains("secret"))
    }

    @Test func 서버가_분명히_거절했을_때만_보내지_않은_것으로_본다() {
        #expect(failure(401, #"{"error":{"code":"unauthorized"}}"#).chatRejected)
        #expect(failure(422, #"{"error":{"code":"validation_error"}}"#).chatRejected)
        #expect(!failure(503, #"{"error":{"code":"validation_error"}}"#).chatRejected)
        #expect(!failure(401, "<html>gateway</html>").chatRejected)
    }

    @Test func 시간이_지났다고_적힌_409_만_실행하지_않은_것으로_본다() {
        for body in [
            #"{"error":{"code":"conflict","message":"승인 시간이 만료되어 실행하지 않았습니다"}}"#, #"{"error":{"code":"approval_expired"}}"#,
            #"{"detail":"승인 시간이 만료되어 실행하지 않았습니다"}"#, #"{"detail":{"code":"approval_expired"}}"#,
        ] { #expect(failure(409, body).approvalExpired, "\(body)") }
        for (status, body) in [(409, #"{"error":{"code":"conflict","message":"Already decided"}}"#), (409, #"{"detail":"already decided"}"#), (503, #"{"detail":"approval_expired"}"#), (409, "?")] {
            #expect(!failure(status, body).approvalExpired, "\(body)")
        }
    }

    @Test func 닿지_않는_까닭을_가려_말한다() {
        let tailnet = "https://host.tail1234.ts.net"
        for (error, server, up, problem) in [
            (URLError(.notConnectedToInternet), tailnet, true, .offline), (URLError(.cannotFindHost), tailnet, false, .tailscaleOff),
            (URLError(.timedOut), "http://100.100.1.2:8000", false, .tailscaleOff), (URLError(.timedOut), tailnet, true, .noAnswer),
            (URLError(.cannotConnectToHost), "https://example.com", false, .noAnswer), (URLError(.serverCertificateUntrusted), tailnet, true, .untrusted),
            (failure(401), tailnet, true, .badToken), (failure(502), tailnet, true, .serverDown), (failure(404), tailnet, true, .notOurServer),
            (ReconnectStopped(status: 401), tailnet, true, .badToken), (ReconnectStopped(status: 404), tailnet, true, .notOurServer),
            (URLError(.badServerResponse), tailnet, true, .serverDown), (URLError(.cancelled), tailnet, true, nil),
        ] as [(Error, String, Bool, ConnectionProblem?)] {
            #expect(ConnectionProblem(error, server: server, tailscaleUp: up) == problem, "\(error)")
        }
        #expect(isTailscaleAddress("100.64.0.1") && isTailscaleAddress("100.127.255.255"))
        #expect(!isTailscaleAddress("100.128.0.1") && !isTailscaleAddress("192.168.0.1"))
    }
}

/// 시험이 스스로 흘려보내는 시계.
private final class Clock: @unchecked Sendable {
    private let lock = NSLock()
    private var millis = 0
    private(set) var connections = 0

    var now: Int { lock.withLock { millis } }
    func pass(_ more: Int) { lock.withLock { millis += more } }
    func connect() -> Int { lock.withLock { connections += 1; return connections } }
}

extension ConnectionEvent {
    fileprivate var name: String {
        switch self {
        case .connecting: "connecting"
        case .message: "message"
        case .retrying(let seconds, _): "retry \(seconds)"
        case .unavailable(let stopped): "stopped \(stopped.status)"
        }
    }
}

private func events(_ count: Int, _ clock: Clock, _ connect: @escaping @Sendable (Int, AsyncThrowingStream<ServerEvent, Error>.Continuation) -> Void) async -> [String] {
    var seen: [String] = []
    let stream = reconnecting(connect: { AsyncThrowingStream { connect(clock.connect(), $0) } }, now: { clock.now }, sleep: { clock.pass($0 * 1_000) })
    for await event in stream {
        seen.append(event.name)
        if seen.count == count { break }
    }
    return seen
}

@Suite struct ReconnectTests {
    @Test func 기다리는_시간은_두_배씩_늘어_삼십_초에_머문다() {
        #expect((0..<7).map(retrySeconds) == [1, 2, 4, 8, 16, 30, 30])
    }

    @Test func 조용히_닫히면_다시_잇고_앞의_이벤트를_되풀이하지_않는다() async {
        let clock = Clock()
        let seen = await events(4, clock) { number, stream in
            if number > 1 { stream.yield(ServerEvent(.ready)) } else { stream.finish() }
        }
        #expect(seen == ["connecting", "retry 1", "connecting", "message"])
        #expect(clock.connections == 2)
    }

    @Test func 붙자마자_끊기면_갈수록_드물게_잇고_오래_붙어_있었으면_처음부터_센다() async {
        let clock = Clock()
        let seen = await events(9, clock) { number, stream in
            stream.yield(ServerEvent(.ready))
            Task {
                // 준비된 것을 앱이 본 뒤에 시간이 흐른다.
                try? await Task.sleep(for: .milliseconds(50))
                if number == 3 { clock.pass(30_000) }
                stream.finish(throwing: URLError(.networkConnectionLost))
            }
        }
        #expect(seen.filter { $0.hasPrefix("retry") } == ["retry 1", "retry 2", "retry 1"])
    }

    @Test func 서버가_거절하면_다시_잇지_않는다() async {
        let clock = Clock()
        let seen = await events(9, clock) { _, stream in stream.finish(throwing: ReconnectStopped(status: 401)) }
        #expect(seen == ["connecting", "stopped 401"])
        #expect(clock.connections == 1 && clock.now == 0)
    }
}
