import Foundation
import Observation

public enum ConnectionTone: Sendable { case connected, pending, failed }

public struct ConnectionStatus: Equatable, Sendable {
    public let label: String
    public let tone: ConnectionTone

    init(_ label: String, _ tone: ConnectionTone) { (self.label, self.tone) = (label, tone) }
}

/// 보내지 못했거나 갔는지 모르는 글. 저절로 다시 보내지 않는다.
public struct FailedDraft: Equatable, Sendable {
    public let issue: DeliveryIssue
    let bubble: String
    let text: String
    let key: String
    let files: [FileInfo]
    let replyTo: String?
}

/// 지난 대화를 읽지 못한 까닭.
public enum HistoryProblem: Sendable {
    case oldServer, failed

    var status: String { self == .oldServer ? "서버 업데이트 필요" : "대화를 불러오지 못했습니다" }
    public var explanation: String {
        self == .oldServer ? "지금 서버에서는 채팅을 열 수 없습니다. 서버를 업데이트한 뒤 다시 연결해 주세요."
            : "지난 대화를 불러오지 못했습니다. 다시 연결해 주세요."
    }
}

/// 이 맥에서는 할 수 없어 폰에서 이어 할 일.
public struct PhoneCard: Equatable, Sendable, Identifiable {
    public let id: String
    public let title: String
    public let reason: String
    public let expiresAt: String

    init(_ handover: Handover) {
        (id, title, reason, expiresAt) = (handover.id, "\(handover.site)에서 직접 확인", handover.reason, handover.expiresAt)
    }

    init(_ login: LoginRequest) {
        let card = login.kind == "card"
        let what = card ? "결제 카드" : "로그인"
        (id, title, expiresAt) = (login.id, login.site.map { "\($0) \(what)" } ?? what, login.expiresAt)
        reason = card ? "카드 번호와 유효기간을 기다리고 있습니다." : "아이디와 비밀번호를 기다리고 있습니다."
    }
}

/// 하나뿐인 채팅의 상태. 폰 앱의 ChatScreen.kt 와 같은 규칙을 따른다.
///
/// - 보내기는 REST 로 하고 답은 WebSocket 으로 받는다. 다시 보내기는 사용자가 눌렀을 때만, 같은 `client_message_id` 로 한다.
/// - 연결될 때마다 최근 글, 기다리는 승인, 하고 있는 일을 다시 읽는다.
/// - 다른 대화(뒤에서 도는 일)의 이벤트는 버린다. 승인 요청은 어디서 와도 보인다.
@MainActor @Observable
public final class ChatModel {
    public private(set) var bubbles: [ChatBubble] = []
    public private(set) var olderCursor: String?
    public private(set) var olderFailed = false
    public private(set) var skipped: SkippedHistory?
    public private(set) var skippedFailed = false
    public private(set) var historyLoaded = false
    public private(set) var historyProblem: HistoryProblem?

    public private(set) var approvals: [Approval] = []
    public private(set) var approvalsSynced = false
    public private(set) var deciding: Set<String> = []
    /// 됐는지 모르게 끝난 일. 오래된 것부터다.
    public private(set) var unsure: [Approval] = []
    public private(set) var telling: Set<String> = []
    public private(set) var phoneCards: [PhoneCard] = []

    public private(set) var status = ConnectionStatus("실시간 연결 중…", .pending)
    public private(set) var problem: ConnectionProblem?
    public private(set) var online = false
    public private(set) var canRetryNow = false

    /// 파일이나 승인 기록처럼 답의 진행이 아닌 안내.
    public private(set) var notice: String?
    public private(set) var failedDraft: FailedDraft?
    public private(set) var sending = false
    public private(set) var replyingTo: Quote?
    /// 보낸 횟수와, 마지막으로 보낼 때 나오던 답.
    public private(set) var sent = 0
    public private(set) var answerWhenSent: String?

