import Foundation
import Observation

public struct Schedule: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    public var title: String
    public var prompt: String
    public var scheduleType: String
    public var runAt: String?
    public var intervalSeconds: Int?
    public var dailyTime: String?
    /// 0 이 월요일이다.
    public var weekdays: [Int]?
    public var monthDay: Int?
    public var timezone: String
    public var enabled: Bool
    public var nextRunAt: String?
    public var lastRunAt: String?
    public var lastStatus: String?
    public var lastResult: String?
    public var silentIfUnchanged: Bool?
    public var condition: String?
    public var stopWhenMet: Bool?
    /// 마지막으로 확인했을 때 조건이 맞았는지. 확인한 적이 없으면 nil 이다.
    public var conditionMet: Bool?

    var zone: TimeZone { TimeZone(identifier: timezone) ?? .current }
}

public enum ScheduleKind: String, CaseIterable, Sendable {
    case once, daily, weekly, monthly, interval

    public var label: String {
        switch self {
        case .once: "한 번"
        case .daily: "매일"
        case .weekly: "매주"
        case .monthly: "매월"
        case .interval: "간격"
        }
    }
}

public let weekdayNames = ["월", "화", "수", "목", "금", "토", "일"]
public let workdays: Set<Int> = [0, 1, 2, 3, 4]

/// 만들거나 고치는 중인 값.
public struct ScheduleDraft: Equatable, Sendable {
    public var title = ""
    public var prompt = ""
    /// 이 앱이 모르는 종류면 nil 이다. 새로 골라야 저장한다.
    public var kind: ScheduleKind? = .once
    public var runAt: Date
    public var hours = "1"
    public var minutes = ""
    /// "09:00"
    public var time = "09:00"
    public var weekdays = workdays
    public var monthDay = 1
    public var condition = ""
    public var stopWhenMet = false
    public var silentIfUnchanged = false
    public var enabled = true

    /// 새로 만들 때는 내일 아침 9시로 시작한다.
    public init(now: Date = .now, zone: TimeZone = .current) {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = zone
        let tomorrow = calendar.date(byAdding: .day, value: 1, to: now)!
        runAt = calendar.date(bySettingHour: 9, minute: 0, second: 0, of: tomorrow)!
    }

    /// 이 종류가 쓰지 않는 값은 새로 만들 때와 같다.
    public init(_ schedule: Schedule, now: Date = .now) {
        self.init(now: now, zone: schedule.zone)
        (title, prompt, kind, enabled) = (schedule.title, schedule.prompt, ScheduleKind(rawValue: schedule.scheduleType), schedule.enabled)
        if let at = serverTime(schedule.runAt) { runAt = at }
        if let seconds = schedule.intervalSeconds { (hours, minutes) = ("\(seconds / 3_600)", "\(seconds / 60 % 60)") }
        time = schedule.dailyTime ?? time
        weekdays = schedule.weekdays.map(Set.init) ?? weekdays
        monthDay = schedule.monthDay ?? monthDay
        condition = schedule.condition ?? ""
        (stopWhenMet, silentIfUnchanged) = (schedule.stopWhenMet == true, schedule.silentIfUnchanged == true)
    }

    /// 켜 두고 저장하면 곧바로 실행될 지난 시각인지. 서버는 지난 시각도 받아서 바로 실행한다.
    public func runsInPast(now: Date = .now) -> Bool { kind == .once && enabled && runAt <= now }
}

/// 서버로 보낼 값. 쓰지 않는 값은 null 이다.
enum ScheduleBody: Equatable {
    case ready([String: JSONValue])
    case invalid(String)

    var body: [String: JSONValue]? { if case .ready(let body) = self { body } else { nil } }

