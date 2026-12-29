import OpenPickleKit
import SwiftUI

/// 스케줄, 맡긴 일, 기억, 규칙, 볼트를 보고 고치는 창.
struct ManageView: View {
    let app: AppModel
    let onOpenResult: (String) -> Void

    var body: some View {
        Group {
            if let manage = app.manage {
                ManagePages(manage: manage, onOpenResult: onOpenResult).id(ObjectIdentifier(manage))
            } else {
                Message("먼저 채팅 창에서 서버에 연결하세요.", symbol: "network").frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .frame(minWidth: 620, minHeight: 420)
        .background(Color.ink(Ink.canvas))
        .environment(\.textScale, app.textScale)
    }
}

struct ManagePages: View {
    @Bindable var manage: ManageModel
    let onOpenResult: (String) -> Void

    var body: some View {
        HStack(spacing: 0) {
            VStack(spacing: 2) {
                ForEach(ManageModel.Page.allCases, id: \.self) { page in
                    PageRow(page: page, summary: manage.summary(page), selected: manage.page == page) { manage.page = page }
                }
                Spacer(minLength: 0)
            }
            .padding(10).padding(.top, 28).frame(width: 178).background(Color.ink(Ink.subtle))
            Rectangle().fill(Color.ink(Ink.hairline)).frame(width: 1)
            Group {
                switch manage.page {
                case .schedules: SchedulesPage(schedules: manage.schedules, shown: manage.shown)
                case .jobs: JobsPage(jobs: manage.jobs, shown: manage.shown, onOpen: onOpenResult)
                case .memories: MemoriesPage(memories: manage.memories)
                case .rules: RulesPage(rules: manage.rules)
                case .vault: VaultPage(vault: manage.vault)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .ignoresSafeArea(edges: .top)
    }
}

private extension ManageModel.Page {
    var title: String {
        switch self {
        case .schedules: "스케줄"
        case .jobs: "맡긴 일"
        case .memories: "기억"
        case .rules: "규칙"
        case .vault: "볼트"
        }
    }

    var symbol: String {
        switch self {
        case .schedules: "clock"
        case .jobs: "briefcase"
        case .memories: "book.closed"
        case .rules: "checklist"
        case .vault: "lock"
        }
    }
}

private struct PageRow: View {
    let page: ManageModel.Page
    let summary: String
    let selected: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: page.symbol).frame(width: 18)
                Text(page.title)
                Spacer(minLength: 4)
                Text(summary).type(.small, Ink.tertiary).monospacedDigit().lineLimit(1)
            }
            .type(selected ? .detail.weight(.semibold) : .detail)
            .padding(.horizontal, 8).frame(minHeight: 30)
            .background(Color.ink(Ink.hairline).opacity(selected ? 1 : 0), in: .rect(cornerRadius: 7))
            .contentShape(.rect(cornerRadius: 7))
        }
        .buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
    }
}

// MARK: 목록 화면

/// 제목, 한 줄 설명, 안내, 목록. 목록을 읽지 못했으면 그 까닭을 보인다.
struct ListPage<Item: Codable & Sendable & Identifiable, Header: View, Rows: View>: View where Item.ID == String {
    let title: String
    let hint: String
    let list: ListModel<Item>
    let empty: String
    var unsupported = "이 서버에는 이 목록이 없습니다. 서버를 업데이트하면 쓸 수 있습니다."
    var onAdd: (() -> Void)?
    @ViewBuilder var header: Header
    @ViewBuilder let rows: Rows

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 2) {
                Text(title).type(Typeface(size: 19, line: 26, weight: .semibold)).accessibilityAddTraits(.isHeader)
                Spacer(minLength: 8)
                IconButton(symbol: "arrow.clockwise", label: "새로고침", size: 12) { Task { await list.load() } }.disabled(list.busy)
                if let onAdd { Button("추가", action: onAdd).buttonStyle(QuietButton()).disabled(list.busy || !list.loaded).keyboardShortcut("n") }
            }
            Text(hint).type(.small, Ink.tertiary)
            header
            NoticeStrip(notice: list.notice).padding(.top, 10)
            if list.stale { Text("서버에 연결하지 못해 앞서 읽은 목록을 보이고 있습니다.").type(.small, Ink.warning).padding(.top, 10) }
            Rectangle().fill(Color.ink(Ink.hairline)).frame(height: 1).padding(.top, 10)
            switch list.state {
            case .loading: Message("확인하는 중…")
            case .unsupported: Message(unsupported)
            case .signInRequired: Message("목록을 읽을 수 없습니다. 설정에서 서버 주소와 토큰을 확인하세요.")
            case .unavailable: Message("목록을 확인하지 못했습니다. 연결을 확인하고 새로고침해 보세요.")
            case .items(let items) where items.isEmpty: Message(empty)
            case .items: ScrollView { LazyVStack(alignment: .leading, spacing: 0) { rows }.padding(.bottom, 20) }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 24).padding(.top, 20)
    }
}

