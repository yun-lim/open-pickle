import AppKit
import OpenPickleKit

/// 글 하나를 그릴 모양. 색은 밝고 어두운 화면에 따라 그릴 때 정해지므로 크기가 바뀔 때만 다시 만든다.
@MainActor
enum ReplyText {
    static func answer(_ text: String, arriving: Bool, width: CGFloat, scale: CGFloat) -> NSAttributedString {
        let out = NSMutableAttributedString()
        for (index, block) in parseReplyBlocks(text, arriving: arriving).enumerated() {
            let heading = if case .prose(let spans) = block { spans.first?.style == .heading } else { false }
            if index > 0 { out.append(space((heading ? 18 : 12) * scale)) }
            switch block {
            case .prose(let spans): out.append(prose(spans, ink: Ink.primary, scale: scale))
            case .quote(let spans):
                let bar = NSTextBlock()
                bar.setWidth(2, type: .absoluteValueType, for: .border, edge: .minX)
                bar.setBorderColor(Ink.minor, for: .minX)
                bar.setWidth(10, type: .absoluteValueType, for: .padding, edge: .minX)
                bar.setContentWidth(width - 12, type: .absoluteValueType)
                out.append(prose(spans, ink: Ink.secondary, scale: scale).inside([bar]))
            case .code(let code):
                let face = Typeface.code.scaled(scale)
                let style = face.paragraph()
                style.lineBreakMode = .byCharWrapping
                let lines = NSAttributedString(string: code, attributes: [
                    .font: face.font, .foregroundColor: Ink.primary, .paragraphStyle: style, .baselineOffset: face.lift,
                ])
                let back = CodeBlock()
                back.setContentWidth(width - 24, type: .absoluteValueType)
                out.append(lines.inside([back]))
            case .table(let rows): out.append(table(rows, width: width, scale: scale))
            case .rule:
                let line = NSTextBlock()
                line.setWidth(1, type: .absoluteValueType, for: .border, edge: .minY)
                line.setBorderColor(Ink.hairline, for: .minY)
                line.setContentWidth(width, type: .absoluteValueType)
                out.append(space(1, end: "").inside([line]))
            }
            out.append(NSAttributedString(string: "\n", attributes: out.length > 0 ? out.attributes(at: out.length - 1, effectiveRange: nil) : [:]))
        }
        // 마지막 줄바꿈은 빈 줄 하나로 보인다.
        if out.length > 0 { out.deleteCharacters(in: NSRange(location: out.length - 1, length: 1)) }
        return out
    }

    static func plain(_ text: String, _ face: Typeface, _ ink: NSColor, scale: CGFloat, centered: Bool = false) -> NSAttributedString {
        let face = face.scaled(scale)
        let style = face.paragraph()
        if centered { style.alignment = .center }
        return NSAttributedString(string: text, attributes: [
            .font: face.font, .foregroundColor: ink, .paragraphStyle: style, .baselineOffset: face.lift,
        ])
    }

    private static func space(_ height: CGFloat, end: String = "\n") -> NSAttributedString {
        let style = NSMutableParagraphStyle()
        style.minimumLineHeight = height
        style.maximumLineHeight = height
        return NSAttributedString(string: end.isEmpty ? " " : end, attributes: [.font: NSFont.systemFont(ofSize: 1), .paragraphStyle: style])
    }

