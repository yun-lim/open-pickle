import AppKit
import OpenPickleKit
import SwiftUI

/// 채팅 화면의 목록과 입력 칸을 서로 이어 준다.
@MainActor @Observable
final class ChatPane {
    /// 지난 글 찾기가 열려 있는지.
    var finding = false
    /// 맨 아래에서 한 화면 넘게 올라와 있는지.
    fileprivate(set) var awayFromEnd = false

    @ObservationIgnored weak var list: MessageListView?
    @ObservationIgnored weak var composer: ComposerTextView?
    /// 입력 칸에서 Esc 를 쳤고 닫을 찾기가 없다.
    @ObservationIgnored var onCancel: () -> Void = {}
    @ObservationIgnored private var keys: Any?

    init() {
        keys = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            MainActor.assumeIsolated { self?.redirect(event) == true } ? nil : event
        }
    }

    func cancel() { if finding { finding = false } else { onCancel() } }

    /// 어디를 눌러 두었든 글자를 치면 입력 칸에 쓴다. 그대로 두면 SwiftUI 가 빈칸을 화면의 첫 단추를 누른 것으로 본다.
    /// 키보드로 단추를 고르게 설정한 맥에서는 빈칸이 고른 단추를 누른다.
    func redirect(_ event: NSEvent) -> Bool {
        guard let composer, let window = composer.window, event.window === window, window.attachedSheet == nil,
              !(window.firstResponder is NSText), !(event.keyCode == 49 && NSApp.isFullKeyboardAccessEnabled) else { return false }
        return composer.take(event)
    }

    isolated deinit { if let keys { NSEvent.removeMonitor(keys) } }
}

struct MessageList: NSViewRepresentable {
    let chat: ChatModel
    let files: FileStore
    let pane: ChatPane
    @Environment(\.textScale) private var scale

    func makeNSView(context: Context) -> MessageListView {
        let view = MessageListView(chat: chat, files: files, pane: pane, scale: scale)
        pane.list = view
        return view
    }

    func updateNSView(_ view: MessageListView, context: Context) { view.scale = scale }
}

/// 말풍선과 승인 카드의 목록.
///
/// 맨 아래에 있으면 새 글을 따라가고, 다른 곳을 읽고 있으면 앞이나 뒤에 글이 붙어도 읽던 줄이 움직이지 않는다.
/// 승인 카드가 오면 단추까지 보이게 옮기고, 끝나면 보던 자리로 돌아간다.
final class MessageListView: NSView, NSTableViewDataSource, NSTableViewDelegate {
    private static let column: CGFloat = 720
    private static let side: CGFloat = 24
    private static let preloadRows = 5

    let chat: ChatModel
    let files: FileStore
    private let pane: ChatPane
    var scale: CGFloat { didSet { if scale != oldValue { remeasure() } } }

    let table = PlainTable()
    let scroll = NSScrollView()
    private(set) var rows: [ListRow] = []
    private var open: Set<String> = []
    private var found: String?

    private let ruler = TextRuler()
    private let sizer = NSHostingController(rootView: AnyView(EmptyView()))
    private var texts: [String: (row: ListRow, width: CGFloat, text: NSAttributedString, size: CGSize)] = [:]
    private var heights: [String: (row: ListRow, width: CGFloat, height: CGFloat)] = [:]

    /// 맨 아래를 따라가는 중인지.
    private(set) var follow = true
    private var placing = false
    private var scrolling = false
    private var sentSeen: Int
    /// 마지막으로 보낼 때 나오던 답. 그 답이 맨 끝인 동안에는 맨 아래 대신 보낸 글을 보인다.
    private var answerWhenSent: String?
    private var shownApprovals: Set<String> = []
    /// 이 앱을 연 때 이미 기다리던 승인.
    private var waitingAtOpen: Set<String>?
    private var followBeforeApproval = true
    private var readingBeforeApproval: Anchor?
    /// 스크롤하는 손이 멈추면 보일 카드.
    private var wantedCard: String?
    private var loading = false
    /// 붙일 글의 크기를 먼저 재는 중.
    private var measuring: Task<Void, Never>?
    private var laidOut = CGSize.zero
    private var ticking: Timer?

    private struct Anchor {
        let key: String
        /// 화면 위 끝에서 이 줄까지.
        let offset: CGFloat
    }

