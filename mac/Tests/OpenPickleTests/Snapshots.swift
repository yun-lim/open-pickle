import Foundation
import Testing
@testable import OpenPickle
@testable import OpenPickleKit

/// 시험 서버(스텁 모델)에 붙여 본다. 서버가 없으면 건너뛴다.
private let server = ProcessInfo.processInfo.environment["OPEN_PICKLE_TEST_SERVER"]

/// 관리 창에서 만들고, 고치고, 지운다. 만든 것은 모두 지운다.
@MainActor
@Test(.enabled(if: server != nil)) func listsAreKeptLive() async throws {
    let manage = ManageModel(api: try #require(RuntimeAPI(ServerSettings(url: server!, token: ProcessInfo.processInfo.environment["OPEN_PICKLE_API_TOKEN"] ?? ""))))
    await manage.refresh()
    print("lists", ManageModel.Page.allCases.map(manage.summary), manage.vault.list.state)
    let (schedules, memories) = (manage.schedules, manage.memories)

    schedules.open(nil)
    (schedules.edit!.draft.title, schedules.edit!.draft.prompt, schedules.edit!.draft.condition) = ("맥에서 만든 시험", "안녕이라고 해 줘", "비가 온다")
    await schedules.save()
    #expect(schedules.edit == nil && schedules.list.notice == nil)
    var made = try #require(schedules.list.items.first { $0.title == "맥에서 만든 시험" })
    #expect(made.whenText() == "내일 09:00 한 번")
    #expect(made.nextRunText() == "내일 09:00")
    schedules.open(made)
    (schedules.edit!.draft.kind, schedules.edit!.draft.weekdays, schedules.edit!.draft.time, schedules.edit!.draft.condition) = (.weekly, [0, 2], "07:30", "")
    await schedules.save()
    await schedules.list.refresh()
    made = try #require(schedules.list.items.first { $0.id == made.id })
    #expect(made.whenText() == "매주 월·수 07:30")
    #expect(made.runAt == nil && made.conditionText == nil)
    await schedules.toggle(made)
    #expect(schedules.list.items.first { $0.id == made.id }?.enabled == false)
    await schedules.delete(made)
    await schedules.list.refresh()
    #expect(!schedules.list.items.contains { $0.id == made.id })

    memories.open(nil)
    memories.edit!.text = "맥에서  만든\n시험 기억"
    await memories.save()
    let memory = try #require(memories.list.items.first { $0.content == "맥에서 만든 시험 기억" })
    memories.open(memory)
    memories.edit!.text = "고친 시험 기억"
    await memories.save()
    await memories.list.refresh()
    #expect(memories.list.items.first { $0.id == memory.id }?.content == "고친 시험 기억")
    await memories.delete(memory)
    await memories.list.refresh()
    #expect(!memories.list.items.contains { $0.id == memory.id })
}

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
