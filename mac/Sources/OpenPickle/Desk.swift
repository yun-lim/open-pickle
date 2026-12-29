import AppKit
import OpenPickleKit
import SwiftUI

/// 앱의 창들. 채팅 창을 닫아도 앱은 남아 알림을 받고, 메뉴 막대와 Dock 과 단축키로 다시 연다.
@MainActor
final class Desk: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let app = AppModel()
    private let hotKey = HotKey()
    private lazy var window = makeWindow()
    private lazy var manage = makeManage()
    private lazy var quick = QuickPanel(app: app, onOpenChat: { [weak self] in self?.showChat() })
    /// 알림을 눌렀지만 서버에 닿지 못해 아직 찾지 못한 답.
    private var wantedAnswer: String?

    func applicationDidFinishLaunching(_ notification: Notification) {
        app.onShortcut = { [weak self] in self?.hotKey.set($0) ?? false }
        app.onReady = { [weak self] in self?.findAnswer() }
        app.notifier?.watching = { [weak self] in self?.watching == true }
        app.notifier?.onOpen = { [weak self] in self?.open(card: $0, task: $1) }
        hotKey.onPress = { [weak self] in self?.quick.toggle() }
        hotKey.set(app.shortcut)
        app.start()
        // 로그인할 때 저절로 켜졌거나 숨긴 채로 켰으면 창을 띄우지 않는다.
        if !openedAtLogin, !NSApp.isHidden { showChat() }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        showChat()
        return false
    }

    func windowDidBecomeKey(_ notification: Notification) {
        if notification.object as? NSWindow === window { app.notifier?.clearSeen() } else if let manage = app.manage { Task { await manage.refresh() } }
    }

    func windowDidChangeOcclusionState(_ notification: Notification) {
        guard let changed = notification.object as? NSWindow, changed !== window else { return }
        app.manage?.shown = changed.occlusionState.contains(.visible)
    }

    func showChat() {
        quick.hide()
        NSApp.activate()
        window.makeKeyAndOrderFront(nil)
    }

    func showQuick() { quick.show() }

    func showManage() {
        quick.hide()
        NSApp.activate()
        manage.makeKeyAndOrderFront(nil)
    }

    func find() {
        showChat()
        app.pane.finding = true
    }

    /// 기다리는 승인 카드로 간다.
    func showApproval() { open(card: app.chat?.approvals.first?.id, task: nil) }

    private var watching: Bool { NSApp.isActive && window.isKeyWindow || quick.watching }

    private var openedAtLogin: Bool {
        NSAppleEventManager.shared().currentAppleEvent?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem
    }

    private func open(card: String?, task: String?) {
        showChat()
        app.pane.finding = false
        wantedAnswer = task
        if card != nil {
            Task {
                guard let chat = app.chat else { return }
                if !chat.approvals.contains(where: { $0.id == card }) { await chat.syncChat() }
                if let card { app.pane.list?.showCard(card) }
            }
        } else {
            findAnswer()
        }
    }

    /// 알림이 가리키는 답으로 간다. 서버에 닿지 못했으면 다시 연결됐을 때 찾는다.
    private func findAnswer() {
        guard let task = wantedAnswer, let chat = app.chat else { return }
        Task {
            let answer = await chat.answer(to: task)
            guard wantedAnswer == task, answer != nil || chat.historyProblem == nil else { return }
            wantedAnswer = nil
            if let answer { app.pane.list?.go(to: answer.id) }
        }
    }

    private func makeWindow() -> NSWindow {
        let window = window("오픈 피클", NSSize(width: 760, height: 820), ChatWindow(app: app), name: "chat")
        let buttons = NSTitlebarAccessoryViewController()
        buttons.layoutAttribute = .trailing
        buttons.view = NSHostingView(rootView: TitleButtons(app: app, onManage: { [weak self] in self?.showManage() }))
        buttons.view.setFrameSize(NSSize(width: 72, height: 28))
        window.addTitlebarAccessoryViewController(buttons)
        return window
    }

    private func makeManage() -> NSWindow {
        let window = window("관리", NSSize(width: 780, height: 620), ManageView(app: app, onOpenResult: { [weak self] in self?.openResult($0) }), name: "manage")
        window.styleMask.insert(.fullSizeContentView)
        window.titleVisibility = .hidden
        window.titlebarSeparatorStyle = .none
        return window
    }

    private func window(_ title: String, _ size: NSSize, _ view: some View, name: String) -> NSWindow {
        let window = NSWindow(
            contentRect: NSRect(origin: .zero, size: size), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false
        )
        let content = NSHostingController(rootView: view)
        content.sizingOptions = .minSize
        window.contentViewController = content
        window.setContentSize(size)
        window.title = title
        window.titlebarAppearsTransparent = true
        window.backgroundColor = Ink.canvas
        window.isReleasedWhenClosed = false
        window.tabbingMode = .disallowed
        window.center()
        window.setFrameAutosaveName(name)
        window.delegate = self
        return window
    }

    /// 맡긴 일의 결과로 간다. 아직 불러오지 않은 옛 글이면 그 자리부터 불러온다.
    private func openResult(_ message: String) {
        showChat()
        app.pane.finding = false
        guard let chat = app.chat else { return }
        Task {
            let find = FindModel(chat: chat)
            if await find.open(message) { app.pane.list?.go(to: message, mark: true) } else if let problem = find.problem { chat.tell(problem) }
        }
    }
}

