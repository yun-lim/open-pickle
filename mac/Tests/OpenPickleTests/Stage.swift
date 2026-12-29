import AppKit
import SwiftUI
import Testing
@testable import OpenPickle
@testable import OpenPickleKit

/// 화면을 띄우지 않고 창 하나를 그려 본다. `OPEN_PICKLE_PICTURES` 에 폴더를 주면 그린 그림을 PNG 로 둔다.
@MainActor
final class Stage {
    let window: NSWindow
    let chat: ChatModel
    let pane = ChatPane()

    init(chat: ChatModel, size: CGSize = CGSize(width: 760, height: 820), dark: Bool = false, scale: CGFloat = 1) {
        NSApplication.shared.setActivationPolicy(.prohibited)
        self.chat = chat
        window = NSWindow(contentRect: CGRect(origin: .zero, size: size), styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        let files = FileStore(api: chat.api, folder: .temporaryDirectory.appending(path: "op-mac-test-\(UUID().uuidString)"))
        window.contentView = NSHostingView(rootView: ChatView(chat: chat, files: files, pane: pane).environment(\.textScale, scale))
        window.setContentSize(size)
    }

    var list: MessageListView { pane.list! }
    var composer: ComposerTextView { pane.composer! }

    /// 바뀐 상태가 화면에 옮겨질 때까지 기다린다.
    func settle(_ seconds: Double = 0.25) async {
        window.contentView?.layoutSubtreeIfNeeded()
        try? await Task.sleep(for: .seconds(seconds))
        window.contentView?.layoutSubtreeIfNeeded()
    }

    /// 지금 보이는 글들.
    var texts: [SelectableText] {
        (0..<list.rows.count).compactMap { (list.table.view(atColumn: 0, row: $0, makeIfNecessary: false) as? TextCell)?.text }
    }

    func picture(_ name: String) {
        guard let folder = ProcessInfo.processInfo.environment["OPEN_PICKLE_PICTURES"], let view = window.contentView,
              let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return }
        view.cacheDisplay(in: view.bounds, to: bitmap)
        try? FileManager.default.createDirectory(atPath: folder, withIntermediateDirectories: true)
        try? bitmap.representation(using: .png, properties: [:])?.write(to: URL(filePath: folder).appending(path: "\(name).png"))
    }
}

extension SelectableText {
    /// 모든 글자가 이 칸 안에 그려지는지.
    var drawsAll: Bool {
        guard let layoutManager, let textContainer, let textStorage else { return false }
        let glyphs = layoutManager.glyphRange(for: textContainer)
        return layoutManager.characterRange(forGlyphRange: glyphs, actualGlyphRange: nil).length == textStorage.length
            && layoutManager.usedRect(for: textContainer).maxY <= bounds.height + 1
    }
}
