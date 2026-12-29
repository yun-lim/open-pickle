import AppKit
import OpenPickleKit
import SwiftUI

/// 목록의 한 줄. 글 하나는 인용, 본문, 파일, 진행처럼 여러 줄로 나뉜다. 본문은 통째로 한 줄이라 끝까지 이어 고를 수 있다.
struct ListRow: Equatable {
    enum Content: Equatable {
        case user(String)
        case answer(String, arriving: Bool)
        case error(String)
        case day(String)
        case quote(Quote, mine: Bool)
        case files([FileInfo], mine: Bool)
        case live(LiveAnswer, LiveLink, written: Bool)
        case issue(DeliveryIssue)
        case unsure([Approval], telling: Set<String>)
        case approval(Approval, ApprovalAvailability, open: Set<String>)
        case older(failed: Bool)
        case skipped(failed: Bool)
    }

    let key: String
    let content: Content
    let gap: CGFloat
    /// 이 줄이 든 글.
    var bubble: ChatBubble?
    var found = false

    static func == (left: ListRow, right: ListRow) -> Bool {
        left.key == right.key && left.found == right.found && left.gap == right.gap && left.content == right.content
            && left.bubble?.id == right.bubble?.id && left.bubble?.canReply == right.bubble?.canReply && left.bubble?.taskId == right.bubble?.taskId
    }

    static let approvalKey = "approval:"
}

@MainActor
func listRows(_ chat: ChatModel, open: Set<String> = [], found: String? = nil, now: Date = .now) -> [ListRow] {
    var rows: [ListRow] = []
    if chat.olderCursor != nil { rows.append(ListRow(key: "older", content: .older(failed: chat.olderFailed), gap: 0)) }
    let quotes = quotes(chat.bubbles)
    for row in chatRows(chat.bubbles, skippedAfter: chat.skipped?.after, hasOlder: chat.olderCursor != nil) {
        switch row {
        case .day(let key, let label): rows.append(ListRow(key: key, content: .day(label), gap: 18))
        case .skipped: rows.append(ListRow(key: row.key, content: .skipped(failed: chat.skippedFailed), gap: 8))
        case .message(let bubble):
            let mine = bubble.fromUser
            var first = true
            func add(_ part: String, _ content: ListRow.Content, _ gap: CGFloat) {
                let top: CGFloat = first ? (mine ? 18 : quotes[bubble.id] == nil ? 8 : 14) : gap
                rows.append(ListRow(key: row.key + part, content: content, gap: top, bubble: bubble, found: bubble.id == found))
                first = false
            }
            if let quote = quotes[bubble.id] { add("/quote", .quote(quote, mine: mine), 0) }
            if mine, !bubble.files.isEmpty { add("/files", .files(bubble.files, mine: true), 6) }
            if !bubble.text.allSatisfy(\.isWhitespace) {
                let text: ListRow.Content = mine ? .user(bubble.text) : bubble.isError ? .error(bubble.text)
                    : .answer(bubble.text, arriving: bubble.live?.typing == true)
                add("", text, 6)
            }
            if !mine, !bubble.files.isEmpty { add("/files", .files(bubble.files, mine: false), 10) }
            if let live = bubble.live { add("/live", .live(live, chat.liveLink, written: !bubble.text.isEmpty || !bubble.files.isEmpty), 6) }
            if let issue = bubble.issue { add("/issue", .issue(issue), 4) }
            let unsure = chat.unsure(under: bubble)
            if !unsure.isEmpty { add("/unsure", .unsure(unsure, telling: chat.telling), 10) }
        }
    }
    for approval in chat.approvals {
        let can = approvalAvailability(approval, synced: chat.approvalsSynced, submitting: chat.deciding.contains(approval.id), now: now)
        let mine = open.filter { $0.hasPrefix(approval.id) }
        rows.append(ListRow(key: ListRow.approvalKey + approval.id, content: .approval(approval, can, open: mine), gap: 10))
    }
    return rows
}

// MARK: 답을 준비하는 동안

struct LiveLine: View {
    let live: LiveAnswer
    let link: LiveLink
    let written: Bool
    let onToggle: () -> Void
    let onStop: () -> Void

    private var steps: Bool { !live.done.isEmpty || live.job != nil }
    private var canStop: Bool { live.phase != .stopped && !live.stopping && (live.job == nil || live.open) }
    private var working: Bool { live.phase == .working && link == .online && !live.stopping }

