import Foundation
import Testing
@testable import OpenPickleKit

/// 폰 앱의 ReplyBodyTest.kt 와 V1ChatPresentationTest.kt 의 답 읽기와 같은 경우들.

private func bold(_ text: String, arriving: Bool = false) -> [String] {
    parseAssistantReply(text, arriving: arriving).filter { $0.style == .bold || $0.strong }.map(\.text)
}

private func shown(_ text: String, arriving: Bool = false) -> String { parseAssistantReply(text, arriving: arriving).text }

private func texts(_ block: ReplyBlock) -> [[String]]? { if case .table(let rows) = block { rows.map { $0.map(\.text) } } else { nil } }

private func shown(_ block: ReplyBlock) -> String {
    switch block {
    case .prose(let spans), .quote(let spans): spans.text
    case .code(let code): code
    case .table(let rows): rows.flatMap { $0 }.map(\.text).joined()
    case .rule: ""
    }
}

@Suite struct ReplyTests {
    @Test func 긴_답도_빠짐없이_보이고_링크에는_주소를_적는다() {
        let long = (1...160).map { "- 설명 \($0)" }.joined(separator: "\n")
        let spans = parseAssistantReply("## 요약\n**근거**\n\(long)\n[문서](https://example.com/guide)\n(https://example.org/test).")
        #expect(spans.text.hasPrefix("요약\n근거\n• 설명 1"))
        #expect(spans.text.contains("• 설명 160"))
        #expect(spans.text.hasSuffix("문서 (example.com)\n(https://example.org/test)."))
        #expect(spans.compactMap(\.url?.absoluteString) == ["https://example.com/guide", "https://example.org/test"])
    }

    @Test func 웹_주소가_아닌_것과_비밀번호가_든_주소는_열리지_않는다() {
        let text = "[open](intent://test) [device](file:///test) [account](https://name:secret@example.com/) `https://example.com/inline`"
        #expect(parseAssistantReply(text).allSatisfy { $0.url == nil })
        #expect(safeURL("javascript:alert(1)") == nil)
    }

    @Test func 표는_줄과_칸이_되고_링크와_굵은_글을_지닌다() throws {
        let blocks = parseReplyBlocks("""
        비교했습니다.

        | 헬스장 | 월 요금 |
        |:---|---:|
        | **튼튼짐** | 55,000원 |
        | [바디랩](https://example.com/lab) | 60,000원<br>3개월부터 |

        ---
        튼튼짐이 쌉니다.
        """)
        #expect(blocks.count == 4)
        #expect(texts(blocks[1]) == [["헬스장", "월 요금"], ["튼튼짐", "55,000원"], ["바디랩 (example.com)", "60,000원\n3개월부터"]])
        guard case .table(let rows) = blocks[1] else { return }
        #expect(rows[1][0].map(\.style) == [.bold])
        #expect(rows[2][0].compactMap(\.url?.absoluteString) == ["https://example.com/lab"])
        #expect(blocks[2] == .rule)
        #expect(shown(blocks[3]) == "튼튼짐이 쌉니다.")
    }

    @Test func 칸_수가_달라도_잃는_것이_없다() throws {
        let block = try #require(parseReplyBlocks("날짜 | 할 일\n--- | ---\n월\\|화 | 수영 | 저녁\n수 |").first)
        #expect(texts(block) == [["날짜", "할 일"], ["월|화", "수영 | 저녁"], ["수", ""]])
    }

    @Test func 표가_아닌_세로줄은_글로_남고_코드는_통째로_남는다() {
        for text in ["월 | 화 중에 고르세요", "| 항목 | 금액 |", "- 하나\n- 둘", ""] {
            #expect(parseReplyBlocks(text).allSatisfy { if case .prose = $0 { true } else { false } })
            #expect(parseReplyBlocks(text).map(shown).joined() == shown(text))
        }
        #expect(parseReplyBlocks("```\n| a | b |\n|---|---|\n\n> c\n```") == [.code("| a | b |\n|---|---|\n\n> c")])
    }

