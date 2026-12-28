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

    @Test fun `edge whitespace and line breaks keep their JSON notation`() {
        assertEquals("\" a@b.c\"", approvalValueText(JsonPrimitive(" a@b.c")))
        assertEquals("\"a@b.c \"", approvalValueText(JsonPrimitive("a@b.c ")))
        assertEquals(""""first\nsecond"""", approvalValueText(JsonPrimitive("first\nsecond")))
        assertEquals(""""a\tb"""", approvalValueText(JsonPrimitive("a\tb")))
        assertEquals("내일 오전 10시 회의", approvalValueText(JsonPrimitive("내일 오전 10시 회의")))
    }
}
