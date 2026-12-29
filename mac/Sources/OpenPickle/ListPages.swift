import OpenPickleKit
import SwiftUI

// MARK: 맡긴 일

struct JobsPage: View {
    let jobs: JobsModel
    let shown: Bool
    let onOpen: (String) -> Void
    @State private var opened: Set<String> = []

    var body: some View {
        ListPage(
            title: "맡긴 일", hint: "뒤에서 하는 일과 그 결과 · 끝난 일을 누르면 결과로 갑니다", list: jobs.list, empty: "맡긴 일이 없습니다.", header: {}
        ) {
            if !jobs.doing.isEmpty {
                group("지금 하는 일")
                ForEach(jobs.doing) { job in
                    LiveLine(
                        live: job.live(open: opened.contains(job.id), stopping: jobs.stopping.contains(job.id)), link: jobs.list.stale ? .connecting : .online,
                        written: false, onToggle: { opened.formSymmetricDifference([job.id]) }, onStop: { Task { await jobs.stop(job) } }
                    )
                    .padding(.bottom, 8)
                }
            }
            if !jobs.ended.isEmpty {
                group("끝난 일")
                ForEach(jobs.ended) { job in
                    if let message = job.messageId {
                        OpenRow(label: "결과 보기", onOpen: { onOpen(message) }) { EndedJob(job: job) } side: {
                            Image(systemName: "chevron.right").type(.small, Ink.minor).padding(.top, 6)
                        }
                    } else {
                        VStack(alignment: .leading, spacing: 3) { EndedJob(job: job) }.padding(.vertical, 12)
                    }
                    RowLine()
                }
            }
        }
        .task(id: shown && !jobs.doing.isEmpty) {
            while shown, !jobs.doing.isEmpty, (try? await Task.sleep(for: .seconds(5))) != nil { await jobs.list.refresh() }
        }
    }

    private func group(_ title: String) -> some View {
        Text(title).type(.small.weight(.medium), Ink.secondary).padding(.top, 14).padding(.bottom, 6).accessibilityAddTraits(.isHeader)
    }
}

private struct EndedJob: View {
    let job: Job

    var body: some View {
        Text(job.title).type(.title).lineLimit(2)
        if let line = job.line { Text(replyPlainText(line)).type(.detail, Ink.secondary).lineLimit(1) }
        (Text(job.outcome).foregroundStyle(Color.ink(job.troubled ? Ink.danger : Ink.secondary)) + Text(momentText(job.updatedAt).map { " · \($0)" } ?? ""))
            .type(.small, Ink.tertiary).monospacedDigit()
    }
}

// MARK: 기억

struct MemoriesPage: View {
    @Bindable var memories: MemoriesModel

    var body: some View {
        if let edit = memories.edit {
            MemoryEditor(memories: memories, edit: Binding($memories.edit, or: edit))
        } else {
            ListPage(
                title: "기억", hint: "서버에 저장된 장기 기억 · 누르면 고칠 수 있습니다", list: memories.list, empty: "저장된 기억이 없습니다.",
                onAdd: { memories.open(nil) }
            ) {
                if !memories.list.items.isEmpty {
                    TextField("찾기", text: $memories.query, prompt: Text("내용으로 찾기").foregroundStyle(Color.ink(Ink.minor))).textFieldStyle(.plain).type(.detail).boxed().padding(.top, 10)
                }
            } rows: {
                if memories.found.isEmpty { Message("맞는 기억이 없습니다.") }
                ForEach(memories.found) { memory in
                    OpenRow(label: "고치기", onOpen: { memories.open(memory) }) {
                        Text(memory.content).type(.detail).lineLimit(3)
                        if let at = momentText(memory.updatedAt ?? memory.createdAt) { Text(at).type(.small, Ink.tertiary).monospacedDigit() }
                    } side: {}
                    RowLine()
                }
            }
        }
    }
}

private struct MemoryEditor: View {
    let memories: MemoriesModel
    @Binding var edit: MemoriesModel.Edit
    @State private var deleting = false

