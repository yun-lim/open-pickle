import FakeServer
import Foundation
import Testing
@testable import OpenPickleKit

/// 채팅의 상태가 서버와 어떻게 맞춰지는지. 두 번 가면 안 되는 글과 승인을 주로 본다.

private func message(_ id: String, _ role: String, _ minute: Int, task: String? = nil, text: String? = nil) -> ChatMessage {
    ChatMessage(id: id, conversationId: "conv_main", role: role, text: text ?? id, taskId: task, createdAt: String(format: "2026-12-29T01:%02d:00Z", minute))
}

private func json(_ value: some Encodable) -> String {
    let encoder = JSONEncoder()
    encoder.keyEncodingStrategy = .convertToSnakeCase
    return String(decoding: try! encoder.encode(value), as: UTF8.self)
}

private func approval(_ id: String, status: String = "pending", seconds: Double = 600, execution: String? = nil, settled: String? = nil) -> Approval {
    Approval(
        id: id, taskId: "t1", toolName: "gmail_send", summary: "메일 보내기", risk: "high", status: status,
        expiresAt: serverText(.now.addingTimeInterval(seconds)), execution: execution, settled: settled
    )
}

private func accepted(_ message: String, _ task: String, status: String = "queued") -> String {
    #"{"message_id":"\#(message)","conversation_id":"conv_main","task_id":"\#(task)","status":"\#(status)","created_at":"2026-12-29T01:30:00Z"}"#
}

private func event(_ type: String, _ data: String, at minute: Int = 40) throws -> ConnectionEvent {
    let text = #"{"type":"\#(type)","ts":"2026-12-29T01:\#(minute):00Z","data":\#(data)}"#
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    return .message(try decoder.decode(ServerEvent.self, from: Data(text.utf8)))
}

private let ready = ConnectionEvent.message(ServerEvent(.ready, ts: "2026-12-29T01:29:00Z"))
private let lost = ConnectionEvent.retrying(seconds: 1, URLError(.networkConnectionLost))

extension FakeServer {
    fileprivate func history(_ messages: ChatMessage...) { on("GET /conversations/conv_main/messages", json(MessagePage(items: messages))) }

    fileprivate func approvals(pending: [Approval] = [], unsure: [Approval] = []) {
        on("GET /approvals") { (200, json(Listed(items: $0.query["status"] == "pending" ? pending : unsure))) }
    }
}

@MainActor
private func until(_ what: Comment, _ done: () -> Bool) async throws {
    for _ in 0..<300 where !done() { try await Task.sleep(for: .milliseconds(10)) }
    try #require(done(), what)
}

@MainActor
@Suite struct ChatModelTests {
    let server = FakeServer()

    private func opened() async -> ChatModel {
        let chat = ChatModel(api: server.api)
        await chat.receive(ready)
        return chat
    }

    // MARK: 끊겼다가 다시 연결됨

