import OpenPickleKit
import SwiftUI

struct SettingsView: View {
    let app: AppModel

    var body: some View {
        ConnectionForm(app: app).frame(width: 460).fixedSize(horizontal: false, vertical: true)
    }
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
