import Foundation

public struct HTTPFailure: Error, Equatable {
    public let status: Int
    public let code: String?
    public let message: String?

    init(status: Int, body: Data) {
        self.status = status
        let root = try? JSONDecoder().decode([String: JSONValue].self, from: body)
        var said: [String: JSONValue] = [:]
        if case .object(let error)? = root?["error"] ?? root?["detail"] { said = error }
        code = said["code"]?.string
        message = said["message"]?.string ?? root?["detail"]?.string
    }

    /// 승인할 시간이 지나 서버가 실행하지 않았다.
    public var approvalExpired: Bool {
        status == 409 && (code == "approval_expired" || message == "승인 시간이 만료되어 실행하지 않았습니다")
    }

    /// 서버가 글을 받지 않은 것이 분명하다. 그 밖의 오류는 이미 받았을 수 있다.
    public var chatRejected: Bool {
        switch status {
        case 401: code == "unauthorized"
        case 422: code == "validation_error" || code == "file_not_attachable"
        default: false
        }
    }
}

public struct RuntimeAPI: Sendable {
    public let settings: ServerSettings
    private let base: URL
    private let configuration: URLSessionConfiguration
    private let session: URLSession

    /// 주소를 쓸 수 없으면 nil 이다.
    public init?(_ settings: ServerSettings, protocols: [AnyClass]? = nil) {
        guard let url = normalizeServerURL(settings.url).flatMap(URL.init(string:)), isValidToken(settings.token) else { return nil }
        self.settings = settings
        base = url
        configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 30
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.httpAdditionalHeaders = ["Accept": "application/json"]
        if let protocols { configuration.protocolClasses = protocols }
        session = URLSession(configuration: configuration, delegate: NoRedirect.shared, delegateQueue: nil)
    }

    public func close() { session.invalidateAndCancel() }

    // MARK: 채팅

    public func mainConversation() async throws -> Conversation { try await get(["conversations", "main"]) }

    public func messages(_ conversation: String, limit: Int, cursor: String? = nil, from: String? = nil) async throws -> MessagePage {
        try await get(["conversations", conversation, "messages"], ["limit": "\(limit)", "cursor": cursor, "from_message_id": from])
    }

    /// 낱말이 모두 든 글을 새것부터. 찾는 말이 서버의 접근 기록에 남지 않게 본문으로 보낸다.
    public func search(_ conversation: String, text: String, cursor: String? = nil) async throws -> FoundPage {
        try await call("POST", ["conversations", conversation, "messages", "search"], body: ["text": .string(text), "cursor": cursor.map(JSONValue.string) ?? .null])
    }

    /// `key` 는 같은 글을 다시 보낼 때도 같은 값을 써서 서버가 한 번만 받게 한다.
    public func send(_ text: String, to conversation: String, key: String, files: [String], replyTo: String?) async throws -> AcceptedMessage {
        try await call("POST", ["chat", "messages"], body: [
            "conversation_id": .string(conversation), "client_message_id": .string(key), "text": .string(text),
            "file_ids": .array(files.map(JSONValue.string)), "reply_to_message_id": replyTo.map(JSONValue.string) ?? .null,
        ], once: true)
    }

    public func task(_ id: String) async throws -> TaskInfo { try await get(["tasks", id]) }

    public func unfinishedTasks() async throws -> [TaskInfo] {
        let list: Listed<TaskInfo> = try await get(["tasks"], ["unfinished": "true"])
        return list.items
    }

    /// 이미 끝났으면 끝난 그대로 오므로 다시 불러도 된다.
    public func cancel(task: String) async throws -> TaskInfo { try await call("POST", ["tasks", task, "cancel"], timeout: 60) }

    // MARK: 승인

    public func pendingApprovals() async throws -> [Approval] {
        let list: Listed<Approval> = try await get(["approvals"], ["status": "pending"])
        return list.items.filter { $0.status == "pending" }
    }

    /// 됐는지 모르게 끝난 일. 새것부터다.
    public func unsureApprovals() async throws -> [Approval] {
        let list: Listed<Approval> = try await get(["approvals"], ["execution": "unknown"])
        return list.items
    }

    public func approval(_ id: String) async throws -> Approval { try await get(["approvals", id]) }

    public func decide(_ id: String, _ decision: String) async throws -> Approval {
        struct Reply: Decodable, Sendable { let approval: Approval }
        let reply: Reply = try await call("POST", ["approvals", id, "decision"], body: ["decision": .string(decision)], once: true)
        return reply.approval
    }

    /// 됐는지 모르던 일이 됐는지 알려 준다. 같은 답은 다시 보내도 된다.
    public func settle(_ id: String, done: Bool) async throws -> Approval {
        try await call("POST", ["approvals", id, "settle"], body: ["done": .bool(done)])
    }

    /// 기다리는 직접 확인과 로그인. 그 기능이 없는 서버면 비어 있다.
    public func handovers() async throws -> [Handover] { try await waiting(["browser", "handovers"]) }
    public func logins() async throws -> [LoginRequest] { try await waiting(["vault", "logins"]) }

