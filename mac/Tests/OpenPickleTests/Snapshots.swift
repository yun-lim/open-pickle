import Foundation
import Testing
@testable import OpenPickle
@testable import OpenPickleKit

/// 시험 서버(스텁 모델)에 붙여 본다. 서버가 없으면 건너뛴다.
private let server = ProcessInfo.processInfo.environment["OPEN_PICKLE_TEST_SERVER"]

@MainActor
@Test(.enabled(if: server != nil)) func answersArriveLive() async throws {
    let api = try #require(RuntimeAPI(ServerSettings(url: server!, token: ProcessInfo.processInfo.environment["OPEN_PICKLE_API_TOKEN"] ?? "")))
    let chat = ChatModel(api: api)
    let stage = Stage(chat: chat)
    chat.connect()
    for _ in 0..<50 where !chat.historyLoaded { await stage.settle(0.1) }
    #expect(chat.historyLoaded)
    stage.picture("live-1-opened")
    #expect(chat.send("안녕? 이번 주 일정 좀 정리해 줘."))
    var seen: Set<Int> = []
    for step in 0..<80 {
        await stage.settle(0.05)
        if let answer = chat.bubbles.last, !answer.fromUser, !answer.text.isEmpty { seen.insert(answer.text.count) }
        if step == 1 { stage.picture("live-2-sent") }
        if seen.count == 3 { stage.picture("live-3-arriving") }
        if chat.bubbles.last?.createdAt != nil, chat.bubbles.last?.fromUser == false { break }
    }
    await stage.settle()
    stage.picture("live-4-done")
    print("rows", stage.list.rows.map { "\($0.key) \($0.content)".prefix(120) }, "lengths", seen.sorted(), chat.status)
    #expect(seen.count > 2)
    #expect(chat.bubbles.last?.createdAt != nil)
    // 글이 담겼어도 그릴 자리가 없으면 화면에는 보이지 않는다.
    let shown = stage.texts
    #expect(shown.contains { $0.string.contains("스텁 응답") })
    #expect(shown.allSatisfy { $0.drawsAll })
}