    /// 서버가 보낸 이벤트마다, 채팅에 옮기기 전에 부른다.
    @ObservationIgnored public var onEvent: (ServerEvent) -> Void = { _ in }
    @ObservationIgnored public let api: RuntimeAPI
    @ObservationIgnored private let saved: SavedChat?
    @ObservationIgnored private var fromDisk: Set<String> = []
    @ObservationIgnored private var link: Task<Void, Never>?
    @ObservationIgnored private var conversation: String?
    @ObservationIgnored private var conversationChangedAt: Date?
    @ObservationIgnored private var clock = ServerClock()
    @ObservationIgnored private var mark = ReadMark()
    @ObservationIgnored private let reading = OneAtATime()
    @ObservationIgnored private var chatTasks: Set<String> = []
    @ObservationIgnored private var endedTasks: Set<String> = []
    @ObservationIgnored private var sessions = 0
    @ObservationIgnored private var nextLocal = 0
    @ObservationIgnored private var approvalEvents = 0
    @ObservationIgnored private var unsureEvents = 0
    @ObservationIgnored private var taskEvents = 0
    @ObservationIgnored private var cardEvents = 0

    static let page = 50
    private static let taskRetries = 2

    public init(api: RuntimeAPI, saved: SavedChat? = nil) {
        (self.api, self.saved) = (api, saved)
        if let messages = saved?.load(server: api.settings.url) {
            bubbles = messages.bubbles
            fromDisk = Set(bubbles.map(\.id))
        }
    }

    // MARK: 연결

    /// 새로 연결한다. 하던 연결은 끊는다.
    public func connect() {
        link?.cancel()
        canRetryNow = false
        link = Task { [weak self, api] in
            for await update in api.connection() {
                guard !Task.isCancelled, let self else { return }
                await self.receive(update)
            }
        }
    }

    public func close() {
        link?.cancel()
        api.close()
    }

    public var liveLink: LiveLink { online ? .online : status.tone == .failed ? .lost : .connecting }

    /// 글도 승인도 없을 때 가운데에 보일 글.
    public var emptyText: String? {
        guard bubbles.isEmpty, approvals.isEmpty, olderCursor == nil else { return nil }
        if historyLoaded { return "메시지를 입력해 대화를 시작하세요." }
        if let problem { return problem.explanation }
        if let historyProblem { return historyProblem.explanation }
        return online ? "지난 대화를 불러오는 중…" : ""
    }

    func receive(_ update: ConnectionEvent) async {
        guard case .message(let event) = update else {
            online = false
            approvalsSynced = false
            mark.lose(bubbles)
            switch update {
            case .connecting:
                canRetryNow = false
                status = ConnectionStatus("실시간 연결 중…", .pending)
            case .retrying(let seconds, let error):
                canRetryNow = false
                problem = error.flatMap { ConnectionProblem($0, server: api.settings.url) }
                status = ConnectionStatus("\(problem?.explanation ?? "연결 끊김") · \(seconds)초 뒤 다시 연결", .pending)
            case .unavailable(let stopped):
                canRetryNow = true
                problem = ConnectionProblem(stopped, server: api.settings.url)
                status = ConnectionStatus(problem?.explanation ?? "연결할 수 없습니다. 설정을 확인하세요", .failed)
            case .message: break
            }
            return
        }
        clock.hear(event.ts)
        onEvent(event)
        await handle(event)
    }

