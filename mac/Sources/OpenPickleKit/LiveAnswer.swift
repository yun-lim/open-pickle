import Foundation

/// 답을 준비하는 태스크의 상태. `queued` 는 맡긴 일이 앞선 일이 끝나기를 기다리는 것이다.
public enum LivePhase: Sendable { case queued, working, approval, stopped }

/// 답의 진행을 들을 수 있는지. `lost` 는 저절로 다시 연결하지 않는 것이다.
public enum LiveLink: Sendable { case online, connecting, lost }

/// 답을 준비하는 동안 비서의 말풍선에 보일 것. 답을 다 쓰면 없어진다.
public struct LiveAnswer: Equatable, Sendable {
    /// 물은 때. 이 맥이 켜진 뒤 흐른 시간(밀리초)이다.
    public var since: Int
    public var phase = LivePhase.working
    /// 지금 하는 일. 모델이 생각하는 중이면 nil 이다.
    public var doing: String?
    /// 마지막으로 시작했다고 들은 일의 차례 번호. 맡긴 일에는 없다.
    public var seq: Int?
    /// 지금까지 한 일. 오래된 순이다.
    public var done: [String] = []
    /// 글이 나오는 중이다. 글이 곧 진행이므로 따로 알리지 않는다.
    public var typing = false
    /// 사용자가 지금까지 한 일을 펼쳤다.
    public var open = false
    /// 맡긴 일이면 그 제목.
    public var job: String?
    /// 사용자가 멈추기를 눌렀다. 승인받은 일을 하는 중이면 그 일이 끝나야 멈춘다.
    public var stopping = false

    private func with(_ change: (inout LiveAnswer) -> Void) -> LiveAnswer {
        var next = self
        change(&next)
        return next
    }

    /// 다시 연결하면 서버가 아직 하는 일을 같은 번호로 다시 알리므로, 한 일로 옮겨 둔 것을 되돌린다.
    /// 끊긴 답을 서버가 이어서 하면 번호를 1부터 다시 세어 다른 일의 번호가 같을 수 있다.
    func start(_ step: String, seq: Int? = nil) -> LiveAnswer {
        let told = settle()
        let again = seq != nil && seq == self.seq && step == told.done.last
        return told.with {
            $0.phase = .working
            $0.doing = step
            $0.seq = seq
            if again { $0.done.removeLast() }
        }
    }

    func type() -> LiveAnswer {
        settle().with {
            $0.phase = .working
            $0.typing = true
            $0.open = false
        }
    }

    func enter(_ next: LivePhase) -> LiveAnswer { next == phase ? self : settle().with { $0.phase = next } }

    /// 하던 일을 한 일로 옮긴다. 무엇을 하는지 다시 들을 때까지는 준비하는 중으로만 보인다.
    func settle() -> LiveAnswer {
        with {
            if let doing { $0.done.append(doing) }
            $0.doing = nil
            $0.typing = false
        }
    }

    /// 서버에 물은 `steps` 로 맞춘다. 그사이 이벤트로 더 들은 것이 있거나 글이 나오는 중이면 그대로 둔다.
    func catchUp(_ steps: [String]?) -> LiveAnswer {
        guard let steps, let last = steps.last, !typing, steps.count >= done.count + (doing == nil ? 0 : 1) else { return self }
        return with {
            $0.doing = last
            $0.done = steps.dropLast()
        }
    }

    public func text(_ link: LiveLink) -> String {
        if phase == .stopped { return "하지 않고 멈췄습니다." }
        if stopping { return "멈추고 있습니다." }
        if link == .connecting { return "서버에 연결하고 있습니다." }
        if link == .lost { return "연결이 끊겨 진행 상황을 볼 수 없습니다." }
        return switch phase {
        case .queued: "순서를 기다리고 있습니다."
        case .approval: "승인을 기다리고 있습니다."
        default: doing ?? (job == nil ? "답을 준비하고 있습니다" : "준비하고 있습니다")
        }
    }
}

