import Foundation

public enum ReplyStyle: Sendable { case plain, heading, bold, code, link }

/// `strong` 은 굵은 글이나 제목 안에 있는 링크와 코드다.
public struct ReplySpan: Equatable, Sendable {
    public var text: String
    public var style = ReplyStyle.plain
    public var url: URL?
    public var strong = false

    init(_ text: String, _ style: ReplyStyle = .plain, url: URL? = nil, strong: Bool = false) {
        (self.text, self.style, self.url, self.strong) = (text, style, url, strong)
    }
}

/// 답을 위에서부터 그릴 조각. 표의 첫 줄은 제목이다. `code` 는 여러 줄로 적은 코드다.
public enum ReplyBlock: Equatable, Sendable {
    case prose([ReplySpan])
    case code(String)
    case quote([ReplySpan])
    case table([[[ReplySpan]]])
    case rule
}

extension [ReplySpan] {
    public var text: String { map(\.text).joined() }
}

struct Pattern: @unchecked Sendable {
    let regex: NSRegularExpression

    init(_ pattern: String, _ options: NSRegularExpression.Options = []) { regex = try! NSRegularExpression(pattern: pattern, options: options) }

    func all(_ text: String) -> [Match] {
        let whole = text as NSString
        return regex.matches(in: text, range: NSRange(location: 0, length: whole.length)).map { Match(text: whole, result: $0) }
    }

    func first(_ text: String) -> Match? {
        let whole = text as NSString
        return regex.firstMatch(in: text, range: NSRange(location: 0, length: whole.length)).map { Match(text: whole, result: $0) }
    }

    func found(in text: String) -> Bool { first(text) != nil }

    func replacing(_ text: String, with template: String) -> String {
        regex.stringByReplacingMatches(in: text, range: NSRange(location: 0, length: (text as NSString).length), withTemplate: template)
    }

    struct Match {
        let text: NSString
        let result: NSTextCheckingResult
        var range: NSRange { result.range }
        var value: String { text.substring(with: range) }
        subscript(_ group: Int) -> String? {
            let range = result.range(at: group)
            return range.location == NSNotFound ? nil : text.substring(with: range)
        }
    }
}

