import OpenPickleKit
import SwiftUI

struct VaultPage: View {
    @Bindable var vault: VaultModel
    @State private var deleting: VaultItem?

    var body: some View {
        if let edit = vault.edit {
            VaultEditor(vault: vault, edit: Binding($vault.edit, or: edit))
        } else if let uses = vault.uses {
            VaultUsesPage(vault: vault, uses: uses)
        } else {
            ListPage(
                title: "볼트", hint: "서버에 암호화해 저장한 항목 · 값은 다시 볼 수 없습니다", list: vault.list, empty: "저장한 항목이 없습니다.",
                unsupported: vault.secure ? "이 서버에서 볼트를 사용할 수 없습니다." : "볼트를 쓰려면 HTTPS 서버 연결이 필요합니다.", onAdd: { vault.add() }
            ) {
                // 항목을 모두 지웠어도 그전에 쓴 기록은 볼 수 있다.
                if vault.list.loaded { Button("쓴 기록 보기") { Task { await vault.showUses() } }.buttonStyle(QuietButton()).padding(.leading, -8).padding(.top, 4) }
            } rows: {
                ForEach(vault.list.items) { item in
                    row(item)
                    RowLine()
                }
            }
            .confirmationDialog("'\(deleting?.label ?? "")' 항목을 지울까요?", isPresented: Binding { deleting != nil } set: { if !$0 { deleting = nil } }, presenting: deleting) { item in
                Button("지우기", role: .destructive) { Task { await vault.delete(item) } }
            } message: { item in
                // 이름이 같은 항목이 둘일 수 있다.
                Text("허용 호스트: \(item.domains.joined(separator: ", "))\n만든 날: \(created(item))\n비서가 이 값을 더는 쓸 수 없고, 되돌릴 수 없습니다.")
            }
        }
    }

    private func created(_ item: VaultItem) -> String { momentText(item.createdAt) ?? "확인할 수 없음" }

    private func row(_ item: VaultItem) -> some View {
        HStack(alignment: .top, spacing: 8) {
            VStack(alignment: .leading, spacing: 3) {
                Text(item.label).type(.title)
                ValueLine(name: "유형", value: item.known?.label ?? "유형 미확인")
                ValueLine(name: "허용 호스트", value: item.domains.joined(separator: ", "))
                if let host = item.loginHost { ValueLine(name: "저장한 곳", value: host) }
                ValueLine(name: "만든 날", value: created(item))
            }
            .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
            HStack(spacing: 0) {
                if item.known != nil { Button("고치기") { vault.fix(item) }.accessibilityLabel("\(item.label) 고치기") }
                Button("지우기…") { deleting = item }.accessibilityLabel("\(item.label) 지우기")
            }
            .buttonStyle(QuietButton()).disabled(vault.list.busy)
        }
        .padding(.vertical, 12)
    }
}

private struct VaultEditor: View {
    let vault: VaultModel
    @Binding var edit: VaultModel.Edit

    var body: some View {
        EditorPage(
            title: edit.item == nil ? "볼트 보안 입력" : "저장한 값 고치기",
            hint: edit.item == nil ? "서버의 볼트에만 저장하고 이 맥에는 남기지 않습니다. 이름에는 비밀값을 적지 마세요." : "적은 값만 바뀝니다. 비워 둔 것은 그대로입니다.",
            notice: edit.notice, busy: edit.saving, changed: edit.changed, canSave: !edit.blocked && edit.problem == nil,
            onCancel: { Task { await vault.close() } }, onSave: { Task { await vault.save() } }
        ) {
            Group {
                if let item = edit.item {
                    VStack(alignment: .leading, spacing: 3) {
                        ValueLine(name: "이름", value: item.label)
                        ValueLine(name: "허용 호스트", value: item.domains.joined(separator: ", "))
                    }
                } else {
                    FieldBox(label: "유형") {
                        HStack(spacing: 5) {
                            ForEach(VaultKind.allCases, id: \.self) { kind in Choice(label: kind.label, selected: edit.kind == kind) { edit.kind = kind } }
                        }
                    }
                    LineField(label: "이름", text: $edit.label, prompt: "예: cgv-main")
                    LineField(label: "허용 호스트 (쉼표로 구분)", text: $edit.hosts, prompt: "예: cgv.co.kr", hint: "비서는 여기 적은 사이트에만 이 값을 넣을 수 있습니다.")
                }
                ForEach(edit.kind.fields) { field in
                    LineField(label: field.required || edit.item != nil ? field.label : "\(field.label) (선택)", text: value(field), secret: true)
                }
            }
            .disabled(edit.blocked)
            if edit.changed, let problem = edit.problem { Text(problem).type(.small, Ink.tertiary) }
        }
    }

    private func value(_ field: VaultField) -> Binding<String> {
        Binding { edit.values[field.id] ?? "" } set: { edit.values[field.id] = $0 }
    }
}

private struct VaultUsesPage: View {
    let vault: VaultModel
    let uses: ListState<VaultUse>

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 2) {
                IconButton(symbol: "chevron.left", label: "볼트로 돌아가기", size: 13) { vault.hideUses() }.padding(.leading, -8)
                Text("쓴 기록").type(Typeface(size: 19, line: 26, weight: .semibold)).accessibilityAddTraits(.isHeader)
                Spacer()
                IconButton(symbol: "arrow.clockwise", label: "새로고침", size: 12) { Task { await vault.showUses() } }
            }
            Text("비서가 볼트의 값을 사이트에 넣은 때 · 값은 남기지 않습니다").type(.small, Ink.tertiary)
            Rectangle().fill(Color.ink(Ink.hairline)).frame(height: 1).padding(.top, 10)
            switch uses {
            case .loading: Message("확인하는 중…")
            case .unsupported: Message("이 서버에는 쓴 기록이 없습니다. 서버를 업데이트해 주세요.")
            case .signInRequired, .unavailable: Message("쓴 기록을 확인하지 못했습니다. 새로고침해 보세요.")
            case .items(let items) where items.isEmpty: Message("아직 쓴 적이 없습니다.")
            case .items(let items):
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(items.enumerated()), id: \.offset) { _, use in
                            VStack(alignment: .leading, spacing: 3) {
                                Text(use.label ?? "지운 항목").type(.title, use.label == nil ? Ink.secondary : Ink.primary)
                                ValueLine(name: "사이트", value: use.host)
                                ValueLine(name: "넣은 칸", value: use.fieldsText)
                                ValueLine(name: "때", value: momentText(use.usedAt) ?? "확인할 수 없음")
                            }
                            .padding(.vertical, 12)
                            RowLine()
                        }
                    }
                    .padding(.bottom, 20)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 24).padding(.top, 20)
    }
}
