import OpenPickleKit
import SwiftUI

/// ⌘F 로 여는 지난 글 찾기. 대화를 가리지 않고 그 위에 자리를 차지한다. 결과를 눌러도 남아 다음 결과로 갈 수 있다.
struct FindPanel: View {
    let find: FindModel
    let onOpen: (FoundMessage) -> Void
    let onClose: () -> Void
    @FocusState private var typing: Bool

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass").foregroundStyle(Color.ink(Ink.secondary))
                TextField("지난 글 찾기", text: Binding(get: { find.query }, set: { find.search($0) }))
                    .textFieldStyle(.plain).type(.user).focused($typing)
                    .onSubmit(openSelected)
                    .onKeyPress(.downArrow) { move(1) }
                    .onKeyPress(.upArrow) { move(-1) }
                IconButton(symbol: "xmark", label: "찾기 닫기", size: 11, action: onClose)
            }
            .padding(.leading, 12).padding(.trailing, 4).padding(.vertical, 4)
            if let problem = find.problem { Text(problem).type(.small, Ink.danger).frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 14).padding(.bottom, 8) }
            if find.state != .idle {
                Rectangle().fill(Color.ink(Ink.hairline)).frame(height: 1)
                results
            }
        }
        .background(Color.ink(Ink.card), in: .rect(cornerRadius: 14))
        .clipShape(.rect(cornerRadius: 14))
        .overlay { RoundedRectangle(cornerRadius: 14).strokeBorder(Color.ink(Ink.hairline)) }
        .onExitCommand(perform: onClose)
        .onAppear { typing = true }
    }

    private var results: some View {
        ScrollViewReader { scroll in
            ScrollView {
                LazyVStack(spacing: 0) {
                    ForEach(find.items) { found in
                        Button { onOpen(found) } label: { FoundRow(found: found, selected: found.id == find.selected) }
                            .buttonStyle(.plain).accessibilityHint("그 자리로 가기")
                            .onAppear { if found.id == find.items.last?.id, find.state == .more { find.more() } }
                    }
                    end
                }
            }
            .frame(maxHeight: find.items.isEmpty ? 90 : 216).fixedSize(horizontal: false, vertical: find.items.count < 3)
            .onChange(of: find.selected) { _, id in if let id { scroll.scrollTo(id) } }
        }
    }

    @ViewBuilder private var end: some View {
        switch find.state {
        case .searching: note("찾는 중…")
        case .ended where find.items.isEmpty: note("맞는 글이 없습니다.")
        case .failed(let why):
            VStack(spacing: 2) {
                note(why)
                Button("다시 불러오기") { find.more() }.buttonStyle(QuietButton()).padding(.bottom, 8)
            }
        default: EmptyView()
        }
    }

    private func note(_ text: String) -> some View { Text(text).type(.detail, Ink.secondary).frame(maxWidth: .infinity).padding(.vertical, 14).padding(.horizontal, 12) }

    private func move(_ step: Int) -> KeyPress.Result {
        find.move(step)
        return .handled
    }

    private func openSelected() {
        if find.selected == nil { find.move(1) }
        if let found = find.items.first(where: { $0.id == find.selected }) { onOpen(found) }
    }
}

private struct FoundRow: View {
    let found: FoundMessage
    let selected: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(found.role == "user" ? "나" : "오픈 피클").type(.small.weight(.medium))
                Spacer()
                Text(foundTime(found.createdAt)).type(.small, Ink.tertiary)
            }
            Text(snippet).type(.detail, Ink.secondary).lineLimit(3).frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, 14).padding(.vertical, 9)
        .background(Color.ink(Ink.subtle).opacity(selected ? 1 : 0))
        .contentShape(.rect)
    }

    /// 맞은 부분은 색이 아니라 진하기와 굵기로 가린다.
    private var snippet: AttributedString {
        let cut = FoundSnippet(found)
        var text = AttributedString(cut.text)
        for mark in cut.marks {
            guard let range = Range(mark, in: text) else { continue }
            text[range].foregroundColor = Color.ink(Ink.primary)
            text[range].inlinePresentationIntent = .stronglyEmphasized
        }
        return text
    }
}