    private func handle(_ event: ServerEvent) async {
        switch event.body {
        case .ready:
            online = true
            problem = nil
            sessions += 1
            status = ConnectionStatus("실시간 연결됨 · 승인 확인 중…", .pending)
            // 끊긴 사이 멈춘 답이 있으면 그 자리에 둔다. 아직 쓰는 중이면 이어서 온다.
            bubbles = bubbles.stopWriting(at: bubbles.lastSaved).map { bubble in
                bubble.with {
                    $0.live = $0.live?.settle()
                    $0.live?.stopping = false
                }
            }
            await syncChat()
        case .accepted(let said) where here(said.conversationId):
            chatTasks.insert(said.taskId)
            taskEvents += 1
            bubbles = bubbles.updateLive(said.taskId, since: uptimeMillis(), sending: sending) { $0 }
            // 다른 기기에서 보낸 글이다. 이 이벤트에는 글이 없어 서버에서 읽는다.
            if !sending, !bubbles.contains(where: { $0.id == said.messageId }) { later { await $0.syncHistory() } }
        case .toolStarted(let tool):
            // 맡긴 일은 따로 만든 대화에서 한다.
            guard let task = tool.taskId, here(tool.conversationId) || bubbles.hasJob(task) else { return }
            bubbles = bubbles.updateLive(task, since: uptimeMillis(), sending: sending) { $0.start(tool.label, seq: tool.seq) }
        case .delta(let more) where here(more.conversationId):
            let held = bubbles.updateLive(more.taskId, since: uptimeMillis(), sending: sending) { $0 }
            bubbles = more.replace == true ? held.finalize(more.messageId, more.delta, task: more.taskId)
                : held.applyDelta(more.messageId, more.delta, task: more.taskId)
        case .completed(let whole) where here(whole.conversationId):
            bubbles = bubbles.finalize(
                whole.messageId, whole.text, files: whole.attachments ?? [], at: serverTime(event.ts) ?? .now, task: whole.taskId
            )
            // 뒤에서 끝난 일의 결과가 끼어든 것이면 지금 나오는 답의 안내는 그대로 둔다.
            if chatTasks.contains(whole.taskId) { clearNotice() }
            keep()
        case .merged(let merged) where here(merged.conversationId):
            taskEvents += 1
            endedTasks.insert(merged.taskId)
            bubbles = bubbles.mergeLive(merged.taskId, message: merged.messageId, answer: merged.answeredByTaskId)
        case .task(let task) where here(task.conversationId):
            taskEvents += 1
            show(task, at: serverTime(event.ts) ?? .now)
            // chat.merged 를 놓쳤어도 하던 답에 합쳐진 말인지는 저장된 글에 있다.
            if bubbles.endedWithoutAnswer(task) { later { await $0.syncHistory() } }
        case .approvalRequested(let approval):
            approvalEvents += 1
            approvals.upsert(approval)
        case .approvalResolved(let approval):
            approvalEvents += 1
            approvals.removeAll { $0.id == approval.id }
            notice = Self.said(approval.status)
        case .approvalUpdated(let approval):
            unsureEvents += 1
            for item in [approval].unsure { unsure.upsert(item) }
        case .conversationDeleted(let id) where here(id):
            replyingTo = nil
            // 다시 읽지 못해도 지운 글이 남아 있지 않게 먼저 치운다.
            bubbles = bubbles.dropDeleted(readUntil: serverTime(event.ts))
            olderCursor = nil
            skipped = nil
            saved?.forget()
            later { await $0.syncHistory() }
        case .handover(let handover): show(PhoneCard(handover), waiting: handover.status == "waiting")
        case .login(let login): show(PhoneCard(login), waiting: login.status == "waiting")
        case .failure(let failure):
            // 뒤에서 도는 일의 오류는 이 채팅의 답이 아니다. 알릴 것은 서버가 메시지로 보낸다.
            if let task = failure.taskId, !chatTasks.contains(task) { return }
            bubbles = bubbles.failLive(taskError(failure.taskId, failure.message, at: serverTime(event.ts) ?? .now))
        default: break
        }
    }

    private func here(_ id: String?) -> Bool { conversation != nil && conversation == id }

    private func later(_ work: @escaping @MainActor (ChatModel) async -> Void) {
        Task { [weak self] in if let self { await work(self) } }
    }

    // MARK: 서버와 맞추기

    /// 기다리는 승인, 최근 글, 하고 있는 일을 서버에서 다시 읽는다.
    public func syncChat() async {
        approvalsSynced = false
        async let history: Void = syncHistory()
        async let unsure: Void = syncUnsure()
        async let cards: Void = syncCards()
        if let listed = try? await settled({ self.approvalEvents }, { try await self.api.pendingApprovals() }) {
            approvals = listed
            approvalsSynced = true
        }
        _ = await (history, unsure, cards)
        // 읽는 사이 연결이 끊겼으면 연결 상태를 덮어쓰지 않는다.
        guard online, !Task.isCancelled else { return }
        let problem = historyProblem?.status ?? (approvalsSynced ? nil : "승인 목록 확인 실패")
        canRetryNow = problem != nil
        status = problem.map { ConnectionStatus("실시간 연결됨 · \($0)", .failed) } ?? ConnectionStatus("실시간 연결됨", .connected)
        // 여러 태스크를 묻는 동안 새 글과 승인 카드를 막지 않는다.
        later { await $0.syncTasks() }
    }