    /// 시각은 시간대 없이 보내고 `timezone` 으로 읽게 한다. 이 맥과 서버의 시간대가 달라도 어긋나지 않는다.
    init(_ draft: ScheduleDraft, timezone: String) {
        func trimmed(_ text: String) -> String { text.trimmingCharacters(in: .whitespacesAndNewlines) }
        let (title, prompt, condition) = (trimmed(draft.title), trimmed(draft.prompt), trimmed(draft.condition))
        if title.isEmpty { self = .invalid("스케줄 이름을 적어 주세요."); return }
        if prompt.isEmpty { self = .invalid("무엇을 할지 적어 주세요."); return }
        if let problem = lengthNotice(title, 200) { self = .invalid("이름은 \(problem)"); return }
        if let problem = lengthNotice(prompt, 8_000) { self = .invalid("할 일은 \(problem)"); return }
        if let problem = lengthNotice(condition, 500) { self = .invalid("조건은 \(problem)"); return }
        guard let kind = draft.kind else { self = .invalid("언제 할지 골라 주세요."); return }
        var body: [String: JSONValue] = [
            "title": .string(title), "prompt": .string(prompt), "schedule_type": .string(kind.rawValue), "timezone": .string(timezone),
            "enabled": .bool(draft.enabled), "silent_if_unchanged": .bool(draft.silentIfUnchanged),
            "condition": condition.isEmpty ? .null : .string(condition), "stop_when_met": .bool(draft.stopWhenMet && !condition.isEmpty),
            "run_at": .null, "interval_seconds": .null, "daily_time": .null, "weekdays": .null, "month_day": .null,
        ]
        switch kind {
        case .once: body["run_at"] = .string(stamp(draft.runAt, "yyyy-MM-dd'T'HH:mm:ss", TimeZone(identifier: timezone) ?? .current))
        case .interval:
            let parts = [draft.hours, draft.minutes].map { trimmed($0).isEmpty ? 0 : Int(trimmed($0)) ?? -1 }
            if parts.contains(where: { $0 < 0 }) || parts == [0, 0] { self = .invalid("간격은 1분 이상 숫자로 적어 주세요."); return }
            let year = 366 * 24 * 60
            if parts[0] > year / 60 || parts[1] > year || parts[0] * 60 + parts[1] > year { self = .invalid("간격은 1년을 넘을 수 없습니다."); return }
            body["interval_seconds"] = .int(Int64((parts[0] * 60 + parts[1]) * 60))
        case .daily, .weekly, .monthly:
            body["daily_time"] = .string(draft.time)
            if kind == .monthly { body["month_day"] = .int(Int64(draft.monthDay)) }
            if kind == .weekly {
                if draft.weekdays.isEmpty { self = .invalid("요일을 하나 이상 골라 주세요."); return }
                body["weekdays"] = .array(draft.weekdays.sorted().map { .int(Int64($0)) })
            }
        }
        self = .ready(body)
    }
}

/// `before` 와 달라진 값만. 종류를 바꿔 쓰지 않게 된 값은 null 로 지운다.
func schedulePatch(_ before: [String: JSONValue]?, _ after: [String: JSONValue]) -> [String: JSONValue] {
    after.filter { before?[$0.key] != $0.value }
}

/// 넘으면 무엇을 고쳐야 하는지. 글자 수는 서버와 같게 코드 포인트로 센다.
public func lengthNotice(_ text: String, _ longest: Int) -> String? {
    let count = text.unicodeScalars.count
    return count > longest ? "\(longest.formatted(.number.grouping(.never)))자까지 적을 수 있습니다 (지금 \(count.formatted(.number.grouping(.never)))자)" : nil
}

// MARK: 목록에 보일 글

private func stamp(_ date: Date, _ format: String, _ zone: TimeZone) -> String {
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = zone
    formatter.dateFormat = format
    return formatter.string(from: date)
}

/// "내일 09:00", "12월 31일 (목) 09:00". 읽을 수 없으면 nil 이다.
public func momentText(_ value: String?, now: Date = .now, calendar: Calendar = .current) -> String? {
    guard let at = serverTime(value) else { return nil }
    let days = calendar.dateComponents([.day], from: calendar.startOfDay(for: now), to: calendar.startOfDay(for: at)).day!
    let parts = calendar.dateComponents([.year, .month, .day, .weekday], from: at)
    let year = parts.year == calendar.component(.year, from: now) ? "" : "\(parts.year!)년 "
    let day = [-1: "어제", 0: "오늘", 1: "내일"][days] ?? "\(year)\(parts.month!)월 \(parts.day!)일 (\(weekdayNames[(parts.weekday! + 5) % 7]))"
    return "\(day) \(stamp(at, "HH:mm", calendar.timeZone))"
}