    private static func prose(_ spans: [ReplySpan], ink: NSColor, scale: CGFloat) -> NSAttributedString {
        let out = NSMutableAttributedString()
        for paragraph in replyParagraphs(spans) {
            if out.length > 0 { out.append(NSAttributedString(string: "\n", attributes: out.attributes(at: out.length - 1, effectiveRange: nil))) }
            if paragraph.gap >= 12 { out.append(space(CGFloat(paragraph.gap) * scale)) }
            let face = (paragraph.isHeading ? Typeface.heading : .body).scaled(scale)
            let indent = paragraph.marker.isEmpty ? 0 : (paragraph.marker as NSString).size(withAttributes: [.font: face.font]).width
            let first = face.paragraph()
            first.headIndent = indent
            first.paragraphSpacingBefore = paragraph.gap < 12 && out.length > 0 ? CGFloat(paragraph.gap) * scale : 0
            let next = first.mutableCopy() as! NSMutableParagraphStyle
            next.paragraphSpacingBefore = 0
            let start = out.length
            for span in paragraph.spans { out.append(words(span, face, ink)) }
            let whole = NSRange(location: start, length: out.length - start)
            out.addAttribute(.paragraphStyle, value: next, range: whole)
            let opening = (out.string as NSString).paragraphRange(for: NSRange(location: start, length: 0))
            out.addAttribute(.paragraphStyle, value: first, range: NSIntersectionRange(opening, whole))
        }
        return out
    }

    private static func words(_ span: ReplySpan, _ face: Typeface, _ ink: NSColor) -> NSAttributedString {
        let bold = span.strong || span.style == .bold
        var font = bold ? face.weight(.bold).font : face.font
        if span.style == .code { font = .monospacedSystemFont(ofSize: face.size - 1, weight: bold ? .bold : .regular) }
        var attributes: [NSAttributedString.Key: Any] = [.font: font, .foregroundColor: ink, .baselineOffset: face.lift]
        if let url = span.url {
            attributes[.link] = url
            attributes[.toolTip] = url.absoluteString
        }
        return NSAttributedString(string: span.text, attributes: attributes)
    }

    private static func table(_ rows: [[[ReplySpan]]], width: CGFloat, scale: CGFloat) -> NSAttributedString {
        let face = Typeface.detail.scaled(scale)
        let edge: CGFloat = 12
        func widest(_ texts: [Substring]) -> Double {
            texts.map { Double(($0 as NSString).size(withAttributes: [.font: face.weight(.semibold).font]).width.rounded(.up) + edge) }.max() ?? 0
        }
        let columns = rows[0].indices.map { column in rows.map { $0[column].text } }
        let lines = columns.map { widest($0.flatMap { $0.split(separator: "\n") }) }
        let available = min(Double(width), max(lines.reduce(0, +) * 1.4, Double(width) * 0.5))
        var widths = columnWidths(
            words: columns.map { widest($0.flatMap { $0.split(whereSeparator: \.isWhitespace) }) }, lines: lines, available: available
        )
        let total = widths.reduce(0, +)
        if total > available { widths = widths.map { $0 * available / total } }

        let table = NSTextTable()
        table.numberOfColumns = columns.count
        table.layoutAlgorithm = .fixedLayoutAlgorithm
        table.collapsesBorders = true
        table.hidesEmptyCells = false
        table.setContentWidth(available, type: .absoluteValueType)
        let out = NSMutableAttributedString()
        for (number, row) in rows.enumerated() {
            for (column, cell) in row.enumerated() {
                let block = NSTextTableBlock(table: table, startingRow: number, rowSpan: 1, startingColumn: column, columnSpan: 1)
                block.setContentWidth(widths[column] - edge, type: .absoluteValueType)
                block.setWidth(7 * scale, type: .absoluteValueType, for: .padding, edge: .minY)
                block.setWidth(7 * scale, type: .absoluteValueType, for: .padding, edge: .maxY)
                block.setWidth(edge, type: .absoluteValueType, for: .padding, edge: .maxX)
                if number < rows.count - 1 {
                    block.setWidth(1, type: .absoluteValueType, for: .border, edge: .maxY)
                    block.setBorderColor(Ink.hairline, for: .maxY)
                }
                let style = face.paragraph()
                style.textBlocks = [block]
                let text = NSMutableAttributedString()
                for span in cell { text.append(words(span, number == 0 ? face.weight(.semibold) : face, number == 0 ? Ink.secondary : Ink.primary)) }
                text.append(NSAttributedString(string: "\n", attributes: [.font: face.font, .baselineOffset: face.lift]))
                text.addAttribute(.paragraphStyle, value: style, range: NSRange(location: 0, length: text.length))
                out.append(text)
            }
        }
        // 표의 마지막 줄바꿈은 부르는 쪽이 붙인다.
        out.deleteCharacters(in: NSRange(location: out.length - 1, length: 1))
        return out
    }

