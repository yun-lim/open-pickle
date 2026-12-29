import FakeServer
import Foundation
import Testing
@testable import OpenPickleKit

/// 요청마다 차례로 답한다. nil 이면 연결이 끊긴다. 다 쓰면 마지막 답을 되풀이한다.
private final class Replies: @unchecked Sendable {
    private let lock = NSLock()
    private var left: [(Int, String)?]

    init(_ replies: [(Int, String)?]) { left = replies }

    func next() throws -> (status: Int, json: String) {
        let reply = lock.withLock { left.count > 1 ? left.removeFirst() : left[0] }
        guard let reply else { throw URLError(.networkConnectionLost) }
        return (reply.0, reply.1)
    }
}

extension FakeServer {
    fileprivate func answer(_ route: String, _ replies: (Int, String)?...) {
        let replies = Replies(replies)
        on(route) { _ in try replies.next() }
    }

    fileprivate var writes: [Request] { requests.filter { $0.method != "GET" } }
}

private let seoul: Calendar = {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = TimeZone(identifier: "Asia/Seoul")!
    return calendar
}()
/// 서울 12월 27일 21시.
private let now = serverTime("2026-12-27T12:00:00Z")!

private func json(_ text: String) -> [String: JSONValue] { try! JSONDecoder().decode([String: JSONValue].self, from: Data(text.utf8)) }

private func schedule(_ type: String, _ change: (inout Schedule) -> Void = { _ in }) -> Schedule {
    var schedule = Schedule(id: "sch_1", title: "아침 날씨", prompt: "오늘 날씨 알려 줘", scheduleType: type, timezone: "Asia/Seoul", enabled: true)
    change(&schedule)
    return schedule
}

// MARK: 스케줄

@Suite struct ScheduleTests {
    private func draft(_ change: (inout ScheduleDraft) -> Void = { _ in }) -> ScheduleDraft {
        var draft = ScheduleDraft(now: now, zone: seoul.timeZone)
        (draft.title, draft.prompt) = ("아침 날씨", "오늘 날씨 알려 줘")
        change(&draft)
        return draft
    }

    private func body(_ change: (inout ScheduleDraft) -> Void = { _ in }) throws -> [String: JSONValue] {
        try #require(ScheduleBody(draft(change), timezone: "Asia/Seoul").body)
    }

    private func problem(_ change: (inout ScheduleDraft) -> Void) -> String {
        if case .invalid(let why) = ScheduleBody(draft(change), timezone: "Asia/Seoul") { why } else { "" }
    }

