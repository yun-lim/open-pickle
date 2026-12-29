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
        window = KeyWindow(contentRect: CGRect(origin: .zero, size: size), styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        let files = FileStore(api: chat.api, folder: .temporaryDirectory.appending(path: "op-mac-test-\(UUID().uuidString)"))
        window.contentView = NSHostingView(rootView: ChatView(chat: chat, files: files, pane: pane).environment(\.textScale, scale))
        window.setContentSize(size)
    }

    isolated deinit { window.orderOut(nil) }

    var list: MessageListView { pane.list! }
    var composer: ComposerTextView { pane.composer! }

    /// 바뀐 상태가 화면에 옮겨질 때까지 기다린다.
    func settle(_ seconds: Double = 0.25) async {
        window.contentView?.layoutSubtreeIfNeeded()
        try? await Task.sleep(for: .seconds(seconds))
        window.contentView?.layoutSubtreeIfNeeded()
    }

    /// `ready` 가 될 때까지 기다린다. 느린 기계에서도 같게 길게는 10초까지 본다.
    func until(_ ready: () -> Bool) async { for _ in 0..<200 where !ready() { await settle(0.05) } }

    /// 지금 보이는 글들.
    var texts: [SelectableText] {
        (0..<list.rows.count).compactMap { (list.table.view(atColumn: 0, row: $0, makeIfNecessary: false) as? TextCell)?.text }
    }

    /// 투명한 채로 화면 밖에 놓는다. SwiftUI 의 단추는 놓이지 않은 창에서는 눌리지 않는다. 앞에 있는 앱의 초점은 그대로다.
    func raise() async {
        window.alphaValue = 0
        window.ignoresMouseEvents = true
        window.setFrameOrigin(NSPoint(x: -20_000, y: -20_000))
        window.orderBack(nil)
        await settle()
    }

    /// Tab 으로 고른 SwiftUI 의 단추.
    var heldButton: NSView? { (window.firstResponder as? NSView).flatMap { $0.className.contains("KeyViewProxy") ? $0 : nil } }

    func press(_ characters: String, _ code: UInt16, _ flags: NSEvent.ModifierFlags = []) {
        for type in [NSEvent.EventType.keyDown, .keyUp] {
            guard let event = NSEvent.keyEvent(
                with: type, location: .zero, modifierFlags: flags, timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                context: nil, characters: characters, charactersIgnoringModifiers: characters, isARepeat: false, keyCode: code
            ) else { continue }
            // 앱에서는 NSEvent 의 감시가 먼저 부른다. 감시는 맨 앞의 앱에서만 돈다.
            if type == .keyDown, pane.redirect(event) { continue }
            if type == .keyDown, window.performKeyEquivalent(with: event) { continue }
            window.sendEvent(event)
        }
    }

    /// `point` 는 창의 좌표다.
    func click(_ point: NSPoint) async {
        for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
            guard let event = NSEvent.mouseEvent(
                with: type, location: point, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                context: nil, eventNumber: 0, clickCount: 1, pressure: type == .leftMouseDown ? 1 : 0
            ) else { continue }
            window.sendEvent(event)
            await settle(0.1)
        }
    }

    /// `point` 로 끌어 온 것을 받을 칸. 앞에 있는 것부터, 받겠다고 한 가장 안쪽의 것이다.
    func takesDrags(at point: NSPoint, _ view: NSView) -> NSView? {
        guard !view.isHidden, view.convert(view.bounds, to: nil).contains(point) else { return nil }
        for inside in view.subviews.reversed() { if let found = takesDrags(at: point, inside) { return found } }
        return view.registeredDraggedTypes.isEmpty ? nil : view
    }

    func picture(_ name: String) { OpenPickleTests.picture(window.contentView, name) }
}

/// 초점을 옮기는 시험은 한 번에 하나만 한다. 함께 돌면 SwiftUI 가 다른 창의 초점을 놓친다.
struct FocusTrait: TestTrait, TestScoping {
    private actor Turn {
        private var taken = false
        private var waiting: [CheckedContinuation<Void, Never>] = []

        func take() async {
            if taken { await withCheckedContinuation { waiting.append($0) } } else { taken = true }
        }

        func leave() { if waiting.isEmpty { taken = false } else { waiting.removeFirst().resume() } }
    }

    private static let turn = Turn()

    func provideScope(for test: Test, testCase: Test.Case?, performing function: @Sendable () async throws -> Void) async throws {
        await Self.turn.take()
        let result = await Result { try await function() }
        await Self.turn.leave()
        try result.get()
    }
}

extension Trait where Self == FocusTrait {
    static var focus: FocusTrait { FocusTrait() }
}

private extension Result where Failure == Error {
    init(_ body: () async throws -> Success) async { do { self = .success(try await body()) } catch { self = .failure(error) } }
}

@MainActor
func picture(_ view: NSView?, _ name: String) {
    guard let folder = ProcessInfo.processInfo.environment["OPEN_PICKLE_PICTURES"], let view,
          let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return }
    view.cacheDisplay(in: view.bounds, to: bitmap)
    try? FileManager.default.createDirectory(atPath: folder, withIntermediateDirectories: true)
    try? bitmap.representation(using: .png, properties: [:])?.write(to: URL(filePath: folder).appending(path: "\(name).png"))
}

/// 띄우지 않아도 앞에 있는 창처럼 군다. 뒤에 있는 창의 첫 클릭은 창을 앞으로 가져오기만 한다.
private final class KeyWindow: NSWindow {
    override var isKeyWindow: Bool { true }
    override var isMainWindow: Bool { true }
    /// 아무도 받지 않은 키로 소리를 내지 않는다.
    override func noResponder(for eventSelector: Selector) {}
}

/// 끌어 온 것.
final class Drag: NSObject, NSDraggingInfo {
    private let board: NSPasteboard
    private let window: NSWindow
    private let point: NSPoint

    init(_ board: NSPasteboard, _ window: NSWindow, _ point: NSPoint) { (self.board, self.window, self.point) = (board, window, point) }

    var draggingPasteboard: NSPasteboard { board }
    var draggingDestinationWindow: NSWindow? { window }
    var draggingLocation: NSPoint { point }
    var draggingSourceOperationMask: NSDragOperation { .copy }
    var draggedImageLocation: NSPoint { point }
    var draggedImage: NSImage? { nil }
    var draggingSource: Any? { nil }
    var draggingSequenceNumber: Int { 1 }
    var draggingFormation = NSDraggingFormation.default
    var animatesToDestination = false
    var numberOfValidItemsForDrop = 1
    var springLoadingHighlight: NSSpringLoadingHighlight { .none }
    func slideDraggedImage(to screenPoint: NSPoint) {}
    func resetSpringLoading() {}
    func enumerateDraggingItems(
        options: NSDraggingItemEnumerationOptions, for view: NSView?, classes: [AnyClass], searchOptions: [NSPasteboard.ReadingOptionKey: Any],
        using block: @escaping (NSDraggingItem, Int, UnsafeMutablePointer<ObjCBool>) -> Void
    ) {}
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
