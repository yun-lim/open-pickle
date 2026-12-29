import FakeServer
import Foundation
import Testing
@testable import OpenPickleKit

/// 폰 앱의 FoundTextTest.kt 와 같은 경우들과, 찾은 글로 가는 것.

extension FoundSnippet {
    fileprivate var marked: [String] { marks.map { String(text[$0]) } }
}

private func foundSnippet(_ text: String, fromUser: Bool, found: [String]) -> FoundSnippet {
    FoundSnippet(FoundMessage(id: "m", role: fromUser ? "user" : "assistant", text: text, createdAt: "", found: found))
}

@Suite struct FoundTextTests {
    @Test func 짧은_글은_그대로_보이고_맞은_부분을_모두_칠한다() {
        let snippet = foundSnippet("병원 예약했어. 병원은 강남이야", fromUser: true, found: ["병원"])
        #expect(snippet.text == "병원 예약했어. 병원은 강남이야")
        #expect(snippet.marked == ["병원", "병원"])
    }

    @Test func 긴_글은_맞은_부분의_둘레만_보인다() throws {
        let text = String(repeating: "가", count: 500) + " 치과 예약 " + String(repeating: "나", count: 500)
        let snippet = foundSnippet(text, fromUser: true, found: ["치과", "예약"])
        #expect(snippet.marked == ["치과", "예약"])
        #expect(snippet.text.hasPrefix("…가") && snippet.text.hasSuffix("나…"))
        #expect(snippet.text.distance(from: snippet.text.startIndex, to: snippet.marks[0].lowerBound) < 30)
        #expect(snippet.text.count <= 202)
    }

    @Test func 비서의_글은_보이는_대로_표시를_빼고_줄바꿈을_잇는다() {
        let snippet = foundSnippet("## 예약\n\n- **서울 병원** 오전 10시\n- 접수", fromUser: false, found: ["서울 병원"])
        #expect(snippet.marked == ["서울 병원"])
        #expect(!snippet.text.contains("**") && !snippet.text.contains("\n"))
        #expect(foundSnippet("a **b** c", fromUser: true, found: ["b"]).text == "a **b** c")
        #expect(foundSnippet("내일 약속\n장소 알려줘", fromUser: true, found: ["약속\n장소"]).marked == ["약속 장소"])
    }

    @Test func 찾은_때는_이_맥의_시간대로_적는다() throws {
        var seoul = Calendar(identifier: .gregorian)
        seoul.timeZone = try #require(TimeZone(identifier: "Asia/Seoul"))
        let now = try #require(serverTime("2026-12-28T03:00:00Z"))
        #expect(foundTime("2026-12-27T15:30:00Z", now: now, calendar: seoul) == "12월 28일 월요일 오전 12:30")
        #expect(foundTime("2025-12-31T06:05:00+00:00", now: now, calendar: seoul) == "2025년 12월 31일 수요일 오후 3:05")
        #expect(foundTime("", now: now, calendar: seoul) == "")
    }
}

@MainActor
@Suite struct FindTests {
    let server = FakeServer()
    private static let route = "POST /conversations/conv_main/messages/search"

    private func wait(_ done: () -> Bool) async throws {
        for _ in 0..<300 where !done() { try await Task.sleep(for: .milliseconds(10)) }
        try #require(done())
    }

