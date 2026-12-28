package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.data.RuntimeApiClient.SharedFileDto
import java.time.LocalDate
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class FoundTextTest {
    private val seoul = ZoneId.of("Asia/Seoul")
    private val today = LocalDate.of(2026, 12, 28)

    private fun FoundSnippet.marked() = marks.map { text.substring(it) }

    @Test
    fun `짧은 글은 그대로 보이고 맞은 부분을 모두 칠한다`() {
        val snippet = foundSnippet("병원 예약했어. 병원은 강남이야", true, listOf("병원"))
        assertEquals("병원 예약했어. 병원은 강남이야", snippet.text)
        assertEquals(listOf("병원", "병원"), snippet.marked())
    }

    @Test
    fun `긴 글은 맞은 부분의 둘레만 보인다`() {
        val snippet = foundSnippet("가".repeat(500) + " 치과 예약 " + "나".repeat(500), true, listOf("치과", "예약"))
        assertEquals(listOf("치과", "예약"), snippet.marked())
        assertTrue(snippet.text.startsWith("…가") && snippet.text.endsWith("나…"))
        assertTrue("처음 줄에 보인다", snippet.text.indexOf("치과") < 30)
        assertTrue(snippet.text.length <= 202)
    }

    @Test
    fun `비서의 글은 보이는 대로 표시를 빼고 줄바꿈을 잇는다`() {
        val snippet = foundSnippet("## 예약\n\n- **서울 병원** 오전 10시\n- 접수", false, listOf("서울 병원"))
        assertEquals(listOf("서울 병원"), snippet.marked())
        assertTrue(snippet.text, "**" !in snippet.text && "\n" !in snippet.text)
        assertEquals("a **b** c", foundSnippet("a **b** c", true, listOf("b")).text)
    }

    @Test
    fun `맞은 부분에 줄바꿈이 있어도 칠한다`() {
        assertEquals(listOf("약속 장소"), foundSnippet("내일 약속\n장소 알려줘", true, listOf("약속\n장소")).marked())
    }

    @Test
    fun `이모지를 반으로 자르지 않는다`() {
        val text = "😀".repeat(200) + "치과" + "😀".repeat(200)
        for (shift in 0..1) {
            val snippet = foundSnippet("a".repeat(shift) + text, true, listOf("치과"))
            val body = snippet.text.trim('…')
            assertTrue(!body.first().isLowSurrogate() && !body.last().isHighSurrogate())
            assertEquals(listOf("치과"), snippet.marked())
        }
    }

    @Test
    fun `찾은 때는 이 기기의 시간대로 적는다`() {
        assertEquals("12월 28일 월요일 오전 12:30", foundTime("2026-12-27T15:30:00Z", seoul, today))
        assertEquals("2025년 12월 31일 수요일 오후 3:05", foundTime("2025-12-31T06:05:00+00:00", seoul, today))
        assertEquals("", foundTime("", seoul, today))
    }

    @Test
    fun `파일은 달마다 묶고 새것부터의 차례를 지킨다`() {
        fun file(id: String, at: String) = SharedFileDto("m$id", at, FileDto(id, id, "image/png"))
        val files = listOf(
            file("a", "2026-12-20T00:00:00Z"), file("b", "2026-11-30T15:00:00Z"),
            file("c", "2026-11-30T14:59:00Z"), file("d", "2025-12-01T00:00:00Z"),
        )
        assertEquals(
            listOf("12월" to listOf("a", "b"), "11월" to listOf("c"), "2025년 12월" to listOf("d")),
            byMonth(files, seoul, today).map { (month, items) -> month to items.map { it.file.id } },
        )
    }
}
