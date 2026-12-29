import Foundation

public struct ServerSettings: Equatable, Sendable, CustomStringConvertible {
    public let url: String
    public let token: String

    public init(url: String, token: String) { (self.url, self.token) = (url, token) }

    public var description: String { "ServerSettings(\(url))" }
}

/// 저장할 수 있는 서버 주소로 정리한다. http 는 터널 안(Tailscale)과 이 맥에서만 받는다. 쓸 수 없는 주소면 nil 이다.
public func normalizeServerURL(_ input: String) -> String? {
    let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
    guard var parts = URLComponents(string: text), let host = parts.host?.lowercased(), !host.isEmpty else { return nil }
    let scheme = parts.scheme?.lowercased()
    guard scheme == "https" || (scheme == "http" && (["localhost", "127.0.0.1"].contains(host) || host.hasSuffix(".ts.net"))) else { return nil }
    guard parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil else { return nil }
    parts.scheme = scheme
    var url = parts.string ?? text
    while url.hasSuffix("/") { url.removeLast() }
    return url
}

/// Authorization 헤더에 넣을 수 있는 토큰인지.
public func isValidToken(_ token: String) -> Bool {
    !token.isEmpty && token.unicodeScalars.allSatisfy { ("!"..."~").contains($0) }
}

/// 서버에 닿지 못한 까닭.
public enum ConnectionProblem: Equatable, Sendable {
    case offline, tailscaleOff, noAnswer, serverDown, badToken, notOurServer, untrusted

    public init?(_ error: Error, server: String, tailscaleUp: Bool = isTailscaleUp()) {
        if let stopped = error as? ReconnectStopped {
            self = [401, 403].contains(stopped.status) ? .badToken : .notOurServer
        } else if let failure = error as? HTTPFailure {
            switch failure.status {
            case 401, 403: self = .badToken
            case 404, 405: self = .notOurServer
            case 500...: self = .serverDown
            default: return nil
            }
        } else if error is DecodingError {
            self = .notOurServer
        } else if let error = error as? URLError {
            let host = URLComponents(string: server)?.host ?? ""
            let tailnet = host.hasSuffix(".ts.net") || isTailscaleAddress(host)
            switch error.code {
            case .cancelled: return nil
            case .badServerResponse: self = .serverDown
            case .notConnectedToInternet, .dataNotAllowed: self = .offline
            case .secureConnectionFailed where !tailnet || tailscaleUp: self = .untrusted
            case .serverCertificateUntrusted, .serverCertificateHasBadDate, .serverCertificateHasUnknownRoot,
                 .serverCertificateNotYetValid: self = .untrusted
            default: self = tailnet && !tailscaleUp ? .tailscaleOff : .noAnswer
            }
        } else {
            return nil
        }
    }

    public var explanation: String {
        switch self {
        case .offline: "인터넷에 연결되어 있지 않습니다"
        case .tailscaleOff: "이 맥의 Tailscale이 꺼져 있습니다"
        case .noAnswer: "서버가 답하지 않습니다. 서버가 켜져 있는지 확인하세요"
        case .serverDown: "서버에 문제가 생겨 답하지 못했습니다"
        case .badToken: "토큰이 맞지 않습니다. 설정에서 토큰을 확인하세요"
        case .notOurServer: "이 주소에 오픈 피클 서버가 없습니다. 설정에서 주소를 확인하세요"
        case .untrusted: "서버의 인증서를 믿을 수 없어 연결하지 않았습니다"
        }
    }
}

/// Tailscale 이 나눠 주는 100.64.0.0/10 안의 주소인지.
func isTailscaleAddress(_ address: String) -> Bool {
    let parts = address.split(separator: ".").compactMap { UInt8($0) }
    return parts.count == 4 && parts[0] == 100 && (64...127).contains(parts[1])
}

/// Tailscale 을 켜면 이 맥의 터널 장치에 그 주소가 생긴다.
public func isTailscaleUp() -> Bool {
    var list: UnsafeMutablePointer<ifaddrs>?
    guard getifaddrs(&list) == 0 else { return false }
    defer { freeifaddrs(list) }
    return sequence(first: list, next: { $0?.pointee.ifa_next }).contains { item in
        guard let item = item?.pointee, let address = item.ifa_addr, address.pointee.sa_family == UInt8(AF_INET),
              String(cString: item.ifa_name).hasPrefix("utun") else { return false }
        return address.withMemoryRebound(to: sockaddr_in.self, capacity: 1) {
            isTailscaleAddress(String(cString: inet_ntoa($0.pointee.sin_addr)))
        }
    }
}

public enum ConnectionEvent: Sendable {
    case connecting
    case message(ServerEvent)
    case retrying(seconds: Int, Error?)
    /// 다시 연결해도 같을 것이라 멈췄다.
    case unavailable(ReconnectStopped)
}

/// 서버가 연결을 거절했다. 저절로 다시 연결하지 않는다.
public struct ReconnectStopped: Error, Equatable {
    public let status: Int
}

func retrySeconds(attempt: Int) -> Int { min(1 << min(max(attempt, 0), 5), 30) }

/// 읽는 연결만 다시 잇는다. 채팅이나 승인을 다시 보내지 않는다.
func reconnecting(
    connect: @escaping @Sendable () -> AsyncThrowingStream<ServerEvent, Error>,
    now: @escaping @Sendable () -> Int = uptimeMillis,
    sleep: @escaping @Sendable (Int) async throws -> Void = { try await Task.sleep(for: .seconds($0)) }
) -> AsyncStream<ConnectionEvent> {
    AsyncStream { events in
        let work = Task {
            defer { events.finish() }
            var attempt = 0
            while !Task.isCancelled {
                events.yield(.connecting)
                var readyAt: Int?
                var failure: Error?
                do {
                    for try await event in connect() {
                        if case .ready = event.body, readyAt == nil { readyAt = now() }
                        events.yield(.message(event))
                    }
                } catch let stopped as ReconnectStopped {
                    events.yield(.unavailable(stopped))
                    return
                } catch {
                    failure = error
                }
                // 붙자마자 끊기는 서버에는 갈수록 드물게 다시 잇는다.
                if let readyAt, now() - readyAt >= 30_000 { attempt = 0 }
                let wait = retrySeconds(attempt: attempt)
                events.yield(.retrying(seconds: wait, failure))
                guard (try? await sleep(wait)) != nil else { return }
                attempt = min(attempt + 1, 5)
            }
        }
        events.onTermination = { _ in work.cancel() }
    }
}

/// 이 맥이 켜진 뒤 흐른 시간. 잠든 동안도 센다.
public func uptimeMillis() -> Int { Int(clock_gettime_nsec_np(CLOCK_MONOTONIC) / 1_000_000) }