/// 답에서 링크로 여는 곳. 서버가 읽은 주소인지 볼 때 쓰는 식(server/app/tools/addresses.py)과 같아야 한다.
private let link = #"\[([^\[\]\n]{1,240})\]\((https?://[^\s()<>]+)\)"#
private let bareAddress = #"https?://[^\s<>"`|\\*\[\]]+"#
private let codeSpan = #"`([^`\n]+)`"#
private let particle = Pattern(#"(?:'|(?<=[A-Za-z0-9]))(?:에서(?:는|도)?|에(?:는|도)?|은|는|을|를|이|가|으?로(?:는|도)?|와|과|의|도|만|까지|부터|이?라고|입니다|이에요|예요|이고|이며)$"#)
private let marks = CharacterSet(charactersIn: ".,;:!?'")
private let inlineMarkup = Pattern("\(link)|\(bareAddress)|\(codeSpan)|" + #"(?<!\*)(?!(?<=[\p{L}\p{N}])\*{1,99}@)\*{2,3}(?!\*)"#, .caseInsensitive)
private let boldName = Pattern(#"\*{2,3}([^*]+)\*{2,3}"#)
private let loneStar = Pattern(#"(?<!\*)\*(?!\*)"#)
private let heading = Pattern(#"^#{1,6}\s+"#)
private let headingMark = Pattern(#"^#{1,6}[\s*]*$"#)
private let bullet = Pattern(#"^(\s*)[-*]\s+"#)
private let tableRule = Pattern(#"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$"#)
private let rule = Pattern(#"^\s*(-{3,}|\*{3,}|_{3,})\s*$"#)
private let quoteMark = Pattern(#"^\s{0,3}(>\s?)+"#)
private let cellBreak = Pattern(#"<br\s*/?>"#, .caseInsensitive)
private let columnEdge = Pattern(#"(?<!\\)\|"#)
private let lastEdge = Pattern(#"(?<!\\)\|$"#)

private func isFence(_ line: String) -> Bool { line.trimmingPrefix(while: \.isWhitespace).hasPrefix("```") }

extension String {
    var allLines: [String] { replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n").components(separatedBy: "\n") }
}

/// `arriving` 은 답이 아직 오는 중인지. 그동안은 답의 마지막 줄에서 닫히지 않은 ** 와 글이 아직 없는 제목 표시를 감춘다.
public func parseReplyBlocks(_ text: String, arriving: Bool = false) -> [ReplyBlock] {
    var lines = text.allLines
    if arriving, headingMark.found(in: lines.last!) { lines[lines.count - 1] = "" }
    var blocks: [ReplyBlock] = []
    var prose: [String] = []
    func flush(open: Bool = false) {
        let body = prose.drop(while: \.isBlank).reversed().drop(while: \.isBlank).reversed()
        if !body.isEmpty { blocks.append(.prose(parseAssistantReply(body.joined(separator: "\n"), arriving: open))) }
        prose = []
    }
    var at = 0
    while at < lines.count {
        let line = lines[at]
        let next = at + 1 < lines.count ? lines[at + 1] : nil
        if isFence(line) {
            flush()
            let body = lines[(at + 1)...].prefix { !isFence($0) }
            if !body.allSatisfy(\.isBlank) { blocks.append(.code(body.joined(separator: "\n"))) }
            at += body.count + 1
        } else if quoteMark.found(in: line) {
            flush()
            let body = lines[at...].prefix(while: quoteMark.found)
            let said = body.map { quoteMark.replacing($0, with: "") }.joined(separator: "\n").trimmingCharacters(in: ["\n"])
            at += body.count - 1
            if !said.isBlank { blocks.append(.quote(parseAssistantReply(said, arriving: arriving && at == lines.count - 1))) }
        } else if line.contains("|"), let next, next.contains("|"), tableRule.found(in: next), cells(line).count == cells(next).count {
            flush()
            let body = lines[(at + 2)...].prefix { $0.contains("|") }
            let width = cells(line).count
            at += 1 + body.count
            let open = arriving && at == lines.count - 1
            blocks.append(.table(([line] + body).enumerated().map { index, row in
                fit(cells(row), width).map { parseAssistantReply($0, arriving: open && index == body.count) }
            }))
        } else if rule.found(in: line) {
            flush()
            blocks.append(.rule)
        } else {
            prose.append(line)
        }
        at += 1
    }
    flush(open: arriving && !lines.last!.isBlank)
    return blocks
}

private func cells(_ row: String) -> [String] {
    var row = row.trimmingCharacters(in: .whitespaces)
    if row.hasPrefix("|") { row.removeFirst() }
    row = lastEdge.replacing(row, with: "")
    let whole = row as NSString
    var parts: [String] = []
    var from = 0
    for edge in columnEdge.all(row) {
        parts.append(whole.substring(with: NSRange(location: from, length: edge.range.location - from)))
        from = edge.range.upperBound
    }
    parts.append(whole.substring(from: from))
    return parts.map { cellBreak.replacing($0.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: "\\|", with: "|"), with: "\n") }
}

/// 모델이 칸을 빠뜨리거나 더 적어도 내용을 버리지 않는다.
private func fit(_ row: [String], _ width: Int) -> [String] {
    row.count <= width ? row + Array(repeating: "", count: width - row.count)
        : row.prefix(width - 1) + [row[(width - 1)...].joined(separator: " | ")]
}

/// 알림처럼 글만 보일 곳에 쓴다.
public func replyPlainText(_ text: String) -> String {
    parseReplyBlocks(text).compactMap { block in
        switch block {
        case .prose(let spans), .quote(let spans): spans.text
        case .code(let code): code
        case .table(let rows): rows.map { row in row.map(\.text).filter { !$0.isBlank }.joined(separator: " · ") }.joined(separator: "\n")
        case .rule: nil
        }
    }.joined(separator: "\n\n").trimmingCharacters(in: .whitespacesAndNewlines)
}

/// 답은 자료다. HTML, 그림, 스크립트, HTTP(S) 가 아닌 주소는 글로만 보인다.
func parseAssistantReply(_ text: String, arriving: Bool = false) -> [ReplySpan] {
    var spans: [ReplySpan] = []
    let lines = text.allLines
    for (index, original) in lines.enumerated() {
        if index > 0 { spans.append(ReplySpan("\n")) }
        let isHeading = heading.found(in: original)
        let style = isHeading ? ReplyStyle.heading : .plain
        let line = isHeading ? heading.replacing(original, with: "") : bullet.replacing(original, with: "$1• ")
        let whole = line as NSString
        var bold = false
        func say(_ words: String) {
            if !words.isEmpty { spans.append(ReplySpan(words, bold && !isHeading ? .bold : style)) }
        }
        let open = arriving && index == lines.count - 1
        let matches = inlineMarkup.all(line)
        if isHeading, matches.first?.range.location == 0 { spans.append(ReplySpan("", .heading)) }
        var position = 0
        for (at, match) in matches.enumerated() {
            say(whole.substring(with: NSRange(location: position, length: match.range.location - position)))
            position = match.range.upperBound
            if let label = match[1], let address = match[2] {
                let name = boldName.replacing(label, with: "$1")
                if let url = safeURL(address) {
                    spans.append(ReplySpan("\(name) (\(shownHost(url)))", .link, url: url, strong: bold || isHeading || name != label))
                } else {
                    say(match.value)
                }
            } else if let code = match[3] {
                spans.append(ReplySpan(code, .code, strong: bold || isHeading))
            } else if match.value.hasPrefix("*") {
                if bold { bold = false }
                else if closes(whole, matches[at...]) || (open && startsBold(whole, match.range)) { bold = true }
                else { say(match.value) }
            } else {
                let address = bareLinkText(match.value)
                if let url = safeURL(address) {
                    spans.append(ReplySpan(address, .link, url: url, strong: bold || isHeading))
                    say(String(match.value.dropFirst(address.count)))
                } else {
                    say(match.value)
                }
            }
        }
        let rest = whole.substring(from: position)
        say(bold && rest.hasSuffix("*") ? String(rest.dropLast()) : rest)
    }
    return spans
}

/// 첫 표시인 ** 를 닫는 표시가 같은 줄에 있는지. 사이에 별 하나가 따로 있으면 파일 경로처럼 표시가 아닌 글이다.
private func closes(_ line: NSString, _ matches: ArraySlice<Pattern.Match>) -> Bool {
    guard let close = matches.indices.dropFirst().first(where: { matches[$0].value.hasPrefix("*") }) else { return false }
    let run = matches[...close]
    return !zip(run, run.dropFirst()).contains { before, after in
        let from = before.range.upperBound
        return loneStar.found(in: line.substring(with: NSRange(location: from, length: after.range.location - from)))
    }
}

/// 답이 오는 중이라 아직 닫히지 않은 ** 로 굵은 글이 시작되는지. 곱셈(2**3)은 그대로 둔다.
private func startsBold(_ line: NSString, _ mark: NSRange) -> Bool {
    let before = mark.location > 0 ? Character(line.substring(with: line.rangeOfComposedCharacterSequence(at: mark.location - 1))) : nil
    guard mark.upperBound < line.length else { return true }
    let after = Character(line.substring(with: line.rangeOfComposedCharacterSequence(at: mark.upperBound)))
    if after.isWhitespace { return false }
    guard let before, before.isLetter || before.isNumber || before == ")" else { return true }
    return !before.isASCII || !after.isASCII
}

/// 글에 그냥 적은 주소에서 뒤에 붙은 괄호, 문장부호, 조사를 뺀다.
private func bareLinkText(_ text: String) -> String {
    var depth = 0
    var inside = String(text.prefix { char in
        depth += char == "(" ? 1 : char == ")" ? -1 : 0
        return depth >= 0
    })
    func trim() { while let last = inside.unicodeScalars.last, marks.contains(last) { inside.unicodeScalars.removeLast() } }
    trim()
    inside = particle.replacing(inside, with: "")
    trim()
    return inside
}

func safeURL(_ text: String) -> URL? {
    guard let url = URL(string: text), ["http", "https"].contains(url.scheme?.lowercased()), url.host(percentEncoded: true)?.isEmpty == false,
          url.user(percentEncoded: true) == nil, url.password(percentEncoded: true) == nil else { return nil }
    return url
}

/// 한글 도메인은 xn-- 로 보여, 비슷한 글자로 꾸민 주소가 진짜처럼 보이지 않게 한다.
private func shownHost(_ url: URL) -> String { url.host(percentEncoded: true)?.lowercased() ?? "" }

/// 간격과 들여쓰기가 같은 줄의 묶음. `marker` 는 글머리나 들여 쓴 빈칸이고, 넘어간 줄은 그 뒤에 맞춘다.
public struct ReplyParagraph: Equatable, Sendable {
    public var spans: [ReplySpan]
    public let marker: String
    public let isHeading: Bool
    /// 앞 묶음과의 간격.
    public let gap: Int
}

private let lineStart = Pattern(#"^\s{0,8}(?:(?:•|\d{1,3}[.)])\s+)?"#)

public func replyParagraphs(_ spans: [ReplySpan]) -> [ReplyParagraph] {
    var lines: [[ReplySpan]] = [[]]
    for span in spans {
        if span.text == "\n" { lines.append([]) } else { lines[lines.count - 1].append(span) }
    }
    var found: [ReplyParagraph] = []
    var breaks = 0
    for line in lines {
        breaks += 1
        if line.allSatisfy({ $0.text.isBlank && $0.style != .code }) { continue }
        let marker = line[0].style == .plain ? lineStart.first(line[0].text)?.value ?? "" : ""
        let isHeading = line.contains { $0.style == .heading }
        let gap: Int
        if let before = found.last {
            gap = if isHeading { 18 }
                else if before.isHeading { 6 }
                else if breaks > 1 { 12 }
                else if !marker.isBlank || (marker.isEmpty && !before.marker.isEmpty) { 6 }
                else if marker != before.marker { 2 }
                else { 0 }
        } else {
            gap = 0
        }
        if gap == 0, !found.isEmpty {
            found[found.count - 1].spans += [ReplySpan("\n")] + line
        } else {
            found.append(ReplyParagraph(spans: line, marker: marker, isHeading: isHeading, gap: gap))
        }
        breaks = 0
    }
    return found
}

/// 표의 칸 너비. `words` 는 칸마다 가장 긴 낱말, `lines` 는 가장 긴 줄의 너비다. 낱말이 끊기지 않는 너비를 먼저 주고,
/// 남는 너비는 조금만 더 있으면 한 줄이 되는 칸부터 채운다. 다 들어가지 않으면 합이 `available` 보다 넓다.
public func columnWidths(words: [Double], lines: [Double], available: Double, longestWord: Double = 160) -> [Double] {
    let least = words.map { min($0, longestWord) }
    let (allLines, allLeast) = (lines.reduce(0, +), least.reduce(0, +))
    if allLines <= available { return lines.map { $0 * available / max(allLines, 1) } }
    if allLeast > available { return zip(least, lines).map { max($0, min($1, longestWord)) } }
    var widths = least
    var spare = available - allLeast
    let order = least.indices.sorted { lines[$0] - least[$0] < lines[$1] - least[$1] }
    for (done, column) in order.enumerated() {
        let more = min(lines[column] - least[column], spare / Double(least.count - done))
        widths[column] += more
        spare -= more
    }
    return widths
}

/// 찾은 글에서 보일 부분. `marks` 는 `text` 안의 맞은 자리다.
public struct FoundSnippet: Equatable, Sendable {
    public let text: String
    public let marks: [Range<String.Index>]

    /// 맞은 부분이 보이게 그 둘레만 한 줄로 잇는다.
    public init(_ found: FoundMessage) {
        func line(_ text: String) -> String { text.split(whereSeparator: \.isWhitespace).joined(separator: " ") }
        let whole = line(found.role == "user" ? found.text : replyPlainText(found.text))
        let words = found.found.map(line).filter { !$0.isEmpty }
        let first = words.compactMap { whole.range(of: $0)?.lowerBound }.min() ?? whole.startIndex
        let from = whole.index(first, offsetBy: -24, limitedBy: whole.startIndex) ?? whole.startIndex
        let to = whole.index(from, offsetBy: 200, limitedBy: whole.endIndex) ?? whole.endIndex
        let cut = (from > whole.startIndex ? "…" : "") + whole[from..<to].trimmingCharacters(in: .whitespaces) + (to < whole.endIndex ? "…" : "")
        text = cut
        marks = words.flatMap { cut.ranges(of: $0) }
    }
}