    private func openChat() async throws -> String {
        if let conversation { return conversation }
        let main = try await api.mainConversation()
        conversationChangedAt = serverTime(main.updatedAt)
        conversation = main.id
        return main.id
    }

    /// 최근 글. 대화를 모두 지우면 채팅도 없어지므로, 그때는 다시 열어 새 채팅을 읽는다.
    private func latest() async throws -> MessagePage {
        let id = try await openChat()
        do {
            return try await api.messages(id, limit: Self.page)
        } catch let failure as HTTPFailure where failure.status == 404 {
            conversation = nil
            return try await api.messages(try await openChat(), limit: Self.page)
        }
    }

    /// 최근 글을 다시 읽어 합친다. 못 본 사이 글이 많이 쌓였으면 여기서부터 앞으로 다시 이어 읽는다.
    func syncHistory() async {
        await reading.run {
            mark.lose(bubbles)
            do {
                let page = try await latest()
                // 서버의 글이 이것뿐이면, 그보다 앞의 글은 그사이 지운 것이다.
                let gap = page.nextCursor == nil || hasGap(mark.until, page.items)
                // 이 맥에 두었던 글은 끈 사이 지워졌을 수 있다. 서버의 글을 처음 읽으면 버린다.
                var shown = bubbles.filter { !fromDisk.contains($0.id) }
                if page.items.isEmpty { shown = shown.dropDeleted(readUntil: mark.until) }
                let merge = shown.merging(page.items, gap: gap)
                bubbles = merge.bubbles
                fromDisk = []
                if gap {
                    olderCursor = page.nextCursor
                    olderFailed = false
                    skipped = nil
                }
                // 미확인으로 남은 글이 서버 기록에서 확인되면 안내를 지운다.
                if let draft = failedDraft, merge.confirmed.contains(draft.bubble) { failedDraft = nil }
                mark.catchUp(bubbles, online: online)
                historyLoaded = true
                historyProblem = nil
                keep()
            } catch {
                if Task.isCancelled { return }
                let status = (error as? HTTPFailure)?.status
                historyProblem = conversation == nil && [404, 405].contains(status) ? .oldServer : .failed
            }
        }
    }

    /// 앞의 글을 한 번 더 불러온다.
    public func loadOlder() async {
        await reading.run {
            guard let cursor = olderCursor else { return }
            olderFailed = false
            do {
                let page = try await api.messages(try await openChat(), limit: Self.page, cursor: cursor)
                bubbles = bubbles.prepending(page.items)
                olderCursor = page.nextCursor
            } catch {
                olderFailed = true
            }
        }
    }

    /// 찾아간 옛 글과 최근 글 사이를 더 읽는다.
    public func fillSkipped(fromAbove: Bool) async {
        await reading.run {
            guard let gap = skipped else { return }
            skippedFailed = false
            do {
                let id = try await openChat()
                let page = fromAbove ? try await api.messages(id, limit: Self.page, from: gap.newer)
                    : try await api.messages(id, limit: Self.page, cursor: gap.older)
                (bubbles, skipped) = bubbles.fillSkipped(gap, page, fromAbove: fromAbove)
            } catch {
                skippedFailed = true
            }
        }
    }

    /// 찾은 글을 목록에 둔다. 아직 불러오지 않은 옛 글이면 그 자리부터 불러온다. 갈 수 없으면 false.
    public func open(message id: String) async -> Bool {
        // 최근 글부터 맞춘다. 나중에 맞추면 못 본 글이 많을 때 찾아간 옛 글이 목록에서 빠진다.
        if !mark.caughtUp {
            await syncHistory()
            if historyProblem != nil { return false }
        }
        return await reading.run {
            if bubbles.contains(where: { $0.id == id }) { return true }
            guard let page = try? await api.messages(try await openChat(), limit: Self.page, from: id) else { return false }
            let past = bubbles.openPast(page, skipped: skipped, olderCursor: olderCursor)
            (bubbles, skipped, olderCursor) = (past.bubbles, past.skipped, past.olderCursor)
            (skippedFailed, olderFailed) = (false, false)
            return bubbles.contains { $0.id == id }
        }
    }