    var body: some View {
        EditorPage(
            title: edit.memory == nil ? "기억 추가" : "기억 고치기", hint: "비서가 답할 때 참고하는 사실입니다.",
            notice: memories.list.notice, busy: memories.list.busy, changed: edit.changed, canSave: edit.ready,
            onCancel: { Task { await memories.close() } }, onSave: { Task { await memories.save() } }
        ) {
            TextBox(label: "내용", text: $edit.text, prompt: "예: 매운 음식을 못 먹는다", problem: edit.problem, height: 84).disabled(memories.list.busy)
            if let memory = edit.memory {
                Button("이 기억 지우기…") { deleting = true }.buttonStyle(QuietButton()).padding(.leading, -8).disabled(memories.list.busy)
                    .confirmationDialog("이 기억을 지울까요?", isPresented: $deleting) {
                        Button("지우기", role: .destructive) { Task { await memories.delete(memory) } }
                    } message: {
                        Text("비서가 더는 기억하지 않습니다. 되돌릴 수 없습니다.")
                    }
            }
        }
    }
}

// MARK: 규칙

struct RulesPage: View {
    @Bindable var rules: RulesModel

    var body: some View {
        if let edit = rules.edit {
            RuleEditor(rules: rules, edit: Binding($rules.edit, or: edit))
        } else {
            ListPage(
                title: "규칙", hint: "앞으로 이렇게 해 달라고 한 것 · 누르면 고칠 수 있습니다", list: rules.list,
                empty: "아직 규칙이 없습니다. 채팅에서 \"앞으로 이렇게 해 줘\"라고 말하면 여기에 모입니다.", header: {}
            ) {
                ForEach(rules.list.items) { rule in
                    OpenRow(label: "고치기", onOpen: { rules.open(rule) }) {
                        Text(rule.instruction).type(.detail, rule.enabled ? Ink.primary : Ink.tertiary).lineLimit(3)
                        OnOff(on: rule.enabled)
                    } side: {
                        Button(rule.enabled ? "끄기" : "켜기") { Task { await rules.toggle(rule) } }.buttonStyle(QuietButton())
                            .accessibilityLabel("\(rule.instruction) \(rule.enabled ? "끄기" : "켜기")")
                    }
                    .disabled(rules.list.busy)
                    RowLine()
                }
            }
        }
    }
}

private struct RuleEditor: View {
    let rules: RulesModel
    @Binding var edit: RulesModel.Edit
    @State private var deleting = false

    var body: some View {
        let works = edit.rule.enabled ? "비서가 다음 답부터 이대로 합니다." : "꺼 둔 규칙입니다. 목록에서 켜야 비서가 이대로 합니다."
        EditorPage(
            title: "규칙 고치기", hint: "\(works) 저장할 때 지킬 수 있는 규칙인지 확인하느라 20초쯤 걸릴 수 있습니다.",
            notice: rules.list.notice, busy: rules.list.busy, changed: edit.changed, canSave: edit.ready, saving: "확인하는 중…",
            onCancel: { rules.close() }, onSave: { Task { await rules.save() } }
        ) {
            TextBox(label: "규칙", text: $edit.text, problem: edit.problem, height: 84).disabled(rules.list.busy)
            if let said = edit.rule.said, !said.isEmpty {
                FieldBox(label: "내가 한 말") { Text(said).type(.detail).textSelection(.enabled) }
            }
            Button("이 규칙 지우기…") { deleting = true }.buttonStyle(QuietButton()).padding(.leading, -8).disabled(rules.list.busy)
                .confirmationDialog("이 규칙을 지울까요?", isPresented: $deleting) {
                    Button("지우기", role: .destructive) { Task { await rules.delete(edit.rule) } }
                } message: {
                    Text("잘못 지웠으면 바로 채팅에서 \"방금 지운 규칙 되돌려 줘\"라고 말해 주세요.")
                }
        }
    }
}