private struct ChatWindow: View {
    let app: AppModel

    var body: some View {
        Group {
            if let chat = app.chat, let files = app.files {
                ChatView(chat: chat, files: files, pane: app.pane).id(ObjectIdentifier(chat))
            } else {
                ConnectionForm(app: app).frame(maxWidth: 480).frame(minWidth: 380, maxWidth: .infinity, minHeight: 320, maxHeight: .infinity)
            }
        }
        .environment(\.textScale, app.textScale)
    }
}

private struct TitleButtons: View {
    let app: AppModel
    let onManage: () -> Void

    var body: some View {
        if app.chat != nil {
            HStack(spacing: 2) {
                IconButton(symbol: "slider.horizontal.3", label: "스케줄, 맡긴 일, 기억, 규칙, 볼트", size: 13, action: onManage)
                IconButton(symbol: "magnifyingglass", label: "지난 글 찾기", size: 13) { app.pane.finding.toggle() }
            }
        }
    }
}

// MARK: 작은 창

/// 단축키로 뜨는 작은 창. 쓰던 앱은 앞에 그대로 있고, 다른 곳을 누르거나 Esc 를 치면 사라진다. 쓰던 글은 남는다.
///
/// 창의 크기는 그대로이고 내용만 아래에서 위로 늘어난다. 그래야 입력 칸이 움직이지 않는다. 비어 투명한 곳을 누르면 뒤의 창이 눌린다.
@MainActor
final class QuickPanel: NSPanel {
    @Observable
    final class Shown {
        /// 대화까지 보이는지. 승인할 일이 없으면 보낸 뒤에 펼친다.
        var chat = false
    }

    private let app: AppModel
    private let shown = Shown()
    private let pane = ChatPane()