    /// 이 일의 답. 아직 불러오지 않았으면 앞의 글을 몇 번 더 읽는다. 알림을 눌렀을 때 쓴다.
    public func answer(to task: String) async -> ChatBubble? {
        func found() -> ChatBubble? { bubbles.last { $0.answers(task) && !$0.preparing } }
        // 답을 찾은 뒤에 맞추면 그 답이 빈 구간과 함께 목록에서 빠질 수 있다.
        await syncHistory()
        await reading.run {
            guard let gap = skipped, found() == nil else { return }
            (bubbles, olderCursor, skipped, olderFailed) = (bubbles.recentOnly(gap), gap.older, nil, false)
        }
        for _ in 0..<4 where found() == nil && olderCursor != nil && !olderFailed { await loadOlder() }
        return found()
    }

    public func search(_ text: String, cursor: String?) async throws -> FoundPage {
        try await api.search(try await openChat(), text: text, cursor: cursor)
    }

    /// 끊긴 사이 놓친 태스크의 상태를 맞춘다. 앱을 새로 열었으면 답이 없는 최근 질문의 답이 아직 준비 중인지도 본다.
    /// 읽지 못한 것은 잠시 뒤 다시 묻는다. 그사이 다시 연결되면 그때 모두 새로 묻는다.
    func syncTasks(_ tasks: [String]? = nil, retries: Int = taskRetries, jobs: Bool = true) async {
        let session = sessions
        var missed: Set<String> = []
        var missedJobs = false
        if jobs {
            do {
                let running = try await settled({ self.taskEvents }, { try await self.api.unfinishedTasks() })
                    .filter { $0.isJob && !$0.ended && here($0.conversationId) }
                bubbles = bubbles.filter { bubble in bubble.live?.job == nil || running.contains { $0.id == bubble.taskId } }
                running.forEach { show($0, at: .now) }
            } catch {
                missedJobs = true
            }
        }
        for id in tasks ?? bubbles.unansweredTasks() {
            let task: TaskInfo
            do {
                task = try await settled({ self.taskEvents }, { try await self.api.task(id) })
            } catch {
                // 서버가 모르는 태스크는 더 기다려도 답이 오지 않는다.
                if (error as? HTTPFailure)?.status == 404 { bubbles = bubbles.dropLive(id) } else { missed.insert(id) }
                continue
            }
            if task.status == "completed" {
                // 글을 읽은 뒤에 끝났을 수 있다. 답이 정말 없을 때만 말풍선을 없앤다.
                await syncHistory()
                if historyProblem != nil {
                    missed.insert(id)
                    continue
                }
            }
            if bubbles.contains(where: { $0.answers(id) && $0.live == nil }) { continue }
            let known = bubbles.contains { $0.answers(id) }
            // 전에 끝난 일은 지금 알리지 않는다.
            if !known, task.ended { continue }
            if !known {
                let asked = bubbles.last { $0.fromUser && $0.taskId == id }?.createdAt
                bubbles = bubbles.startLive(id, since: uptimeMillis() - passed(since: asked), task: id)
            }
            show(task, at: clock.now ?? .now)
        }
        guard !missed.isEmpty || missedJobs, retries > 0 else { return }
        later { [missed, missedJobs] model in
            try? await Task.sleep(for: .seconds(3))
            guard model.online, model.sessions == session else { return }
            await model.syncTasks(model.bubbles.unansweredTasks().filter(missed.contains), retries: retries - 1, jobs: missedJobs)
        }
    }

    /// 읽지 못했으면 보이던 대로 둔다.
    private func syncUnsure() async {
        if let listed = try? await settled({ self.unsureEvents }, { try await self.api.unsureApprovals() }) { unsure = listed.unsure }
    }