    var body: some View {
        if written, live.typing, !live.stopping, link == .online {
            Button(action: onStop) { Label("멈추기", systemImage: "stop.circle") }
                .buttonStyle(.plain).type(.small.weight(.medium), Ink.secondary).accessibilityLabel("답 멈추기")
        } else {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    if steps {
                        Button(action: onToggle) { line }.buttonStyle(.plain)
                            .accessibilityHint(live.open ? "지금까지 한 일 접기" : "지금까지 한 일 보기")
                    } else {
                        line
                    }
                    Spacer(minLength: 0)
                    if canStop { IconButton(symbol: "stop.circle", label: "\(live.job ?? "답") 멈추기", action: onStop) }
                }
                .frame(minHeight: 30)
                if steps, live.open { done }
            }
            .padding(.horizontal, written ? 0 : 14).padding(.vertical, written ? 0 : 3)
            .background(Color.ink(Ink.subtle).opacity(written ? 0 : 1), in: .rect(cornerRadius: 16))
        }
    }

    private var line: some View {
        HStack(spacing: 8) {
            mark.frame(width: 22)
            (Text(live.job.map { "\($0) · " } ?? "").foregroundStyle(Color.ink(Ink.primary)) + Text(live.text(link))).lineLimit(1)
            if working {
                TimelineView(.periodic(from: .now, by: 1)) { _ in
                    let seconds = (uptimeMillis() - live.since) / 1_000
                    if seconds >= 10 { Text(elapsedText(seconds)).monospacedDigit() }
                }
            }
            if steps { Image(systemName: "chevron.down").imageScale(.small).rotationEffect(.degrees(live.open ? 180 : 0)) }
        }
        .type(.detail, Ink.secondary)
        .contentShape(.rect)
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private var mark: some View {
        switch (live.phase, link) {
        case (.stopped, _): Image(systemName: "stop.circle")
        case (_, .lost): Circle().fill(Color.ink(Ink.danger)).frame(width: 6)
        case (_, .connecting): Circle().fill(Color.ink(Ink.warning)).frame(width: 6)
        case (.queued, _): Image(systemName: "clock")
        case (.approval, _): Image(systemName: "checkmark.shield")
        default: WorkingDots()
        }
    }

    /// 하는 동안에는 높이가 그대로이고 새로 한 일은 안에서 밀려 올라온다. 높이가 늘면 멈추기 단추가 움직인다.
    private var done: some View {
        let list = VStack(alignment: .leading, spacing: 4) {
            if live.done.isEmpty { Text("아직 끝낸 일이 없습니다.") }
            ForEach(Array(live.done.enumerated()), id: \.offset) { Text("·  \($0.element)") }
        }
        .type(.detail, Ink.secondary).frame(maxWidth: .infinity, alignment: .leading).padding(.leading, 30)
        return Group {
            if live.phase == .stopped { list } else { ScrollView { list }.defaultScrollAnchor(.bottom).frame(height: 96) }
        }
        .padding(.bottom, 8)
    }
}

/// 점 셋이 차례로 오르내린다. 화면 서버가 움직이므로 앱은 일하지 않는다.
private struct WorkingDots: NSViewRepresentable {
    @Environment(\.accessibilityReduceMotion) private var still

    func makeNSView(context: Context) -> DotsView { DotsView() }
    func updateNSView(_ view: DotsView, context: Context) { view.move(!still) }
    func sizeThatFits(_ proposal: ProposedViewSize, nsView: DotsView, context: Context) -> CGSize? { CGSize(width: 22, height: 12) }

    final class DotsView: NSView {
        private let dots = (0..<3).map { _ in CALayer() }
        override var isFlipped: Bool { true }

        init() {
            super.init(frame: .zero)
            wantsLayer = true
            dots.forEach { layer?.addSublayer($0) }
        }

        required init?(coder: NSCoder) { fatalError() }

        override func updateLayer() {
            effectiveAppearance.performAsCurrentDrawingAppearance { dots.forEach { $0.backgroundColor = Ink.secondary.cgColor } }
        }

        override var wantsUpdateLayer: Bool { true }

        func move(_ moving: Bool) {
            for (index, dot) in dots.enumerated() {
                dot.frame = CGRect(x: 1 + Double(index) * 8, y: 3.5, width: 5, height: 5)
                dot.cornerRadius = 2.5
                dot.removeAllAnimations()
                guard moving else { continue }
                let wave = CAKeyframeAnimation(keyPath: "position.y")
                wave.values = (0...20).map { step -> Double in
                    let turn = Double(step) / 20 - Double(index) * 0.16
                    return 6 + 2.5 * cos(2 * Double.pi * turn)
                }
                wave.duration = 1.3
                wave.repeatCount = .infinity
                dot.add(wave, forKey: "wave")
            }
        }
    }
}

// MARK: 작은 줄

struct QuoteLine: View {
    let quote: Quote
    let onOpen: () -> Void

    var body: some View {
        Button(action: onOpen) { QuoteText(quote: quote).padding(.vertical, 5).contentShape(.rect) }
            .buttonStyle(.plain).accessibilityLabel("인용: \(quote.line)").accessibilityHint("그 글로 이동")
    }
}

struct QuoteText: View {
    let quote: Quote

    var body: some View {
        Text(quote.line).type(.small, Ink.tertiary).lineLimit(1).padding(.leading, 9)
            .overlay(alignment: .leading) { Rectangle().fill(Color.ink(Ink.minor)).frame(width: 2) }
    }
}

struct LoadingLine: View {
    let text: String
    let failed: String?
    let onRetry: () -> Void

    var body: some View {
        VStack(spacing: 2) {
            Text(failed ?? text).type(.small, Ink.tertiary)
            if failed != nil { Button("다시 불러오기", action: onRetry).buttonStyle(QuietButton()) }
        }
        .frame(maxWidth: .infinity, minHeight: 40)
    }
}

/// 됐는지 모르게 끝난 일마다 한 줄. 알려 주면 단추 자리에 그 말이 남는다.
struct UnsureLines: View {
    let items: [Approval]
    let telling: Set<String>
    let onTell: (Approval, Bool) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(items) { item in
                VStack(alignment: .leading, spacing: 6) {
                    if items.count > 1 { Text(item.summary.prefix { !$0.isNewline }).type(.detail, Ink.secondary).lineLimit(1) }
                    switch item.settled {
                    case nil:
                        HStack(spacing: 8) {
                            Button("됐음") { onTell(item, true) }
                            Button("안 됐음") { onTell(item, false) }
                        }
                        .buttonStyle(WideButton()).fixedSize().disabled(telling.contains(item.id))
                    case "done": Text("됐다고 하셨습니다.").type(.small, Ink.tertiary)
                    case "redone": Text("다시 해서 됐습니다.").type(.small, Ink.tertiary)
                    default: Text("안 됐다고 하셨습니다.").type(.small, Ink.tertiary)
                    }
                }
            }
        }
    }
}