public func elapsedText(_ seconds: Int) -> String {
    if seconds < 60 { return "\(seconds)초" }
    if seconds < 3_600 { return "\(seconds / 60)분 \(seconds % 60)초" }
    return "\(seconds / 3_600)시간 \(seconds / 60 % 60)분"
}

extension ChatBubble {
    /// 아직 글이 없는, 상태만 보이는 말풍선인지. 멈춘 것도 든다.
    var waiting: Bool { live != nil && text.isBlank && files.isEmpty }
    /// 첫 글자를 기다리는 말풍선이나 맡긴 일의 진행인지. 답으로 세지 않는다.
    public var preparing: Bool { waiting && (createdAt == nil || live?.job != nil) }

    func answers(_ task: String?) -> Bool { !fromUser && task != nil && taskId == task }
}

extension [ChatBubble] {
    /// 답을 기다리는 말풍선. 태스크 id 는 서버가 접수한 뒤에 알게 되므로 그때까지는 `sent` 로 찾는다.
    func startLive(_ sent: String, since: Int, task: String? = nil) -> [ChatBubble] {
        self + [ChatBubble(id: "live-\(sent)", fromUser: false, text: "", taskId: task, live: LiveAnswer(since: since))]
    }

    /// 접수되지 않은 글의 말풍선을 없앤다. 그 사이 이벤트가 와서 태스크와 이어졌으면 접수된 것이다.
    func cancelLive(_ sent: String) -> [ChatBubble] { filter { !($0.id == "live-\(sent)" && $0.taskId == nil) } }

    /// 접수된 글의 말풍선을 `task` 와 잇는다. 이미 이어졌거나 끝났거나 하던 답에 합쳐졌으면 기다리던 것을 없앤다.
    func bindLive(_ sent: String, task: String, since: Int, ended: Bool) -> [ChatBubble] {
        if ended || contains(where: { $0.taskId == task && (!$0.fromUser || $0.answeredBy != nil) }) { return cancelLive(sent) }
        guard let held = firstIndex(where: { $0.id == "live-\(sent)" && $0.taskId == nil }) else {
            return startLive(task, since: since, task: task)
        }
        return replacing(held) { $0.taskId = task }
    }

    /// 태스크의 말풍선을 `change` 대로 바꾼다. 태스크마다 하나만 두고, 답이 이미 있으면 새로 만들지 않는다.
    /// `sending` 이면 접수를 기다리는 말풍선이 이 태스크의 것이다. 이벤트가 응답보다 먼저 올 수 있다.
    func updateLive(_ task: String, since: Int, sending: Bool = false, _ change: (LiveAnswer) -> LiveAnswer) -> [ChatBubble] {
        var held = self
        if !contains(where: { $0.answers(task) }) {
            if sending, let unbound = firstIndex(where: { $0.preparing && $0.taskId == nil }) {
                held[unbound].taskId = task
            } else {
                held = startLive(task, since: since, task: task)
            }
        }
        return held.map { bubble in
            guard bubble.answers(task), let live = bubble.live else { return bubble }
            var next = bubble
            next.live = change(live)
            // 맡긴 일은 부탁한 때의 자리에 그대로 둔다.
            if bubble.waiting, live.job == nil { next.createdAt = nil }
            return next
        }
    }

    func hasJob(_ task: String) -> Bool { contains { $0.answers(task) && $0.live?.job != nil } }

    /// 맡긴 일의 말풍선을 맡긴 때의 자리에 두고 상태를 맞춘다. 끝나면 없앤다. 결과는 새 글로 온다.
    func showJob(_ task: TaskInfo, since: Int, at: Date) -> [ChatBubble] {
        let phase: LivePhase
        switch task.status {
        case "queued": phase = .queued
        case "running": phase = .working
        case "waiting_approval": phase = .approval
        default: return dropLive(task.id)
        }
        var held = self
        if !contains(where: { $0.answers(task.id) }) {
            let live = LiveAnswer(since: since, phase: phase, job: task.title ?? "")
            held = adding(ChatBubble(id: "live-\(task.id)", fromUser: false, text: "", createdAt: at, taskId: task.id, live: live))
        }
        return held.updateLive(task.id, since: since) { $0.enter(phase).catchUp(task.steps) }
    }

