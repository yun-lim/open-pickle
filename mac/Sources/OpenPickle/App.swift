import AppKit
import OpenPickleKit
import SwiftUI

@main
struct OpenPickleApp: App {
    @State private var app = AppModel()

    var body: some Scene {
        Window("오픈 피클", id: "chat") {
            Group {
                if let chat = app.chat, let files = app.files {
                    ChatView(chat: chat, files: files, pane: app.pane).id(ObjectIdentifier(chat))
                } else {
                    ConnectionForm(app: app).frame(maxWidth: 480).frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
            .environment(\.textScale, app.textScale)
        }
        .defaultSize(width: 760, height: 820)
        .windowToolbarStyle(.unifiedCompact)
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandGroup(after: .toolbar) {
                Button("글자 크게") { app.textScale = min(app.textScale + 0.1, 2) }.keyboardShortcut("+")
                Button("글자 작게") { app.textScale = max(app.textScale - 0.1, 0.8) }.keyboardShortcut("-")
                Button("원래 크기") { app.textScale = 1 }.keyboardShortcut("0")
                Divider()
            }
        }
        Settings { SettingsView(app: app) }
    }
}