    @Test func 다시_연결되면_글과_승인과_하던_일을_다시_읽고_아무것도_다시_보내지_않는다() async throws {
        server.history(message("q1", "user", 1, task: "t1"))
        server.approvals(pending: [approval("a1")])
        server.on("GET /tasks/t1", #"{"id":"t1","status":"waiting_approval","steps":["메일 찾기"]}"#)
        let chat = await opened()
        try await until("하던 일") { chat.bubbles.last?.live?.phase == .approval }
        #expect(chat.approvals.map(\.id) == ["a1"] && chat.approvalsSynced && chat.online)

        await chat.receive(lost)
        #expect(!chat.online && !chat.approvalsSynced)
        // 끊긴 동안에는 카드가 보여도 누를 수 없다.
        chat.decide(try #require(chat.approvals.first), approve: true)
        #expect(chat.deciding.isEmpty)

        // 그사이 다른 기기에서 승인해 답까지 왔다.
        server.history(message("q1", "user", 1, task: "t1"), message("a", "assistant", 5, task: "t1", text: "보냈습니다."))
        server.approvals()
        server.on("GET /tasks/t1", #"{"id":"t1","status":"completed"}"#)
        await chat.receive(.connecting)
        await chat.receive(ready)
        #expect(chat.bubbles.map(\.text) == ["q1", "보냈습니다."])
        #expect(chat.bubbles.allSatisfy { $0.live == nil })
        #expect(chat.approvals.isEmpty && chat.approvalsSynced)
        #expect(chat.status == ConnectionStatus("실시간 연결됨", .connected))
        #expect(server.requests.allSatisfy { $0.method == "GET" })
    }

    @Test func 답이_오다가_끊기면_쓰던_글을_두고_이어서_받는다() async throws {
        server.history(message("q1", "user", 1, task: "t1"))
        server.on("GET /tasks/t1", #"{"id":"t1","status":"running","steps":[]}"#)
        let chat = await opened()
        func delta(_ text: String, replace: Bool) throws -> ConnectionEvent {
            try event("chat.delta", #"{"conversation_id":"conv_main","task_id":"t1","message_id":"a1","delta":"\#(text)","replace":\#(replace)}"#)
        }
        await chat.receive(try delta("첫째. ", replace: false))
        await chat.receive(lost)
        #expect(chat.bubbles.last?.text == "첫째. ")
        await chat.receive(ready)
        // 서버는 다시 이은 연결에 여기까지의 글을 한 번에 보낸다.
        await chat.receive(try delta("첫째. 둘째. ", replace: true))
        await chat.receive(try delta("셋째.", replace: false))
        #expect(chat.bubbles.map(\.text) == ["q1", "첫째. 둘째. 셋째."])
    }

    @Test func 목록을_읽는_사이_온_승인을_늦은_목록으로_덮지_않는다() async throws {
        let chat = await opened()
        let (first, second) = (approval("a1"), approval("a2"))
        let asked = Counter()
        server.on("GET /approvals") { request in
            guard request.query["status"] == "pending" else { return (200, #"{"items":[]}"#) }
            guard asked.next() == 1 else { return (200, json(Listed(items: [first, second]))) }
            try await Task.sleep(for: .milliseconds(200))
            return (200, json(Listed(items: [first])))
        }
        async let syncing: Void = chat.syncChat()
        try await until("목록을 읽기 시작함") { asked.count == 1 }
        await chat.receive(try event("approval.requested", #"{"approval":\#(json(second))}"#))
        await syncing
        #expect(chat.approvals.map(\.id) == ["a1", "a2"])
    }

    // MARK: 보내기

    @Test func 응답을_놓친_글은_저절로_다시_보내지_않고_재시도는_같은_열쇠로_한다() async throws {
        let chat = await opened()
        server.on("POST /chat/messages") { _ in throw URLError(.networkConnectionLost) }
        #expect(chat.send("우유 사다 줘"))
        try await until("실패") { chat.failedDraft != nil }
        #expect(chat.failedDraft?.issue == .unconfirmed)
        #expect(chat.bubbles.map(\.issue) == [.unconfirmed])
        #expect(chat.bubbles.allSatisfy { $0.live == nil })

        await chat.receive(lost)
        await chat.receive(ready)
        #expect(server.requests("POST /chat/messages").count == 1, "다시 연결되어도 보내지 않는다")
        #expect(chat.failedDraft != nil)

        server.on("POST /chat/messages", accepted("m1", "t1"))
        chat.retryFailedDraft()
        try await until("재시도") { !chat.sending }
        let sent = server.requests("POST /chat/messages")
        #expect(sent.count == 2)
        #expect(Set(sent.map { $0.body["client_message_id"]?.string }).count == 1)
        #expect(chat.failedDraft == nil)
        #expect(chat.bubbles.map(\.id).filter { !$0.hasPrefix("live") } == ["m1"])
    }

    @Test func 놓친_글이_서버에_있으면_실패_안내를_지운다() async throws {
        let chat = await opened()
        server.on("POST /chat/messages") { _ in throw URLError(.timedOut) }
        chat.send("우유 사다 줘")
        try await until("실패") { chat.failedDraft != nil }
        server.history(message("m1", "user", 30, task: "t1", text: "우유 사다 줘"), message("a1", "assistant", 31, task: "t1"))
        await chat.receive(lost)
        await chat.receive(ready)
        #expect(chat.failedDraft == nil)
        #expect(chat.bubbles.map(\.id) == ["m1", "a1"])
    }

    @Test func 거절된_글과_채팅을_열지_못한_글을_가려_말한다() async throws {
        let chat = await opened()
        server.on("POST /chat/messages") { _ in (422, #"{"error":{"code":"validation_error"}}"#) }
        chat.send("거절될 글")
        try await until("거절") { chat.failedDraft != nil }
        #expect(chat.failedDraft?.issue == .rejected)

        let closed = FakeServer()
        closed.on("GET /conversations/main") { _ in throw URLError(.cannotConnectToHost) }
        let other = ChatModel(api: closed.api)
        other.send("보내지 못할 글")
        try await until("열지 못함") { other.failedDraft != nil }
        #expect(other.failedDraft?.issue == .notSent)
        #expect(closed.requests("POST /chat/messages").isEmpty)
    }

    @Test func 잇달아_보낸_두_질문이_저마다_답을_받는다() async throws {
        let chat = await opened()
        let sent = Counter()
        server.on("POST /chat/messages") { _ in
            let number = sent.next()
            try await Task.sleep(for: .milliseconds(50))
            return (202, accepted("q\(number)", "t\(number)"))
        }
        #expect(chat.send("첫째 질문"))
        #expect(!chat.send("둘째 질문"), "접수하는 중에는 받지 않아 입력 칸에 그대로 남는다")
        try await until("첫째 접수") { !chat.sending }
        #expect(chat.send("둘째 질문"))
        try await until("둘째 접수") { !chat.sending }
        #expect(chat.bubbles.compactMap(\.live).count == 2)

        func done(_ number: Int, at minute: Int) throws -> ConnectionEvent {
            try event("chat.completed", #"{"conversation_id":"conv_main","task_id":"t\#(number)","message_id":"a\#(number)","text":"답 \#(number)"}"#, at: minute)
        }
        await chat.receive(try done(2, at: 41))
        await chat.receive(try done(1, at: 42))
        #expect(chat.bubbles.map(\.text) == ["첫째 질문", "둘째 질문", "답 2", "답 1"])
        #expect(quotes(chat.bubbles).mapValues(\.id) == ["a1": "q1"])
        #expect(server.requests("POST /chat/messages").count == 2)
    }

    @Test func 다른_대화의_답은_버리고_승인은_보인다() async throws {
        let chat = await opened()
        await chat.receive(try event("chat.completed", #"{"conversation_id":"conv_job","task_id":"t7","message_id":"a7","text":"뒤에서 한 일"}"#))
        await chat.receive(try event("error", #"{"task_id":"t7","message":"뒤에서 난 오류"}"#))
        #expect(chat.bubbles.isEmpty)
        await chat.receive(try event("approval.requested", #"{"approval":\#(json(approval("a7")))}"#))
        #expect(chat.approvals.map(\.id) == ["a7"])
    }

    @Test func 멈추면_한_번만_보내고_못_멈췄으면_알린다() async throws {
        server.history(message("q1", "user", 1, task: "t1"))
        server.on("GET /tasks/t1", #"{"id":"t1","status":"running","steps":["웹 검색"]}"#)
        let chat = await opened()
        try await until("하던 일") { chat.bubbles.last?.live?.doing == "웹 검색" }
        server.on("POST /tasks/t1/cancel") { _ in throw URLError(.timedOut) }
        chat.stop("t1")
        #expect(chat.bubbles.last?.live?.stopping == true)
        try await until("못 멈춤") { chat.notice != nil }
        #expect(chat.bubbles.last?.live?.stopping == false)
        #expect(server.requests("POST /tasks/t1/cancel").count == 1)

        server.on("POST /tasks/t1/cancel", #"{"id":"t1","status":"canceled"}"#)
        chat.stop("t1")
        try await until("멈춤") { chat.bubbles.last?.live?.phase == .stopped }
        #expect(chat.notice == nil)
    }

    // MARK: 승인

    @Test func 승인은_한_번만_가고_서버가_적은_대로_알린다() async throws {
        for (approve, decision, status, said) in [(true, "approve", "approved", "승인 기록됨 · 도구 실행 결과는 별도 확인"), (false, "reject", "rejected", "거절 기록됨")] {
            let server = FakeServer()
            let card = approval("a1")
            server.approvals(pending: [card])
            server.on("POST /approvals/a1/decision") { _ in
                try await Task.sleep(for: .milliseconds(50))
                return (200, #"{"approval":\#(json(approval("a1", status: status)))}"#)
            }
            let chat = ChatModel(api: server.api)
            await chat.receive(ready)
            chat.decide(card, approve: approve)
            chat.decide(card, approve: approve)
            chat.decide(card, approve: !approve)
            try await until("결정") { chat.deciding.isEmpty }
            #expect(server.requests("POST /approvals/a1/decision").map { $0.body["decision"]?.string } == [decision])
            #expect(chat.approvals.isEmpty && chat.notice == said)
        }
    }

    @Test func 시간이_지난_승인은_보내지_않는다() async {
        let card = approval("a1", seconds: -1)
        server.approvals(pending: [card])
        let chat = await opened()
        chat.decide(card, approve: true)
        #expect(chat.deciding.isEmpty)
        #expect(server.requests("POST /approvals/a1/decision").isEmpty)
    }

    @Test func 카드가_바뀌었으면_앞의_카드로_누른_것은_보내지_않는다() async throws {
        let card = approval("a1")
        server.approvals(pending: [card])
        let chat = await opened()
        var changed = card
        changed.arguments = ["to": .string("other@example.com")]
        await chat.receive(try event("approval.requested", #"{"approval":\#(json(changed))}"#))
        #expect(chat.approvals == [changed])
        chat.decide(card, approve: true)
        #expect(chat.deciding.isEmpty)
        #expect(server.requests("POST /approvals/a1/decision").isEmpty)
    }

    @Test(arguments: [
        (409, #"{"error":{"code":"approval_expired"}}"#, "expired", true), (409, #"{"error":{"code":"conflict"}}"#, "expired", true),
        (409, #"{"error":{"code":"conflict"}}"#, "approved", false), (503, "", "expired", false), (0, "", "expired", true), (0, "", "pending", false),
    ])
    func 늦게_누른_승인은_다시_보내지_않고_지난_것인지만_묻는다(_ status: Int, _ body: String, _ now: String, _ expired: Bool) async throws {
        let card = approval("a1")
        server.approvals(pending: [card])
        server.on("POST /approvals/a1/decision") { _ in
            if status == 0 { throw URLError(.networkConnectionLost) }
            return (status, body)
        }
        server.on("GET /approvals/a1", json(approval("a1", status: now)))
        let chat = await opened()
        chat.decide(card, approve: true)
        try await until("결정") { chat.deciding.isEmpty }
        #expect(server.requests("POST /approvals/a1/decision").count == 1)
        #expect(chat.approvals.isEmpty == expired)
        #expect((chat.notice == approvalExpiredText) == expired)
        if !expired {
            #expect(!chat.approvalsSynced && chat.canRetryNow, "목록을 다시 읽기 전에는 누를 수 없다")
            chat.decide(card, approve: true)
            #expect(server.requests("POST /approvals/a1/decision").count == 1)
        }
    }

    // MARK: 됐는지 모르는 일

    @Test func 됐는지_모르는_일은_그_답_아래에서_알려_줄_수_있다() async throws {
        server.history(message("q1", "user", 1, task: "t1"), message("a1", "assistant", 2, task: "t1", text: "메일 보내기\n\(unsureSaid)"))
        server.approvals(unsure: [approval("a2", status: "approved", execution: "unknown"), approval("a1", status: "approved", execution: "unknown")])
        let chat = await opened()
        let answer = try #require(chat.bubbles.last)
        #expect(chat.unsure(under: answer).map(\.id) == ["a1", "a2"])
        #expect(chat.unsure(under: chat.bubbles[0]).isEmpty)

        server.on("POST /approvals/a1/settle", json(approval("a1", status: "approved", execution: "unknown", settled: "done")))
        chat.tell(chat.unsure[0], done: true)
        chat.tell(chat.unsure[0], done: true)
        try await until("알려 줌") { chat.telling.isEmpty }
        #expect(server.requests("POST /approvals/a1/settle").map(\.body) == [["done": .bool(true)]])
        #expect(chat.unsure[0].settled == "done")

        server.on("POST /approvals/a2/settle") { _ in (503, "") }
        chat.tell(chat.unsure[1], done: false)
        try await until("못 적음") { chat.telling.isEmpty }
        #expect(chat.notice == "다시 할 수 있는 일인지 확인하지 못했습니다. 잠시 뒤 다시 눌러 주세요.")
    }

    // MARK: 대화 지우기와 이 맥에 둔 글

    @Test func 대화를_지우면_화면과_이_맥에_둔_글이_없어지고_새_채팅을_연다() async throws {
        let folder = URL.temporaryDirectory.appending(path: "op-mac-test-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: folder) }
        let saved = SavedChat(folder: folder)
        server.history(message("q1", "user", 1, task: "t1"), message("a1", "assistant", 2, task: "t1"))
        let chat = ChatModel(api: server.api, saved: saved)
        await chat.receive(ready)
        saved.finishWriting()
        #expect(saved.load(server: server.api.settings.url)?.map(\.id) == ["q1", "a1"])
        let mode = try FileManager.default.attributesOfItem(atPath: folder.appending(path: "last-chat.json").path)[.posixPermissions] as? Int
        #expect(mode == 0o600)
        #expect(saved.load(server: "https://other.example.com") == nil)

        server.on("GET /conversations/conv_main/messages") { _ in (404, #"{"error":{"code":"not_found"}}"#) }
        server.on("GET /conversations/main", #"{"id":"conv_new","updated_at":"2026-12-29T01:40:00Z"}"#)
        server.on("GET /conversations/conv_new/messages", #"{"items":[]}"#)
        await chat.receive(try event("conversation.deleted", #"{"conversation_id":"conv_main"}"#))
        #expect(chat.bubbles.isEmpty)
        saved.finishWriting()
        #expect(saved.load(server: server.api.settings.url)?.isEmpty != false)
        try await until("새 채팅") { !server.requests("GET /conversations/conv_new/messages").isEmpty }
        server.on("POST /chat/messages", accepted("m1", "t1"))
        chat.send("새 글")
        try await until("보냄") { !chat.sending }
        #expect(server.requests("POST /chat/messages").map { $0.body["conversation_id"] } == [.string("conv_new")])
    }

    @Test func 켜자마자_둔_글을_보이고_그사이_지운_글은_서버를_읽으면_없어진다() async throws {
        let folder = URL.temporaryDirectory.appending(path: "op-mac-test-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: folder) }
        let saved = SavedChat(folder: folder)
        saved.save([message("old", "user", 1), message("q1", "user", 2)], server: server.api.settings.url)
        saved.finishWriting()
        let chat = ChatModel(api: server.api, saved: saved)
        #expect(chat.bubbles.map(\.id) == ["old", "q1"])
        server.history(message("q1", "user", 2), message("a1", "assistant", 3))
        await chat.receive(ready)
        #expect(chat.bubbles.map(\.id) == ["q1", "a1"])
    }

    @Test func 옛_서버와_읽지_못한_것을_가려_말한다() async {
        server.on("GET /conversations/main") { _ in (404, "") }
        let chat = await opened()
        #expect(chat.historyProblem == .oldServer)
        #expect(chat.status == ConnectionStatus("실시간 연결됨 · 서버 업데이트 필요", .failed))
        #expect(chat.canRetryNow)
        server.on("GET /conversations/main") { _ in (503, "") }
        await chat.syncChat()
        #expect(chat.historyProblem == .failed)
    }
}

private final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var number = 0

    var count: Int { lock.withLock { number } }
    func next() -> Int { lock.withLock { number += 1; return number } }
}
