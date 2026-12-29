import Foundation

/// 시간이 지난 승인을 알리는 말. 서버가 답과 알림에 남기는 말(approvals.EXPIRED)과 같다.
public let approvalExpiredText = "시간이 지나 하지 않았습니다. 다시 하려면 말해 주세요"

/// 됐는지 모르게 끝난 일에 서버가 남기는 답의 끝 문장(approvals.UNSURE_SAID).
let unsureSaid = "이미 됐을 수 있어 다시 하지 않았습니다. 확인해 보고 됐는지 알려 주세요."

public enum ApprovalAvailability: Sendable { case actionable, refreshRequired, expired, submitting }

public func approvalAvailability(_ approval: Approval, synced: Bool, submitting: Bool, now: Date) -> ApprovalAvailability {
    if submitting { return .submitting }
    guard let expiry = serverTime(approval.expiresAt), approval.status == "pending" else { return .refreshRequired }
    if now >= expiry { return .expired }
    return synced ? .actionable : .refreshRequired
}

/// `remaining` 은 만료되었으면 nil 이다.
public struct ApprovalExpiry: Equatable, Sendable {
    public let remaining: String?
    public let clock: String

    public init?(_ expiresAt: String, now: Date, calendar: Calendar = .current) {
        guard let expiry = serverTime(expiresAt) else { return nil }
        let left = Int(expiry.timeIntervalSince(now))
        remaining = if now >= expiry { nil }
            // 예약 실행과 맡긴 일의 카드는 12시간을 기다린다.
            else if left >= 7_200 { "\(left / 3_600)시간 \(left / 60 % 60)분" }
            else { String(format: "%02d:%02d", left / 60, left % 60) }
        let parts = calendar.dateComponents([.hour, .minute], from: expiry)
        let tomorrow = calendar.date(byAdding: .day, value: 1, to: now).map { calendar.isDate(expiry, inSameDayAs: $0) } ?? false
        clock = (tomorrow ? "내일 " : "") + String(format: "%02d:%02d", parts.hour!, parts.minute!)
    }

    init(_ remaining: String?, _ clock: String) { (self.remaining, self.clock) = (remaining, clock) }
}

extension [Approval] {
    /// 새것부터 받은 승인에서 서버가 결과를 모르는 일만, 오래된 것부터.
    var unsure: [Approval] { reversed().filter { $0.execution == "unknown" } }
}

private let topDomain = #"(?:xn--[a-z0-9-]+|[a-z]{2,}|한국)"#
/// 최상위 도메인이 아니라 파일 이름의 끝에 오는 말. 보고서.pdf 는 눌러도 열리지 않는다.
private let fileEnding = "(?:pdf|docx?|xlsx?|pptx?|hwpx?|txt|csv|jpe?g|png|gif|webp|heic|svg|html?|xml|json|js|css|exe|apk|gz)(?![a-z0-9-])"
/// 메일 주소(1번 묶음), http 로 시작하는 링크, http 없이 적은 주소의 시작. 메일 앱은 evil.shop 도 눌리게 만든다.
private let destination = Pattern(
    #"((?<![a-z0-9._%+-])[a-z0-9._%+-]++@(?:[\p{L}\p{N}-]+\.){1,30}"# + topDomain + #")|https?://"#
        + #"|(?<![\p{L}\p{N}@._-])(?:[\p{L}\p{N}-]+\.){1,30}(?!"# + fileEnding + ")" + topDomain + #"(?![a-z0-9@-])"#,
    .caseInsensitive
)

/// 글에 적힌 링크와 메일 주소. 빈칸 없이 붙여 적어도 따로 센다. 링크 안에 든 주소는 그 링크의 일부다.
private func destinations(in text: NSString) -> [(end: Int, mail: Bool)] {
    var found: [(end: Int, mail: Bool)] = []
    var wordEnd = 0
    for match in destination.all(text as String) {
        let start = match.range.location
        let mail = match[1] != nil
        if start >= wordEnd {
            let blank = text.rangeOfCharacter(from: .whitespacesAndNewlines, range: NSRange(location: start, length: text.length - start))
            wordEnd = blank.location == NSNotFound ? text.length : blank.location
        } else if let last = found.last, !last.mail {
            if "/=&?#%:~+".utf16.contains(text.character(at: start - 1)) { continue }
            found[found.count - 1].end = start
        }
        found.append((mail ? match.range.upperBound : wordEnd, mail))
    }
    return found
}

