import OpenPickleKit
import SwiftUI

/// 승인 카드 (docs/DESIGN.md 6.3). 사람이 단추를 직접 눌러야만 승인된다. Return 이나 단축키로는 되지 않는다.
struct ApprovalCardView: View {
    let approval: Approval
    let availability: ApprovalAvailability
    /// 펼친 곳. 승인 id 뒤에 자리 이름을 붙인 값이다.
    let open: Set<String>
    let width: CGFloat
    /// 앱을 연 뒤에 막 뜬 카드. 그 자리의 다른 것을 누르려던 손에 눌리지 않게 잠시 누를 수 없다.
    let isNew: Bool
    let onToggle: (String) -> Void
    let onDecide: (Bool) -> Void

    @State private var guarded = false
    /// 카드를 눌러 초점이 온 채로 빈칸을 쳐도 결정되지 않게 한다. 키보드로 단추를 누르겠다고 설정한 맥에서만 초점을 받는다.
    private let byKeyboard = NSApp.isFullKeyboardAccessEnabled

    private var tone: NSColor {
        switch approval.risk.uppercased() {
        case "LOW": Ink.secondary
        case "MEDIUM": Ink.warning
        default: Ink.danger
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 5) {
                Image(systemName: "checkmark.shield").imageScale(.small)
                Text("승인 필요")
                Spacer()
                if approval.card == nil {
                    Text("위험도").type(.small, Ink.tertiary)
                    Text(approval.risk.uppercased()).type(.small.weight(.bold), tone)
                }
            }
            .type(.small.weight(.semibold), Ink.secondary)
            .accessibilityElement(children: .combine)
            Text(approval.card?.title ?? approval.summary).type(.title).textSelection(.enabled).padding(.top, 4)
            if let card = approval.card {
                Text(card.effects.joined(separator: " · ")).type(.detail.weight(.semibold), tone).padding(.top, 2)
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(Array(card.lines.enumerated()), id: \.offset) { index, line in
                        detail(line.label, line.text, fold: line.long == true ? "\(approval.id)/line-\(index)" : nil)
                    }
                    toggle("\(approval.id)/details") { Text("자세히").type(.small.weight(.medium), Ink.secondary) }
                    if open.contains("\(approval.id)/details") {
                        detail("도구", approval.toolName, mono: true)
                        detail("위험도", approval.risk.uppercased())
                        ForEach(Array(card.details.enumerated()), id: \.offset) { detail($0.element.label, $0.element.text) }
                    }
                }
                .padding(.top, 8)
            } else {
                VStack(alignment: .leading, spacing: 6) {
                    detail("도구", approval.toolName, mono: true)
                    ForEach((approval.arguments ?? [:]).sorted { $0.key < $1.key }, id: \.key) { key, value in
                        if let steps = stepLines(key, value) {
                            detail(key, "\(steps.count)단계")
                            ForEach(Array(steps.enumerated()), id: \.offset) { Text("\($0.offset + 1).  \($0.element)").type(.detail).padding(.leading, 14) }
                        } else {
                            detail(key, approvalValueText(value))
                        }
                    }
                }
                .padding(.top, 8)
            }
            Rectangle().fill(Color.ink(Ink.hairlineSoft)).frame(height: 1).padding(.vertical, 9)
            switch availability {
            case .submitting: status("처리 중…", Ink.secondary)
            case .expired: status(approvalExpiredText, Ink.danger)
            case .refreshRequired: status("대기 목록을 확인한 뒤 처리할 수 있습니다.", Ink.warning)
            case .actionable: EmptyView()
            }
            TimelineView(.periodic(from: .now, by: 1)) { expiry(ApprovalExpiry(approval.expiresAt, now: $0.date)) }
            HStack(spacing: 8) {
                Button("거절") { onDecide(false) }.buttonStyle(WideButton()).focusable(byKeyboard)
                Button("승인") { onDecide(true) }.buttonStyle(WideButton(primary: true)).focusable(byKeyboard)
            }
            .disabled(availability != .actionable).allowsHitTesting(!guarded).padding(.top, 10)
        }
        .padding(EdgeInsets(top: 13, leading: 16, bottom: 14, trailing: 16))
        .background(Color.ink(Ink.card), in: .rect(cornerRadius: 16))
        .overlay { RoundedRectangle(cornerRadius: 16).strokeBorder(Color.ink(Ink.hairline)) }
        .frame(width: width)
        .task {
            guard isNew else { return }
            guarded = true
            try? await Task.sleep(for: .milliseconds(700))
            guarded = false
        }
    }

    private func status(_ text: String, _ color: NSColor) -> some View {
        Text(text).type(.small.weight(.semibold), color).padding(.bottom, 3)
    }

    @ViewBuilder private func expiry(_ expiry: ApprovalExpiry?) -> some View {
        HStack(spacing: 5) {
            if let expiry {
                if let left = expiry.remaining {
                    Text("\(left) 남음").type(.detail.weight(.semibold))
                    Text("·").type(.small, Ink.minor)
                }
                Text("\(expiry.clock) 만료").type(.small, Ink.tertiary)
            } else {
                Text("만료: \(approval.expiresAt)").type(.small, Ink.tertiary)
            }
        }
        .monospacedDigit()
    }

    private static let nameWidth: CGFloat = 68

    @ViewBuilder private func detail(_ name: String, _ value: String, mono: Bool = false, fold: String? = nil) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            if !name.isEmpty { Text(name).type(.small.weight(.medium), Ink.secondary).frame(width: Self.nameWidth, alignment: .leading) }
            if let fold {
                folding(value, fold, room: width - 32 - (name.isEmpty ? 0 : Self.nameWidth + 8))
            } else {
                Text(value).type(mono ? .code : .detail).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    @Environment(\.textScale) private var scale

    /// 긴 글은 앞의 몇 줄만 보이고, 가려진 글이 얼마나 되는지와 그 안의 링크와 메일 주소를 함께 알린다.
    @ViewBuilder private func folding(_ text: String, _ key: String, room: CGFloat) -> some View {
        let shown = open.contains(key)
        let cut = linesEnd(text, lines: 6, width: room, font: Typeface.detail.scaled(scale).font)
        let hidden = cut.flatMap { HiddenText(text, visible: $0) }
        VStack(alignment: .leading, spacing: 6) {
            Text(shown || hidden == nil ? text : (text as NSString).substring(to: cut!).trimmingCharacters(in: .whitespacesAndNewlines) + "…")
                .type(.detail).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            if let hidden {
                toggle(key) {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(shown ? "접기" : hidden.label).type(.small.weight(.semibold))
                        if !shown, let warning = hidden.warning { Text(warning).type(.small.weight(.semibold), Ink.warning) }
                    }
                }
                .padding(.horizontal, 10).padding(.vertical, 4).background(Color.ink(Ink.subtle), in: .rect(cornerRadius: 8))
            }
        }
    }

    private func toggle(_ key: String, @ViewBuilder label: () -> some View) -> some View {
        Button { onToggle(key) } label: {
            HStack(spacing: 6) {
                label()
                Image(systemName: "chevron.down").type(.small, Ink.secondary).rotationEffect(.degrees(open.contains(key) ? 180 : 0))
            }
            .frame(minHeight: 22).contentShape(.rect)
        }
        .buttonStyle(.plain).accessibilityValue(open.contains(key) ? "펼침" : "접힘")
    }
}

/// `width` 안에서 앞의 `lines` 줄이 끝나는 자리(UTF-16). 모두 보이면 nil 이다.
func linesEnd(_ text: String, lines: Int, width: CGFloat, font: NSFont) -> Int? {
    let storage = NSTextStorage(string: text, attributes: [.font: font])
    let layout = NSLayoutManager()
    let container = NSTextContainer(size: CGSize(width: width, height: .greatestFiniteMagnitude))
    container.lineFragmentPadding = 0
    layout.addTextContainer(container)
    storage.addLayoutManager(layout)
    var (count, end) = (0, 0)
    layout.enumerateLineFragments(forGlyphRange: layout.glyphRange(for: container)) { _, _, _, glyphs, stop in
        if count == lines { return stop.pointee = true }
        count += 1
        end = layout.characterRange(forGlyphRange: glyphs, actualGlyphRange: nil).upperBound
    }
    return end < storage.length ? end : nil
}