    /// 고른 부분을 글로 복사한다. 표는 칸 사이가 탭, 줄 사이가 줄바꿈이다.
    static func copied(_ text: NSAttributedString) -> String {
        var out = ""
        let whole = text.string as NSString
        whole.enumerateSubstrings(in: NSRange(location: 0, length: whole.length), options: [.byParagraphs, .substringNotRequired]) { _, range, enclosing, _ in
            out += whole.substring(with: range)
            guard enclosing.length > range.length else { return }
            let style = text.attribute(.paragraphStyle, at: range.location, effectiveRange: nil) as? NSParagraphStyle
            let cell = style?.textBlocks.last as? NSTextTableBlock
            out += cell.map { $0.startingColumn < $0.table.numberOfColumns - 1 } == true ? "\t" : "\n"
        }
        return out
    }
}

/// 여러 줄 코드의 바탕. 모서리가 둥글다.
private final class CodeBlock: NSTextBlock {
    override init() {
        super.init()
        for edge in [NSRectEdge.minX, .maxX] { setWidth(12, type: .absoluteValueType, for: .padding, edge: edge) }
        for edge in [NSRectEdge.minY, .maxY] { setWidth(10, type: .absoluteValueType, for: .padding, edge: edge) }
    }

    required init?(coder: NSCoder) { super.init(coder: coder) }

    override func drawBackground(withFrame frame: NSRect, in view: NSView?, characterRange: NSRange, layoutManager: NSLayoutManager) {
        Ink.subtle.setFill()
        NSBezierPath(roundedRect: frame, xRadius: 10, yRadius: 10).fill()
    }
}

extension NSAttributedString {
    fileprivate func inside(_ blocks: [NSTextBlock]) -> NSAttributedString {
        let out = NSMutableAttributedString(attributedString: self)
        out.enumerateAttribute(.paragraphStyle, in: NSRange(location: 0, length: length)) { value, range, _ in
            let style = (value as? NSParagraphStyle)?.mutableCopy() as? NSMutableParagraphStyle ?? NSMutableParagraphStyle()
            style.textBlocks = blocks
            out.addAttribute(.paragraphStyle, value: style, range: range)
        }
        return out
    }
}

/// 글의 크기를 잰다. 그릴 때와 같은 방법(TextKit 1)으로 재야 끝이 잘리지 않는다.
@MainActor
final class TextRuler {
    private let storage = NSTextStorage()
    private let layout = NSLayoutManager()
    private let container = NSTextContainer(size: .zero)

    init() {
        container.lineFragmentPadding = 0
        layout.addTextContainer(container)
        storage.addLayoutManager(layout)
    }

    func size(_ text: NSAttributedString, width: CGFloat) -> CGSize {
        container.size = CGSize(width: width, height: .greatestFiniteMagnitude)
        storage.setAttributedString(text)
        return layout.usedSize(container)
    }
}

extension NSLayoutManager {
    @MainActor
    fileprivate func usedSize(_ container: NSTextContainer) -> CGSize {
        ensureLayout(for: container)
        var used = usedRect(for: container)
        // 글이 표나 코드로 끝나면 그 아래의 여백은 글자 자리에 들지 않는다.
        if let storage = textStorage, storage.length > 0 {
            let style = storage.attribute(.paragraphStyle, at: storage.length - 1, effectiveRange: nil) as? NSParagraphStyle
            for block in style?.textBlocks ?? [] {
                let glyphs = glyphRange(forCharacterRange: NSRange(location: storage.length - 1, length: 1), actualCharacterRange: nil)
                used = used.union(boundsRect(for: block, glyphRange: glyphs))
            }
        }
        return CGSize(width: used.maxX.rounded(.up), height: used.maxY.rounded(.up))
    }
}