/// 평일, 주말, 매일은 한 단어로 적는다. 아는 요일이 없으면 nil 이다.
public func weekdaysText(_ days: [Int]) -> String? {
    let known = Set(days.filter(weekdayNames.indices.contains))
    if known.isEmpty { return nil }
    if known.count == 7 { return "매일" }
    if known == workdays { return "평일" }
    if known == [5, 6] { return "주말" }
    return "매주 " + known.sorted().map { weekdayNames[$0] }.joined(separator: "·")
}

/// 31일로 정하면 어느 달이든 마지막 날에 실행된다.
public func monthDayText(_ day: Int) -> String { day == 31 ? "말일" : "\(day)일" }

extension Schedule {
    /// 언제 실행되는지. 모르는 종류여도 글을 돌려준다.
    public func whenText(now: Date = .now, calendar: Calendar = .current) -> String {
        let label: String?
        switch ScheduleKind(rawValue: scheduleType) {
        case .once: return [momentText(runAt, now: now, calendar: calendar), "한 번"].compactMap { $0 }.joined(separator: " ")
        case .interval:
            guard let seconds = intervalSeconds, seconds > 0 else { return "유형 미확인" }
            if seconds % 60 != 0 { return "\(seconds)초마다" }
            let (hours, minutes) = (seconds / 3_600, seconds / 60 % 60)
            return [hours > 0 ? "\(hours)시간" : nil, minutes > 0 ? "\(minutes)분" : nil].compactMap { $0 }.joined(separator: " ") + "마다"
        case .daily: label = dailyTime.map { "매일 \($0)" }
        case .weekly: label = weekdays.flatMap(weekdaysText).flatMap { days in dailyTime.map { "\(days) \($0)" } }
        case .monthly: label = monthDay.flatMap { day in dailyTime.map { "매월 \(monthDayText(day)) \($0)" } }
        case nil: label = nil
        }
        return label.map { timezone == calendar.timeZone.identifier ? $0 : "\($0) (\(timezone))" } ?? "유형 미확인"
    }

    /// 다음 실행 시각. 이 맥과 다른 시간대의 스케줄은 시간대까지 적는다.
    public func nextRunText(now: Date = .now, calendar: Calendar = .current) -> String? {
        if timezone == calendar.timeZone.identifier { return momentText(nextRunAt, now: now, calendar: calendar) }
        guard let at = serverTime(nextRunAt), let zone = TimeZone(identifier: timezone) else { return nil }
        return "\(stamp(at, "yyyy-MM-dd HH:mm xxx", zone)) (\(timezone))"
    }

    public var conditionText: String? {
        guard let text = condition?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else { return nil }
        let state = conditionMet.map { $0 ? "지금 맞음" : "지금 아님" } ?? "확인 전"
        return "조건: \(text) (\(state)\(stopWhenMet == true ? " · 맞으면 멈춤" : ""))"
    }

    public var lastStatusText: String {
        switch lastStatus {
        case "running": "실행 중"
        case "completed": "완료"
        case "failed": "실패"
        case nil: "아직 없음"
        default: "상태 미확인"
        }
    }

    /// 마지막 결과의 첫 줄. 서버는 실패해도 앞선 결과를 남겨 두므로 완료했을 때만 보인다.
    public var lastResultLine: String? {
        guard lastStatus == "completed", let lastResult else { return nil }
        return lastResult.split(whereSeparator: \.isNewline).lazy.map { line in
            String(line.replacingOccurrences(of: "**", with: "").trimmingCharacters(in: .whitespaces).drop { "#-*> ".contains($0) })
        }.first { !$0.isBlank }
    }
}

// MARK: 만들고 고치기

@MainActor @Observable
public final class SchedulesModel {
    public struct Edit: Sendable {
        /// nil 이면 새로 만든다.
        public let schedule: Schedule?
        public let before: ScheduleDraft
        public var draft: ScheduleDraft
        /// 새로 만들기를 열 때 이미 있던 스케줄.
        var known: Set<String> = []
        /// 만들려고 보냈지만 만들어졌다는 답을 받지 못한 것.
        var tried: [[String: JSONValue]] = []

        public var changed: Bool { draft != before }
        /// 스케줄의 시간대. 새로 만들면 이 맥의 것이다.
        public var zone: TimeZone { schedule?.zone ?? .current }
    }

    private static let pastTime = "이미 지난 시각입니다. 새로 골라 주세요."

    public let list: ListModel<Schedule>
    public var edit: Edit?
    @ObservationIgnored private let api: RuntimeAPI

