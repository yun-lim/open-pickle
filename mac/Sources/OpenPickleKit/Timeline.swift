import Foundation

/// `rejected` 는 서버가 거절한 것, `notSent` 는 서버에 닿지 못해 보내지 않은 것, `unconfirmed` 는 결과를 모르는 것.
public enum DeliveryIssue: Sendable { case rejected, notSent, unconfirmed }

public struct ChatBubble: Equatable, Sendable, Identifiable {
    public var id: String
    public var fromUser: Bool
    public var text: String
    public var issue: DeliveryIssue?
    public var isError = false
    public var files: [FileInfo] = []
    /// 서버에 저장된 시각. 아직 저장되지 않았으면(보내는 중, 쓰는 중) nil 이다.
    public var createdAt: Date?
    public var taskId: String?
    /// 서버 시각으로 이 뒤에 보냈다. 서버의 옛 글을 방금 보낸 글로 잘못 보지 않게 한다.
    public var sentAfter: Date?
    public var live: LiveAnswer?
    /// 답을 기다리던 말풍선의 id. 답이 그 자리를 이어받았을 때만 있다.
    public var slot: String?
    public var replyTo: String?
    /// 하던 답에 합쳐진 말이면 그 답의 태스크 id. 이 말의 태스크에는 따로 답이 없다.
    public var answeredBy: String?

    /// 목록에서 이 글의 줄. 기다리던 말풍선이 답이 되어도 같은 줄이다.
    public var rowKey: String { "chat:\(slot ?? id)" }

    /// 아직 쓰는 중이라 서버에 저장되지 않은 답인지.
    var writing: Bool { !fromUser && !isError && createdAt == nil }

    /// 서버에 저장된 글에만 답장할 수 있다.
    public var canReply: Bool { createdAt != nil && !isError && issue == nil && (!text.isBlank || !files.isEmpty) }

    func with(_ change: (inout ChatBubble) -> Void) -> ChatBubble {
        var next = self
        change(&next)
        return next
    }

    /// 서버의 id 를 모르는 이 말풍선이 `saved` 로 저장된 것인지. 보내기 전부터 있던 같은 글은 아니다.
    fileprivate func landed(as saved: ChatBubble) -> Bool {
        guard text == saved.text, Set(files.map(\.id)) == Set(saved.files.map(\.id)) else { return false }
        guard let sentAfter, let savedAt = saved.createdAt else { return true }
        return savedAt > sentAfter
    }
}

/// 서버의 지금 시각을 어림한다. 맥의 시계는 쓰지 않고, 마지막으로 들은 서버 시각에 그 뒤로 흐른 시간을 더한다.
struct ServerClock {
    var elapsed: () -> Int = uptimeMillis
    private var start: Date?

    init(elapsed: @escaping () -> Int = uptimeMillis) { self.elapsed = elapsed }

    mutating func hear(_ time: String) {
        if let time = serverTime(time) { start = time.addingTimeInterval(-Double(elapsed()) / 1_000) }
    }

    var now: Date? { start?.addingTimeInterval(Double(elapsed()) / 1_000) }
}

/// 어디까지 빠짐없이 읽었는지.
struct ReadMark {
    /// 이때까지는 빠짐없이 읽었다. 아직 읽은 적이 없으면 nil 이다.
    private(set) var until: Date?
    private(set) var caughtUp = false

    /// 이제부터 놓치는 글이 있을 수 있다. 이 뒤에 보낸 글은 읽은 것으로 세지 않는다.
    mutating func lose(_ bubbles: [ChatBubble]) {
        if caughtUp { until = bubbles.lastSaved }
        caughtUp = false
    }

    /// 최근 글까지 읽었다. 읽는 사이 연결이 끊겼으면 지금 있는 글까지만 읽은 것이다.
    mutating func catchUp(_ bubbles: [ChatBubble], online: Bool) {
        caughtUp = true
        if !online { lose(bubbles) }
    }
}

struct HistoryMerge: Equatable {
    var bubbles: [ChatBubble]
    /// 이 맥에만 있던 말풍선 가운데 서버 기록과 같은 글로 확인된 것의 id.
    var confirmed: Set<String> = []
}

