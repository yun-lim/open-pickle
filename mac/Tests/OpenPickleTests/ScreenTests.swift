import AppKit
import FakeServer
import Foundation
import Testing
@testable import OpenPickle
@testable import OpenPickleKit

private let long = """
## 이번 주 배송

세 곳에서 옵니다. **1,250,000원**짜리 노트북은 *서명*을 받습니다.

| 받는 분 | 물건 | 금액 | 도착 |
|---|---|---:|---|
| 김하늘 | 노트북 | 1,250,000원 | 12월 30일 수요일 오전 |
| 이바다 | 책 세 권과 아주 긴 이름을 가진 물건 하나 | 48,000원 | 12월 31일 |

1. 문 앞에 두지 말라고 적어 두었습니다. 길어서 다음 줄로 넘어가는 항목은 번호 뒤에 맞춰야 읽기 쉽습니다. 그래서 일부러 길게 적습니다.
2. 자세한 내용은 [배송 조회](https://example.com/track)에서 봅니다.
   - 안쪽 항목

> 부재중이면 경비실에 맡겨 주세요.

```
curl -s https://example.com/api \\
  | jq '.items[] | .name'
```

---

끝에 적은 `코드 조각`입니다.
"""

private func message(_ id: String, _ role: String, _ text: String, at minute: Int, task: String? = nil) -> String {
    let body: [String: JSONValue] = [
        "id": .string(id), "conversation_id": .string("conv_main"), "role": .string(role), "text": .string(text),
        "task_id": task.map(JSONValue.string) ?? .null, "created_at": .string(String(format: "2026-12-29T%02d:%02d:00Z", minute / 60, minute % 60)),
    ]
    return JSONValue.object(body).json
}

