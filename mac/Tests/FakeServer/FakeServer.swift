import Foundation
import OpenPickleKit

/// 시험마다 하나씩 두는 가짜 서버. 정해 둔 답을 하고 받은 요청을 적어 둔다.
public final class FakeServer: @unchecked Sendable {
    public struct Request: Sendable {
        public let method: String
        public let path: String
        public let query: [String: String]
        public let body: [String: JSONValue]
        public let headers: [String: String]
    }

    public typealias Answer = @Sendable (Request) async throws -> (status: Int, json: String)

    private static let lock = NSLock()
    nonisolated(unsafe) private static var servers: [String: FakeServer] = [:]

    public let host = "\(UUID().uuidString.lowercased()).test"
    private let lock = NSLock()
    private var answers: [String: Answer] = [:]
    private var received: [Request] = []

    public init() {
        Self.lock.withLock { Self.servers[host] = self }
        on("GET /conversations/main") { _ in (200, #"{"id":"conv_main","updated_at":"2026-12-29T00:00:00Z"}"#) }
        on("GET /conversations/conv_main/messages") { _ in (200, #"{"items":[]}"#) }
        for list in ["approvals", "tasks", "browser/handovers", "vault/logins"] { on("GET /\(list)") { _ in (200, #"{"items":[]}"#) } }
    }

    public var api: RuntimeAPI { RuntimeAPI(ServerSettings(url: "https://\(host)", token: "test-token"), protocols: [Route.self])! }
    public var requests: [Request] { lock.withLock { received } }
    public func requests(_ route: String) -> [Request] { requests.filter { "\($0.method) \($0.path)" == route } }

    /// `route` 는 "GET /tasks/t1" 처럼 적는다.
    public func on(_ route: String, _ answer: @escaping Answer) { lock.withLock { answers[route] = answer } }
    public func on(_ route: String, _ json: String) { on(route) { _ in (200, json) } }

    fileprivate static func at(_ host: String) -> FakeServer? { lock.withLock { servers[host] } }

    fileprivate func take(_ request: Request) async throws -> (status: Int, json: String) {
        let answer = lock.withLock {
            received.append(request)
            return answers["\(request.method) \(request.path)"]
        }
        return try await answer?(request) ?? (404, #"{"error":{"code":"not_found","message":"없습니다"}}"#)
    }

    private final class Route: URLProtocol, @unchecked Sendable {
        private var work: Task<Void, Never>?

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

        override func startLoading() {
            let url = request.url!
            let parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
            let query = Dictionary((parts?.queryItems ?? []).map { ($0.name, $0.value ?? "") }, uniquingKeysWith: { first, _ in first })
            let got = Request(
                method: request.httpMethod ?? "GET", path: url.path.replacingOccurrences(of: "/api/v1", with: ""), query: query,
                body: (try? JSONDecoder().decode([String: JSONValue].self, from: read())) ?? [:], headers: request.allHTTPHeaderFields ?? [:]
            )
            let answering: @Sendable () async -> Void = { await self.answer(got, url) }
            work = Task(operation: answering)
        }

        @Sendable private func answer(_ got: Request, _ url: URL) async {
            do {
                guard let server = FakeServer.at(url.host() ?? "") else { throw URLError(.cannotConnectToHost) }
                let (status, json) = try await server.take(got)
                if Task.isCancelled { return }
                client?.urlProtocol(self, didReceive: HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil)!, cacheStoragePolicy: .notAllowed)
                client?.urlProtocol(self, didLoad: Data(json.utf8))
                client?.urlProtocolDidFinishLoading(self)
            } catch {
                client?.urlProtocol(self, didFailWithError: error)
            }
        }

        override func stopLoading() { work?.cancel() }

        private func read() -> Data {
            guard let stream = request.httpBodyStream else { return request.httpBody ?? Data() }
            stream.open()
            defer { stream.close() }
            var data = Data()
            var buffer = [UInt8](repeating: 0, count: 4_096)
            while case let count = stream.read(&buffer, maxLength: buffer.count), count > 0 { data.append(contentsOf: buffer[..<count]) }
            return data
        }
    }
}
