package com.openpickle.app.ui

import java.time.Instant
import java.time.ZoneId
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ApprovalPresentationTest {
    private val seoul = ZoneId.of("Asia/Seoul")
    private val now = Instant.parse("2026-12-26T10:40:19Z")

    @Test fun `expiry keeps both the countdown and the local clock time`() {
        assertEquals(ApprovalExpiry("04:41", "19:45"), approvalExpiry("2026-12-26T10:45:00+00:00", now, seoul))
        assertEquals(ApprovalExpiry("90:00", "21:10"), approvalExpiry("2026-12-26T21:10:19+09:00", now, seoul))
    }

    @Test fun `a card that waits for hours says hours and the next day`() {
        assertEquals(ApprovalExpiry("2시간 0분", "21:40"), approvalExpiry("2026-12-26T12:40:19Z", now, seoul))
        assertEquals(ApprovalExpiry("11시간 58분", "내일 07:38"), approvalExpiry("2026-12-26T22:38:30Z", now, seoul))
        assertEquals(ApprovalExpiry(null, "19:39"), approvalExpiry("2026-12-26T10:39:19Z", now, seoul))
    }

    @Test fun `expired requests show no countdown and unreadable ones no made up time`() {
        assertEquals(ApprovalExpiry(null, "19:40"), approvalExpiry("2026-12-26T10:40:19Z", now, seoul))
        assertNull(approvalExpiry("?", now, seoul))
    }

    @Test fun `argument values stay complete and distinguishable`() {
        assertEquals("test@example.com", approvalValueText(JsonPrimitive("test@example.com")))
        assertEquals("\"\"", approvalValueText(JsonPrimitive("")))
        assertEquals("\"  \"", approvalValueText(JsonPrimitive("  ")))
        assertEquals("3", approvalValueText(JsonPrimitive(3)))
        assertEquals("null", approvalValueText(JsonNull))
        assertEquals("""{"to":"a@b.c"}""", approvalValueText(buildJsonObject { put("to", "a@b.c") }))
    }

    @Test fun `folded writing tells how much is hidden`() {
        val text = "안녕하세요. https://a.example/x 를 보고 kim@example.com 에 답해 주세요 🙂"
        assertNull(hiddenText(text, text.length))
        assertNull(hiddenText("끝 \n ", 1))
        assertEquals(HiddenText(chars = 2, links = 0, addresses = 0), hiddenText("하나 둘셋", 2))
        assertEquals(HiddenText(1, 0, 0), hiddenText(text, text.length - 2))
        // 접힌 자리에 걸린 링크와 주소는 끝이 보이지 않는다.
        for (cut in listOf(0, text.indexOf("a.example"), text.indexOf(" 를") - 1)) {
            val hidden = hiddenText(text, cut)!!
            assertEquals("$cut", 1 to 1, hidden.links to hidden.addresses)
        }
        assertEquals(0, hiddenText(text, text.indexOf(" 를"))!!.links)
        assertEquals("나머지 1,214자 보기", HiddenText(1214, 0, 0).label)
        assertNull(HiddenText(1, 0, 0).warning)
        assertEquals("가려진 링크 2개 · 메일 주소 1개", HiddenText(9, 2, 1).warning)
        assertEquals("가려진 메일 주소 3개", HiddenText(9, 0, 3).warning)
    }

    @Test fun `links without a scheme count and file names do not`() {
        fun links(text: String) = hiddenText(text, 0)!!.links
        listOf("bit.ly/3abc", "www.shop.example", "naver.com에서", "HTTP://A.example", "shop.co.kr").forEach { assertEquals(it, 1, links(it)) }
        listOf("보고서.pdf", "report.pdf", "3.5점", "kim@example.com", "1.2.3", "오전 10시/오후 3시").forEach { assertEquals(it, 0, links(it)) }
    }

    @Test fun `edge whitespace and line breaks keep their JSON notation`() {
        assertEquals("\" a@b.c\"", approvalValueText(JsonPrimitive(" a@b.c")))
        assertEquals("\"a@b.c \"", approvalValueText(JsonPrimitive("a@b.c ")))
        assertEquals(""""first\nsecond"""", approvalValueText(JsonPrimitive("first\nsecond")))
        assertEquals(""""a\tb"""", approvalValueText(JsonPrimitive("a\tb")))
        assertEquals("내일 오전 10시 회의", approvalValueText(JsonPrimitive("내일 오전 10시 회의")))
    }
}