    init(api: RuntimeAPI) {
        self.api = api
        list = ListModel { await api.list(["schedules"]) }
    }

    public var running: Bool { list.items.contains { $0.lastStatus == "running" } }

    public func open(_ schedule: Schedule?) {
        let draft = schedule.map { ScheduleDraft($0) } ?? ScheduleDraft()
        edit = Edit(schedule: schedule, before: draft, draft: draft, known: Set(list.items.map(\.id)))
        list.notice = nil
    }

    public func close() async {
        let unsure = edit?.tried.isEmpty == false
        (edit, list.notice) = (nil, nil)
        if unsure { await list.refresh() }
    }

    public func save() async {
        guard let edit, !list.busy else { return }
        let timezone = edit.schedule?.timezone ?? TimeZone.current.identifier
        let body: [String: JSONValue]
        switch ScheduleBody(edit.draft, timezone: timezone) {
        case .invalid(let why): return list.tell(why)
        case .ready(let ready): body = ready
        }
        if edit.draft.runsInPast() { return list.tell(Self.pastTime) }
        if edit.schedule == nil { self.edit?.tried.append(body) }
        let outcome = await send("저장됐는지 확인하지 못했습니다. 연결을 확인하고 다시 저장해 주세요.", "저장하지 못했습니다. 다시 시도해 주세요.") {
            guard let schedule = edit.schedule else { return await self.create(body, edit) }
            return await self.api.write("PATCH", ["schedules", schedule.id], schedulePatch(ScheduleBody(edit.before, timezone: timezone).body, body))
        }
        if case .saved = outcome { self.edit = nil }
    }

    private func create(_ body: [String: JSONValue], _ edit: Edit) async -> WriteOutcome<Schedule> {
        await api.create(
            ["schedules"], body.filter { $0.value != .null }, known: edit.known, tried: edit.tried,
            same: { .string($0.title) == $1["title"] && .string($0.prompt) == $1["prompt"] },
            fix: { made in
                let patch = schedulePatch(ScheduleBody(ScheduleDraft(made), timezone: made.timezone).body, body)
                return patch.isEmpty ? .saved(made) : await self.api.write("PATCH", ["schedules", made.id], patch)
            }
        )
    }

    public func toggle(_ schedule: Schedule) async {
        var on = ScheduleDraft(schedule)
        on.enabled = true
        if !schedule.enabled, on.runsInPast() {
            open(schedule)
            edit?.draft = on
            return list.tell(Self.pastTime)
        }
        await send("바뀌었는지 확인하지 못했습니다. 새로고침해 확인해 주세요.", "스케줄을 바꾸지 못했습니다. 다시 시도해 주세요.") {
            await self.api.write("PATCH", ["schedules", schedule.id], ["enabled": .bool(!schedule.enabled)])
        }
    }

    /// 예약 시각은 그대로 두고 지금 한 번 실행한다.
    public func run(_ schedule: Schedule) async {
        let outcome = await send("실행됐는지 확인하지 못했습니다. 목록에서 최근 실행을 확인해 주세요.", "실행하지 못했습니다. 다시 시도해 주세요.") {
            await self.api.write("POST", ["schedules", schedule.id, "run"])
        }
        guard case .done = outcome else { return }
        edit = nil
        var running = schedule
        running.lastStatus = "running"
        list.put(running)
        list.tell("실행을 시작했습니다. 끝나면 최근 실행에 보입니다.", isError: false)
    }

    public func delete(_ schedule: Schedule) async {
        let outcome = await send("지워졌는지 확인하지 못했습니다. 다시 시도해 주세요.", "지우지 못했습니다. 다시 시도해 주세요.") {
            await self.api.write("DELETE", ["schedules", schedule.id])
        }
        guard case .done = outcome else { return }
        edit = nil
        list.remove(schedule.id)
    }

    @discardableResult
    private func send(_ unconfirmed: String, _ failed: String, _ call: () async -> WriteOutcome<Schedule>) async -> WriteOutcome<Schedule>? {
        let outcome = await list.send(Words(gone: "이미 지워진 스케줄입니다.", failed: failed, unconfirmed: unconfirmed), call)
        switch outcome {
        case .gone:
            edit = nil
            await list.refresh()
        case .unconfirmed: await list.refresh()
        default: break
        }
        return outcome
    }
}
