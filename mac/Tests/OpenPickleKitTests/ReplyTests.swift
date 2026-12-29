import Foundation
import Testing
@testable import OpenPickleKit

@Test func readsServerTimeToTheMicrosecond() throws {
    let time = try #require(serverTime("2026-12-29T01:26:22.046564Z"))
    #expect(serverText(time) == "2026-12-29T01:26:22.046564Z")
    #expect(serverTime("2026-12-29T10:26:22+09:00") == serverTime("2026-12-29T01:26:22Z"))
    #expect(serverTime("어제") == nil)
}

@Test func tablesAndCodeStayWhole() {
    let blocks = parseReplyBlocks("앞\n\n| 곳 | 값 |\n|---|---|\n| 가 | 1,000원 |\n\n```\nlet a = 1\n```")
    #expect(blocks == [
        .prose([ReplySpan("앞")]),
        .table([[[ReplySpan("곳")], [ReplySpan("값")]], [[ReplySpan("가")], [ReplySpan("1,000원")]]]),
        .code("let a = 1"),
    ])
}

@Test func onlyWebAddressesBecomeLinks() {
    #expect(safeURL("https://example.com/a") != nil)
    #expect(safeURL("javascript:alert(1)") == nil)
    #expect(safeURL("file:///etc/passwd") == nil)
    #expect(safeURL("https://user:pass@example.com") == nil)
}