/// 접은 글에서 가려진 것. 중간에서 잘린 링크와 주소는 끝을 볼 수 없으므로 가려진 것으로 센다.
public struct HiddenText: Equatable, Sendable {
    let chars: Int
    let links: Int
    let addresses: Int

    init(chars: Int, links: Int, addresses: Int) { (self.chars, self.links, self.addresses) = (chars, links, addresses) }

    /// `visible` 은 보이는 UTF-16 글자 수다. 가려진 것이 없으면 nil 이다.
    public init?(_ text: String, visible: Int) {
        let whole = text as NSString
        let rest = whole.substring(from: min(visible, whole.length)).trimmingCharacters(in: .whitespacesAndNewlines)
        if rest.isEmpty { return nil }
        let cut = destinations(in: whole).filter { $0.end > visible }
        self.init(chars: rest.unicodeScalars.count, links: cut.count { !$0.mail }, addresses: cut.count(where: \.mail))
    }

    public var label: String { "나머지 \(chars.formatted(.number.locale(Locale(identifier: "ko_KR"))))자 보기" }

    /// 가려진 채로 승인하면 안 될 만한 것. 없으면 nil 이다.
    public var warning: String? {
        let parts = [links > 0 ? "링크 \(links)개" : nil, addresses > 0 ? "메일 주소 \(addresses)개" : nil].compactMap { $0 }
        return parts.isEmpty ? nil : "가려진 " + parts.joined(separator: " · ")
    }
}

/// 평범한 한 줄 글만 따옴표 없이 보인다. 앞뒤 빈칸이나 줄바꿈이 있으면 실제로 쓰일 값을 알 수 있게 JSON 으로 적는다.
public func approvalValueText(_ value: JSONValue) -> String {
    guard let text = value.string, !text.isEmpty, text == text.trimmingCharacters(in: .whitespacesAndNewlines),
          !text.unicodeScalars.contains(where: { $0.properties.generalCategory == .control || $0 == "\u{2028}" || $0 == "\u{2029}" })
    else { return value.json }
    return text
}

/// 브라우저에서 할 일들을 사람이 읽는 줄로 바꾼다. 하나라도 모르는 모양이면 nil 이고, 부르는 쪽이 JSON 을 그대로 보인다.
/// 승인 카드는 실행할 것을 하나도 빠뜨리면 안 된다.
public func stepLines(_ key: String, _ value: JSONValue) -> [String]? {
    guard key == "steps", case .array(let steps) = value, !steps.isEmpty else { return nil }
    let lines = steps.compactMap(stepLine)
    return lines.count == steps.count ? lines : nil
}

private func stepLine(_ value: JSONValue) -> String? {
    guard case .object(let step) = value,
          Set(step.keys).isSubset(of: ["action", "ref", "name", "text", "item_id", "item_label", "field"]) else { return nil }
    func said(_ key: String) -> String? {
        guard let value = step[key], value.string != nil else { return nil }
        let text = approvalValueText(value)
        return text.isBlank ? nil : text
    }
    guard let action = said("action"), let name = said("name") else { return nil }
    let text = said("text")
    switch action {
    case "fill": return text.map { "'\(name)' 칸에 \"\($0)\" 입력" }
    case "fill_vault":
        let what = [nil, "password"].contains(said("field")) ? "비밀번호" : "값"
        return said("item_label").map { "'\(name)' 칸에 볼트의 '\($0)' \(what) 입력" }
    case "select": return text.map { "'\(name)'에서 \"\($0)\" 고르기" }
    case "check": return "'\(name)' 체크"
    case "uncheck": return "'\(name)' 체크 풀기"
    case "click": return "'\(name)' 누르기"
    case "enter": return "'\(name)' 칸에서 엔터"
    default: return nil
    }
}