@MainActor
private func opened(_ server: FakeServer, _ messages: [String]) async -> ChatModel {
    server.on("GET /conversations/conv_main/messages", #"{"items":[\#(messages.joined(separator: ","))]}"#)
    let chat = ChatModel(api: server.api)
    await chat.receive(.message(ServerEvent(.ready, ts: "2026-12-29T05:00:00Z")))
    return chat
}

@MainActor
@Test func answersWithTablesAndCodeAreDrawnWhole() async throws {
    let chat = await opened(FakeServer(), [message("m1", "user", "이번 주에 뭐가 와?", at: 1, task: "t1"), message("m2", "assistant", long, at: 2, task: "t1")])
    for (name, size, dark, scale) in [
        ("answer", CGSize(width: 760, height: 900), false, 1.0), ("answer-dark", CGSize(width: 760, height: 900), true, 1),
        ("answer-narrow", CGSize(width: 400, height: 1_100), false, 1), ("answer-large", CGSize(width: 760, height: 1_300), false, 1.5),
    ] {
        let stage = Stage(chat: chat, size: size, dark: dark, scale: scale)
        await stage.settle()
        stage.picture(name)
        #expect(stage.texts.count == 3, "\(name)")
        #expect(stage.texts.allSatisfy { $0.drawsAll }, "\(name)")
    }
}

@MainActor
@Test func aTableIsCopiedWithTabs() throws {
    let text = SelectableText.make()
    text.show(ReplyText.answer("앞\n\n| 곳 | 값 |\n|---|---|\n| 가 | 1원 |\n\n뒤", arriving: false, width: 600, scale: 1))
    text.selectAll(nil)
    let board = NSPasteboard(name: .init("op-mac-test-\(UUID().uuidString)"))
    defer { board.releaseGlobally() }
    board.declareTypes([.string], owner: nil)
    #expect(text.writeSelection(to: board, type: .string))
    #expect(board.string(forType: .string) == "앞\n\n곳\t값\n가\t1원\n\n뒤")
}

// MARK: 승인 카드

private func approval(_ id: String = "ap1", minutes: Double = 60, card: Bool = true, status: String = "pending") -> String {
    let body = (1...12).map { "\($0)번째 줄입니다. 회의 자료를 미리 보내 드립니다." }.joined(separator: "\n") + "\n확인: https://example.com/doc 문의 help@example.com"
    let line: (String, String, Bool) -> JSONValue = { .object(["label": .string($0), "text": .string($1), "long": .bool($2)]) }
    return JSONValue.object([
        "id": .string(id), "task_id": .string("t9"), "tool_name": .string("gmail_send"), "summary": .string("메일 보내기"), "risk": .string("HIGH"),
        "status": .string(status), "expires_at": .string(serverText(.now.addingTimeInterval(minutes * 60))),
        "arguments": .object(["to": .string("kim@example.com"), "body": .string(body), "count": .int(2)]),
        "card": !card ? .null : .object([
            "title": .string("메일 보내기"), "effects": .array([.string("메일이 나감"), .string("되돌릴 수 없음")]),
            "lines": .array([
                line("받는 사람", "김하늘 <kim@example.com>, 이바다 <lee@example.com>, 박나무 <park@example.com>, 최구름 <choi@example.com>", false),
                line("제목", "주간 보고", false), line("내용", body, true),
            ]),
            "details": .array([line("id", "msg_123", false)]),
        ]),
    ]).json
}

@MainActor
private func waiting(_ server: FakeServer, _ approvals: [String]) async -> ChatModel {
    server.on("GET /approvals") { request in
        (200, request.query["status"] == "pending" ? #"{"items":[\#(approvals.joined(separator: ","))]}"# : #"{"items":[]}"#)
    }
    return await opened(server, [message("m1", "user", "보고서 메일로 보내 줘", at: 1, task: "t9")])
}

@MainActor
@Test func approvalCardsShowWhatWillHappen() async throws {
    let cards = [
        ("approval", approval()), ("approval-plain", approval(card: false)), ("approval-expired", approval(minutes: -1)),
    ]
    for (name, json) in cards {
        for dark in [false, true] {
            let chat = await waiting(FakeServer(), [json])
            let stage = Stage(chat: chat, dark: dark)
            await stage.settle(0.4)
            stage.picture(name + (dark ? "-dark" : ""))
            #expect(chat.approvals.count == 1)
        }
    }
}

@MainActor
@Test(.focus) func onlyAPressOnTheButtonApproves() async throws {
    let server = FakeServer()
    server.on("POST /approvals/ap1/decision", #"{"approval":\#(approval(status: "approved"))}"#)
    let chat = await waiting(server, [approval()])
    let stage = Stage(chat: chat)
    await stage.raise()
    #expect(stage.window.defaultButtonCell == nil)

    // 입력 칸, 목록, 창, 카드 어디에 초점이 있어도 글쇠만으로는 승인도 거절도 되지 않는다.
    let row = try #require(stage.list.rows.lastIndex { $0.key == "approval:ap1" })
    let inside = stage.list.table.view(atColumn: 0, row: row, makeIfNecessary: false)?.subviews.first
    let card = stage.list.table.convert(stage.list.table.rect(ofRow: row), to: nil)
    let decisions = CGRect(x: card.minX, y: card.minY, width: card.width, height: 60)
    for focus in [stage.composer, stage.list.table, stage.window.contentView, inside, nil] as [NSResponder?] {
        stage.window.makeFirstResponder(focus)
        for _ in 0..<12 {
            stage.press("\t", 48)
            if let button = stage.heldButton { #expect(!decisions.intersects(button.convert(button.bounds, to: nil))) }
        }
        stage.window.makeFirstResponder(focus)
        for (characters, code, flags) in [("\t", 48, []), ("\r", 36, []), ("\u{3}", 76, []), (" ", 49, []), ("\t", 48, []), (" ", 49, []), ("\r", 36, .command)] as [(String, UInt16, NSEvent.ModifierFlags)] {
            // 키보드로 단추를 고르게 설정한 맥에서는 Tab 이 단추로도 간다. 승인과 거절에는 서지 않는다.
            // 다른 단추에서 빈칸을 치면 파일 고르는 창이 진짜로 뜨므로 치지 않는다.
            if let button = stage.heldButton {
                #expect(!decisions.intersects(button.convert(button.bounds, to: nil)))
                if characters == " " { continue }
            }
            stage.press(characters, code, flags)
        }
        await stage.settle(0.1)
        #expect(stage.window.sheets.isEmpty)
    }
    #expect(stage.composer.string.contains(" "))
    stage.composer.clear()
    await stage.settle(0.3)
    #expect(server.requests("POST /approvals/ap1/decision").isEmpty)
    #expect(chat.approvals.count == 1)

    let frame = stage.list.table.rect(ofRow: row)
    let edge = (stage.list.bounds.width - 712) / 2
    await stage.click(stage.list.table.convert(NSPoint(x: edge + 420, y: frame.maxY - 32), to: nil))
    await stage.until { chat.approvals.isEmpty }
    #expect(server.requests("POST /approvals/ap1/decision").map { $0.body["decision"] } == [.string("approve")])
    #expect(chat.approvals.isEmpty)
}

// MARK: 폰에서 이어 할 일

@MainActor
@Test func whatOnlyThePhoneCanDoIsSaidSoAndGoesAwayWhenDone() async throws {
    let server = FakeServer()
    let soon = serverText(.now.addingTimeInterval(540))
    let card = #"{"id":"l2","kind":"card","site":"pay.example","status":"waiting","expires_at":"\#(soon)"}"#
    server.on("GET /vault/logins", #"{"items":[{"id":"l1","kind":"login","site":"shop.example","status":"waiting","expires_at":"\#(soon)"},\#(card)]}"#)
    server.on("GET /browser/handovers", #"{"items":[{"id":"h1","site":"shop.example","reason":"문자로 온 번호를 적어 주세요","status":"waiting","expires_at":"\#(soon)"}]}"#)
    server.on("GET /tasks/t1", #"{"id":"t1","conversation_id":"conv_main","kind":"chat","status":"running","steps":["로그인 부탁하기"],"created_at":"2026-12-29T04:59:00Z"}"#)
    let chat = await opened(server, [message("m1", "user", "지난주에 산 우산 어디쯤 왔어?", at: 299, task: "t1")])
    let stage = Stage(chat: chat)
    await stage.until { chat.bubbles.last?.live != nil }
    await stage.settle()
    stage.picture("phone-cards")
    #expect(chat.bubbles.last?.live?.phase == .working)
    #expect(chat.phoneCards.map(\.title) == ["shop.example에서 직접 확인", "shop.example 로그인", "pay.example 결제 카드"])

    await chat.receive(.message(ServerEvent(.login(LoginRequest(id: "l1", site: "shop.example", status: "saved", expiresAt: soon)))))
    await chat.receive(.message(ServerEvent(.handover(Handover(id: "h1", site: "shop.example", reason: "", status: "done", expiresAt: soon)))))
    #expect(chat.phoneCards.map(\.id) == ["l2"])
}

// MARK: 입력 칸

@MainActor
@Test(.focus) func returnSendsTheLastKoreanLetterOnce() async throws {
    let server = FakeServer()
    let taken = #"{"message_id":"m9","conversation_id":"conv_main","task_id":"t9","status":"queued","created_at":"2026-12-29T05:01:00Z"}"#
    server.on("POST /chat/messages", taken)
    let stage = Stage(chat: await opened(server, []))
    await stage.settle()
    let text = stage.composer
    text.focus()
    let none = NSRange(location: NSNotFound, length: 0)

    // 입력기는 글자를 다 적은 뒤에 Return 을 넘긴다.
    text.insertText("안녕하세", replacementRange: none)
    text.setMarkedText("요", selectedRange: NSRange(location: 1, length: 0), replacementRange: none)
    #expect(text.hasMarkedText())
    text.insertText("요", replacementRange: none)
    text.doCommand(by: #selector(NSResponder.insertNewline(_:)))
    #expect(text.string.isEmpty)
    #expect(!text.hasMarkedText())
    await stage.until { !stage.chat.sending }
    #expect(server.requests("POST /chat/messages").map { $0.body["text"] } == [.string("안녕하세요")])

    // 조합하던 중에 전송 단추를 눌러도 마지막 글자까지 한 번만 간다.
    text.insertText("또 만나", replacementRange: none)
    text.setMarkedText("요", selectedRange: NSRange(location: 1, length: 0), replacementRange: none)
    text.submit()
    #expect(text.string.isEmpty)
    #expect(!text.hasMarkedText())
    await stage.until { !stage.chat.sending }
    #expect(server.requests("POST /chat/messages").map { $0.body["text"] } == [.string("안녕하세요"), .string("또 만나요")])
}

@MainActor
@Test(.focus) func typingGoesToTheComposerFromAnywhere() async throws {
    let stage = Stage(chat: await waiting(FakeServer(), [approval(card: false)]))
    await stage.raise()
    #expect(stage.window.initialFirstResponder === stage.composer)

    for focus in [stage.composer, stage.list.table, stage.window.contentView, nil] as [NSResponder?] {
        stage.window.makeFirstResponder(focus)
        stage.press("a", 0)
        #expect(stage.window.firstResponder === stage.composer)
    }
    stage.press("\t", 48)
    stage.press("b", 11)
    stage.press("\t", 48, .shift)
    #expect(stage.composer.string == "aaaab")
}

@MainActor
@Test(.focus) func shiftReturnBreaksTheLine() async throws {
    let server = FakeServer()
    let stage = Stage(chat: await opened(server, []))
    await stage.settle()
    stage.window.makeFirstResponder(stage.composer)
    stage.composer.insertText("첫 줄", replacementRange: NSRange(location: NSNotFound, length: 0))
    stage.press("\r", 36, .shift)
    #expect(stage.composer.string == "첫 줄\n")
    #expect(server.requests("POST /chat/messages").isEmpty)
}

// MARK: 찾기와 맨 아래로

@MainActor
@Test(.focus) func aFoundMessageIsShownAndTheEndIsOneClickAway() async throws {
    let server = FakeServer()
    let all = (0..<50).map { message("m\($0)", $0 % 2 == 0 ? "user" : "assistant", "\($0)번째 글입니다. 치과 예약을 이야기했습니다.", at: $0) }
    server.on("POST /conversations/conv_main/messages/search") { _ in
        let items = [4, 2].map { #"{"id":"m\#($0)","role":"user","text":"\#($0)번째 글입니다. 치과 예약을 이야기했습니다.","created_at":"2026-12-29T00:0\#($0):00Z","found":["치과","예약"]}"# }
        return (200, #"{"items":[\#(items.joined(separator: ","))]}"#)
    }
    let chat = await opened(server, all)
    let stage = Stage(chat: chat)
    await stage.raise()
    #expect(!stage.pane.awayFromEnd)

    stage.pane.finding = true
    await stage.settle()
    let field = try #require(stage.window.firstResponder as? NSTextView)
    #expect(field !== stage.composer)
    field.insertText("치과", replacementRange: NSRange(location: NSNotFound, length: 0))
    await stage.until { !server.requests("POST /conversations/conv_main/messages/search").isEmpty }
    await stage.settle(0.4)
    stage.picture("find")
    // Return 은 첫 결과로 가고, 찾기는 남아 있다.
    field.doCommand(by: #selector(NSResponder.insertNewline(_:)))
    await stage.until { stage.pane.awayFromEnd }
    stage.picture("find-opened")
    #expect(stage.pane.finding)
    let top = stage.list.scroll.contentView.bounds.minY
    let row = try #require(stage.list.rows.firstIndex { $0.bubble?.id == "m4" })
    #expect(stage.list.table.rect(ofRow: row).minY - top == 12)
    #expect(stage.list.rows[row].found)
    #expect(stage.pane.awayFromEnd)
    #expect(server.requests("POST /chat/messages").isEmpty)

    stage.pane.cancel()
    await stage.until { stage.window.firstResponder === stage.composer }
    #expect(!stage.pane.finding)
    #expect(stage.window.firstResponder === stage.composer)
    stage.list.goToEnd()
    await stage.until { !stage.pane.awayFromEnd }
    #expect(!stage.pane.awayFromEnd && stage.list.follow)
}

@MainActor
@Test func olderMessagesComeInWithoutMovingWhatIsRead() async throws {
    let server = FakeServer()
    let all = (0..<120).map { message("m\($0)", $0 % 2 == 0 ? "user" : "assistant", "\($0)번째 글입니다.\n\n- 한 줄\n- 두 줄", at: $0) }
    server.on("GET /conversations/conv_main/messages") { request in
        let end = Int(request.query["cursor"] ?? "") ?? 120
        let next = end > 50 ? #","next_cursor":"\#(end - 50)""# : ""
        return (200, #"{"items":[\#(all[max(end - 50, 0)..<end].joined(separator: ","))]\#(next)}"#)
    }
    let chat = ChatModel(api: server.api)
    let stage = Stage(chat: chat)
    await chat.receive(.message(ServerEvent(.ready, ts: "2026-12-29T05:00:00Z")))
    await stage.settle()
    let clip = stage.list.scroll.contentView
    func top(_ id: String) throws -> CGFloat {
        let row = try #require(stage.list.rows.firstIndex { $0.bubble?.id == id })
        return stage.list.table.rect(ofRow: row).minY - clip.bounds.minY
    }
    let whole = Set((0..<120).map { "m\($0)" })
    #expect(chat.bubbles.count == 50)
    clip.setBoundsOrigin(NSPoint(x: 0, y: 40))
    // 불러오는 줄 다음의 첫 글이 붙들린다.
    let before = try top("m71")
    await stage.until { stage.list.rows.contains { $0.bubble?.id == "m20" } }
    #expect(try top("m71") == before)

    clip.setBoundsOrigin(NSPoint(x: 0, y: 0))
    await stage.until { stage.list.rows.contains { $0.bubble?.id == "m0" } }
    #expect(Set(stage.list.rows.compactMap { $0.bubble?.id }) == whole)
    #expect(server.requests("GET /conversations/conv_main/messages").count == 3)
}

// MARK: 파일

private func png(_ width: Int, _ height: Int) throws -> Data {
    let bitmap = try #require(NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: width, pixelsHigh: height, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
        colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0
    ))
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
    NSGradient(starting: .systemTeal, ending: .systemOrange)?.draw(in: NSRect(x: 0, y: 0, width: width, height: height), angle: 30)
    NSGraphicsContext.restoreGraphicsState()
    return try #require(bitmap.representation(using: .png, properties: [:]))
}

@MainActor
@Test func pastedPicturesAndFilesGoWithTheMessage() async throws {
    let server = FakeServer()
    server.on("POST /files") { _ in
        try await Task.sleep(for: .milliseconds(300))
        return (200, #"{"id":"file_1","name":"붙여 넣은 그림.jpg","mime":"image/jpeg","size":3,"kind":"image","width":20,"height":10}"#)
    }
    server.on("POST /chat/messages") { _ in (202, #"{"message_id":"m9","conversation_id":"conv_main","task_id":"t9","status":"queued","created_at":"2026-12-29T05:01:00Z"}"#) }
    let stage = Stage(chat: await opened(server, []))
    await stage.settle()
    let board = NSPasteboard(name: .init("op-mac-test-\(UUID().uuidString)"))
    defer { board.releaseGlobally() }

    // 웹에서 복사하면 글과 그림이 함께 온다. 글을 붙이게 둔다.
    board.declareTypes([.string, .png], owner: nil)
    board.setString("글", forType: .string)
    board.setData(try png(20, 10), forType: .png)
    #expect(!stage.composer.attach(from: board))

    board.declareTypes([.png], owner: nil)
    board.setData(try png(20, 10), forType: .png)
    #expect(stage.composer.attach(from: board))
    await stage.settle(0.1)
    stage.composer.insertText("이게 뭐야?", replacementRange: NSRange(location: NSNotFound, length: 0))
    stage.composer.submit()
    #expect(stage.composer.string == "이게 뭐야?", "다 올릴 때까지 보내지 않고 쓰던 글도 그대로다")
    stage.picture("draft-file")
    await stage.until {
        stage.composer.submit()
        return stage.composer.string.isEmpty
    }
    await stage.until { !stage.chat.sending }
    let sent = server.requests("POST /chat/messages")
    #expect(sent.map { $0.body["file_ids"] } == [.array([.string("file_1")])])
    #expect(sent.map { $0.body["text"] } == [.string("이게 뭐야?")])
    #expect(stage.composer.string.isEmpty)
}

@MainActor
@Test func aFileCanBeDroppedAnywhereInTheWindow() async throws {
    let server = FakeServer()
    server.on("POST /files", #"{"id":"file_1","name":"메모.txt","mime":"text/plain","size":3,"kind":"text"}"#)
    let stage = Stage(chat: await opened(server, (0..<30).map { message("m\($0)", $0 % 2 == 0 ? "user" : "assistant", "\($0)번째 글입니다.", at: $0) }))
    await stage.raise()
    let file = URL.temporaryDirectory.appending(path: "op-mac-test-\(UUID().uuidString).txt")
    try Data("abc".utf8).write(to: file)
    defer { try? FileManager.default.removeItem(at: file) }
    let board = NSPasteboard(name: .init("op-mac-test-\(UUID().uuidString)"))
    defer { board.releaseGlobally() }
    board.clearContents()
    board.writeObjects([file as NSURL])

    let places = [NSPoint(x: 400, y: 400), NSPoint(x: 700, y: 300), stage.composer.convert(NSPoint(x: 30, y: 8), to: nil)]
    for (number, point) in places.enumerated() {
        let target = try #require(stage.takesDrags(at: point, stage.window.contentView!))
        let drag = Drag(board, stage.window, point)
        #expect(target.draggingEntered(drag) == .copy)
        #expect(target.draggingUpdated(drag) == .copy)
        #expect(target.prepareForDragOperation(drag))
        #expect(target.performDragOperation(drag))
        target.concludeDragOperation(drag)
        await stage.until { server.requests("POST /files").count == number + 1 }
        #expect(server.requests("POST /files").count == number + 1)
    }
    #expect(stage.composer.string.isEmpty)
}

@MainActor
@Test func filesInAnswersAreShownWithoutMovingTheList() async throws {
    let server = FakeServer()
    server.on("GET /files/f1", try png(1_200, 800))
    let files = #"[{"id":"f1","name":"차트.png","mime":"image/png","size":120000,"kind":"image","width":1200,"height":800},{"id":"f2","name":"이번 달 정리.pdf","mime":"application/pdf","size":2621440,"kind":"pdf"}]"#
    let answer = #"{"id":"m2","conversation_id":"conv_main","role":"assistant","text":"그려 봤습니다.","created_at":"2026-12-29T00:02:00Z","attachments":\#(files)}"#
    let chat = await opened(server, [message("m1", "user", "이번 달 지출 그려 줘", at: 1), answer])
    let stage = Stage(chat: chat)
    let row = try #require(stage.list.rows.lastIndex { $0.key.hasSuffix("/files") })
    stage.window.contentView?.layoutSubtreeIfNeeded()
    let before = stage.list.table.rect(ofRow: row)
    await stage.until { !server.requests("GET /files/f1").isEmpty }
    await stage.settle(0.4)
    stage.picture("files")
    #expect(server.requests("GET /files/f1").count == 1)
    #expect(stage.list.table.rect(ofRow: row) == before)
}
