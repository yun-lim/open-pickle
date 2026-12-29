import OpenPickleKit
import SwiftUI

struct SchedulesPage: View {
    @Bindable var schedules: SchedulesModel
    let shown: Bool

    var body: some View {
        if let edit = schedules.edit {
            ScheduleEditor(schedules: schedules, edit: Binding($schedules.edit, or: edit))
        } else {
            ListPage(
                title: "스케줄", hint: "서버에 등록된 스케줄 · 누르면 고칠 수 있습니다", list: schedules.list, empty: "등록된 스케줄이 없습니다.",
                onAdd: { schedules.open(nil) }, header: {}
            ) {
                ForEach(schedules.list.items) { schedule in
                    ScheduleRow(schedule: schedule, onOpen: { schedules.open(schedule) }, onToggle: { Task { await schedules.toggle(schedule) } })
                        .disabled(schedules.list.busy)
                    RowLine()
                }
            }
            // 실행 중인 것이 있으면 끝날 때까지 다시 읽는다.
            .task(id: shown && schedules.running) {
                while shown, schedules.running, (try? await Task.sleep(for: .seconds(5))) != nil { await schedules.list.refresh() }
            }
        }
    }
}

private struct ScheduleRow: View {
    let schedule: Schedule
    let onOpen: () -> Void
    let onToggle: () -> Void

    var body: some View {
        OpenRow(label: "고치기", onOpen: onOpen) {
            Text(schedule.title).type(.title).lineLimit(2)
            HStack(spacing: 6) {
                Text(schedule.whenText()).type(.small, Ink.secondary)
                OnOff(on: schedule.enabled)
            }
            if let condition = schedule.conditionText { Text(condition).type(.small, Ink.secondary) }
            if schedule.enabled { ValueLine(name: "다음 실행", value: schedule.nextRunText() ?? "확인할 수 없음") }
            ValueLine(name: "최근 실행", value: last, face: strong ? .detail.weight(.semibold) : .detail, color: color)
            if let result = schedule.lastResultLine { Text(result).type(.small, Ink.secondary).lineLimit(1) }
        } side: {
            Button(schedule.enabled ? "끄기" : "켜기", action: onToggle).buttonStyle(QuietButton())
                .accessibilityLabel("\(schedule.title) \(schedule.enabled ? "끄기" : "켜기")")
        }
    }

    private var last: String {
        let at = schedule.lastStatus == "running" ? nil : momentText(schedule.lastRunAt)
        return [schedule.lastStatusText, at].compactMap { $0 }.joined(separator: " · ")
    }

    private var strong: Bool { ["running", "failed"].contains(schedule.lastStatus) }

    private var color: NSColor {
        switch schedule.lastStatus {
        case "running": Ink.primary
        case "failed": Ink.danger
        case nil: Ink.tertiary
        default: Ink.secondary
        }
    }
}

private struct ScheduleEditor: View {
    let schedules: SchedulesModel
    @Binding var edit: SchedulesModel.Edit
    @State private var deleting = false

    var body: some View {
        EditorPage(
            title: edit.schedule == nil ? "스케줄 추가" : "스케줄 고치기", hint: "정한 시각에 비서가 시킨 일을 합니다.",
            notice: schedules.list.notice, busy: schedules.list.busy, changed: edit.changed, saving: "처리 중…",
            onCancel: { Task { await schedules.close() } }, onSave: { Task { await schedules.save() } }
        ) {
            Group {
                LineField(label: "이름", text: $edit.draft.title, prompt: "예: 아침 날씨")
                TextBox(label: "무엇을 할지", text: $edit.draft.prompt, prompt: "예: 오늘 날씨와 우산이 필요한지 알려 줘")
                kind
                timing
                if edit.zone.identifier != TimeZone.current.identifier { Text("\(edit.zone.identifier) 시간대 기준입니다.").type(.small, Ink.tertiary) }
                TextBox(
                    label: "조건 (선택)", text: $edit.draft.condition, prompt: "예: 내일 비가 온다",
                    hint: "적어 두면 실행할 때마다 확인해 맞을 때만 알립니다.", height: 40
                )
                VStack(alignment: .leading, spacing: 8) {
                    Toggle("조건이 맞으면 끄기", isOn: $edit.draft.stopWhenMet).disabled(edit.draft.condition.allSatisfy(\.isWhitespace))
                    Toggle("지난 실행과 같으면 알리지 않기", isOn: $edit.draft.silentIfUnchanged)
                    if edit.schedule != nil { Toggle("켜 두기", isOn: $edit.draft.enabled) }
                }
                .toggleStyle(.checkbox).type(.detail)
            }
            .disabled(schedules.list.busy)
            if let schedule = edit.schedule { actions(schedule) }
        }
    }

