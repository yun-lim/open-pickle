import AppKit
import Carbon.HIToolbox
import FakeServer
import SwiftUI
import Testing
@testable import OpenPickle
@testable import OpenPickleKit

@MainActor
private func key(_ code: Int, _ flags: NSEvent.ModifierFlags) throws -> NSEvent {
    try #require(NSEvent.keyEvent(
        with: .keyDown, location: .zero, modifierFlags: flags, timestamp: 0, windowNumber: 0, context: nil,
        characters: "ㅔ", charactersIgnoringModifiers: "ㅔ", isARepeat: false, keyCode: UInt16(code)
    ))
}

@MainActor
@Test func shortcutsNeedAModifierAndReadInLatinLetters() throws {
    #expect(KeyCombo.standard.label == "⌃⌥P")
    #expect(KeyCombo(try key(kVK_ANSI_P, [])) == nil)
    #expect(KeyCombo(try key(kVK_ANSI_P, .shift)) == nil)
    // 한글을 치고 있어도, Caps Lock 이 켜져 있어도 같은 단축키다.
    #expect(KeyCombo(try key(kVK_ANSI_P, [.control, .option, .capsLock])) == .standard)
    #expect(try KeyCombo(key(kVK_Space, [.command, .shift]))?.label == "⇧⌘Space")
    #expect(try KeyCombo(key(kVK_F5, .command))?.label == "⌘F5")
    #expect(try JSONDecoder().decode(KeyCombo.self, from: JSONEncoder().encode(KeyCombo.standard)) == .standard)
}

@MainActor
@Test func settingsAreDrawn() async throws {
    let app = AppModel(environment: ["OPEN_PICKLE_URL": "https://example.test", "OPEN_PICKLE_API_TOKEN": "t", "OPEN_PICKLE_DATA": NSTemporaryDirectory() + "op-mac-test-\(UUID().uuidString)"])
    #expect(app.notifies && app.inMenuBar && app.shortcut == .standard && app.chat == nil)
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 480, height: 460), styleMask: .titled, backing: .buffered, defer: false)
    window.isReleasedWhenClosed = false
    window.contentView = NSHostingView(rootView: SettingsView(app: app))
    try await Task.sleep(for: .milliseconds(300))
    picture(window.contentView, "settings")
}

@MainActor
@Test func theSmallWindowOpensUpAfterSending() async throws {
    let server = FakeServer()
    server.on("GET /conversations/conv_main/messages", #"{"items":[{"id":"m1","conversation_id":"conv_main","role":"user","text":"내일 날씨 어때?","created_at":"2026-12-29T01:00:00Z"},{"id":"m2","conversation_id":"conv_main","role":"assistant","text":"맑고 최고 3도입니다.","created_at":"2026-12-29T01:00:05Z"}]}"#)
    server.on("POST /chat/messages") { _ in (202, #"{"message_id":"m3","conversation_id":"conv_main","task_id":"t3","status":"queued","created_at":"2026-12-29T01:01:00Z"}"#) }
    let chat = ChatModel(api: server.api)
    await chat.receive(.message(ServerEvent(.ready)))
    let (pane, shown) = (ChatPane(), QuickPanel.Shown())
    let files = FileStore(api: chat.api, folder: .temporaryDirectory.appending(path: "op-mac-test-\(UUID().uuidString)"))
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 660, height: 560), styleMask: .borderless, backing: .buffered, defer: false)
    window.isReleasedWhenClosed = false
    window.contentView = NSHostingView(rootView: VStack {
        Spacer(minLength: 0)
        QuickChat(chat: chat, files: files, pane: pane, shown: shown, onOpenChat: {})
    }.padding(20))
    try await Task.sleep(for: .milliseconds(300))
    picture(window.contentView, "quick")
    let composer = try #require(pane.composer)
    #expect(pane.list == nil)
    let before = composer.convert(composer.bounds, to: nil).minY

    composer.insertText("우산은?", replacementRange: NSRange(location: NSNotFound, length: 0))
    composer.submit()
    try await Task.sleep(for: .milliseconds(400))
    picture(window.contentView, "quick-open")
    #expect(shown.chat)
    #expect(pane.list?.rows.contains { $0.bubble?.text == "우산은?" } == true)
    #expect(composer.convert(composer.bounds, to: nil).minY == before, "펼쳐져도 입력 칸은 움직이지 않는다")
}