/// 최근 서버 기록과 이미 보이는 글 사이에 읽지 못한 글이 있을 수 있는지.
func hasGap(_ readUntil: Date?, _ latest: [ChatMessage]) -> Bool {
    guard let readUntil else { return true }
    guard let first = serverTime(latest.first?.createdAt) else { return false }
    return readUntil < first
}

extension [ChatMessage] {
    /// 툴·시스템 기록과, 글도 파일도 없는 글은 그리지 않는다.
    var bubbles: [ChatBubble] {
        filter { ["user", "assistant"].contains($0.role) && (!$0.text.isBlank || $0.attachments?.isEmpty == false) }.map {
            ChatBubble(
                id: $0.id, fromUser: $0.role == "user", text: $0.text, files: $0.attachments ?? [], createdAt: serverTime($0.createdAt),
                taskId: $0.taskId, replyTo: $0.replyToMessageId, answeredBy: $0.answeredByTaskId
            )
        }
    }
}

/// 지금 보내는 글. `shown` 에 있는 마지막 서버 시각 뒤에 보낸 것으로 적는다. 어림한 서버 시각을 알면 그 1분 전부터로 좁혀,
/// 끊긴 사이 다른 기기에서 보낸 같은 글과 섞지 않는다.
func newBubble(_ id: String, _ text: String, files: [FileInfo] = [], shown: [ChatBubble], serverNow: Date? = nil, replyTo: String? = nil) -> ChatBubble {
    let last = shown.lastSaved
    let after = last.map { last in serverNow.map { Swift.max(last, $0.addingTimeInterval(-60)) } ?? last }
    return ChatBubble(id: id, fromUser: true, text: text, files: files, sentAfter: after, replyTo: replyTo)
}

extension [ChatBubble] {
    var lastSaved: Date? { compactMap(\.createdAt).max() }

    /// 맨 끝에서 쓰는 중인 답의 id. 첫 글자를 기다리는 말풍선은 답으로 세지 않는다.
    public var answerInProgress: String? { last { !$0.preparing }.flatMap { $0.writing ? $0.id : nil } }

    /// 맨 아래로 가면 가려질 수 있는, 방금 보낸 글. 보낸 글은 그때 나오던 답(`answer`)과 승인 카드 위에 놓인다.
    /// 그 답 뒤에 다른 글이 오면 nil 이고, 다시 맨 아래를 따라가면 된다.
    public func sentAbove(answer: String?, cards: Bool) -> ChatBubble? {
        guard let last = last(where: { !$0.preparing }) else { return nil }
        return (last.fromUser ? cards : last.id == answer) ? self.last(where: \.fromUser) : nil
    }

    /// 글 하나를 서버에 저장되는 순서대로 넣는다. 쓰는 중인 답은 다 쓴 뒤에야 저장되므로 늘 맨 뒤에 남는다.
    func adding(_ bubble: ChatBubble) -> [ChatBubble] {
        let at = lastIndex { !$0.writing && (bubble.createdAt == nil || $0.createdAt == nil || $0.createdAt! <= bubble.createdAt!) }.map { $0 + 1 } ?? 0
        return self[..<at] + [bubble] + self[at...]
    }

    func applyDelta(_ message: String, _ delta: String, task: String? = nil) -> [ChatBubble] {
        let held = takeOver(message, task: task)
        guard let index = held.firstIndex(where: { $0.id == message }) else {
            return self + [ChatBubble(id: message, fromUser: false, text: delta, taskId: task)]
        }
        let more = held[index].with {
            $0.text += delta
            $0.createdAt = nil
            $0.live = $0.live?.type()
        }
        if held[index].writing { return held.replacing(index) { $0 = more } }
        // 연결이 끊겨 멈춘 것으로 본 답이 이어서 오면 다시 쓰는 중인 답이다.
        let others = held.filter { $0.id != message }
        return others.filter { !($0.preparing && $0.createdAt == nil) } + [more] + others.filter { $0.preparing && $0.createdAt == nil }
    }

    /// 답 하나를 전체 글로 바꾼다. `at` 이 있으면 다 쓴 답이라 저장된 순서에 맞춰 넣는다.
    func finalize(_ message: String, _ text: String, files: [FileInfo] = [], at: Date? = nil, task: String? = nil) -> [ChatBubble] {
        let held = takeOver(message, task: task)
        let known = held.firstIndex { $0.id == message }
        let whole = (known.map { held[$0] } ?? ChatBubble(id: message, fromUser: false, text: "", taskId: task)).with {
            $0.text = text
            $0.files = files
            $0.live = at == nil ? $0.live?.type() : nil
            $0.createdAt = at ?? $0.createdAt
        }
        if at != nil { return held.filter { $0.id != message }.adding(whole) }
        guard let known else { return self + [whole] }
        return held.replacing(known) { $0 = whole }
    }