    init(chat: ChatModel, files: FileStore, pane: ChatPane, scale: CGFloat = 1) {
        (self.chat, self.files, self.pane, self.scale) = (chat, files, pane, scale)
        sentSeen = chat.sent
        super.init(frame: .zero)
        table.addTableColumn(NSTableColumn(identifier: .init("chat")))
        table.headerView = nil
        table.style = .plain
        table.backgroundColor = Ink.canvas
        table.selectionHighlightStyle = .none
        table.intercellSpacing = .zero
        table.allowsTypeSelect = false
        table.refusesFirstResponder = true
        table.columnAutoresizingStyle = .lastColumnOnlyAutoresizingStyle
        table.dataSource = self
        table.delegate = self
        table.setAccessibilityLabel("대화")
        scroll.documentView = table
        scroll.drawsBackground = true
        scroll.backgroundColor = Ink.canvas
        scroll.hasVerticalScroller = true
        scroll.automaticallyAdjustsContentInsets = false
        scroll.contentInsets = NSEdgeInsets(top: 6, left: 0, bottom: 14, right: 0)
        scroll.contentView.postsBoundsChangedNotifications = true
        addSubview(scroll)
        let center = NotificationCenter.default
        center.addObserver(self, selector: #selector(moved), name: NSView.boundsDidChangeNotification, object: scroll.contentView)
        center.addObserver(self, selector: #selector(began), name: NSScrollView.willStartLiveScrollNotification, object: scroll)
        center.addObserver(self, selector: #selector(ended), name: NSScrollView.didEndLiveScrollNotification, object: scroll)
        watch()
    }

    required init?(coder: NSCoder) { fatalError() }

    // MARK: 줄 맞추기

    /// 상태가 바뀔 때마다 부른다. 한 번에 여러 번 바뀌어도 한 번만 다시 그린다.
    private func watch() {
        let next = withObservationTracking {
            (rows: listRows(chat, open: open, found: found), sent: chat.sent)
        } onChange: { [weak self] in
            DispatchQueue.main.async { self?.watch() }
        }
        update(next.rows, sent: next.sent)
    }

    /// 앞의 대화가 한꺼번에 붙으면 크기를 조금씩 먼저 재고 보인다. 한 번에 재면 그동안 스크롤이 멈춘다.
    private func update(_ next: [ListRow], sent: Int) {
        let fresh = rows.isEmpty || sent != sentSeen ? [] : next.filter { heights[$0.key] == nil }
        guard fresh.count > 8 else { return show(next, sent: sent) }
        measuring?.cancel()
        measuring = Task { [weak self] in
            var began = CACurrentMediaTime()
            for row in fresh {
                guard let self else { return }
                _ = height(row)
                guard CACurrentMediaTime() - began > 0.003 else { continue }
                try? await Task.sleep(for: .milliseconds(5))
                if Task.isCancelled { return }
                began = CACurrentMediaTime()
            }
            self?.refresh()
        }
    }

    private func refresh() { show(listRows(chat, open: open, found: found), sent: chat.sent) }

    private func show(_ next: [ListRow], sent: Int) {
        measuring?.cancel()
        measuring = nil
        let anchor = firstVisible()
        let seesCard = seesCard()
        let old = rows
        rows = next
        let (before, after) = (old.map(\.key), next.map(\.key))
        NSAnimationContext.runAnimationGroup { context in
            context.duration = 0
            context.allowsImplicitAnimation = false
            if before != after {
                table.beginUpdates()
                for change in after.difference(from: before) {
                    switch change {
                    case .remove(let index, _, _): table.removeRows(at: [index])
                    case .insert(let index, _, _): table.insertRows(at: [index])
                    }
                }
                table.endUpdates()
            }
            let known = Dictionary(old.map { ($0.key, $0) }, uniquingKeysWith: { first, _ in first })
            let changed = IndexSet(next.indices.filter { index in known[next[index].key].map { $0 != next[index] } ?? false })
            if !changed.isEmpty {
                table.noteHeightOfRows(withIndexesChanged: changed)
                for index in changed { if let cell = table.view(atColumn: 0, row: index, makeIfNecessary: false) { fill(cell, next[index]) } }
            }
        }
        if before != after {
            let live = Set(after)
            texts = texts.filter { live.contains($0.key) }
            heights = heights.filter { live.contains($0.key) }
        }
        if sent != sentSeen {
            sentSeen = sent
            answerWhenSent = chat.answerWhenSent
            follow = true
            followBeforeApproval = true
        }
        approvalsChanged(anchor, seesCard)
        settle(anchor)
        lookAway()
        tick()
        preload()
    }

    /// 따라가는 중이면 맨 아래로, 아니면 읽던 줄을 제자리에 둔다.
    private func settle(_ anchor: Anchor?) {
        guard scroll.contentView.bounds.height > 0, !rows.isEmpty else { return }
        if let wantedCard, !scrolling { return showCard(wantedCard) }
        if follow, !scrolling {
            if let sent = chat.bubbles.sentAbove(answer: answerWhenSent, cards: !chat.approvals.isEmpty), let index = rows.firstIndex(where: { $0.bubble?.id == sent.id }) {
                place(table.rect(ofRow: index).minY)
                // 카드가 있으면 한 번만 옮긴다. 그 뒤에는 누르려던 단추가 움직이지 않게 카드를 붙든다.
                if !shownApprovals.isEmpty { follow = false }
            } else {
                place(bottom)
            }
        } else if let anchor, let index = rows.firstIndex(where: { $0.key == anchor.key }) {
            place(table.rect(ofRow: index).minY - anchor.offset)
        }
    }

    private func approvalsChanged(_ anchor: Anchor?, _ seesCard: Bool) {
        let pending = Set(chat.approvals.map(\.id))
        if waitingAtOpen == nil, chat.approvalsSynced { waitingAtOpen = pending }
        guard pending != shownApprovals else { return }
        let before = shownApprovals
        shownApprovals = pending
        if !pending.subtracting(before).isEmpty {
            if before.isEmpty {
                followBeforeApproval = follow
                readingBeforeApproval = anchor
            }
            follow = false
            // 이미 카드를 보고 있으면 그대로 둔다. 누르려던 단추가 다른 카드의 단추로 바뀌면 안 된다.
            if before.isDisjoint(with: pending) || !seesCard { wantedCard = chat.approvals.first?.id }
        } else if pending.isEmpty {
            wantedCard = nil
            // 카드를 두고 지난 글을 읽는 중이면 읽던 자리를 끌어내리지 않는다.
            guard seesCard else { return }
            if followBeforeApproval {
                follow = true
            } else if let reading = readingBeforeApproval, let index = rows.firstIndex(where: { $0.key == reading.key }) {
                place(table.rect(ofRow: index).minY - reading.offset)
            }
        }
    }

    // MARK: 자리

    private var top: CGFloat { -scroll.contentInsets.top }
    private var content: CGFloat { rows.isEmpty ? 0 : table.rect(ofRow: rows.count - 1).maxY }
    private var bottom: CGFloat { max(content + scroll.contentInsets.bottom - scroll.contentView.bounds.height, top) }
    private var atBottom: Bool { scroll.contentView.bounds.minY >= bottom - 4 }

    private func place(_ y: CGFloat) {
        let clip = scroll.contentView
        let y = min(max(y, top), bottom).rounded()
        guard abs(clip.bounds.minY - y) > 0.5 else { return }
        placing = true
        clip.setBoundsOrigin(NSPoint(x: 0, y: y))
        scroll.reflectScrolledClipView(clip)
        placing = false
        lookAway()
    }

    private func firstVisible() -> Anchor? {
        let visible = scroll.contentView.bounds
        let range = table.rows(in: visible)
        // 위에 걸친 날짜나 불러오는 줄은 곧 없어질 수 있어, 글이 든 줄을 붙든다.
        let index = (range.lowerBound..<range.upperBound).first { rows.indices.contains($0) && (rows[$0].bubble != nil || rows[$0].key.hasPrefix(ListRow.approvalKey)) }
        return index.map { Anchor(key: rows[$0].key, offset: table.rect(ofRow: $0).minY - visible.minY) }
    }

    private func seesCard() -> Bool {
        let range = table.rows(in: scroll.contentView.bounds)
        return (range.lowerBound..<range.upperBound).contains { rows.indices.contains($0) && rows[$0].key.hasPrefix(ListRow.approvalKey) }
    }

    /// 카드를 단추까지 보이게 둔다. 화면보다 긴 카드는 위 끝부터 보인다.
    func showCard(_ id: String) {
        guard let index = rows.firstIndex(where: { $0.key == ListRow.approvalKey + id }) else { return wantedCard = nil }
        if scrolling { return wantedCard = id }
        wantedCard = nil
        follow = false
        let card = table.rect(ofRow: index)
        let room = scroll.contentView.bounds.height - scroll.contentInsets.bottom
        place(card.height > room ? card.minY : card.maxY - room)
    }

    /// 이 글로 간다. 끝까지 보이면 그때부터 따라간다.
    func go(to id: String, mark: Bool = false) {
        watchFound(mark ? id : nil)
        guard let index = rows.firstIndex(where: { $0.bubble?.id == id }) else { return }
        follow = false
        place(table.rect(ofRow: index).minY - (mark ? 12 : 0))
        follow = chat.approvals.isEmpty && atBottom
    }

    private func watchFound(_ id: String?) {
        found = id
        refresh()
        guard id != nil else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
            guard let self, self.found == id else { return }
            self.found = nil
            self.refresh()
        }
    }

    func goToEnd() {
        follow = chat.approvals.isEmpty
        answerWhenSent = nil
        place(bottom)
    }

    /// 화면을 그리는 중에 불릴 수 있어 그 뒤에 적는다.
    private func lookAway() {
        let height = scroll.contentView.bounds.height
        let away = height > 0 && scroll.contentView.bounds.minY < bottom - height
        guard away != pane.awayFromEnd else { return }
        DispatchQueue.main.async { [pane] in pane.awayFromEnd = away }
    }

    @objc private func began() { scrolling = true }

    @objc private func ended() {
        scrolling = false
        if let wantedCard { showCard(wantedCard) }
    }

    /// 사용자가 옮겼다. 맨 아래까지 내렸으면 다시 따라간다.
    @objc private func moved() {
        guard !placing, laidOut == bounds.size else { return }
        answerWhenSent = nil
        follow = chat.approvals.isEmpty && atBottom
        lookAway()
        preload()
    }

    /// 앞의 글이나 빈 곳에 가까워지면 미리 불러온다. 툴 기록만 있어 보일 글이 없는 쪽이면 이어서 더 불러온다.
    private func preload() {
        guard !loading, measuring == nil, scroll.contentView.bounds.height > 0 else { return }
        let visible = table.rows(in: scroll.contentView.bounds)
        guard visible.length > 0 else { return }
        let gap = rows.firstIndex { $0.key == ChatRow.skipped.key }
        let above = gap.map { $0 >= visible.lowerBound } ?? false
        if chat.olderCursor != nil, !chat.olderFailed, visible.lowerBound < Self.preloadRows {
            load { await $0.loadOlder() }
        } else if let gap, !chat.skippedFailed, gap >= visible.lowerBound - Self.preloadRows, gap <= visible.upperBound + Self.preloadRows {
            load { await $0.fillSkipped(fromAbove: above) }
        }
    }

    private func load(_ work: @escaping @MainActor (ChatModel) async -> Void) {
        loading = true
        Task { [weak self, chat] in
            await work(chat)
            guard let self else { return }
            loading = false
            update(listRows(chat, open: open, found: found), sent: chat.sent)
        }
    }

    /// 승인을 기다리는 동안에만, 시간이 지났는지 매초 본다.
    private func tick() {
        if chat.approvals.isEmpty {
            ticking?.invalidate()
            ticking = nil
        } else if ticking == nil {
            ticking = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
                MainActor.assumeIsolated { self?.refresh() }
            }
        }
    }

    // MARK: 크기

    private var room: CGFloat { max(min(bounds.width - 2 * Self.side, Self.column), 120) }

    override func layout() {
        super.layout()
        guard bounds.size != laidOut else { return }
        let anchor = firstVisible()
        let widened = laidOut.width != bounds.width
        let shrunk = bounds.height < laidOut.height
        let card = shrunk ? lastWholeCard() : nil
        placing = true
        scroll.frame = bounds
        table.sizeLastColumnToFit()
        placing = false
        laidOut = bounds.size
        if widened { measureAll() }
        // 안내 줄이나 길어진 입력 칸에 가려진 카드는 단추가 다시 보이게 올린다.
        if let card, !follow { showCard(card) } else { settle(anchor) }
    }

    private func remeasure() {
        let anchor = firstVisible()
        measureAll()
        settle(anchor)
    }

    private func measureAll() {
        guard !rows.isEmpty else { return }
        NSAnimationContext.runAnimationGroup { context in
            context.duration = 0
            table.noteHeightOfRows(withIndexesChanged: IndexSet(rows.indices))
        }
        table.enumerateAvailableRowViews { _, index in
            if let cell = table.view(atColumn: 0, row: index, makeIfNecessary: false), rows.indices.contains(index) { fill(cell, rows[index]) }
        }
    }

    private func lastWholeCard() -> String? {
        let visible = scroll.contentView.bounds
        let range = table.rows(in: visible)
        return (range.lowerBound..<range.upperBound).last {
            rows.indices.contains($0) && rows[$0].key.hasPrefix(ListRow.approvalKey) && table.rect(ofRow: $0).maxY <= visible.maxY
        }.map { String(rows[$0].key.dropFirst(ListRow.approvalKey.count)) }
    }

    /// 줄 하나의 글과 크기. 사용자의 말풍선은 안쪽 여백을 뺀 너비로 잰다.
    private func text(_ row: ListRow) -> (text: NSAttributedString, size: CGSize)? {
        let mine: Bool
        switch row.content {
        case .user: mine = true
        case .answer, .error, .day: mine = false
        default: return nil
        }
        let width = mine ? room * 0.8 - 2 * TextCell.pad.width : room
        if let held = texts[row.key], held.width == width, held.row.content == row.content { return (held.text, held.size) }
        let text = switch row.content {
        case .user(let said): ReplyText.plain(said, .user, Ink.primary, scale: scale)
        case .error(let said): ReplyText.plain(said, .detail, Ink.danger, scale: scale)
        case .day(let label): ReplyText.plain(label, .small, Ink.tertiary, scale: scale, centered: true)
        case .answer(let said, let arriving): ReplyText.answer(said, arriving: arriving, width: width, scale: scale)
        default: NSAttributedString()
        }
        let size = ruler.size(text, width: width)
        texts[row.key] = (row, width, text, size)
        return (text, size)
    }

    private func height(_ row: ListRow) -> CGFloat {
        if let held = heights[row.key], held.width == room, held.row == row { return held.height }
        let inside: CGFloat
        if let text = text(row) {
            inside = text.size.height + (row.isMine ? 2 * TextCell.pad.height : 0)
        } else {
            sizer.rootView = view(row)
            inside = sizer.sizeThatFits(in: CGSize(width: room, height: .greatestFiniteMagnitude)).height.rounded(.up)
        }
        let height = max(inside + row.gap, 1)
        heights[row.key] = (row, room, height)
        return height
    }

    // MARK: 표

    func numberOfRows(in tableView: NSTableView) -> Int { rows.count }
    func tableView(_ tableView: NSTableView, heightOfRow row: Int) -> CGFloat { rows.indices.contains(row) ? height(rows[row]) : 1 }

    func tableView(_ tableView: NSTableView, viewFor column: NSTableColumn?, row: Int) -> NSView? {
        let hosted = text(rows[row]) == nil
        let id = NSUserInterfaceItemIdentifier(hosted ? "view" : "text")
        let cell = tableView.makeView(withIdentifier: id, owner: nil) ?? (hosted ? HostCell() : TextCell())
        cell.identifier = id
        fill(cell, rows[row])
        return cell
    }

    private func fill(_ cell: NSView, _ row: ListRow) {
        let edge = ((bounds.width - room) / 2).rounded()
        if let cell = cell as? TextCell, let (text, size) = text(row) {
            cell.show(text, size: size, mine: row.isMine, room: room, edge: edge, gap: row.gap, found: row.found)
            cell.text.isSelectable = if case .day = row.content { false } else { true }
            cell.text.onReply = reply(row)
            cell.text.onType = { [weak pane] in pane?.composer?.take($0) ?? false }
        } else if let cell = cell as? HostCell {
            cell.show(view(row), key: row.key, room: room, edge: edge, gap: row.gap)
        }
    }

    private func reply(_ row: ListRow) -> (() -> Void)? {
        guard let bubble = row.bubble, bubble.canReply else { return nil }
        return { [chat, weak pane] in
            chat.reply(to: bubble)
            pane?.composer?.focus()
        }
    }

    private func view(_ row: ListRow) -> AnyView {
        let inside: any View = switch row.content {
        case .quote(let quote, let mine):
            QuoteLine(quote: quote) { [weak self] in self?.go(to: quote.id) }
                .frame(maxWidth: room * 0.8, alignment: mine ? .trailing : .leading).frame(maxWidth: .infinity, alignment: mine ? .trailing : .leading)
        case .files(let attached, let mine):
            MessageFiles(attached: attached, mine: mine, files: files, onReply: reply(row), onProblem: { [chat] in chat.tell($0) })
                .frame(maxWidth: .infinity, alignment: mine ? .trailing : .leading)
        case .live(let live, let link, let written):
            LiveLine(live: live, link: link, written: written) { [chat] in
                if let bubble = row.bubble { chat.toggleSteps(bubble.rowKey) }
            } onStop: { [chat] in
                if let task = row.bubble?.taskId { chat.stop(task) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        case .issue(let issue):
            Text(issue == .unconfirmed ? "전송 미확인" : "전송되지 않음")
                .type(.small.weight(.semibold), issue == .unconfirmed ? Ink.warning : Ink.danger).frame(maxWidth: .infinity, alignment: .trailing)
        case .unsure(let items, let telling):
            UnsureLines(items: items, telling: telling) { [chat] in chat.tell($0, done: $1) }.frame(maxWidth: .infinity, alignment: .leading)
        case .approval(let approval, let availability, let open):
            ApprovalCardView(
                approval: approval, availability: availability, open: open, width: min(room, 560),
                isNew: waitingAtOpen.map { !$0.contains(approval.id) } ?? false,
                onToggle: { [weak self] in self?.toggle($0) }, onDecide: { [chat] in chat.decide(approval, approve: $0) }
            )
            .frame(maxWidth: .infinity, alignment: .leading)
        case .older(let failed):
            LoadingLine(text: "앞의 대화를 불러오는 중…", failed: failed ? "앞의 대화를 불러오지 못했습니다." : nil) { [weak self] in
                self?.load { await $0.loadOlder() }
            }
        case .skipped(let failed):
            LoadingLine(text: "사이의 대화를 불러오는 중…", failed: failed ? "사이의 대화를 불러오지 못했습니다." : nil) { [weak self] in
                self?.load { await $0.fillSkipped(fromAbove: false) }
            }
        default: EmptyView()
        }
        return AnyView(AnyView(inside).environment(\.textScale, scale))
    }

    private func toggle(_ key: String) {
        open.formSymmetricDifference([key])
        refresh()
    }
}

extension ListRow {
    fileprivate var isMine: Bool { if case .user = content { true } else { false } }
}

/// 글을 바로 고를 수 있는 표. 원래는 먼저 줄을 골라야 그 안의 글에 손이 닿는다.
final class PlainTable: NSTableView {
    override func validateProposedFirstResponder(_ responder: NSResponder, for event: NSEvent?) -> Bool { true }
    override func menu(for event: NSEvent) -> NSMenu? { nil }
}

final class TextCell: NSView {
    static let pad = CGSize(width: 14, height: 7)

    let text = SelectableText.make()
    private let back = NSView()
    private var mine = false

    override var isFlipped: Bool { true }

    init() {
        super.init(frame: .zero)
        back.wantsLayer = true
        back.layer?.cornerRadius = 16
        addSubview(back)
        addSubview(text)
    }

    required init?(coder: NSCoder) { fatalError() }

    func show(_ content: NSAttributedString, size: CGSize, mine: Bool, room: CGFloat, edge: CGFloat, gap: CGFloat, found: Bool) {
        self.mine = mine
        // 한글은 재고 그리는 사이 끝자리가 1점쯤 다를 수 있어 조금 넉넉히 둔다.
        let width = mine ? size.width + 2 : room
        let left = mine ? edge + room - width - Self.pad.width : edge
        text.frame = CGRect(x: left, y: gap + (mine ? Self.pad.height : 0), width: width, height: size.height)
        text.show(content)
        back.isHidden = !mine && !found
        back.frame = mine ? text.frame.insetBy(dx: -Self.pad.width, dy: -Self.pad.height) : text.frame.insetBy(dx: -10, dy: -6)
        color = found ? Ink.hairline : Ink.userBubble
    }

    private var color = Ink.userBubble { didSet { paint() } }

    private func paint() { effectiveAppearance.performAsCurrentDrawingAppearance { back.layer?.backgroundColor = color.cgColor } }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        paint()
    }
}

private final class HostCell: NSView {
    private let host = NSHostingView(rootView: AnyView(EmptyView()))
    override var isFlipped: Bool { true }

    init() {
        super.init(frame: .zero)
        host.sizingOptions = []
        addSubview(host)
    }

    required init?(coder: NSCoder) { fatalError() }

    private var place = (room: CGFloat(0), edge: CGFloat(0), gap: CGFloat(0))

    func show(_ view: AnyView, key: String, room: CGFloat, edge: CGFloat, gap: CGFloat) {
        place = (room, edge, gap)
        host.rootView = AnyView(view.id(key))
        needsLayout = true
    }

    override func layout() {
        super.layout()
        host.frame = CGRect(x: place.edge, y: place.gap, width: place.room, height: max(bounds.height - place.gap, 0))
    }
}