    private func syncCards() async {
        let listed = try? await settled({ self.cardEvents }) {
            async let handovers = self.api.handovers()
            async let logins = self.api.logins()
            return try await handovers.filter { $0.status == "waiting" }.map(PhoneCard.init)
                + logins.filter { $0.status == "waiting" }.map(PhoneCard.init)
        }
        if let listed { phoneCards = listed }
    }

    /// 목록을 읽는 사이 이벤트가 와서 `version` 이 바뀌었으면, 늦은 목록으로 덮지 않도록 다시 읽는다.
    private func settled<Listed>(_ version: () -> Int, _ read: () async throws -> Listed) async throws -> Listed {
        while true {
            let before = version()
            let listed = try await read()
            if version() == before { return listed }
        }
    }

    private func show(_ card: PhoneCard, waiting: Bool) {
        cardEvents += 1
        if waiting { phoneCards.upsert(card) } else { phoneCards.removeAll { $0.id == card.id } }
    }

    /// 태스크 하나의 상태를 말풍선에 옮긴다. 맡긴 일은 답이 아니므로 맡긴 자리에 따로 한 줄을 둔다.
    private func show(_ task: TaskInfo, at: Date) {
        let now = uptimeMillis()
        if task.isJob {
            let asked = serverTime(task.createdAt) ?? at
            bubbles = bubbles.showJob(task, since: now - passed(since: asked), at: asked)
            return
        }
        chatTasks.insert(task.id)
        if task.ended { endedTasks.insert(task.id) }
        // 답이 끝났으면 "승인 기록됨 · 도구 실행 결과는 별도 확인" 같은 안내는 할 일이 끝났다.
        if ["completed", "failed"].contains(task.status) { clearNotice() }
        switch task.status {
        case "completed": bubbles = bubbles.dropLive(task.id)
        case "failed": bubbles = bubbles.failLive(taskError(task.id, task.error, at: at))
        case "canceled": bubbles = bubbles.stopLive(task.id, at: at)
        default:
            let phase = task.status == "waiting_approval" ? LivePhase.approval : .working
            bubbles = bubbles.updateLive(task.id, since: now, sending: sending) { $0.enter(phase).catchUp(task.steps) }
        }
    }

    private func taskError(_ task: String?, _ message: String?, at: Date) -> ChatBubble {
        ChatBubble(
            id: "err-\(local())", fromUser: false, text: message.map { "[오류] \($0)" } ?? "답을 끝내지 못했습니다.",
            isError: true, createdAt: at, taskId: task
        )
    }

    /// 서버의 시각 `at` 부터 흐른 시간(밀리초). 서버의 시계를 아직 모르면 0 이다.
    private func passed(since at: Date?) -> Int {
        guard let at, let now = clock.now else { return 0 }
        return max(Int(now.timeIntervalSince(at) * 1_000), 0)
    }

    private func local() -> Int {
        nextLocal += 1
        return nextLocal
    }

    // MARK: 보내기

    public func reply(to bubble: ChatBubble?) { replyingTo = bubble.flatMap { $0.canReply ? Quote($0) : nil } }

    /// 보냈으면 true. 앞의 글을 접수하는 중이거나 보낼 것이 없으면 false 이고, 입력 칸은 그대로 두어야 한다.
    @discardableResult
    public func send(_ input: String, files: [FileInfo] = []) -> Bool {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty || !files.isEmpty, !sending else { return false }
        let quoted = replyingTo?.id
        replyingTo = nil
        let bubble = newBubble("u-\(local())", text, files: files, shown: bubbles, serverNow: clock.now, replyTo: quoted)
        answerWhenSent = bubbles.answerInProgress
        bubbles = bubbles.adding(bubble)
        dispatch(bubble, key: UUID().uuidString.lowercased())
        return true
    }

    /// 실패한 글을 사용자가 직접 다시 보낸다.
    public func retryFailedDraft() {
        guard let draft = failedDraft, !sending else { return }
        failedDraft = nil
        answerWhenSent = bubbles.answerInProgress
        bubbles = bubbles.map { $0.id == draft.bubble ? $0.with { $0.issue = nil } : $0 }
        dispatch(ChatBubble(id: draft.bubble, fromUser: true, text: draft.text, files: draft.files, replyTo: draft.replyTo), key: draft.key)
    }