    init(app: AppModel, onOpenChat: @escaping () -> Void) {
        self.app = app
        super.init(contentRect: NSRect(x: 0, y: 0, width: 660, height: 620), styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        level = .floating
        isFloatingPanel = true
        hidesOnDeactivate = false
        isReleasedWhenClosed = false
        isMovableByWindowBackground = true
        animationBehavior = .utilityWindow
        collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        title = "오픈 피클에게 바로 묻기"
        pane.onCancel = { [weak self] in self?.hide() }
        let content = NSHostingView(rootView: QuickView(app: app, pane: pane, shown: shown, onOpenChat: onOpenChat, onHide: { [weak self] in self?.hide() }))
        content.sizingOptions = []
        contentView = content
    }

    override var canBecomeKey: Bool { true }

    /// 대화가 보이는 채로 이 창을 쓰고 있는지.
    var watching: Bool { isKeyWindow && shown.chat }

    func toggle() { if isVisible { hide() } else { show() } }

    func show() {
        shown.chat = app.chat?.approvals.isEmpty == false
        // 마우스가 있는 화면의 아래쪽 가운데.
        let screen = NSScreen.screens.first { $0.frame.contains(NSEvent.mouseLocation) } ?? NSScreen.main
        if let room = screen?.visibleFrame {
            setFrame(NSRect(x: room.midX - 330, y: room.minY + (room.height * 0.16).rounded(), width: 660, height: min(620, room.height * 0.8)), display: true)
        }
        makeKeyAndOrderFront(nil)
        pane.composer?.focus()
    }

    func hide() { orderOut(nil) }

    override func cancelOperation(_ sender: Any?) { hide() }

    override func resignKey() {
        super.resignKey()
        // 파일을 고르는 창이 뜨면서 초점을 넘긴 것이면 그대로 둔다.
        DispatchQueue.main.async { [self] in if !isKeyWindow, attachedSheet == nil { hide() } }
    }
}

private struct QuickView: View {
    let app: AppModel
    let pane: ChatPane
    let shown: QuickPanel.Shown
    let onOpenChat: () -> Void
    let onHide: () -> Void

    var body: some View {
        VStack(spacing: 0) {
            Spacer(minLength: 0)
            if let chat = app.chat, let files = app.files {
                QuickChat(chat: chat, files: files, pane: pane, shown: shown, onOpenChat: onOpenChat).id(ObjectIdentifier(chat))
            } else {
                Button("먼저 서버에 연결하세요", action: onOpenChat).buttonStyle(WideButton()).fixedSize()
                    .padding(14).background(Color.ink(Ink.canvas), in: .rect(cornerRadius: 24))
            }
        }
        .padding(.horizontal, 20).padding(.bottom, 24)
        .environment(\.textScale, app.textScale)
        .onExitCommand(perform: onHide)
    }
}

struct QuickChat: View {
    let chat: ChatModel
    let files: FileStore
    let pane: ChatPane
    let shown: QuickPanel.Shown
    let onOpenChat: () -> Void
    @State private var drafts: DraftBox

    init(chat: ChatModel, files: FileStore, pane: ChatPane, shown: QuickPanel.Shown, onOpenChat: @escaping () -> Void) {
        (self.chat, self.files, self.pane, self.shown, self.onOpenChat) = (chat, files, pane, shown, onOpenChat)
        _drafts = State(initialValue: DraftBox(chat: chat))
    }

    var body: some View {
        VStack(spacing: 0) {
            if shown.chat {
                HStack {
                    Spacer()
                    IconButton(symbol: "arrow.up.left.and.arrow.down.right", label: "채팅 창에서 보기", size: 11, action: onOpenChat)
                }
                .padding(.horizontal, 10).padding(.top, 6)
                MessageList(chat: chat, files: files, pane: pane).frame(maxHeight: 420)
                Rectangle().fill(Color.ink(Ink.hairline)).frame(height: 1)
            }
            if shown.chat || chat.status.tone != .connected { StatusLine(chat: chat) }
            ChatFooter(chat: chat, drafts: drafts, pane: pane, framed: false, onSent: { shown.chat = true }).padding(6)
        }
        .clipShape(.rect(cornerRadius: 26))
        .background { RoundedRectangle(cornerRadius: 26).fill(Color.ink(Ink.canvas)).shadow(color: .black.opacity(0.22), radius: 18, y: 8) }
        .overlay { RoundedRectangle(cornerRadius: 26).strokeBorder(Color.ink(Ink.hairline)) }
        .onChange(of: chat.approvals.isEmpty) { _, none in if !none { shown.chat = true } }
        .dropDestination(for: URL.self) { urls, _ in
            let dropped = urls.filter(\.isFileURL)
            drafts.add(dropped)
            return !dropped.isEmpty
        }
    }
}