    /// 답 없이 끝난 태스크의 말풍선을 없앤다. 쓰던 글이 있으면 글은 남긴다.
    func dropLive(_ task: String) -> [ChatBubble] {
        filter { !($0.answers(task) && $0.waiting) }.map { $0.answers(task) ? $0.with { $0.live = nil } : $0 }
    }

    /// 하던 답(`answer`)이 `task` 의 말까지 함께 답한다. 그 말의 말풍선은 쓰던 글까지 없애고, 말에 어느 답인지 남긴다.
    func mergeLive(_ task: String, message: String, answer: String) -> [ChatBubble] {
        filter { !$0.answers(task) }.map { bubble in
            bubble.id != message ? bubble : bubble.with {
                $0.taskId = task
                $0.answeredBy = answer
            }
        }
    }

    /// 하지 않고 멈춘 태스크. 말풍선을 `at` 의 자리에 남기고 까닭을 보인다.
    func stopLive(_ task: String, at: Date) -> [ChatBubble] {
        stopWriting(at: at, task: task).map { $0.answers(task) ? $0.with { $0.live = $0.live?.enter(.stopped) } : $0 }
    }

    /// 실패한 태스크. 기다리던 말풍선이 `error` 로 바뀌고, 쓰던 글이 있으면 그 뒤에 둔다. 같은 태스크의 오류는 하나만 보인다.
    func failLive(_ error: ChatBubble) -> [ChatBubble] {
        // 됐는지 모르게 끝난 일은 답에 이미 그렇게 적혀 있다.
        if let task = error.taskId, contains(where: { $0.answers(task) && $0.text.contains(unsureSaid) }) { return dropLive(task) }
        if let told = firstIndex(where: { $0.isError && $0.answers(error.taskId) }) { return replacing(told) { $0.text = error.text } }
        let held = first { $0.answers(error.taskId) && $0.waiting }
        let rest = filter { $0.id != held?.id }.map { bubble in
            !bubble.answers(error.taskId) ? bubble : bubble.with {
                $0.live = nil
                $0.createdAt = $0.createdAt ?? error.createdAt
            }
        }
        return rest.adding(error.with { $0.slot = held.map { $0.slot ?? $0.id } })
    }

    /// `message` 의 답이 왔다. 그 태스크를 기다리던 말풍선이 있으면 자리를 그대로 이어받는다.
    func takeOver(_ message: String, task: String?) -> [ChatBubble] {
        if contains(where: { $0.id == message }) { return self }
        guard let held = firstIndex(where: { $0.answers(task) && $0.waiting }) else { return self }
        // 맡긴 일의 결과는 맨 뒤에 온다. 자리를 이어받으면 그 줄을 보던 목록이 함께 맨 뒤로 간다.
        if self[held].live?.job != nil { return filter { $0.id != self[held].id } }
        return replacing(held) {
            $0.slot = $0.slot ?? $0.id
            $0.id = message
        }
    }

    /// 서버에 상태를 물어볼 태스크. 준비 중인 것과, 아직 답이 없는 최근 질문 다섯까지의 것이다.
    func unansweredTasks() -> [String] {
        let waiting = filter { $0.live != nil && $0.live?.job == nil && $0.live?.phase != .stopped }.compactMap(\.taskId)
        let answered = Set(filter { !$0.fromUser }.compactMap(\.taskId))
        let asked = filter(\.fromUser).compactMap { $0.answeredBy ?? $0.taskId }.unique()
        return (waiting + asked.filter { !answered.contains($0) }.suffix(5)).unique()
    }

    func replacing(_ index: Int, _ change: (inout ChatBubble) -> Void) -> [ChatBubble] {
        var next = self
        change(&next[index])
        return next
    }
}

extension Sequence where Element: Hashable {
    func unique() -> [Element] {
        var seen = Set<Element>()
        return filter { seen.insert($0).inserted }
    }
}

extension StringProtocol {
    var isBlank: Bool { allSatisfy(\.isWhitespace) }
}
