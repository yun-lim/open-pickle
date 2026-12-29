import Foundation
import Testing
@testable import OpenPickleKit

/// 폰 앱의 ApprovalPresentationTest.kt, ToolProgressTest.kt 와 V1ChatPresentationTest.kt 의 승인과 같은 경우들.

private func json(_ text: String) -> JSONValue { try! JSONDecoder().decode(JSONValue.self, from: Data(text.utf8)) }

private func counts(_ text: String, visible: Int = 0) -> [Int] { HiddenText(text, visible: visible).map { [$0.links, $0.addresses] } ?? [] }

@Suite struct ApprovalTests {
    @Test func 시간이_지났거나_읽지_못한_승인은_누를_수_없다() throws {
        let now = try #require(serverTime("2026-12-26T09:00:00Z"))
        var pending = Approval(id: "a", taskId: "t", toolName: "demo", summary: "Review", risk: "medium", status: "pending", expiresAt: "2026-12-26T18:00:01+09:00")
        #expect(approvalAvailability(pending, synced: true, submitting: false, now: now) == .actionable)
        #expect(approvalAvailability(pending, synced: false, submitting: false, now: now) == .refreshRequired)
        #expect(approvalAvailability(pending, synced: true, submitting: true, now: now) == .submitting)
        #expect(approvalAvailability(pending, synced: true, submitting: false, now: now.addingTimeInterval(1)) == .expired)
        pending.expiresAt = "?"
        #expect(approvalAvailability(pending, synced: true, submitting: false, now: now) == .refreshRequired)
        (pending.expiresAt, pending.status) = ("2026-12-26T18:00:01+09:00", "approved")
        #expect(approvalAvailability(pending, synced: true, submitting: false, now: now) == .refreshRequired)
    }

    @Test func 만료는_남은_시간과_시각을_함께_보인다() throws {
        var seoul = Calendar(identifier: .gregorian)
        seoul.timeZone = try #require(TimeZone(identifier: "Asia/Seoul"))
        let now = try #require(serverTime("2026-12-26T10:40:19Z"))
        for (at, left, clock) in [
            ("2026-12-26T10:45:00+00:00", "04:41", "19:45"), ("2026-12-26T21:10:19+09:00", "90:00", "21:10"),
            ("2026-12-26T12:40:19Z", "2시간 0분", "21:40"), ("2026-12-26T22:38:30Z", "11시간 58분", "내일 07:38"),
            ("2026-12-26T10:39:19Z", nil, "19:39"), ("2026-12-26T10:40:19Z", nil, "19:40"),
        ] as [(String, String?, String)] {
            #expect(ApprovalExpiry(at, now: now, calendar: seoul) == ApprovalExpiry(left, clock))
        }
        #expect(ApprovalExpiry("?", now: now) == nil)
    }