    /// 끝까지 오지 않을 답을 `at` 에 쓴 것으로 굳혀, 다시 읽을 때 새 글 뒤로 밀리지 않게 한다.
    /// `task` 가 없으면 연결이 끊긴 것이다. 첫 글자를 기다리는 말풍선은 태스크가 끝날 때까지 그대로 기다린다.
    func stopWriting(at: Date?, task: String? = nil) -> [ChatBubble] {
        map { $0.writing && (task == nil ? !$0.preparing : $0.taskId == task) ? $0.with { $0.createdAt = at } : $0 }
    }

    /// 접수된 글이 말풍선으로도, 서버 기록으로도 보이지 않으면 `sent` 를 다시 넣는다.
    func keepSent(_ sent: ChatBubble, message: String) -> [ChatBubble] {
        contains { $0.id == sent.id || $0.id == message } ? self : adding(sent)
    }

    /// 보낸 말풍선에 서버가 정한 id 를 붙이고 저장된 순서에 둔다. 그 사이 서버 기록으로 이미 들어왔으면 하나만 남긴다.
    func confirmSent(_ local: String, message: String, at: Date?, task: String? = nil) -> [ChatBubble] {
        let others = filter { $0.id != local }
        if others.contains(where: { $0.id == message }) { return others }
        guard let sent = first(where: { $0.id == local }) else { return self }
        return others.adding(sent.with {
            $0.id = message
            $0.issue = nil
            $0.createdAt = at
            $0.taskId = task
        })
    }

    /// 서버에 글이 하나도 없다. 전에 읽은 글이 있으면 그사이 대화를 모두 지운 것이라, 읽기 시작한 때까지의 글을 버린다.
    func dropDeleted(readUntil: Date?) -> [ChatBubble] {
        guard let readUntil else { return self }
        return filter { $0.live?.job != nil || $0.createdAt == nil || $0.createdAt! > readUntil }
    }