    public func forgetFailedDraft() { failedDraft = nil }

    private func dispatch(_ bubble: ChatBubble, key: String) {
        sending = true
        sent += 1
        let session = sessions
        clearNotice()
        // 처음 보낸 글의 답이 이미 와 있을 때 다시 보내도 줄이 겹치지 않게 매번 새 이름을 쓴다.
        let attempt = UUID().uuidString
        bubbles = bubbles.startLive(attempt, since: uptimeMillis())
        later { model in
            defer { model.sending = false }
            var opened = false
            do {
                let chat = try await model.openChat()
                opened = true
                // 지난 글을 읽기 전에 보냈으면 이 채팅이 마지막으로 바뀐 때까지는 옛 글로 본다.
                model.bubbles = model.bubbles.map { held in
                    held.id == bubble.id ? held.with { $0.sentAfter = $0.sentAfter ?? model.conversationChangedAt } : held
                }
                let taken = try await model.api.send(bubble.text, to: chat, key: key, files: bubble.files.map(\.id), replyTo: bubble.replyTo)
                model.bubbles = model.bubbles.keepSent(bubble, message: taken.messageId)
                    // 서버가 발급한 id 로 맞춰야 서버 기록과 합칠 때 같은 글을 두 번 그리지 않는다.
                    .confirmSent(bubble.id, message: taken.messageId, at: serverTime(taken.createdAt), task: taken.taskId)
                    .bindLive(attempt, task: taken.taskId, since: uptimeMillis(), ended: model.endedTasks.contains(taken.taskId))
                model.chatTasks.insert(taken.taskId)
                // 전에 접수된 글을 다시 보낸 것이거나 그사이 연결이 끊겼으면 그 답은 이미 끝났을 수 있다.
                if taken.status != "queued" || model.sessions != session { model.later { await $0.syncTasks() } }
            } catch {
                // 응답을 놓친 것이 서버가 글을 받지 않았다는 뜻은 아니다. 여기서 다시 보내지 않는다.
                let issue: DeliveryIssue = !opened ? .notSent : (error as? HTTPFailure)?.chatRejected == true ? .rejected : .unconfirmed
                model.bubbles = model.bubbles.cancelLive(attempt).map { $0.id == bubble.id ? $0.with { $0.issue = issue } : $0 }
                model.failedDraft = FailedDraft(
                    issue: issue, bubble: bubble.id, text: bubble.text, key: key, files: bubble.files, replyTo: bubble.replyTo
                )
            }
        }
    }

    /// 답이나 맡긴 일을 멈춘다. 그때까지의 글과 한 일은 서버가 글로 보낸다.
    public func stop(_ task: String) {
        func mark(_ stopping: Bool) {
            bubbles = bubbles.map { bubble in bubble.answers(task) ? bubble.with { $0.live?.stopping = stopping } : bubble }
        }
        mark(true)
        later { model in
            do {
                let ended = try await model.api.cancel(task: task)
                model.clearNotice()
                if ended.ended, model.bubbles.contains(where: { $0.answers(task) && $0.live != nil }) {
                    // 이벤트가 닿지 않는 동안에도 멈춘 것이 보이게 한다.
                    await model.syncHistory()
                    model.show(ended, at: model.clock.now ?? .now)
                }
            } catch {
                mark(false)
                model.notice = "멈추지 못했습니다. 다시 눌러 주세요."
            }
        }
    }

    public func toggleSteps(_ row: String) {
        bubbles = bubbles.map { bubble in bubble.rowKey == row ? bubble.with { $0.live?.open.toggle() } : bubble }
    }

    // MARK: 승인