    @Test func 인자의_값은_빠짐없이_구별되게_보인다() {
        for (value, shown) in [
            (.string("test@example.com"), "test@example.com"), (.string(""), "\"\""), (.string("  "), "\"  \""), (.int(3), "3"), (.null, "null"),
            (.object(["to": .string("a@b.c")]), #"{"to":"a@b.c"}"#), (.string(" a@b.c"), "\" a@b.c\""), (.string("a@b.c "), "\"a@b.c \""),
            (.string("first\nsecond"), #""first\nsecond""#), (.string("a\tb"), #""a\tb""#), (.string("내일 오전 10시 회의"), "내일 오전 10시 회의"),
        ] as [(JSONValue, String)] {
            #expect(approvalValueText(value) == shown)
        }
    }

    @Test func 접은_글은_얼마나_가렸는지_알린다() {
        let text = "안녕하세요. https://a.example/x 를 보고 kim@example.com 에 답해 주세요 🙂"
        let whole = text as NSString
        #expect(HiddenText(text, visible: whole.length) == nil)
        #expect(HiddenText("끝 \n ", visible: 1) == nil)
        #expect(HiddenText("하나 둘셋", visible: 2) == HiddenText(chars: 2, links: 0, addresses: 0))
        #expect(HiddenText(text, visible: whole.length - 2) == HiddenText(chars: 1, links: 0, addresses: 0))
        // 접힌 자리에 걸린 링크와 주소는 끝이 보이지 않는다.
        for cut in [0, whole.range(of: "a.example").location, whole.range(of: " 를").location - 1] { #expect(counts(text, visible: cut) == [1, 1]) }
        #expect(counts(text, visible: whole.range(of: " 를").location)[0] == 0)
        #expect(HiddenText(chars: 1_214, links: 0, addresses: 0).label == "나머지 1,214자 보기")
        #expect(HiddenText(chars: 1, links: 0, addresses: 0).warning == nil)
        #expect(HiddenText(chars: 9, links: 2, addresses: 1).warning == "가려진 링크 2개 · 메일 주소 1개")
        #expect(HiddenText(chars: 9, links: 0, addresses: 3).warning == "가려진 메일 주소 3개")
    }

    @Test(arguments: [
        ("bit.ly/3abc", 1, 0), ("www.shop.example", 1, 0), ("naver.com에서", 1, 0), ("HTTP://A.example", 1, 0), ("shop.co.kr", 1, 0),
        ("보고서.pdf", 0, 0), ("3.5점", 0, 0), ("1.2.3", 0, 0), ("오전 10시/오후 3시", 0, 0), ("회의록.HWPX", 0, 0), ("node.js", 0, 0), ("했습니다.그리고", 0, 0),
        ("https://a.example/x,https://evil.example/y", 2, 0), ("https://a.example/x·https://evil.example/y", 2, 0),
        ("https://a.example/x,evil.shop,pay.evil.io", 3, 0), ("evil.shop(kim@example.com)결제.com", 2, 1),
        ("https://a.example/x?from=naver.com", 1, 0), ("https://kim@evil.example/", 1, 0), ("https://a.example/x?to=https://b.example", 1, 0),
        ("결제.한국", 1, 0), ("xn--od1b.xn--3e0b707e", 1, 0), ("주소:evil.shop", 1, 0), ("evil.shop.다음", 1, 0),
        ("kim.lee@example.com", 0, 1), ("문의는kim@example.com으로", 0, 1), ("kim.lee@결제.com", 0, 1), ("a+b@example.co.kr.", 0, 1),
    ])
    func 가려진_링크와_메일_주소를_하나씩_센다(_ text: String, _ links: Int, _ addresses: Int) {
        #expect(counts(text) == [links, addresses])
    }

    @Test(.timeLimit(.minutes(1))) func 빈칸_없는_긴_글도_금방_센다() {
        for text in [
            String(repeating: "a", count: 60_000), String(repeating: "a.", count: 30_000), String(repeating: "aa.", count: 20_000) + "@",
            String(repeating: "https://a.co,", count: 4_600), String(repeating: "a@", count: 30_000), String(repeating: "가.", count: 30_000),
        ] { _ = HiddenText(text, visible: 0) }
    }

    @Test func 브라우저에서_할_일은_한_줄씩_읽고_모르는_모양이면_그대로_보인다() {
        let steps = json("""
        [{"action":"fill","ref":3,"name":"이름","text":"홍길동"},
         {"action":"fill_vault","ref":5,"name":"비밀번호","item_id":"v","item_label":"네이버","field":"password"},
         {"action":"select","ref":6,"name":"인원","text":"2명"},{"action":"check","ref":7,"name":"개인정보 동의"},
         {"action":"uncheck","ref":1,"name":"광고"},{"action":"enter","ref":2,"name":"검색"},{"action":"click","ref":9,"name":"예약하기"}]
        """)
        #expect(stepLines("steps", steps) == [
            "'이름' 칸에 \"홍길동\" 입력", "'비밀번호' 칸에 볼트의 '네이버' 비밀번호 입력", "'인원'에서 \"2명\" 고르기", "'개인정보 동의' 체크",
            "'광고' 체크 풀기", "'검색' 칸에서 엔터", "'예약하기' 누르기",
        ])
        for unknown in [
            #"["네이버에 접속",{"action":"click","ref":1,"name":"결제"}]"#, #"[{"action":"click","ref":1,"name":"결제","unknown":1}]"#,
            #"[{"action":"swipe","ref":1,"name":"결제"}]"#, #"[{"action":"click","ref":1}]"#, #"[{"action":"fill","ref":1,"name":"이름"}]"#, #"{"a":1}"#, "[]",
        ] { #expect(stepLines("steps", json(unknown)) == nil) }
        #expect(stepLines("url", steps) == nil)
    }
}
