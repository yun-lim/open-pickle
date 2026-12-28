package com.openpickle.app.ui

import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ReplyBodyTest {
    private fun bold(text: String) = parseAssistantReply(text).filter { it.style == ReplyStyle.Bold || it.strong }.map { it.text }

    private fun shown(text: String) = parseAssistantReply(text).joinToString("") { it.text }

    @Test fun `no stars are shown at any moment while a reply arrives`() {
        val reply = """
            결론은 **튼튼짐**이 쌉니다.

            ## **요금** 비교
            - **월 55,000원**(3개월)부터이고 약**3시간** 걸립니다.
            1. ***꼭*** 확인: **[홈페이지](https://example.com/gym)**에서
            > **주의** 바랍니다

            | 헬스장 | 요금 |
            |---|---|
            | **튼튼짐** | **55,000원** |

            **12월 28일**까지
        """.trimIndent()
        for (end in 1..reply.length) {
            val arrived = reply.take(end)
            val text = replyPlainText(arrived)
            assertFalse("$end: ${text.takeLast(30)}", "**" in text)
        }
        assertEquals(
            listOf("튼튼짐", "월 55,000원", "3시간", "꼭", "홈페이지 (example.com)", "주의", "튼튼짐", "55,000원", "12월 28일"),
            bold(reply),
        )
    }

    @Test fun `words after an unclosed mark are already bold while they arrive`() {
        assertEquals(listOf("내일 오전"), bold("회의는 **내일 오전"))
        assertEquals(listOf("내일 오전"), bold("회의는 **내일 오전*"))
        assertEquals("회의는 ", shown("회의는 **"))
        assertEquals(listOf("참고: 추정입니다"), bold("**참고: 추정입니다\n다음 줄"))
    }

    @Test fun `stars that are not marks are kept`() {
        listOf("2**10 = 1024", "카드 1234-****-****-5678", "kim***@example.com 으로", "2 ** 3 은 8", "홍**님\n예약 확인").forEach {
            assertEquals(it, shown(it))
            assertEquals(it, emptyList<String>(), bold(it))
        }
        assertEquals("a**b", shown("`a**b`"))
    }

    @Test fun `links and code inside bold text still work and stay safe`() {
        val spans = parseAssistantReply(
            "**[튼튼짐](https://example.com/gym)** [**바디랩**](https://example.org/) **https://example.net/a** **`코드`** " +
                "**[열기](intent://test)** **[계정](https://name:secret@example.com/)**",
        )
        assertEquals(
            listOf("https://example.com/gym", "https://example.org/", "https://example.net/a"),
            spans.mapNotNull { it.url },
        )
        assertTrue(spans.filter { it.style == ReplyStyle.Link || it.style == ReplyStyle.Code }.all { it.strong })
        assertEquals("바디랩 (example.org)", spans.first { it.url == "https://example.org/" }.text)
    }

    /** 서버가 읽은 주소인지 보는 곳과 같아야 한다. server/tests/test_answer_check.py 의 OPENED 에 같은 글과 주소가 있다. */
    @Test fun `the address that opens is the one the server checks`() {
        listOf(
            "[글](https://a.kr/x**?d=1)" to "https://a.kr/x**?d=1",
            "[글](https://a.kr**.b.kr/1)" to "https://a.kr**.b.kr/1",
            "[글](https://a.kr/x|1)" to "https://a.kr/x|1",
            "[글](https://a.kr/x'1)" to "https://a.kr/x'1",
            "[글](https://a.kr/x에서)" to "https://a.kr/x에서",
            "[글](https://a.kr/x_(1)), 다음" to "https://a.kr/x_(1)",
            "[a`](https://a.kr/x)`" to "https://a.kr/x",
            "**https://a.kr/x**에서" to "https://a.kr/x",
            "https://a.kr/x|1" to "https://a.kr/x",
            "https://a.kr/x에서 확인" to "https://a.kr/x",
            "https://a.kr에서." to "https://a.kr",
            "(https://a.kr/x)에서" to "https://a.kr/x",
            "https://a.kr/서울" to "https://a.kr/서울",
            "`https://a.kr/x`" to null,
        ).forEach { (text, url) ->
            assertEquals(text, url?.toHttpUrl()?.toString(), parseAssistantReply(text).mapNotNull { it.url }.singleOrNull())
        }
    }

    @Test fun `a quote is its own block`() {
        val blocks = parseReplyBlocks("원문입니다.\n> **첫 줄**\n>\n> - 둘째\n답입니다.")
        assertEquals(3, blocks.size)
        assertEquals("첫 줄\n\n• 둘째", (blocks[1] as ReplyBlock.Quote).spans.joinToString("") { it.text })
        assertEquals("원문입니다.\n\n첫 줄\n\n• 둘째\n\n답입니다.", replyPlainText("원문입니다.\n> **첫 줄**\n>\n> - 둘째\n답입니다."))
        assertTrue(parseReplyBlocks("```\n> 코드\n```").single() is ReplyBlock.Prose)
        assertTrue(parseReplyBlocks(">").isEmpty())
    }

    private fun paragraphs(text: String) = replyParagraphs(parseAssistantReply(text))

    @Test fun `wrapped lines are aligned after bullets, numbers, and inner items`() {
        assertEquals(
            listOf("", "• ", "  • ", "    ", "10. ", ""),
            paragraphs("골랐습니다.\n- **하나**\n  - 안쪽\n    이어지는 말\n10. 열\n끝").map { it.marker },
        )
        assertEquals(listOf(""), paragraphs("2026. 12. 28. 월요일").map { it.marker })
    }

    @Test fun `headings and paragraphs have space above and list items stay close`() {
        val found = paragraphs("첫 문단\n같은 문단\n\n\n둘째 문단\n### 준비물\n\n- 여권\n- 우산\n\n끝")
        assertEquals(listOf(0, 12, 18, 6, 6, 12), found.map { it.gap })
        assertEquals(listOf("준비물"), found.filter { it.isHeading }.map { p -> p.spans.joinToString("") { it.text } })
        assertEquals("첫 문단\n같은 문단", found.first().spans.joinToString("") { it.text })
    }

    @Test fun `blank lines inside code are kept`() {
        assertEquals("a\n\nb", paragraphs("```\na\n\nb\n```").single().spans.joinToString("") { it.text })
    }
}