    private var kind: some View {
        FieldBox(label: "언제", problem: edit.draft.kind == nil ? "이 앱이 모르는 방식입니다. 고쳐서 저장하려면 새로 골라 주세요." : nil) {
            HStack(spacing: 5) {
                ForEach(ScheduleKind.allCases, id: \.self) { kind in Choice(label: kind.label, selected: edit.draft.kind == kind) { edit.draft.kind = kind } }
            }
        }
    }

    @ViewBuilder private var timing: some View {
        switch edit.draft.kind {
        case .once:
            FieldBox(label: "날짜와 시각") {
                DatePicker("날짜와 시각", selection: $edit.draft.runAt).labelsHidden().environment(\.timeZone, edit.zone).environment(\.locale, Self.korean)
            }
        case .daily: clock
        case .weekly:
            FieldBox(label: "요일") {
                HStack(spacing: 4) {
                    ForEach(weekdayNames.indices, id: \.self) { day in
                        Choice(label: weekdayNames[day], selected: edit.draft.weekdays.contains(day)) { edit.draft.weekdays.formSymmetricDifference([day]) }
                            .accessibilityLabel("\(weekdayNames[day])요일")
                    }
                    Button("평일만") { edit.draft.weekdays = workdays }.buttonStyle(QuietButton())
                }
            }
            clock
        case .monthly:
            FieldBox(label: "날", hint: (29...30).contains(edit.draft.monthDay) ? "그날이 없는 달에는 말일에 실행합니다." : nil) {
                Picker("날", selection: $edit.draft.monthDay) { ForEach(1...31, id: \.self) { Text("매월 \(monthDayText($0))") } }.labelsHidden().fixedSize()
            }
            clock
        case .interval:
            HStack(spacing: 10) {
                LineField(label: "시간", text: digits($edit.draft.hours), prompt: "0")
                LineField(label: "분마다", text: digits($edit.draft.minutes), prompt: "0")
            }
            .frame(maxWidth: 260)
        case nil: EmptyView()
        }
    }

    private static let korean = Locale(identifier: "ko_KR")

    /// 날짜와 시간대가 없는 시각이라 정해 둔 하루의 시각으로 바꿔 고른다.
    private var clock: some View {
        let time = Binding {
            let parts = edit.draft.time.split(separator: ":").compactMap { Int($0) }
            return Date(timeIntervalSinceReferenceDate: parts.count == 2 ? Double(parts[0] * 3_600 + parts[1] * 60) : 9 * 3_600)
        } set: {
            let minutes = Int($0.timeIntervalSinceReferenceDate / 60) % 1_440
            edit.draft.time = String(format: "%02d:%02d", minutes / 60, minutes % 60)
        }
        return FieldBox(label: "시각") {
            DatePicker("시각", selection: time, displayedComponents: .hourAndMinute).labelsHidden().environment(\.timeZone, .gmt).environment(\.locale, Self.korean)
        }
    }

    private func digits(_ text: Binding<String>) -> Binding<String> {
        Binding { text.wrappedValue } set: { text.wrappedValue = String($0.filter { "0123456789".contains($0) }.prefix(5)) }
    }

    private func actions(_ schedule: Schedule) -> some View {
        let canRun = !edit.changed && schedule.enabled
        return VStack(alignment: .leading, spacing: 4) {
            RowLine()
            HStack(spacing: 4) {
                Button("지금 한 번 실행") { Task { await schedules.run(schedule) } }.disabled(!canRun)
                Button("이 스케줄 지우기…") { deleting = true }
            }
            .buttonStyle(QuietButton()).padding(.leading, -8).disabled(schedules.list.busy)
            if !canRun { Text("켜 둔 채로 저장한 뒤에 실행할 수 있습니다.").type(.small, Ink.tertiary) }
        }
        .confirmationDialog("이 스케줄을 지울까요?", isPresented: $deleting) {
            Button("지우기", role: .destructive) { Task { await schedules.delete(schedule) } }
        } message: {
            Text("'\(schedule.title)' 스케줄을 지웁니다. 되돌릴 수 없습니다.")
        }
    }
}