    /// 카드에 보이던 그대로일 때만 보낸다. 늦게 눌렀거나 목록을 확인하지 못했으면 보내지 않는다.
    public func decide(_ approval: Approval, approve: Bool, now: Date = .now) {
        guard approvals.contains(approval),
              approvalAvailability(approval, synced: approvalsSynced, submitting: deciding.contains(approval.id), now: now) == .actionable
        else { return }
        deciding.insert(approval.id)
        later { model in
            defer { model.deciding.remove(approval.id) }
            do {
                let result = try await model.api.decide(approval.id, approve ? "approve" : "reject")
                model.approvals.removeAll { $0.id == approval.id }
                model.notice = Self.said(result.status)
            } catch {
                if await model.expired(approval.id, error) {
                    model.approvals.removeAll { $0.id == approval.id }
                    model.notice = approvalExpiredText
                } else {
                    model.notice = "승인 처리 결과를 확인하지 못했습니다. 대기 목록을 다시 불러오세요."
                    model.approvalsSynced = false
                    model.canRetryNow = true
                }
            }
        }
    }

    /// 응답을 놓쳤거나 충돌했으면 결정을 다시 보내지 않고, 시간이 지난 것인지만 물어본다.
    private func expired(_ id: String, _ error: Error) async -> Bool {
        if let failure = error as? HTTPFailure {
            if failure.approvalExpired { return true }
            if failure.status != 409 { return false }
        }
        guard let now = try? await api.approval(id) else { return false }
        return now.id == id && now.status == "expired"
    }

    /// 됐는지 모르게 끝난 일이 됐는지 알려 준다. 안 됐다고 하면 다시 할지 서버가 새 카드로 묻는다.
    public func tell(_ approval: Approval, done: Bool) {
        guard telling.insert(approval.id).inserted else { return }
        later { model in
            defer { model.telling.remove(approval.id) }
            do {
                let told = try await model.api.settle(approval.id, done: done)
                model.unsureEvents += 1
                model.unsure.upsert(told)
                model.clearNotice()
            } catch {
                // 응답만 놓쳤거나 다른 기기에서 먼저 알려 줬으면 그대로 보인다.
                await model.syncUnsure()
                guard model.unsure.first(where: { $0.id == approval.id })?.settled == nil else { return }
                model.notice = (error as? HTTPFailure)?.status == 503 ? "다시 할 수 있는 일인지 확인하지 못했습니다. 잠시 뒤 다시 눌러 주세요."
                    : "알려 주신 것을 적지 못했습니다. 다시 눌러 주세요."
            }
        }
    }

    /// 답 아래에서 됐는지 알려 줄 일들. 다 쓴 답에만 둔다.
    public func unsure(under bubble: ChatBubble) -> [Approval] {
        guard !bubble.fromUser, !bubble.isError, bubble.live == nil, bubble.createdAt != nil else { return [] }
        return unsure.filter { $0.taskId == bubble.taskId }
    }

    private static func said(_ status: String) -> String {
        switch status {
        case "approved": "승인 기록됨 · 도구 실행 결과는 별도 확인"
        case "rejected": "거절 기록됨"
        case "expired": approvalExpiredText
        default: "승인 상태: \(status)"
        }
    }

    public func tell(_ text: String) { notice = text }

    /// 승인 카드가 남아 있으면 지우지 않아, 누르려던 버튼이 움직이지 않는다.
    private func clearNotice() { if approvals.isEmpty { notice = nil } }

    /// 다음에 켤 때 먼저 보일 글을 이 맥에 둔다.
    private func keep() {
        saved?.save(bubbles.filter { $0.createdAt != nil && $0.live == nil && !$0.isError }.suffix(Self.page).map(ChatMessage.init), server: api.settings.url)
    }
}

/// 한 번에 하나씩, 온 차례대로 한다.
@MainActor
final class OneAtATime {
    private var busy = false
    private var waiting: [CheckedContinuation<Void, Never>] = []

    func run<Result>(_ work: () async -> Result) async -> Result {
        if busy { await withCheckedContinuation { waiting.append($0) } }
        busy = true
        defer { if waiting.isEmpty { busy = false } else { waiting.removeFirst().resume() } }
        return await work()
    }
}

extension Array where Element: Identifiable {
    mutating func upsert(_ item: Element) {
        if let index = firstIndex(where: { $0.id == item.id }) { self[index] = item } else { append(item) }
    }
}