    private func waiting<Item: Codable & Sendable>(_ path: [String]) async throws -> [Item] {
        do {
            let list: Listed<Item> = try await get(path)
            return list.items
        } catch let failure as HTTPFailure where [404, 405, 503].contains(failure.status) {
            return []
        }
    }

    // MARK: 알림

    /// 등록한 기기마다 알림이 따로 쌓인다. 같은 기기를 다시 등록해도 된다.
    public func register(device: String, name: String) async throws {
        let _: JSONValue = try await call("POST", ["devices", "register"], body: ["device_id": .string(device), "name": .string(String(name.prefix(100)))])
    }

    public func outbox(device: String, since: String?, limit: Int) async throws -> [OutboxItem] {
        let list: Listed<OutboxItem> = try await get(["devices", device, "notifications", "outbox"], ["limit": "\(limit)", "since_id": since])
        return list.items
    }

    // MARK: 파일

    func upload(name: String, mime: String, data: Data) async throws -> FileInfo {
        try await post(["files"], form: [.file("file", name: name, mime: mime, data)])
    }

    /// 영상은 장면만 올린다. 원본은 이 맥에 남는다.
    func uploadScenes(name: String, duration: Int, scenes: [(at: Int, jpeg: Data)]) async throws -> FileInfo {
        try await post(["files", "video"], form: [.text("name", name), .text("duration_ms", "\(duration)")] + scenes.enumerated().flatMap { number, scene in
            [.text("scenes_ms", "\(scene.at)"), .file("scenes", name: "\(number).jpg", mime: "image/jpeg", scene.jpeg)]
        })
    }

    private enum Part { case text(String, String), file(String, name: String, mime: String, Data) }

    private func post(_ path: [String], form: [Part]) async throws -> FileInfo {
        let boundary = "open-pickle-\(UUID().uuidString)"
        var body = Data()
        func add(_ text: String) { body.append(Data(text.utf8)) }
        for part in form {
            add("--\(boundary)\r\nContent-Disposition: form-data; ")
            switch part {
            case .text(let key, let value): add("name=\"\(key)\"\r\n\r\n\(value)")
            case .file(let key, let name, let mime, let data):
                let quoted = name.replacingOccurrences(of: "\"", with: "%22").components(separatedBy: .newlines).joined(separator: " ")
                add("name=\"\(key)\"; filename=\"\(quoted)\"\r\nContent-Type: \(mime)\r\n\r\n")
                body.append(data)
            }
            add("\r\n")
        }
        add("--\(boundary)--\r\n")
        var request = request("POST", path, timeout: 120)
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        request.httpBody = body
        return try await reply(to: request, on: session)
    }

    /// 파일이나 붙인 영상의 장면 하나를 `target` 에 받는다. 끝까지 받은 것만 남는다.
    public func download(_ id: String, scene: Int? = nil, to target: URL) async throws {
        let (received, response) = try await session.download(for: request("GET", ["files", id] + (scene.map { ["scenes", "\($0)"] } ?? []), timeout: 120))
        defer { try? FileManager.default.removeItem(at: received) }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200 else { throw HTTPFailure(status: status, body: Data()) }
        try? FileManager.default.removeItem(at: target)
        try FileManager.default.moveItem(at: received, to: target)
    }

    // MARK: 실시간

    /// 연결 하나. 끊기면 끝나고, 서버가 거절하면 `ReconnectStopped` 를 던진다.
    func events() -> AsyncThrowingStream<ServerEvent, Error> {
        AsyncThrowingStream { events in
            var parts = URLComponents(url: base.appending(path: "ws/chat"), resolvingAgainstBaseURL: false)!
            parts.scheme = parts.scheme == "https" ? "wss" : "ws"
            var request = URLRequest(url: parts.url!, timeoutInterval: 10)
            request.setValue("Bearer \(settings.token)", forHTTPHeaderField: "Authorization")
            // 폰이 할 수 있다고 알린 것(연락처와 일정 찾기, 로그인 카드)을 서버가 이 연결의 것으로 덮어쓰지 않게 한다.
            request.setValue("mac", forHTTPHeaderField: "X-App")
            let socket = session.webSocketTask(with: request)
            socket.maximumMessageSize = 16 * 1024 * 1024
            let answered = Pong()
            let work = Task {
                let decoder = Self.decoder()
                do {
                    while true {
                        guard case .string(let text) = try await socket.receive() else { continue }
                        if let event = try? decoder.decode(ServerEvent.self, from: Data(text.utf8)) { events.yield(event) }
                    }
                } catch {
                    let status = (socket.response as? HTTPURLResponse)?.statusCode ?? 0
                    if (400..<500).contains(status), status != 408 {
                        events.finish(throwing: ReconnectStopped(status: status))
                    } else if [1008, 4401, 4403].contains(socket.closeCode.rawValue) {
                        events.finish(throwing: ReconnectStopped(status: 401))
                    } else {
                        events.finish(throwing: error)
                    }
                }
            }
            // 조용히 끊긴 연결은 읽기만 해서는 알 수 없다.
            let ping = Task {
                while (try? await Task.sleep(for: .seconds(20))) != nil {
                    guard answered.ask() else { return socket.cancel(with: .goingAway, reason: nil) }
                    socket.sendPing { if $0 == nil { answered.hear() } }
                }
            }
            events.onTermination = { _ in
                work.cancel()
                ping.cancel()
                socket.cancel(with: .goingAway, reason: nil)
            }
            socket.resume()
        }
    }