    /// 받은 스케줄을 열어 `change` 만 고쳤을 때 서버로 보내는 값.
    private func patch(_ schedule: Schedule, _ change: (inout ScheduleDraft) -> Void = { _ in }) throws -> [String: JSONValue] {
        let before = ScheduleDraft(schedule, now: now)
        var after = before
        change(&after)
        return schedulePatch(ScheduleBody(before, timezone: schedule.timezone).body, try #require(ScheduleBody(after, timezone: schedule.timezone).body))
    }

    @Test func aNewScheduleStartsTomorrowMorning() throws {
        let sent = try body()
        #expect(sent["schedule_type"] == .string("once"))
        #expect(sent["run_at"] == .string("2026-12-28T09:00:00"))
        #expect(sent["timezone"] == .string("Asia/Seoul"))
        #expect(sent["interval_seconds"] == .null)
        // 조건이 없으면 끄기도 보내지 않는다.
        #expect(try body { $0.stopWhenMet = true }["stop_when_met"] == .bool(false))
        #expect(try body { ($0.stopWhenMet, $0.condition) = (true, " 비가 올 때 ") }["condition"] == .string("비가 올 때"))
    }

    @Test func whatIsMissingIsSaid() {
        #expect(problem { $0.title = "  " }.contains("이름"))
        #expect(problem { $0.prompt = "" }.contains("무엇을 할지"))
        #expect(problem { $0.condition = String(repeating: "가", count: 501) }.contains("500자"))
        #expect(problem { ($0.kind, $0.weekdays) = (.weekly, []) }.contains("요일"))
        #expect(problem { ($0.kind, $0.hours, $0.minutes) = (.interval, "", "0") }.contains("간격"))
        #expect(problem { ($0.kind, $0.minutes) = (.interval, "삼십") }.contains("간격"))
        #expect(problem { ($0.kind, $0.hours) = (.interval, "99999") }.contains("1년"))
        #expect(problem { $0.kind = nil }.contains("언제"))
    }

    @Test func eachKindSendsOnlyItsOwnTimes() throws {
        let weekly = try body { ($0.kind, $0.weekdays, $0.time) = (.weekly, [6, 0, 2], "07:30") }
        #expect(weekly["weekdays"] == .array([.int(0), .int(2), .int(6)]))
        #expect(weekly["daily_time"] == .string("07:30"))
        #expect(weekly["run_at"] == .null)
        let monthly = try body { ($0.kind, $0.monthDay) = (.monthly, 31) }
        #expect(monthly["month_day"] == .int(31))
        #expect(monthly["weekdays"] == .null)
        #expect(try body { ($0.kind, $0.minutes) = (.interval, "30") }["interval_seconds"] == .int(5_400))
        #expect(try body { ($0.kind, $0.hours, $0.minutes) = (.interval, "", "30") }["interval_seconds"] == .int(1_800))
    }

    @Test func onlyWhatChangedIsSent() throws {
        let daily = schedule("daily") { ($0.dailyTime, $0.condition, $0.stopWhenMet) = ("09:00", "비가 온다", true) }
        #expect(try patch(daily) == [:])
        #expect(try patch(daily) { $0.title = " 날씨 " } == json(#"{"title":"날씨"}"#))
        #expect(try patch(daily) { $0.condition = " " } == json(#"{"condition":null,"stop_when_met":false}"#))
        #expect(try patch(daily) { ($0.time, $0.enabled) = ("07:00", false) } == json(#"{"daily_time":"07:00","enabled":false}"#))

        // 종류를 바꾸면 쓰지 않는 값을 지운다.
        let weekly = schedule("weekly") { ($0.dailyTime, $0.weekdays) = ("09:00", [0, 2]) }
        #expect(try patch(weekly) { $0.kind = .interval } == json(#"{"schedule_type":"interval","interval_seconds":3600,"daily_time":null,"weekdays":null}"#))
        #expect(try patch(weekly) { $0.kind = .daily } == json(#"{"schedule_type":"daily","weekdays":null}"#))

        // 건드리지 않은 시각은 화면에 다 보이지 않아도 그대로 둔다.
        #expect(try patch(schedule("interval") { $0.intervalSeconds = 90 }) { $0.title = "날씨" } == json(#"{"title":"날씨"}"#))
        #expect(try patch(schedule("once") { $0.runAt = "2026-12-31T00:00:30Z" }) { $0.title = "날씨" } == json(#"{"title":"날씨"}"#))

        // 모르는 종류는 새로 골라야 저장한다.
        let unknown = schedule("yearly") { $0.dailyTime = "09:00" }
        #expect(ScheduleDraft(unknown).kind == nil)
        #expect(try patch(unknown) { $0.kind = .daily }["schedule_type"] == .string("daily"))
    }

    @Test func aPastTimeCannotBeTurnedOn() {
        let at = serverTime("2026-12-28T00:00:00Z")! // 서울 28일 09:00
        #expect(!draft().runsInPast(now: at.addingTimeInterval(-1)))
        #expect(draft().runsInPast(now: at))
        #expect(!draft { $0.enabled = false }.runsInPast(now: at))
        #expect(!draft { $0.kind = .daily }.runsInPast(now: at))
    }

    @Test func theListSaysWhenInPlainWords() {
        #expect(weekdaysText([4, 3, 2, 1, 0]) == "평일")
        #expect(weekdaysText([5, 6]) == "주말")
        #expect(weekdaysText(Array(0...6)) == "매일")
        #expect(weekdaysText([6, 0, 2, 2]) == "매주 월·수·일")
        #expect(weekdaysText([1, 9]) == "매주 화")
        #expect(weekdaysText([7]) == nil)

        func said(_ type: String, _ change: (inout Schedule) -> Void = { _ in }) -> String { schedule(type, change).whenText(now: now, calendar: seoul) }
        #expect(said("weekly") { ($0.dailyTime, $0.weekdays) = ("09:00", [0, 1, 2, 3, 4]) } == "평일 09:00")
        #expect(said("monthly") { ($0.dailyTime, $0.monthDay) = ("09:00", 31) } == "매월 말일 09:00")
        #expect(said("monthly") { ($0.dailyTime, $0.monthDay) = ("09:00", 5) } == "매월 5일 09:00")
        #expect(said("interval") { $0.intervalSeconds = 5_400 } == "1시간 30분마다")
        #expect(said("interval") { $0.intervalSeconds = 1_800 } == "30분마다")
        #expect(said("interval") { $0.intervalSeconds = 90 } == "90초마다")
        #expect(said("once") { $0.runAt = "2026-12-28T00:00:00Z" } == "내일 09:00 한 번")
        #expect(said("daily") { ($0.dailyTime, $0.timezone) = ("09:00", "Asia/Tokyo") } == "매일 09:00 (Asia/Tokyo)")
        #expect(said("yearly") == "유형 미확인")
        #expect(said("weekly") == "유형 미확인")
    }

    @Test func theNextRunIsSaidInTheZoneOfTheSchedule() {
        func next(_ at: String?, _ zone: String = "Asia/Seoul") -> String? {
            schedule("daily") { ($0.nextRunAt, $0.timezone) = (at, zone) }.nextRunText(now: now, calendar: seoul)
        }
        #expect(next("2026-12-28T00:00:00Z") == "내일 09:00")
        #expect(next("2026-12-27T13:00:00Z") == "오늘 22:00")
        #expect(next("2026-12-28T00:00:00Z", "America/New_York") == "2026-12-27 19:00 -05:00 (America/New_York)")
        #expect(next("2026-12-28T00:00:00Z", "Not/A_Timezone") == nil)
        #expect(next(nil) == nil)
        #expect(next("곧") == nil)
        #expect(momentText("2026-12-31T00:00:00Z", now: now, calendar: seoul) == "12월 31일 (목) 09:00")
        #expect(momentText("2027-01-01T00:00:00Z", now: now, calendar: seoul) == "2027년 1월 1일 (금) 09:00")
        #expect(momentText("2026-12-26T00:00:00Z", now: now, calendar: seoul) == "어제 09:00")
    }

    @Test func theLastResultIsItsFirstLineOnlyWhenItWasDone() {
        let done = schedule("daily") { ($0.lastStatus, $0.lastResult) = ("completed", "\n## **오늘 날씨**\n- 맑음") }
        #expect(done.lastResultLine == "오늘 날씨")
        #expect(schedule("daily") { ($0.lastStatus, $0.lastResult) = ("failed", "앞의 결과") }.lastResultLine == nil)
        #expect(schedule("daily") { ($0.lastStatus, $0.lastResult) = ("completed", " \n ") }.lastResultLine == nil)
        #expect(schedule("daily") { ($0.condition, $0.stopWhenMet) = ("비가 온다", true) }.conditionText == "조건: 비가 온다 (확인 전 · 맞으면 멈춤)")
        #expect(schedule("daily") { ($0.condition, $0.conditionMet) = ("비가 온다", false) }.conditionText == "조건: 비가 온다 (지금 아님)")
        #expect(schedule("daily") { $0.condition = "  " }.conditionText == nil)
    }
}

@MainActor
@Suite struct ScheduleWritingTests {
    private let server = FakeServer()
    private let saved = #"{"id":"sch_2","title":"날씨","prompt":"알려 줘","schedule_type":"daily","daily_time":"09:00","timezone":"\#(TimeZone.current.identifier)","enabled":true}"#

