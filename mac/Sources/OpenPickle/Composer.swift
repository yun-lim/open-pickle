import AppKit
import OpenPickleKit
import SwiftUI

/// 글을 쓰는 칸. Return 은 보내고, ⇧Return 과 ⌥Return 은 줄을 바꾼다.
final class ComposerTextView: NSTextView {
    /// 보냈으면 true. 보내지 못했으면 쓰던 글을 그대로 둔다.
    var onSend: (String) -> Bool = { _ in false }
    var onChange: () -> Void = {}
    var onFiles: ([URL]) -> Void = { _ in }
    var onPicture: (Data) -> Void = { _ in }
    var onCancel: () -> Void = {}
    private var shifted = false
    private var kept: NSTextStorage?

    static func make() -> ComposerTextView {
        let storage = NSTextStorage()
        let layout = NSLayoutManager()
        let container = NSTextContainer(size: CGSize(width: 0, height: CGFloat.greatestFiniteMagnitude))
        container.lineFragmentPadding = 0
        container.widthTracksTextView = true
        layout.addTextContainer(container)
        storage.addLayoutManager(layout)
        let view = ComposerTextView(frame: .zero, textContainer: container)
        view.kept = storage
        view.isRichText = false
        view.importsGraphics = false
        view.allowsUndo = true
        view.drawsBackground = false
        view.textColor = Ink.primary
        view.insertionPointColor = Ink.primary
        view.isVerticallyResizable = true
        view.autoresizingMask = [.width]
        view.maxSize = CGSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        view.isAutomaticQuoteSubstitutionEnabled = false
        view.isAutomaticDashSubstitutionEnabled = false
        view.setAccessibilityLabel("오픈 피클에게 메시지")
        view.registerForDraggedTypes([.fileURL])
        return view
    }

    func scale(_ scale: CGFloat) {
        let face = Typeface.user.scaled(scale)
        guard font != face.font else { return }
        font = face.font
        defaultParagraphStyle = face.paragraph()
        typingAttributes = [.font: face.font, .foregroundColor: Ink.primary, .paragraphStyle: face.paragraph(), .baselineOffset: face.lift]
        textStorage?.setAttributes(typingAttributes, range: NSRange(location: 0, length: textStorage?.length ?? 0))
    }

    func height(width: CGFloat, lines: Int, scale: CGFloat) -> CGFloat {
        guard let container = textContainer, let layout = layoutManager else { return 0 }
        if abs(frame.width - width) > 0.5 { setFrameSize(CGSize(width: width, height: frame.height)) }
        layout.ensureLayout(for: container)
        let line = Typeface.user.scaled(scale).line
        return min(max(layout.usedRect(for: container).height.rounded(.up), line), line * CGFloat(lines))
    }

    func focus() { window?.makeFirstResponder(self) }

    /// 키보드로 단추를 고르게 설정한 맥에서는 창을 처음 띄울 때 첫 단추가 초점을 가져간다.
    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        window?.initialFirstResponder = self
    }

    /// 답을 읽다가 글자를 치면 여기에 쓴다.
    func take(_ event: NSEvent) -> Bool {
        guard event.modifierFlags.isDisjoint(with: [.command, .control]), let typed = event.characters?.unicodeScalars.first,
              typed.value >= 0x20, typed.value != 0x7F, !(0xF700...0xF8FF).contains(typed.value) else { return false }
        focus()
        keyDown(with: event)
        return true
    }

    override func keyDown(with event: NSEvent) {
        shifted = event.modifierFlags.contains(.shift)
        super.keyDown(with: event)
        shifted = false
    }

    /// 한글을 조합하던 중에 Return 을 누르면 입력기가 글자를 다 적은 뒤에 이 명령을 보낸다. 그래서 여기서 읽은 글에는 마지막 글자가 있다.
    override func doCommand(by selector: Selector) {
        switch selector {
        case #selector(insertNewline(_:)): if shifted { insertNewlineIgnoringFieldEditor(nil) } else { submit() }
        case #selector(insertTab(_:)): window?.selectNextKeyView(self)
        case #selector(insertBacktab(_:)): window?.selectPreviousKeyView(self)
        case #selector(cancelOperation(_:)), #selector(complete(_:)): onCancel()
        default: super.doCommand(by: selector)
        }
    }

    func submit() {
        // 단추로 보내면 조합이 끝나지 않았을 수 있다. 적힌 그대로 끝낸다.
        if hasMarkedText() { unmarkText() }
        // 입력기가 조합하던 글자를 잊지 않으면 비운 칸에 그 글자를 다시 적는다.
        inputContext?.discardMarkedText()
        guard onSend(string) else { return }
        clear()
    }

    func clear() {
        string = ""
        undoManager?.removeAllActions(withTarget: textStorage as Any)
        didChangeText()
    }

    override func didChangeText() {
        super.didChangeText()
        onChange()
    }

    override func setMarkedText(_ string: Any, selectedRange: NSRange, replacementRange: NSRange) {
        super.setMarkedText(string, selectedRange: selectedRange, replacementRange: replacementRange)
        onChange()
    }

    // MARK: 파일과 그림

    override var readablePasteboardTypes: [NSPasteboard.PasteboardType] { [.string, .fileURL, .png, .tiff] }

    override func paste(_ sender: Any?) { if !attach(from: .general) { pasteAsPlainText(sender) } }

    /// 파일이나 그림이면 붙이고 true.
    func attach(from board: NSPasteboard) -> Bool {
        if let urls = board.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL], !urls.isEmpty {
            onFiles(urls)
            return true
        }
        // 웹이나 표에서 복사하면 글과 그림이 함께 온다. 글이 있으면 글을 붙인다.
        guard board.string(forType: .string) == nil, let picture = board.data(forType: .png) ?? board.data(forType: .tiff) else { return false }
        onPicture(picture)
        return true
    }

    override func draggingEntered(_ sender: any NSDraggingInfo) -> NSDragOperation { brings(sender) ? .copy : super.draggingEntered(sender) }
    override func draggingUpdated(_ sender: any NSDraggingInfo) -> NSDragOperation { brings(sender) ? .copy : super.draggingUpdated(sender) }
    /// NSTextView 에 맡기면 파일은 놓지 못하게 한다.
    override func prepareForDragOperation(_ sender: any NSDraggingInfo) -> Bool { brings(sender) || super.prepareForDragOperation(sender) }
    override func performDragOperation(_ sender: any NSDraggingInfo) -> Bool {
        brings(sender) ? attach(from: sender.draggingPasteboard) : super.performDragOperation(sender)
    }

    private func brings(_ files: any NSDraggingInfo) -> Bool { files.draggingPasteboard.types?.contains(.fileURL) == true }
}

