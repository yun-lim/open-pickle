import OpenPickleKit
import ServiceManagement
import SwiftUI

struct SettingsView: View {
    let app: AppModel

    var body: some View {
        TabView {
            Form {
                NoticeSection(app: app)
                QuickSection(app: app)
                OpenSection(app: app)
            }
            .formStyle(.grouped).fixedSize(horizontal: false, vertical: true)
            .tabItem { Label("일반", systemImage: "gearshape") }
            ConnectionForm(app: app).fixedSize(horizontal: false, vertical: true).tabItem { Label("서버 연결", systemImage: "network") }
        }
        .frame(width: 480)
    }
}

private struct NoticeSection: View {
    @Bindable var app: AppModel

    var body: some View {
        Section {
            Toggle("알림", isOn: $app.notifies)
            if app.notifies, app.notifier?.blocked == true {
                LabeledContent("macOS 가 알림을 막고 있습니다") {
                    Button("시스템 설정 열기") {
                        if let url = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") { NSWorkspace.shared.open(url) }
                    }
                }
            }
        } footer: {
            Hint("채팅 창을 닫아도 답, 승인 요청, 예약 결과를 알립니다. 채팅을 보고 있을 때는 예약 결과만 알립니다.")
        }
        .onAppear { app.notifier?.refresh() }
    }
}

/// 단추를 누른 뒤 친 키가 새 단축키가 된다. Esc 는 그대로 둔다.
private struct QuickSection: View {
    let app: AppModel
    @State private var monitor: Any?

    var body: some View {
        Section {
            LabeledContent("작은 창 단축키") {
                HStack(spacing: 6) {
                    Button(monitor == nil ? app.shortcut?.label ?? "없음" : "새 단축키를 누르세요") { if monitor == nil { start() } else { stop() } }
                    if app.shortcut != nil, monitor == nil { Button("끄기") { app.use(nil) } }
                }
            }
            if app.shortcutTaken { Text("다른 앱이 쓰고 있는 단축키입니다. 다른 것을 골라 주세요.").foregroundStyle(Color.ink(Ink.danger)) }
        } footer: {
            Hint("다른 앱을 쓰다가 바로 묻고 답을 볼 수 있습니다. ⌘, ⌃, ⌥ 가운데 하나와 함께 누르세요.")
        }
        .onDisappear(perform: stop)
    }

    private func start() {
        app.listen(false)
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            if event.keyCode == 53 { stop() } else if let combo = KeyCombo(event) {
                app.use(combo)
                stop()
            }
            return nil
        }
    }

    private func stop() {
        guard let monitor else { return }
        NSEvent.removeMonitor(monitor)
        self.monitor = nil
        app.listen(true)
    }
}

private struct OpenSection: View {
    @Bindable var app: AppModel
    @State private var atLogin = SMAppService.mainApp.status == .enabled
    @State private var problem: String?

    var body: some View {
        Section {
            Toggle("로그인할 때 열기", isOn: Binding(get: { atLogin }, set: { change($0) }))
            if let problem { Text(problem).foregroundStyle(Color.ink(Ink.danger)) }
            Toggle("메뉴 막대에 보이기", isOn: $app.inMenuBar)
        }
    }

    private func change(_ on: Bool) {
        let service = SMAppService.mainApp
        do { if on { try service.register() } else { try service.unregister() } } catch {}
        atLogin = service.status == .enabled
        problem = atLogin == on ? nil : service.status == .requiresApproval ? "시스템 설정 > 일반 > 로그인 항목에서 허용해 주세요." : "바꾸지 못했습니다. 앱을 응용 프로그램 폴더에 두고 다시 해 보세요."
    }
}

private struct Hint: View {
    let text: String

    init(_ text: String) { self.text = text }

    var body: some View { Text(text).font(.callout).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading) }
}

struct ConnectionForm: View {
    let app: AppModel
    @State private var url = ""
    @State private var token = ""
    @State private var problem: String?
    @State private var removing = false

    private var canSave: Bool { normalizeServerURL(url) != nil && isValidToken(trimmed) }
    private var trimmed: String { token.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        Form {
            Section {
                TextField("서버 주소", text: $url, prompt: Text("https://example.ts.net"))
                SecureField("토큰", text: $token, prompt: Text(app.settings == nil ? "서버의 OPEN_PICKLE_API_TOKEN 값" : "저장되어 있음"))
            } header: {
                Text("서버 연결")
            } footer: {
                VStack(alignment: .leading, spacing: 6) {
                    if !url.isEmpty, normalizeServerURL(url) == nil {
                        Text("https:// 주소를 입력하세요. http:// 는 Tailscale(*.ts.net)과 이 맥에서만 됩니다.").foregroundStyle(Color.ink(Ink.danger))
                    }
                    if let problem {
                        Text(problem).foregroundStyle(Color.ink(Ink.danger))
                    } else if let chat = app.chat {
                        Label(chat.problem?.explanation ?? chat.status.label, systemImage: "circle.fill")
                            .foregroundStyle(Color.ink(chat.status.tone == .connected ? Ink.secondary : chat.status.tone == .failed ? Ink.danger : Ink.warning))
                    }
                    Text("서버 주소와 토큰은 이 맥에만 저장됩니다. 토큰은 열쇠고리에 둡니다.")
                }
                .font(.callout).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack {
                if app.settings != nil { Button("연결 지우기…", role: .destructive) { removing = true } }
                Spacer()
                Button("저장", action: save).disabled(!canSave)
            }
        }
        .formStyle(.grouped)
        .onAppear { url = app.settings?.url ?? "" }
        .confirmationDialog("이 맥에서 연결을 지울까요?", isPresented: $removing) {
            Button("연결 지우기", role: .destructive) {
                app.forget()
                (url, token) = ("", "")
            }
        } message: {
            Text("이 맥에 저장한 토큰, 대화, 받은 파일을 지웁니다. 서버의 대화는 그대로 있습니다.")
        }
    }

    private func save() {
        problem = app.save(url, trimmed)
        if problem == nil { token = "" }
    }
}