    private func listed(_ items: String...) -> (Int, String)? { (200, #"{"items":[\#(items.joined(separator: ","))]}"#) }

    private func adding(_ lists: (Int, String)?...) async -> SchedulesModel {
        let replies = Replies([listed()] + lists)
        server.on("GET /schedules") { _ in try replies.next() }
        let model = SchedulesModel(api: server.api)
        await model.list.refresh()
        model.open(nil)
        (model.edit!.draft.title, model.edit!.draft.prompt, model.edit!.draft.kind) = ("날씨", "알려 줘", .daily)
        return model
    }

    @Test func whatIsNotUsedIsNotSentWhenAdding() async throws {
        server.answer("POST /schedules", (201, saved))
        let model = await adding()
        await model.save()
        #expect(model.edit == nil)
        #expect(model.list.items.map(\.id) == ["sch_2"])
        let sent = try #require(server.writes.first?.body)
        #expect(Set(sent.keys) == ["title", "prompt", "schedule_type", "daily_time", "timezone", "enabled", "silent_if_unchanged", "stop_when_met"])
    }

    /// 만들다 끊기거나 오류 답을 받으면 다시 보내지 않고 목록에서 확인한다.
    @Test(arguments: [nil, 502]) func aLostAnswerIsLookedUpInTheList(_ status: Int?) async throws {
        server.answer("POST /schedules", status.map { ($0, "") })
        let model = await adding(listed(saved))
        await model.save()
        #expect(model.edit == nil)
        #expect(model.list.items.map(\.id) == ["sch_2"])
        #expect(server.writes.count == 1)
    }

    @Test func savingAgainFixesWhatWasAlreadyMade() async throws {
        server.answer("POST /schedules", nil)
        server.answer("PATCH /schedules/sch_2", (200, saved))
        let model = await adding(nil, nil, listed(saved))
        await model.save()
        #expect(model.list.notice?.text.contains("확인하지 못했습니다") == true)
        #expect(model.edit != nil)

        (model.edit!.draft.title, model.edit!.draft.time) = ("저녁 날씨", "18:00")
        await model.save()
        #expect(model.edit == nil)
        #expect(server.writes.map { "\($0.method) \($0.path)" } == ["POST /schedules", "PATCH /schedules/sch_2"])
        #expect(server.writes.last?.body == json(#"{"title":"저녁 날씨","daily_time":"18:00"}"#))
    }

    @Test func theServersReasonIsShownAsItIs() async {
        server.answer("GET /schedules", listed(saved))
        server.answer(
            "PATCH /schedules/sch_2", (422, #"{"error":{"code":"validation_error","message":"요일이 필요합니다"}}"#),
            (409, #"{"detail":"이전 실행이 아직 진행 중입니다"}"#), (422, #"{"detail":[{"msg":"x"}]}"#), (401, "{}"), (500, "{}"), nil, (200, "{}")
        )
        let model = SchedulesModel(api: server.api)
        await model.list.refresh()
        for said in ["요일이 필요합니다", "이전 실행이 아직 진행 중입니다", "바꾸지 못했습니다", "토큰", "바꾸지 못했습니다", "확인하지 못했습니다", "확인하지 못했습니다"] {
            await model.toggle(model.list.items[0])
            #expect(model.list.notice?.text.contains(said) == true, "\(said)")
        }
        #expect(server.writes.allSatisfy { $0.body == ["enabled": .bool(false)] })
    }

    @Test func aScheduleIsRunAndDeleted() async {
        server.answer("GET /schedules", listed(saved), listed())
        server.answer("POST /schedules/sch_2/run", (202, "{}"))
        server.answer("DELETE /schedules/sch_2", (204, ""))
        let model = SchedulesModel(api: server.api)
        await model.list.refresh()
        await model.run(model.list.items[0])
        #expect(model.running)
        #expect(model.list.notice?.isError == false)
        await model.delete(model.list.items[0])
        #expect(model.list.items.isEmpty)
    }

    @Test func aPastOnceIsOpenedInsteadOfTurnedOn() async {
        let past = #"{"id":"sch_3","title":"지난 일","prompt":"알려 줘","schedule_type":"once","run_at":"2020-01-01T00:00:00Z","timezone":"Asia/Seoul","enabled":false}"#
        server.answer("GET /schedules", listed(past))
        let model = SchedulesModel(api: server.api)
        await model.list.refresh()
        await model.toggle(model.list.items[0])
        #expect(model.edit?.draft.enabled == true)
        #expect(model.list.notice?.text.contains("지난 시각") == true)
        await model.save()
        #expect(server.writes.isEmpty)
    }
}

// MARK: 목록

@MainActor
@Suite struct ListTests {
    private let server = FakeServer()

    @Test func anEmptyListIsNotTheSameAsAnUnreadOne() async {
        let model = RulesModel(api: server.api)
        func read(_ status: Int?, _ body: String = "{}") async -> String {
            server.answer("GET /rules", status.map { ($0, body) })
            await model.list.load()
            return "\(model.list.state)"
        }
        #expect(await read(200, #"{"items":[]}"#) == "items([])")
        #expect(await read(404) == "unsupported")
        #expect(await read(401) == "signInRequired")
        #expect(await read(500) == "unavailable")
        #expect(await read(200) == "unavailable")
        #expect(await read(nil) == "unavailable")
    }

    @Test func theListStaysWhenItCannotBeReadAgain() async {
        let rule = #"{"id":"r1","instruction":"답은 짧게","enabled":true}"#
        server.answer("GET /rules", (200, #"{"items":[\#(rule)]}"#), nil, (200, #"{"items":[]}"#))
        let model = RulesModel(api: server.api)
        await model.list.refresh()
        await model.list.refresh()
        #expect(model.list.items.count == 1)
        #expect(model.list.stale)
        await model.list.refresh()
        #expect(model.list.items.isEmpty)
        #expect(!model.list.stale)
    }

    /// 바꾸기 전에 읽기 시작한 목록이 바꾼 뒤에 와도 옛 값으로 돌아가지 않는다.
    @Test func aListReadBeforeAChangeDoesNotUndoIt() async {
        func rule(_ on: Bool) -> String { #"{"id":"r1","instruction":"답은 짧게","enabled":\#(on)}"# }
        let (old, new) = (#"{"items":[\#(rule(true))]}"#, #"{"items":[\#(rule(false))]}"#)
        server.on("GET /rules", old)
        server.on("PATCH /rules/r1", rule(false))
        let model = RulesModel(api: server.api)
        await model.list.refresh()

        let (changed, change) = AsyncStream.makeStream(of: Void.self)
        let first = Replies([(200, old), (200, new)])
        server.on("GET /rules") { _ in
            let reply = try first.next()
            if reply.json == old { for await _ in changed { break } }
            return reply
        }
        let reading = Task { await model.list.refresh() }
        while server.requests("GET /rules").count < 2 { await Task.yield() }
        await model.toggle(model.list.items[0])
        change.yield()
        await reading.value
        #expect(model.list.items.map(\.enabled) == [false])
    }
}

// MARK: 기억과 규칙

@MainActor
@Suite struct MemoryTests {
    private let server = FakeServer()
    private let old = #"{"id":"mem_1","content":"비 오는 날을 좋아한다"}"#
    private let made = #"{"id":"mem_2","content":"매운 음식을 못 먹는다"}"#

    private func listed(_ items: String...) -> (Int, String)? { (200, #"{"items":[\#(items.joined(separator: ","))]}"#) }

    private func adding(_ text: String, _ lists: (Int, String)?...) async -> MemoriesModel {
        let replies = Replies([listed(old)] + lists)
        server.on("GET /memories") { _ in try replies.next() }
        let model = MemoriesModel(api: server.api)
        await model.list.refresh()
        model.open(nil)
        model.edit!.text = text
        return model
    }

    @Test func aLostAnswerIsLookedUpInTheList() async {
        server.answer("POST /memories", nil)
        // 서버는 줄바꿈과 연속 공백을 한 칸으로 줄여 저장한다.
        let model = await adding("매운  음식을\n못 먹는다", listed(made, old))
        model.query = "비"
        await model.save()
        #expect(model.edit == nil)
        #expect(model.query.isEmpty)
        #expect(server.writes.map(\.body) == [["content": .string("매운 음식을 못 먹는다")]])
    }

    @Test func itIsNotCalledAFailureWhenItMayBeSaved() async {
        server.answer("POST /memories", nil)
        let model = await adding("매운 음식을 못 먹는다", nil)
        await model.save()
        #expect(model.list.notice?.text.contains("확인하지 못했습니다") == true)
        #expect(model.edit?.text == "매운 음식을 못 먹는다")
    }

    @Test func savingAgainNeverMakesASecondOne() async {
        server.answer("POST /memories", nil)
        server.answer("PATCH /memories/mem_2", (200, #"{"id":"mem_2","content":"매운 것을 못 먹는다"}"#))
        let model = await adding("매운 음식을 못 먹는다", nil, listed(made, old))
        await model.save()
        model.edit!.text = "매운 것을 못 먹는다"
        await model.save()
        #expect(model.edit == nil)
        #expect(server.writes.map { "\($0.method) \($0.path)" } == ["POST /memories", "PATCH /memories/mem_2"])
    }

    @Test func aLongMemoryIsNotSent() async {
        let model = await adding(String(repeating: "가", count: 501))
        #expect(model.edit?.problem == "500자까지 적을 수 있습니다 (지금 501자)")
        await model.save()
        #expect(server.writes.isEmpty)
    }

    @Test func memoriesAreFoundOnThisMac() async {
        let model = await adding("")
        model.query = " 비 오는 "
        #expect(model.found.map(\.id) == ["mem_1"])
        model.query = "눈"
        #expect(model.found.isEmpty)
    }

    @Test func aMemoryDeletedElsewhereIsSaidSo() async {
        server.answer("DELETE /memories/mem_1", (404, #"{"error":{"message":"memory not found"}}"#))
        let model = await adding("", listed())
        await model.delete(model.list.items[0])
        #expect(model.list.notice?.text == "이 기억은 이미 지워졌습니다.")
        #expect(model.list.items.isEmpty)
    }
}

@MainActor
@Suite struct RuleTests {
    private let server = FakeServer()
    private let rule = #"{"id":"r1","instruction":"답은 짧게","said":"앞으로 짧게 답해 줘","enabled":true}"#

    private func opened(_ lists: (Int, String)?...) async -> RulesModel {
        let replies = Replies([(200, #"{"items":[\#(rule)]}"#)] + lists)
        server.on("GET /rules") { _ in try replies.next() }
        let model = RulesModel(api: server.api)
        await model.list.refresh()
        return model
    }

    @Test func aRuleIsFixedWithTheServersReason() async {
        server.answer("PATCH /rules/r1", (422, #"{"error":{"message":"승인 없이 하라는 규칙은 저장하지 않습니다."}}"#), (200, rule))
        let model = await opened()
        model.open(model.list.items[0])
        await model.save()
        #expect(server.writes.isEmpty)
        model.edit!.text = "묻지 마"
        await model.save()
        #expect(model.list.notice?.text == "승인 없이 하라는 규칙은 저장하지 않습니다.")
        #expect(model.edit?.text == "묻지 마")
        await model.save()
        #expect(model.edit == nil)
        #expect(server.writes.map(\.body) == Array(repeating: ["instruction": .string("묻지 마")], count: 2))
    }

    @Test func aLostToggleIsCheckedInTheList() async {
        server.answer("PATCH /rules/r1", nil)
        let off = rule.replacingOccurrences(of: "true", with: "false")
        let model = await opened((200, #"{"items":[\#(rule)]}"#), (200, #"{"items":[\#(off)]}"#), (200, #"{"items":[]}"#))
        await model.toggle(model.list.items[0])
        #expect(model.list.notice?.text == "바뀌지 않았습니다. 다시 눌러 주세요.")
        await model.toggle(model.list.items[0])
        #expect(model.list.notice == nil)
        #expect(model.list.items.map(\.enabled) == [false])
        await model.toggle(model.list.items[0])
        #expect(model.list.notice?.text == "이미 지워진 규칙입니다.")
    }
}

// MARK: 맡긴 일

@MainActor
@Test func jobsSayHowTheyEndedAndCanBeStopped() async {
    func job(_ id: String, _ status: String, _ more: String = "") -> String {
        #"{"id":"\#(id)","title":"\#(id)","status":"\#(status)","created_at":"2026-12-27T0\#(id.last!):00:00Z","updated_at":"2026-12-27T09:00:00Z"\#(more)}"#
    }
    let server = FakeServer()
    let ended = [job("j3", "completed"), job("j4", "completed", #","asks":true"#), job("j5", "completed", #","undone":true"#), job("j6", "failed"), job("j7", "canceled")]
    server.on("GET /jobs", #"{"items":[\#(([job("j2", "queued"), job("j1", "running", #","steps":["웹 검색","비교하기"]"#)] + ended).joined(separator: ","))]}"#)
    server.answer("POST /tasks/j1/cancel", nil, (200, #"{"id":"j1","status":"running"}"#))
    let jobs = JobsModel(api: server.api)
    await jobs.list.refresh()
    #expect(jobs.doing.map(\.id) == ["j1", "j2"])
    #expect(jobs.ended.map(\.outcome) == ["마침", "물어보고 멈춤", "못 한 일 있음", "끝내지 못함", "멈춤"])
    #expect(jobs.ended.map(\.troubled) == [false, false, true, true, false])

    let live = jobs.doing[0].live(open: true, stopping: false)
    #expect(live.doing == "비교하기")
    #expect(live.done == ["웹 검색"])
    #expect(jobs.doing[1].live(open: false, stopping: false).phase == .queued)

    await jobs.stop(jobs.doing[0])
    #expect(jobs.stopping.isEmpty)
    #expect(jobs.list.notice?.text == "멈추지 못했습니다. 다시 눌러 주세요.")
    // 승인받은 일을 하는 중이면 그 일이 끝나야 멈춘다.
    await jobs.stop(jobs.doing[0])
    #expect(jobs.stopping == ["j1"])
    #expect(jobs.list.notice == nil)
}

// MARK: 볼트

@MainActor
@Suite struct VaultTests {
    private let server = FakeServer()
    private let item = #"{"id":"vlt_1","kind":"login","label":"cgv-main","domains":["cgv.co.kr"],"fields":["username","password"],"created_at":"2026-12-27T00:00:00Z","value":"fixture-secret"}"#

    private func opened() async -> VaultModel {
        server.on("GET /vault/items", #"{"items":[\#(item),{"id":"vlt_2","kind":"passkey","label":"새 유형","domains":[],"fields":[]}]}"#)
        let vault = VaultModel(api: server.api)
        await vault.list.refresh()
        return vault
    }

    private func adding() async -> VaultModel {
        let vault = await opened()
        vault.add()
        (vault.edit!.label, vault.edit!.hosts, vault.edit!.values) = (" 시험 ", "EXAMPLE.com, login.example.org\n", ["username": "fixture-user", "password": "fixture-password"])
        return vault
    }

    @Test func onlyHostNamesAreTaken() {
        #expect(vaultHosts("EXAMPLE.com, login.example.org\nexample.com") == ["example.com", "login.example.org"])
        for bad in ["", "https://example.com", "example.com:443", "evil.example/path", "*.example.com", "-x.example.com", "a..example"] { #expect(vaultHosts(bad) == nil, "\(bad)") }
        #expect(vaultHosts((1...21).map { "a\($0).example" }.joined(separator: ",")) == nil)
    }

    @Test func valuesNeverComeBack() async {
        let vault = await opened()
        #expect(vault.list.items.map(\.known) == [.login, nil])
        #expect(!"\(vault.list.items)".contains("fixture-secret"))
        vault.fix(vault.list.items[1])
        #expect(vault.edit == nil)

        server.on("GET /vault/uses", #"{"items":[{"item_id":"vlt_1","label":null,"host":"pay.shop.example","fields":["number","cvc"],"used_at":"2026-12-26T00:00:00Z","value":"fixture-secret"}]}"#)
        await vault.showUses()
        guard case .items(let uses)? = vault.uses else { return #expect(Bool(false)) }
        #expect(uses.map(\.fieldsText) == ["카드 번호, cvc"])
        #expect(!"\(uses)".contains("fixture-secret"))
    }

    @Test func whatIsMissingIsSaidBeforeSending() async {
        let vault = await opened()
        vault.add()
        #expect(vault.edit?.problem == "이름을 적어 주세요.")
        vault.edit!.label = "시험"
        #expect(vault.edit?.problem?.contains("호스트") == true)
        vault.edit!.hosts = "example.com"
        #expect(vault.edit?.problem == "로그인 ID를 적어 주세요.")
        vault.edit!.kind = .secret
        #expect(vault.edit?.problem == "비밀 키 값을 적어 주세요.")
        await vault.save()
        #expect(server.writes.isEmpty)
    }

    /// 새로 만들었다는 영수증이 와야만 저장했다고 하고, 모르면 같은 것을 또 보내지 못하게 한다.
    @Test func onlyAReceiptMeansSaved() async throws {
        server.answer("POST /vault/items", (201, #"{"id":"vlt_9","kind":"login"}"#))
        let vault = await adding()
        #expect(!"\(vault.edit!)".contains("fixture"))
        await vault.save()
        #expect(vault.edit == nil)
        #expect(vault.list.notice == ListNotice(text: "'시험' 항목을 저장했습니다.", isError: false))
        #expect(server.writes[0].body == json(#"{"label":"시험","kind":"login","domains":["example.com","login.example.org"],"fields":{"username":"fixture-user","password":"fixture-password"}}"#))

        for reply in [(201, #"{"id":"vlt_9","kind":"card"}"#), (201, "x"), (200, #"{"id":"vlt_9","kind":"login"}"#), (500, "{}"), (503, "{}"), nil] as [(Int, String)?] {
            server.answer("POST /vault/items", reply)
            let vault = await adding()
            await vault.save()
            #expect(vault.edit?.result == .unconfirmed)
            #expect(vault.edit?.values == [:])
            let sent = server.writes.count
            vault.edit!.values = ["username": "a", "password": "b"]
            await vault.save()
            #expect(server.writes.count == sent)
        }
    }

    @Test func aRefusedValueCanBeFixedAndIsNotEchoed() async {
        let replies: [((Int, String), VaultSave)] = [
            ((422, #"{"error":{"message":"fixture-password 는 안 됩니다"}}"#), .invalid), ((401, "{}"), .signInRequired),
            ((404, "{}"), .unsupported), ((503, #"{"error":{"code":"vault_disabled","message":"꺼짐"}}"#), .unsupported),
        ]
        for (reply, result) in replies {
            server.answer("POST /vault/items", reply)
            let vault = await adding()
            await vault.save()
            #expect(vault.edit?.result == result)
            #expect(vault.edit?.blocked == false)
            #expect(vault.edit?.values["password"] == "fixture-password")
            #expect(vault.edit?.notice?.text.contains("fixture") == false)
        }
    }

    @Test func fixingSendsOnlyWhatWasWritten() async {
        server.answer("PATCH /vault/items/vlt_1", nil, (200, #"{"id":"vlt_2"}"#), (200, item))
        let vault = await opened()
        vault.fix(vault.list.items[0])
        #expect(vault.edit?.problem == "바꿀 값을 적어 주세요.")
        vault.edit!.values = ["username": " ", "password": "fixture-new"]
        for _ in 0..<2 {
            await vault.save()
            #expect(vault.edit?.result == .unconfirmed)
        }
        await vault.save()
        #expect(vault.edit == nil)
        #expect(server.writes.map(\.body) == Array(repeating: json(#"{"fields":{"password":"fixture-new"}}"#), count: 3))

        server.answer("PATCH /vault/items/vlt_1", (404, "{}"))
        vault.fix(vault.list.items[0])
        vault.edit!.values = ["password": "fixture-new"]
        await vault.save()
        #expect(vault.edit == nil)
        #expect(vault.list.notice?.text == "이미 지워진 항목입니다.")
    }

    @Test func valuesGoOnlyOverHTTPS() async throws {
        func api(_ url: String) throws -> RuntimeAPI { try #require(RuntimeAPI(ServerSettings(url: url, token: "t"))) }
        #expect(try api("https://example.ts.net").carriesSecrets)
        #expect(try api("http://127.0.0.1:8080").carriesSecrets)
        let plain = try api("http://example.ts.net")
        #expect(!plain.carriesSecrets)
        #expect(await plain.addVault(.secret, label: "a", hosts: ["example.com"], fields: ["value": "x"]) == .unsupported)
        let vault = VaultModel(api: plain)
        await vault.list.load()
        #expect("\(vault.list.state)" == "unsupported")
    }
}