    public func connection() -> AsyncStream<ConnectionEvent> { reconnecting(connect: events) }

    // MARK: 안쪽

    private static func decoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    private func request(_ method: String, _ path: [String], _ query: [String: String?] = [:], timeout: TimeInterval) -> URLRequest {
        var url = base.appending(components: "api", "v1")
        for part in path { url.append(component: part) }
        let items = query.compactMap { key, value in value.map { URLQueryItem(name: key, value: $0) } }
        if !items.isEmpty { url.append(queryItems: items.sorted { $0.name < $1.name }) }
        var request = URLRequest(url: url, timeoutInterval: timeout)
        request.httpMethod = method
        request.setValue("Bearer \(settings.token)", forHTTPHeaderField: "Authorization")
        return request
    }

    private func get<Reply: Decodable & Sendable>(_ path: [String], _ query: [String: String?] = [:]) async throws -> Reply {
        try await reply(to: request("GET", path, query, timeout: 30), on: session)
    }

    /// `once` 는 두 번 가면 안 되는 요청이다. 끊긴 연결을 다시 쓰다 실패하면 갔는지 알 수 없으므로 늘 새로 연결한다.
    private func call<Reply: Decodable & Sendable>(
        _ method: String, _ path: [String], body: [String: JSONValue]? = nil, timeout: TimeInterval = 30, once: Bool = false
    ) async throws -> Reply {
        var request = request(method, path, timeout: timeout)
        if let body {
            request.httpBody = try JSONEncoder().encode(body)
            request.setValue("application/json; charset=utf-8", forHTTPHeaderField: "Content-Type")
        }
        guard once else { return try await reply(to: request, on: session) }
        let fresh = URLSession(configuration: configuration, delegate: NoRedirect.shared, delegateQueue: nil)
        defer { fresh.finishTasksAndInvalidate() }
        return try await reply(to: request, on: fresh)
    }

    private func reply<Reply: Decodable & Sendable>(to request: URLRequest, on session: URLSession) async throws -> Reply {
        let (data, response) = try await session.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else { throw HTTPFailure(status: status, body: data) }
        return try Self.decoder().decode(Reply.self, from: data)
    }

    // MARK: 관리 창의 목록

    func list<Item: Codable & Sendable>(_ path: [String]) async -> ListState<Item> {
        guard let (status, data) = try? await answer("GET", path) else { return .unavailable }
        switch status {
        case 200: return (try? Self.decoder().decode(Listed<Item>.self, from: data)).map { .items($0.items) } ?? .unavailable
        case 401, 403: return .signInRequired
        case 404: return .unsupported
        case 503 where HTTPFailure(status: status, body: data).code == "vault_disabled": return .unsupported
        default: return .unavailable
        }
    }

    /// 스스로 다시 보내지 않는다. 답을 받지 못했으면 서버가 처리했는지 모른다.
    func write<Item: Codable & Sendable>(
        _ method: String, _ path: [String], _ body: [String: JSONValue]? = nil, timeout: TimeInterval = 20
    ) async -> WriteOutcome<Item> {
        guard let (status, data) = try? await answer(method, path, body, timeout: timeout) else { return .unconfirmed }
        switch status {
        case 200, 201: return (try? Self.decoder().decode(Item.self, from: data)).map { .saved($0) } ?? .unconfirmed
        case 202, 204: return .done
        case 401, 403: return .signInRequired
        case 404: return .gone
        case 409, 422: return HTTPFailure(status: status, body: data).message.map { .rejected($0) } ?? .unavailable
        default: return .unavailable
        }
    }

    func answer(_ method: String, _ path: [String], _ body: [String: JSONValue]? = nil, timeout: TimeInterval = 20) async throws -> (status: Int, data: Data) {
        var request = request(method, path, timeout: timeout)
        if let body {
            request.httpBody = try JSONEncoder().encode(body)
            request.setValue("application/json; charset=utf-8", forHTTPHeaderField: "Content-Type")
        }
        let fresh = URLSession(configuration: configuration, delegate: NoRedirect.shared, delegateQueue: nil)
        defer { fresh.finishTasksAndInvalidate() }
        let (data, response) = try await fresh.data(for: request)
        return ((response as? HTTPURLResponse)?.statusCode ?? 0, data)
    }
}

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    static let shared = NoRedirect()

    func urlSession(
        _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest
    ) async -> URLRequest? { nil }
}

/// 앞서 보낸 핑의 답이 왔는지.
private final class Pong: @unchecked Sendable {
    private let lock = NSLock()
    private var waiting = false

    /// 앞의 핑에 답이 없었으면 false.
    func ask() -> Bool { lock.withLock { defer { waiting = true }; return !waiting } }
    func hear() { lock.withLock { waiting = false } }
}