    /// 최근 서버 기록을 말풍선에 합친다. 이미 읽은 앞의 글은 남기고, 아직 서버에 없는 말풍선은 뒤에 남긴다. `gap` 이면 앞의
    /// 글을 버리고 이 기록부터 다시 이어 읽는다. 서버가 정한 id 를 모르는 보낸 글(`u-`)은 같은 글의 서버 메시지 한 건과 한 번만 짝짓는다.
    func merging(_ server: [ChatMessage], gap: Bool = false) -> HistoryMerge {
        let read = server.bubbles
        // 하던 답에 합쳐진 말의 답은 오지 않는다. 받던 글이 있어도 버린다.
        let merged = Set(read.filter { $0.answeredBy != nil }.compactMap(\.taskId))
        let expected = filter { $0.fromUser || $0.taskId.map(merged.contains) != true }
        // 끊긴 사이 답이 저장됐으면 기다리던 말풍선이 그 답이 된다.
        let held = read.filter { !$0.fromUser }.reduce(expected) { $0.takeOver($1.id, task: $1.taskId) }
        let known = Dictionary(held.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        let fromServer = read.map { bubble in bubble.with { $0.slot = known[bubble.id]?.slot } }
        let serverIds = Set(fromServer.map(\.id))
        var unmatched = fromServer.filter { $0.fromUser && known[$0.id] == nil }
        var confirmed = Set<String>()
        var remaining: [ChatBubble] = []
        for bubble in held {
            if serverIds.contains(bubble.id) {
                confirmed.insert(bubble.id)
                continue
            }
            let maybe = bubble.fromUser && bubble.id.hasPrefix("u-") && (bubble.issue == nil || bubble.issue == .unconfirmed)
            if maybe, let landed = unmatched.firstIndex(where: { bubble.landed(as: $0) }) {
                unmatched.remove(at: landed)
                confirmed.insert(bubble.id)
            } else {
                remaining.append(bubble)
            }
        }
        let from = gap ? serverTime(server.first?.createdAt) : nil
        let kept = remaining.filter { bubble in
            guard let at = bubble.createdAt else { return false }
            return from == nil || bubble.live?.job != nil || at >= from!
        }
        return HistoryMerge(bubbles: (fromServer + kept).sortedByTime() + remaining.filter { $0.createdAt == nil }, confirmed: confirmed)
    }

    /// 앞의 서버 기록을 지금 보이는 글 앞에 붙인다. 맨 위에 있던 맡긴 일은 그보다 앞에서 맡긴 것일 수 있어 제자리에 다시 둔다.
    func prepending(_ older: [ChatMessage]) -> [ChatBubble] {
        let known = Set(map(\.id))
        let jobs = prefix { $0.live?.job != nil }
        return jobs.reduce(older.bubbles.filter { !known.contains($0.id) }) { $0.adding($1) } + dropFirst(jobs.count)
    }

    /// 같은 시각이면 있던 차례를 지킨다. 시각이 없는 서버 글은 맨 앞이다.
    private func sortedByTime() -> [ChatBubble] {
        enumerated().sorted {
            let (left, right) = ($0.element.createdAt ?? .distantPast, $1.element.createdAt ?? .distantPast)
            return left == right ? $0.offset < $1.offset : left < right
        }.map(\.element)
    }

    /// 답이 오지 않았는데 끝난 일인지. 하던 답에 합쳐진 말일 수 있다. 합쳐졌다고 이미 들었으면 아니다.
    func endedWithoutAnswer(_ task: TaskInfo) -> Bool {
        task.status == "completed" && !contains { $0.taskId == task.id && ($0.answeredBy != nil || !$0.fromUser && $0.createdAt != nil) }
    }
}

// MARK: 찾은 옛 글과 최근 글 사이

/// 아직 읽지 않은 곳. 목록에는 `after` 바로 뒤에 한 줄로 보인다. 빠진 글은 `newer` 부터 `older` 바로 앞까지다.
public struct SkippedHistory: Equatable, Sendable {
    public var after: String
    var newer: String
    var older: String
}

struct PastHistory: Equatable {
    var bubbles: [ChatBubble]
    var skipped: SkippedHistory?
    var olderCursor: String?
}

extension [ChatBubble] {
    /// 빈 곳 뒤의 최근 글만. 맡긴 일의 줄은 맡긴 때의 자리에 있으므로 빈 곳 앞에 있어도 남긴다.
    func recentOnly(_ skipped: SkippedHistory) -> [ChatBubble] {
        let last = firstIndex { $0.id == skipped.after } ?? -1
        return enumerated().filter { $0.offset > last || $0.element.live?.job != nil }.map(\.element)
    }

    /// 찾은 글부터 읽은 `page` 를 최근 글 앞에 둔다. 앞서 열어 둔 옛 글은 버린다. 최근 글까지 닿았으면 빈 곳이 없다.
    func openPast(_ page: MessagePage, skipped: SkippedHistory?, olderCursor: String?) -> PastHistory {
        let same = PastHistory(bubbles: self, skipped: skipped, olderCursor: olderCursor)
        let recent = skipped.map(recentOnly) ?? self
        let recentFrom = recent.first { $0.createdAt != nil && $0.live?.job == nil }?.createdAt
        if let recentFrom, let pageFrom = serverTime(page.items.first?.createdAt), pageFrom >= recentFrom {
            return PastHistory(bubbles: merging(page.items).bubbles, skipped: skipped, olderCursor: olderCursor)
        }
        let merged = recent.merging(page.items).bubbles
        guard let last = merged.lastShown(page) else { return same }
        var rest: SkippedHistory?
        if let older = skipped?.older ?? olderCursor, let newer = page.newerCursor, newer != older, !page.items.contains(where: { $0.id == older }) {
            rest = SkippedHistory(after: last, newer: newer, older: older)
        }
        return PastHistory(bubbles: merged, skipped: rest, olderCursor: page.nextCursor)
    }

    /// 빈 곳을 `page` 로 채운다. `fromAbove` 면 옛 글에서 아래로, 아니면 최근 글에서 위로 이어 읽은 것이다.
    func fillSkipped(_ skipped: SkippedHistory, _ page: MessagePage, fromAbove: Bool) -> ([ChatBubble], SkippedHistory?) {
        let merged = merging(page.items).bubbles
        let end = fromAbove ? skipped.older : skipped.newer
        guard let next = fromAbove ? page.newerCursor : page.nextCursor, next != end, !page.items.contains(where: { $0.id == end }) else {
            return (merged, nil)
        }
        var rest = skipped
        if fromAbove {
            rest.after = merged.lastShown(page) ?? skipped.after
            rest.newer = next
        } else {
            rest.older = next
        }
        return (merged, rest)
    }