struct Message: View {
    let text: String
    var symbol: String?

    init(_ text: String, symbol: String? = nil) { (self.text, self.symbol) = (text, symbol) }

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            if let symbol { Image(systemName: symbol) }
            Text(text)
        }
        .type(.detail, Ink.secondary).padding(.vertical, 18)
    }
}

struct NoticeStrip: View {
    let notice: ListNotice?

    var body: some View {
        if let notice {
            Text(notice.text).type(.detail, notice.isError ? Ink.danger : Ink.primary).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 12).padding(.vertical, 9)
                .background(Color.ink(Ink.subtle), in: .rect(cornerRadius: 10))
        }
    }
}

struct RowLine: View {
    var body: some View { Rectangle().fill(Color.ink(Ink.hairlineSoft)).frame(height: 1) }
}

/// 누르면 고치는 줄. 오른쪽에는 따로 누르는 단추를 둔다.
struct OpenRow<Content: View, Side: View>: View {
    let label: String
    let onOpen: () -> Void
    @ViewBuilder let content: Content
    @ViewBuilder let side: Side

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Button(action: onOpen) {
                VStack(alignment: .leading, spacing: 3) { content }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 12).contentShape(.rect)
            }
            .buttonStyle(.plain).accessibilityHint(label)
            side.padding(.top, 8)
        }
    }
}

struct ValueLine: View {
    let name: String
    let value: String
    var face = Typeface.detail
    var color = Ink.primary

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(name).type(.small, Ink.tertiary).frame(width: 64, alignment: .leading)
            Text(value).type(face, color).monospacedDigit()
        }
        .accessibilityElement(children: .combine)
    }
}

/// 켜짐과 꺼짐. 색만으로 알리지 않는다.
struct OnOff: View {
    let on: Bool

    var body: some View {
        HStack(spacing: 5) {
            Circle().fill(Color.ink(on ? Ink.success : Ink.minor)).frame(width: 5, height: 5)
            Text(on ? "켜짐" : "꺼짐").type(.small, on ? Ink.secondary : Ink.tertiary)
        }
    }
}

// MARK: 고치는 화면

/// 만들거나 고치는 화면. 목록의 자리에 뜬다.
struct EditorPage<Content: View>: View {
    let title: String
    let hint: String
    let notice: ListNotice?
    let busy: Bool
    let changed: Bool
    var canSave = true
    var saving = "저장 중…"
    let onCancel: () -> Void
    let onSave: () -> Void
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 0) {
                Text(title).type(Typeface(size: 19, line: 26, weight: .semibold)).accessibilityAddTraits(.isHeader)
                Text(hint).type(.small, Ink.tertiary)
            }
            .padding(.horizontal, 24).padding(.top, 20).padding(.bottom, 10)
            RowLine()
            ScrollView {
                VStack(alignment: .leading, spacing: 14) { content }
                    .padding(.horizontal, 24).padding(.vertical, 14).frame(maxWidth: 620, alignment: .leading).frame(maxWidth: .infinity, alignment: .leading)
            }
            VStack(spacing: 10) {
                NoticeStrip(notice: notice)
                HStack(spacing: 8) {
                    // 고치던 것이 있으면 Esc 로 버리지 않는다.
                    Button("취소", action: onCancel).buttonStyle(WideButton()).disabled(busy).keyboardShortcut(changed ? nil : .cancelAction)
                    Button(busy ? saving : "저장") {
                        endComposing(in: NSApp.keyWindow)
                        onSave()
                    }
                    .buttonStyle(WideButton(primary: true)).disabled(busy || !changed || !canSave).keyboardShortcut("s")
                }
            }
            .padding(.horizontal, 24).padding(.vertical, 14).frame(maxWidth: 620)
        }
    }
}

/// 한글을 조합하던 중에 단추를 누르면 마지막 글자가 아직 값에 없다. 적힌 그대로 끝낸다.
@MainActor
func endComposing(in window: NSWindow?) {
    guard let text = window?.firstResponder as? NSTextView, text.hasMarkedText() else { return }
    text.unmarkText()
    text.inputContext?.discardMarkedText()
}

extension Binding where Value: Sendable {
    /// 고치는 화면이 닫히는 사이에 값이 없어져도 마지막 값을 읽는다.
    init(_ held: Binding<Value?>, or last: Value) {
        self.init { held.wrappedValue ?? last } set: { if held.wrappedValue != nil { held.wrappedValue = $0 } }
    }
}