    private func found(_ ids: [String], next: String? = nil) -> String {
        let items = ids.map { #"{"id":"\#($0)","role":"user","text":"치과 \#($0)","created_at":"2026-12-01T00:00:00Z","found":["치과"]}"# }
        return #"{"items":[\#(items.joined(separator: ","))],"next_cursor":\#(next.map { "\"\($0)\"" } ?? "null")}"#
    }

    @Test func 다_적은_말로_한_번만_묻고_이어서_더_읽는다() async throws {
        let (first, second) = (found(["m9", "m8"], next: "c1"), found(["m1"]))
        server.on(Self.route) { (200, $0.body["cursor"] == .null ? first : second) }
        let find = FindModel(chat: ChatModel(api: server.api))
        for typed in ["ㅊ", "치", "치고", "치과", "치과 "] { find.search(typed) }
        try await wait { find.state == .more }
        #expect(server.requests(Self.route).map { $0.body["text"] } == [.string("치과")])
        find.more()
        find.more()
        try await wait { find.state == .ended }
        #expect(find.items.map(\.id) == ["m9", "m8", "m1"])
        #expect(server.requests(Self.route).count == 2)
        find.move(1)
        #expect(find.selected == "m9")
        find.move(1)
        find.move(5)
        #expect(find.selected == "m1")
        find.search("")
        #expect(find.state == .idle && find.items.isEmpty && find.selected == nil)
    }

    @Test func 늦게_온_앞의_결과가_새_결과에_섞이지_않는다() async throws {
        let (old, new) = (found(["old"]), found(["new"]))
        server.on(Self.route) { request in
            guard request.body["text"] == .string("치") else { return (200, new) }
            try await Task.sleep(for: .milliseconds(400))
            return (200, old)
        }
        let find = FindModel(chat: ChatModel(api: server.api))
        find.search("치")
        try await wait { !server.requests(Self.route).isEmpty }
        find.search("치과")
        try await wait { find.state == .ended }
        try await Task.sleep(for: .milliseconds(200))
        #expect(find.items.map(\.id) == ["new"])
    }

    @Test func 찾기가_없는_서버와_끊긴_것을_가려_말한다() async throws {
        let find = FindModel(chat: ChatModel(api: server.api))
        find.search("치과")
        try await wait { find.state != .searching }
        #expect(find.state == .failed("지금 서버에서는 지난 글을 찾을 수 없습니다. 서버를 업데이트해 주세요."))
        server.on(Self.route) { _ in throw URLError(.networkConnectionLost) }
        find.more()
        try await wait { find.state != .searching }
        #expect(find.state == .failed("불러오지 못했습니다. 연결을 확인하세요."))
    }

    @Test func 찾은_옛_글을_불러오고_그사이_승인이_오면_가지_않는다() async throws {
        func page(_ ids: [Int], _ rest: String) -> String {
            let items = ids.map { #"{"id":"m\#($0)","conversation_id":"conv_main","role":"user","text":"글 \#($0)","created_at":"2026-12-\#($0)T00:00:00Z"}"# }
            return #"{"items":[\#(items.joined(separator: ","))]\#(rest)}"#
        }
        let (recent, past) = (page([28, 29], #","next_cursor":"m28""#), page([10, 11], #","next_cursor":"m10","newer_cursor":"m12""#))
        server.on("GET /conversations/conv_main/messages") { (200, $0.query["from_message_id"] == "m10" ? past : recent) }
        let chat = ChatModel(api: server.api)
        await chat.receive(.message(ServerEvent(.ready)))
        let find = FindModel(chat: chat)
        #expect(await find.open("m10"))
        #expect(chat.bubbles.map(\.id) == ["m10", "m11", "m28", "m29"])

        server.on("GET /conversations/conv_main/messages") { _ in throw URLError(.timedOut) }
        #expect(await !find.open("m5"))
        #expect(find.problem == "그 자리를 불러오지 못했습니다. 연결을 확인하세요.")

        server.on("GET /conversations/conv_main/messages") { _ in
            try await Task.sleep(for: .milliseconds(100))
            return (200, past)
        }
        async let opened = find.open("m12")
        try await Task.sleep(for: .milliseconds(30))
        let card = Approval(id: "a1", taskId: "t", toolName: "x", summary: "x", risk: "high", status: "pending", expiresAt: "2027-01-01T00:00:00Z")
        await chat.receive(.message(ServerEvent(.approvalRequested(card))))
        #expect(await !opened)
    }
}
