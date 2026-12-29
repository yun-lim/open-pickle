import AppKit
import OpenPickleKit
import SwiftUI

@main
struct OpenPickleApp: App {
    @NSApplicationDelegateAdaptor private var desk: Desk

    var body: some Scene {
        MenuBarExtra(isInserted: Bindable(desk.app).inMenuBar) {
            MenuBarItems(desk: desk)
        } label: {
            let waiting = desk.app.chat?.approvals.isEmpty == false
            Image(systemName: waiting ? "exclamationmark.bubble.fill" : "bubble.left").accessibilityLabel(waiting ? "오픈 피클, 승인을 기다리는 일이 있음" : "오픈 피클")
        }
        Settings { SettingsView(app: desk.app) }
            .commands {
                CommandGroup(replacing: .newItem) {
                    Button("채팅 창") { desk.showChat() }.keyboardShortcut("1")
                    Button("작은 창") { desk.showQuick() }.keyboardShortcut("2")
                    Button("관리 창") { desk.showManage() }.keyboardShortcut("3")
                }
                CommandGroup(after: .pasteboard) {
                    Divider()
                    Button("지난 글 찾기…") { desk.find() }.keyboardShortcut("f").disabled(desk.app.chat == nil)
                }
                CommandGroup(replacing: .sidebar) {}
                CommandGroup(replacing: .help) {}
                CommandGroup(after: .toolbar) {
                    Button("글자 크게") { desk.app.textScale = min(desk.app.textScale + 0.1, 2) }.keyboardShortcut("+")
                    Button("글자 작게") { desk.app.textScale = max(desk.app.textScale - 0.1, 0.8) }.keyboardShortcut("-")
                    Button("원래 크기") { desk.app.textScale = 1 }.keyboardShortcut("0")
                    Divider()
                }
            }
    }
}

private struct MenuBarItems: View {
    let desk: Desk
    @Environment(\.openSettings) private var openSettings

    var body: some View {
        let app = desk.app
        if let chat = app.chat, !chat.approvals.isEmpty {
            Button("승인을 기다리는 일 \(chat.approvals.count)개") { desk.showApproval() }
            Divider()
        }
        Button("채팅 창 열기") { desk.showChat() }
        Button("작은 창 열기" + (app.shortcut.map { "  \($0.label)" } ?? "")) { desk.showQuick() }
        Button("관리 창 열기") { desk.showManage() }
        Divider()
        Text(app.chat?.status.label ?? "연결하지 않음")
        Button("설정…") {
            NSApp.activate()
            openSettings()
        }
        Divider()
        Button("오픈 피클 종료") { NSApp.terminate(nil) }
    }
}