    @Test func 표의_칸은_낱말이_끊기지_않게_나눈다() {
        #expect(columnWidths(words: [30, 60], lines: [50, 100], available: 360) == [120, 240])
        #expect(columnWidths(words: [50, 70], lines: [75, 1_500], available: 360) == [75, 285])
        #expect(columnWidths(words: [80, 90, 60], lines: [95, 90, 900], available: 360) == [95, 90, 175])
        #expect(columnWidths(words: [70, 130, 700], lines: [90, 300, 700], available: 320) == [90, 160, 160])
    }

    @Test func 알림에는_표를_칸과_칸으로_보인다() {
        #expect(replyPlainText("## 오늘 할 일\n| 시간 | 할 일 | 비고 |\n|---|---|---|\n| 09:00 | **수영** | |\n\n---\n끝")
            == "오늘 할 일\n\n시간 · 할 일 · 비고\n09:00 · 수영\n\n끝")
    }

    @Test func 답이_오는_어느_순간에도_꾸밈_표시가_보이지_않는다() {
        let reply = """
        결론은 **튼튼짐**이 쌉니다.

        ## **요금** 비교
        - **월 55,000원**(3개월)부터이고 약**3시간** 걸립니다.
        1. ***꼭*** 확인: **[홈페이지](https://example.com/gym)**에서
        > **주의** 바랍니다

        | 헬스장 | 요금 |
        |---|---|
        | **튼튼짐** | **55,000원** |

        **12월 28일**까지
        """
        for end in 1...reply.count {
            let text = parseReplyBlocks(String(reply.prefix(end)), arriving: true).map(shown).joined(separator: "\n")
            #expect(!text.contains("**") && !text.contains("#"), "\(end): \(text.suffix(30))")
        }
        #expect(bold(reply) == ["튼튼짐", "월 55,000원", "3시간", "꼭", "홈페이지 (example.com)", "주의", "튼튼짐", "55,000원", "12월 28일"])
    }

    @Test func 닫히지_않은_표시_뒤의_글은_오는_동안_굵게_보인다() {
        #expect(bold("회의는 **내일 오전", arriving: true) == ["내일 오전"])
        #expect(bold("회의는 **내일 오전*", arriving: true) == ["내일 오전"])
        #expect(shown("회의는 **", arriving: true) == "회의는 ")
        #expect(shown("홍**님\n**예약", arriving: true) == "홍**님\n예약")
    }

    @Test(arguments: [
        "홍**님 예약이 확인됐습니다.", "연락처 010-**-1234", "src/**/*.kt 를 봤습니다.", "src/**/*.kt 와 test/**/*.kt 를 봤습니다.",
        "파이썬의 **kwargs 는 이름 붙은 인자입니다.", "회의는 **내일 오전", "김**님",
    ])
    func 다_나온_답에서_짝이_없는_별은_그대로_둔다(_ text: String) {
        #expect(replyPlainText(text) == text)
        #expect(replyPlainText("> \(text)\n\n끝") == "\(text)\n\n끝")
        #expect(replyPlainText("| 이름 | 상태 |\n|---|---|\n| \(text) | 확인 |") == "이름 · 상태\n\(text) · 확인")
        #expect(bold(text).isEmpty)
    }

    @Test func 꾸밈_표시가_아닌_별은_그대로_둔다() {
        for text in ["2**10 = 1024", "카드 1234-****-****-5678", "kim***@example.com 으로", "kim***@example.com, lee***@example.com 으로", "2 ** 3 은 8", "홍**님\n예약 확인"] {
            for arriving in [false, true] {
                #expect(shown(text, arriving: arriving) == text)
                #expect(bold(text, arriving: arriving).isEmpty, "\(text)")
            }
        }
        #expect(bold("**kim***@example.com**로 보냈습니다") == ["kim***@example.com"])
        #expect(shown("**kwargs 는 `a**b`") == "**kwargs 는 a**b")
        #expect(shown("[홍**님](https://example.com/)") == "홍**님 (example.com)")
        #expect(bold("계정은 **@a** 이고 값은 **3,000원**") == ["@a", "3,000원"])
    }

    @Test func 굵은_글_안의_링크와_코드도_그대로_된다() {
        let spans = parseAssistantReply(
            "**[튼튼짐](https://example.com/gym)** [**바디랩**](https://example.org/) **https://example.net/a** **`코드`** "
                + "**[열기](intent://test)** **[계정](https://name:secret@example.com/)**"
        )
        #expect(spans.compactMap(\.url?.absoluteString) == ["https://example.com/gym", "https://example.org/", "https://example.net/a"])
        #expect(spans.filter { $0.style == .link || $0.style == .code }.allSatisfy { $0.strong })
        #expect(spans.first { $0.url?.host() == "example.org" }?.text == "바디랩 (example.org)")
    }

    /// 서버가 읽은 주소인지 보는 곳과 같아야 한다. server/tests/test_answer_check.py 의 OPENED 에 같은 글과 주소가 있다.
    @Test(arguments: [
        ("[글](https://a.kr/x**?d=1)", "https://a.kr/x**?d=1"), ("[글](https://a.kr**.b.kr/1)", "https://a.kr**.b.kr/1"),
        ("[글](https://a.kr/x|1)", "https://a.kr/x%7C1"), ("[글](https://a.kr/x'1)", "https://a.kr/x'1"),
        ("[글](https://a.kr/x에서)", "https://a.kr/x에서"), ("[글](https://a.kr/x_(1)), 다음", "https://a.kr/x_(1)"),
        ("[a`](https://a.kr/x)`", "https://a.kr/x"), ("**https://a.kr/x**에서", "https://a.kr/x"), ("https://a.kr/x|1", "https://a.kr/x"),
        ("https://a.kr/x에서 확인", "https://a.kr/x"), ("https://a.kr에서.", "https://a.kr"), ("(https://a.kr/x)에서", "https://a.kr/x"),
        ("https://a.kr/서울", "https://a.kr/서울"), ("https://a.kr/x입니다.", "https://a.kr/x"), ("https://a.kr/x의 내용", "https://a.kr/x"),
        ("https://a.kr/x과 비교", "https://a.kr/x"), ("https://a.kr/x도 참고", "https://a.kr/x"), ("https://a.kr/x만 확인", "https://a.kr/x"),
        ("https://a.kr/2024년 참고", "https://a.kr/2024년"), ("https://a.kr/?q=iPhone케이스", "https://a.kr/?q=iPhone케이스"),
        ("https://a.kr/Schrodinger's_cat은", "https://a.kr/Schrodinger's_cat"), ("'https://a.kr/서울'에서", "https://a.kr/서울"),
        ("'https://a.kr/x', 다음", "https://a.kr/x"), ("`https://a.kr/x`", nil),
    ] as [(String, String?)])
    func 여는_주소는_서버가_본_주소와_같다(_ text: String, _ url: String?) {
        #expect(parseAssistantReply(text).compactMap { $0.url?.absoluteString.removingPercentEncoding } == [url?.removingPercentEncoding].compactMap { $0 })
    }

    @Test func 인용은_따로_한_조각이다() {
        let text = "원문입니다.\n> **첫 줄**\n>\n> - 둘째\n답입니다."
        let blocks = parseReplyBlocks(text)
        #expect(blocks.count == 3)
        #expect(shown(blocks[1]) == "첫 줄\n\n• 둘째")
        #expect(replyPlainText(text) == "원문입니다.\n\n첫 줄\n\n• 둘째\n\n답입니다.")
        #expect(parseReplyBlocks(">").isEmpty)
    }

    @Test func 넘어간_줄은_글머리와_번호_뒤에_맞추고_묶음마다_간격을_둔다() {
        func paragraphs(_ text: String) -> [ReplyParagraph] { replyParagraphs(parseAssistantReply(text)) }
        #expect(paragraphs("골랐습니다.\n- **하나**\n  - 안쪽\n    이어지는 말\n10. 열\n끝").map(\.marker) == ["", "• ", "  • ", "    ", "10. ", ""])
        #expect(paragraphs("2026. 12. 28. 월요일").map(\.marker) == [""])
        let found = paragraphs("첫 문단\n같은 문단\n\n\n둘째 문단\n### 준비물\n\n- 여권\n- 우산\n\n끝")
        #expect(found.map(\.gap) == [0, 12, 18, 6, 6, 12])
        #expect(found.filter(\.isHeading).map(\.spans.text) == ["준비물"])
        #expect(found[0].spans.text == "첫 문단\n같은 문단")
        #expect(paragraphs("## [안내](https://example.com/)\n### `adb devices`").allSatisfy { $0.isHeading })
    }
}
