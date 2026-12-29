import FakeServer
import Foundation
import Testing
@testable import OpenPickleKit

/// 폰 앱의 NotificationInboxTest.kt 와 같은 경우들.
@MainActor
@Suite final class NoticeTests {
    private let server = FakeServer()
    private let suite = "op-mac-test-\(UUID().uuidString)"
    private let defaults: UserDefaults
    private let store: NoticeStore
    private var shown: [Notice] = []

    init() {
        defaults = UserDefaults(suiteName: suite)!
        store = NoticeStore(defaults)
        server.on("POST /devices/register", "{}")
        outbox([])
    }

    isolated deinit { defaults.removePersistentDomain(forName: suite) }

    /// 서버처럼 `since_id` 뒤의 것만 `limit` 개까지 준다.
    private func outbox(_ items: [JSONValue]) {
        server.on("GET /devices/\(store.device)/notifications/outbox") { request in
            func id(_ item: JSONValue) -> String? { if case .object(let fields) = item { fields["id"]?.string } else { nil } }
            let from = request.query["since_id"].map { since in (items.firstIndex { id($0) == since } ?? -1) + 1 } ?? 0
            let page = items.dropFirst(from).prefix(Int(request.query["limit"] ?? "") ?? 0)
            return (200, JSONValue.object(["items": .array(Array(page))]).json)
        }
    }

    private func item(_ id: String, _ title: String = "답변이 왔어요", _ body: String? = nil, kind: String = "answer", approval: String? = nil, _ payload: [String: String] = [:]) -> JSONValue {
        .object([
            "id": .string(id), "kind": .string(kind), "title": .string(title), "body": .string(body ?? "본문 \(id)"),
            "approval_id": approval.map(JSONValue.string) ?? .null, "payload": .object(payload.mapValues(JSONValue.string)),
        ])
    }

    private func pending(_ ids: String...) {
        let items = ids.map { #"{"id":"\#($0)","task_id":"t","tool_name":"mail","summary":"메일 발송","risk":"high","status":"pending","expires_at":"2026-12-27T12:05:00+09:00"}"# }
        server.on("GET /approvals", #"{"items":[\#(items.joined(separator: ","))]}"#)
    }

    private func inbox() -> NoticeInbox { NoticeInbox(api: server.api, store: store, name: "시험 맥") }
    private func sync() async throws { try await inbox().sync { shown.append($0) } }

    @Test func 처음_켜면_지난_알림을_한꺼번에_띄우지_않는다() async throws {
        let old = (0..<NoticeInbox.page + 3).map { item("\($0)") }
        outbox(old)
        try await sync()
        #expect(shown.isEmpty)
        outbox(old + [item("new")])
        try await sync()
        #expect(shown.map(\.text) == ["본문 new"])
    }

    @Test func 아무것도_없을_때_켜도_첫_알림은_뜬다() async throws {
        try await sync()
        #expect(store.cursor == nil)
        outbox([item("first")])
        try await sync()
        #expect(shown.map(\.id) == ["first"])
    }

    @Test func 끊긴_동안_놓친_것을_한_번씩만_띄운다() async throws {
        try await sync()
        let missed = (0..<NoticeInbox.page * 2).map { item("\($0)") }
        outbox(missed)
        try await sync()
        try await sync()
        #expect(shown.map(\.id) == (0..<NoticeInbox.page * 2).map(String.init))
    }

    @Test func 이_맥의_기기로_한_번만_등록하고_서버가_바뀌면_처음부터_센다() async throws {
        try await sync()
        try await sync()
        let registered = server.requests("POST /devices/register").map(\.body)
        #expect(registered == [["device_id": .string(store.device), "name": .string("시험 맥")]])
        #expect(store.device.hasPrefix("mac-"))
        let device = store.device
        store.use(server: "https://other.example.com")
        #expect(!store.registered && !store.started && store.device == device)
        store.enabled = false
        #expect(!store.enabled)
        store.enabled = true
        store.use(server: "https://other.example.com")
        #expect(!store.started, "꺼 둔 동안 쌓인 알림은 건너뛴다")
    }

    @Test func 아직_결정할_수_있는_승인만_알린다() async throws {
        try await sync()
        outbox([item("1", "승인이 필요해요", "메일 발송", approval: "open"), item("2", "승인이 필요해요", approval: "expired")])
        pending("open")
        try await sync()
        #expect(shown == [Notice(id: "1", kind: .approval, title: "승인이 필요해요", text: "메일 발송", card: "open", expiresAt: serverTime("2026-12-27T03:05:00Z"))])
    }

    @Test func 예약_결과는_그_이름으로_알리고_답을_찾을_일의_id_를_갖는다() async throws {
        try await sync()
        outbox([item("1", "스케줄 · 빨래", "꺼내세요", ["schedule_id": "sch", "task_id": "task_1"]), item("2", "답변이 왔어요", "**네**", ["task_id": "task_2"])])
        try await sync()
        #expect(shown == [
            Notice(id: "1", kind: .reminder, title: "빨래", text: "꺼내세요", task: "task_1"),
            Notice(id: "2", kind: .answer, title: "답변이 왔어요", text: "**네**", task: "task_2"),
        ])
    }

    @Test func 아직_기다리는_직접_확인과_로그인만_알린다() async throws {
        try await sync()
        outbox([
            item("1", kind: "browser_handover", ["handover_id": "over"]), item("2", kind: "browser_handover", ["handover_id": "h1"]),
            item("3", kind: "vault_login", ["login_id": "over"]), item("4", kind: "vault_login", ["login_id": "l1"]),
        ])
        server.on("GET /browser/handovers", #"{"items":[{"id":"h1","site":"example.com","reason":"로그인","status":"waiting","expires_at":"2026-12-27T03:10:00Z"}]}"#)
        server.on("GET /vault/logins", #"{"items":[{"id":"l1","site":"example.com","status":"waiting","expires_at":"2026-12-27T03:10:00Z"}]}"#)
        try await sync()
        #expect(shown.map(\.kind) == [.handover, .login])
        #expect(shown.map(\.card) == ["h1", "l1"])

        pending("a1")
        #expect(try await inbox().ended(["a1", "a2", "h1", "h2", "l1", "l2"]) == ["a2", "h2", "l2"])
        #expect(try await inbox().ended(["h1"]).isEmpty)
    }

    @Test func 확인하지_못하면_같은_자리에서_다시_하고_끝났다고_보지_않는다() async throws {
        try await sync()
        outbox([item("1", approval: "open")])
        server.on("GET /approvals") { _ in throw URLError(.networkConnectionLost) }
        await #expect(throws: (any Error).self) { try await self.sync() }
        #expect(store.cursor == nil && shown.isEmpty)
        await #expect(throws: (any Error).self) { try await self.inbox().ended(["a1"]) }
        #expect(try await inbox().ended([]).isEmpty)
        pending("open")
        try await sync()
        #expect(shown.map(\.card) == ["open"])
    }
}