struct FieldBox<Content: View>: View {
    let label: String
    var hint: String?
    var problem: String?
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(label).type(.small.weight(.medium), Ink.secondary)
            content
            if let note = problem ?? hint { Text(note).type(.small, problem == nil ? Ink.tertiary : Ink.danger) }
        }
        .accessibilityElement(children: .contain)
    }
}

extension View {
    /// 글을 적는 칸의 테두리.
    func boxed(_ focused: Bool = false) -> some View {
        padding(.horizontal, 10).padding(.vertical, 7)
            .overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(Color.ink(focused ? Ink.primary : Ink.hairline)) }
    }
}

struct LineField: View {
    let label: String
    @Binding var text: String
    var prompt = ""
    var hint: String?
    var secret = false
    @FocusState private var focused: Bool

    var body: some View {
        FieldBox(label: label, hint: hint) {
            Group {
                let hint = Text(prompt).foregroundStyle(Color.ink(Ink.minor))
                if secret { SecureField(label, text: $text, prompt: hint) } else { TextField(label, text: $text, prompt: hint) }
            }
            .textFieldStyle(.plain).type(.detail).focused($focused).boxed(focused)
        }
    }
}

/// 여러 줄을 적는 칸. Return 은 줄을 바꾼다.
struct TextBox: View {
    let label: String
    @Binding var text: String
    var prompt = ""
    var hint: String?
    var problem: String?
    var height: CGFloat = 62
    @State private var focused = false
    @Environment(\.textScale) private var scale

    var body: some View {
        FieldBox(label: label, hint: hint, problem: problem) {
            TextArea(text: $text, focused: $focused, label: label, face: Typeface.detail.scaled(scale)).frame(height: height)
                .overlay(alignment: .topLeading) {
                    if text.isEmpty { Text(prompt).type(.detail, Ink.minor).allowsHitTesting(false).accessibilityHidden(true) }
                }
                .boxed(focused)
        }
    }
}

/// SwiftUI 의 TextEditor 는 한글을 조합하는 중에 값을 다시 적으면서 조합하던 글자를 지운다. 여기서는 조합하는 글자도 값에 넣는다.
struct TextArea: NSViewRepresentable {
    @Binding var text: String
    @Binding var focused: Bool
    let label: String
    let face: Typeface
    @Environment(\.isEnabled) private var enabled

    func makeNSView(context: Context) -> NSScrollView {
        let area = Area()
        area.isRichText = false
        area.allowsUndo = true
        area.drawsBackground = false
        area.textColor = Ink.primary
        area.insertionPointColor = Ink.primary
        area.isAutomaticQuoteSubstitutionEnabled = false
        area.isAutomaticDashSubstitutionEnabled = false
        area.textContainerInset = .zero
        area.textContainer?.lineFragmentPadding = 0
        area.autoresizingMask = .width
        area.isVerticallyResizable = true
        area.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: .greatestFiniteMagnitude)
        area.setAccessibilityLabel(label)
        let scroll = NSScrollView()
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.documentView = area
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        guard let area = scroll.documentView as? Area else { return }
        area.onChange = { [weak area] in if let area, area.string != text { text = area.string } }
        area.onFocus = { on in DispatchQueue.main.async { focused = on } }
        area.font = face.font
        area.isEditable = enabled
        area.textColor = enabled ? Ink.primary : Ink.tertiary
        if area.string != text { area.string = text }
    }

    final class Area: NSTextView {
        var onChange: () -> Void = {}
        var onFocus: @MainActor (Bool) -> Void = { _ in }

        override func didChangeText() {
            super.didChangeText()
            onChange()
        }

        override func setMarkedText(_ string: Any, selectedRange: NSRange, replacementRange: NSRange) {
            super.setMarkedText(string, selectedRange: selectedRange, replacementRange: replacementRange)
            onChange()
        }

        override func becomeFirstResponder() -> Bool {
            let took = super.becomeFirstResponder()
            if took { onFocus(true) }
            return took
        }

        override func resignFirstResponder() -> Bool {
            let left = super.resignFirstResponder()
            if left { onFocus(false) }
            return left
        }

        override func insertTab(_ sender: Any?) { window?.selectNextKeyView(self) }
        override func insertBacktab(_ sender: Any?) { window?.selectPreviousKeyView(self) }
    }
}

/// 여러 개 중에서 고르는 칸. 고른 것은 색이 아니라 진한 테두리와 굵은 글씨로 보인다.
struct Choice: View {
    let label: String
    let selected: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(label).type(selected ? .detail.weight(.semibold) : .detail).padding(.horizontal, 11).frame(minWidth: 34, minHeight: 30)
                .background(Color.ink(Ink.subtle).opacity(selected ? 1 : 0), in: .rect(cornerRadius: 8))
                .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(Color.ink(selected ? Ink.primary : Ink.hairline)) }
                .contentShape(.rect(cornerRadius: 8))
        }
        .buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
    }
}