struct ComposerText: NSViewRepresentable {
    let pane: ChatPane
    let revision: Int
    let setUp: (ComposerTextView) -> Void
    @Environment(\.textScale) private var scale

    func makeNSView(context: Context) -> NSScrollView {
        let text = ComposerTextView.make()
        let scroll = NSScrollView()
        scroll.documentView = text
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.scrollerStyle = .overlay
        pane.composer = text
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        guard let text = scroll.documentView as? ComposerTextView else { return }
        text.scale(scale)
        setUp(text)
    }

    func sizeThatFits(_ proposal: ProposedViewSize, nsView scroll: NSScrollView, context: Context) -> CGSize? {
        guard let text = scroll.documentView as? ComposerTextView, let width = proposal.width, width.isFinite, width > 0 else { return nil }
        return CGSize(width: width, height: text.height(width: width, lines: 8, scale: scale))
    }
}

struct Composer: View {
    let chat: ChatModel
    let drafts: DraftBox
    let pane: ChatPane
    /// 작은 창에서는 창이 곧 입력 칸의 테두리다.
    var framed = true
    var onSent: () -> Void = {}

    @State private var revision = 0
    @State private var empty = true

    private var canSend: Bool { !chat.sending && drafts.ready && (!empty || !drafts.files.isEmpty) }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if !drafts.files.isEmpty { DraftStrip(drafts: drafts).padding(.horizontal, 12).padding(.top, 10) }
            HStack(alignment: .bottom, spacing: 4) {
                IconButton(symbol: "plus", label: "파일 첨부", action: pick)
                ComposerText(pane: pane, revision: revision, setUp: setUp)
                    .overlay(alignment: .topLeading) {
                        if empty { Text("오픈 피클에게 메시지").type(.user, Ink.tertiary).padding(.top, 2).allowsHitTesting(false).accessibilityHidden(true) }
                    }
                    .padding(.vertical, 5)
                Button { pane.composer?.submit() } label: {
                    Image(systemName: "arrow.up").font(.system(size: 13, weight: .bold))
                        .foregroundStyle(Color.ink(canSend ? Ink.onCta : Ink.tertiary))
                        .frame(width: 28, height: 28).background(Color.ink(canSend ? Ink.cta : Ink.sendOff), in: .circle)
                }
                .buttonStyle(.plain).disabled(!canSend).padding(1).accessibilityLabel(chat.sending ? "전송 중" : "전송")
            }
            .padding(.horizontal, 8).padding(.vertical, 6)
        }
        .background {
            if framed { RoundedRectangle(cornerRadius: 21).fill(Color.ink(Ink.card)).shadow(color: .black.opacity(0.06), radius: 8, y: 2) }
        }
        .overlay { if framed { RoundedRectangle(cornerRadius: 21).strokeBorder(Color.ink(Ink.hairline)) } }
    }

    private func setUp(_ text: ComposerTextView) {
        text.onChange = { [weak text] in
            empty = text?.string.isEmpty ?? true
            revision += 1
        }
        text.onSend = { said in
            guard drafts.ready, chat.send(said, files: drafts.uploaded) else { return false }
            drafts.clear()
            onSent()
            return true
        }
        text.onFiles = { drafts.add($0) }
        text.onPicture = { drafts.add(picture: $0) }
        text.onCancel = { [weak pane] in pane?.cancel() }
    }

    private func pick() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        guard let window = pane.composer?.window else { return }
        panel.beginSheetModal(for: window) { if $0 == .OK { drafts.add(panel.urls) } }
    }
}