    /// 툴 기록만 있는 쪽이면 nil.
    private func lastShown(_ page: MessagePage) -> String? {
        let ids = Set(map(\.id))
        return page.items.last { ids.contains($0.id) }?.id
    }
}

// MARK: 줄

public enum ChatRow: Equatable, Sendable {
    case day(key: String, label: String)
    case message(ChatBubble)
    case skipped

    public var key: String {
        switch self {
        case .day(let key, _): key
        case .message(let bubble): bubble.rowKey
        case .skipped: "skipped"
        }
    }
}

/// 날짜가 바뀌는 곳마다 날짜 줄을 넣는다. 바로 앞의 글을 아직 읽지 않은 맡긴 일은 제자리를 몰라, 읽을 때까지 보이지 않는다.
public func chatRows(_ bubbles: [ChatBubble], skippedAfter: String? = nil, hasOlder: Bool = false, now: Date = .now, calendar: Calendar = .current) -> [ChatRow] {
    var rows: [ChatRow] = []
    var day: DateComponents?
    var unread = hasOlder
    for bubble in bubbles {
        if bubble.live?.job == nil { unread = false } else if unread { continue }
        if let at = bubble.createdAt {
            let next = calendar.dateComponents([.year, .month, .day], from: at)
            if next != day {
                rows.append(.day(key: "day:\(bubble.id)", label: dayLabel(at, now: now, calendar: calendar)))
                day = next
            }
        }
        rows.append(.message(bubble))
        if bubble.id == skippedAfter {
            rows.append(.skipped)
            day = nil
            unread = true
        }
    }
    return rows
}

public func dayLabel(_ date: Date, now: Date = .now, calendar: Calendar = .current) -> String {
    let parts = calendar.dateComponents([.year, .month, .day, .weekday], from: date)
    let weekday = ["일", "월", "화", "수", "목", "금", "토"][parts.weekday! - 1]
    let year = parts.year == calendar.component(.year, from: now) ? "" : "\(parts.year!)년 "
    return "\(year)\(parts.month!)월 \(parts.day!)일 \(weekday)요일"
}

/// 다른 글이 가리키는 글 하나. `line` 은 그 글의 첫 줄이다.
public struct Quote: Equatable, Sendable {
    public let id: String
    public let line: String

    public init(_ bubble: ChatBubble) {
        let text = bubble.fromUser ? bubble.text : replyPlainText(bubble.text)
        let line = text.split(whereSeparator: \.isNewline).lazy.map { $0.trimmingCharacters(in: .whitespaces) }.first { !$0.isEmpty }
        id = bubble.id
        self.line = line ?? bubble.files.map(\.name).joined(separator: ", ")
    }
}

/// 글 위에 한 줄로 보일 인용. 열쇠는 인용을 다는 글의 id 다. 답과 그 질문 사이에 다른 말이나 답이 끼면 답에 질문을 단다.
/// 나중 말까지 합쳐 답했거나, 첫 글자를 기다리거나, 가리키는 글이 없으면 달지 않는다.
public func quotes(_ bubbles: [ChatBubble]) -> [String: Quote] {
    let byId = Dictionary(bubbles.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
    let merged = Set(bubbles.compactMap(\.answeredBy))
    var questions: [String: Int] = [:]
    var found: [String: Quote] = [:]
    for (index, bubble) in bubbles.enumerated() {
        if bubble.fromUser {
            if let target = bubble.replyTo.flatMap({ byId[$0] }) { found[bubble.id] = Quote(target) }
            if let task = bubble.taskId { questions[task] = index }
        } else if let task = bubble.taskId, !bubble.preparing, !merged.contains(task), let question = questions[task] {
            let apart = bubbles[(question + 1)..<index].contains { $0.taskId != task && $0.live?.job == nil && !($0.isError && $0.taskId == nil) }
            if apart { found[bubble.id] = Quote(bubbles[question]) }
        }
    }
    return found
}