/// 마우스로 골라 복사할 수 있는 글.
final class SelectableText: NSTextView {
    var onReply: (() -> Void)?
    /// 글을 고른 채 글자를 치면 입력 칸에 쓴다.
    var onType: ((NSEvent) -> Bool)?

    static func make() -> SelectableText {
        let storage = NSTextStorage()
        let layout = NSLayoutManager()
        let container = NSTextContainer(size: CGSize(width: 0, height: CGFloat.greatestFiniteMagnitude))
        container.lineFragmentPadding = 0
        container.widthTracksTextView = true
        layout.addTextContainer(container)
        storage.addLayoutManager(layout)
        let view = SelectableText(frame: .zero, textContainer: container)
        // 창이 없어도 함께 살아 있게 NSTextView 가 붙드는 저장소를 이어 둔다.
        view.kept = storage
        view.isEditable = false
        view.isSelectable = true
        view.drawsBackground = false
        view.textContainerInset = .zero
        view.isVerticallyResizable = false
        view.isHorizontallyResizable = false
        view.linkTextAttributes = [.underlineStyle: NSUnderlineStyle.single.rawValue, .cursor: NSCursor.pointingHand]
        view.setAccessibilityRole(.staticText)
        return view
    }

    private var kept: NSTextStorage?
    private var resizing = false

    /// NSTextView 는 크기가 바뀔 때마다 자기가 보이게 목록을 옮긴다. 그대로 두면 읽던 자리가 움직인다.
    override func setFrameSize(_ size: NSSize) {
        // 안에서 한 번 더 불린다.
        let already = resizing
        resizing = true
        super.setFrameSize(size)
        resizing = already
    }

    override func scrollToVisible(_ rect: NSRect) -> Bool { !resizing && super.scrollToVisible(rect) }

    func show(_ text: NSAttributedString) {
        guard let storage = textStorage, !storage.isEqual(to: text) else { return }
        // 답이 이어 나오는 동안에도 골라 둔 부분을 지킨다.
        let selected = selectedRange()
        storage.setAttributedString(text)
        if selected.length > 0, selected.upperBound <= text.length { setSelectedRange(selected) }
    }

    override func resignFirstResponder() -> Bool {
        let resigned = super.resignFirstResponder()
        if resigned { setSelectedRange(NSRange(location: 0, length: 0)) }
        return resigned
    }

    override func keyDown(with event: NSEvent) { if onType?(event) != true { super.keyDown(with: event) } }

    override func writeSelection(to pasteboard: NSPasteboard, type: NSPasteboard.PasteboardType) -> Bool {
        guard type == .string, let text = textStorage?.attributedSubstring(from: selectedRange()) else {
            return super.writeSelection(to: pasteboard, type: type)
        }
        return pasteboard.setString(ReplyText.copied(text), forType: .string)
    }

    override func menu(for event: NSEvent) -> NSMenu? {
        let menu = NSMenu()
        if selectedRange().length > 0 { menu.addItem(withTitle: "복사", action: #selector(copy(_:)), keyEquivalent: "") }
        menu.addItem(withTitle: "모두 복사", action: #selector(copyAll), keyEquivalent: "").target = self
        if onReply != nil { menu.addItem(withTitle: "답장", action: #selector(reply), keyEquivalent: "").target = self }
        return menu
    }

    @objc private func copyAll() {
        guard let storage = textStorage else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(ReplyText.copied(storage), forType: .string)
    }

    @objc private func reply() { onReply?() }

    override func clicked(onLink link: Any, at charIndex: Int) {
        guard let url = link as? URL, ["http", "https"].contains(url.scheme?.lowercased()) else { return }
        NSWorkspace.shared.open(url)
    }
}
