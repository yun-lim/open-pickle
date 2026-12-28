package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeJson
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** 서버의 내보내기(JSON)를 사람이 읽을 글로 옮긴다. */
class ChatTextTest {
    private fun message(id: String, role: String, text: String, at: String, more: String = "") =
        """{"id":"$id","conversation_id":"c","role":"$role","text":"$text","created_at":"$at","task_id":null$more}"""

    private fun textOf(vararg messages: String, zone: String = "Asia/Seoul") = chatText(
        RuntimeJson.decodeFromString(
            """{"format_version":1,"exported_at":"2026-12-28T09:40:00Z","conversation":{"id":"c"},""" +
                """"message_count":${messages.size},"messages":[${messages.joinToString(",")}]}""",
        ),
        ZoneId.of(zone),
    )

    @Test
    fun `날짜마다 줄을 두고, 시각과 말한 사람과 글을 적는다`() = assertEquals(
        """
        오픈 피클 대화
        내보낸 때: 2026년 12월 28일 월요일 오후 6:40
        글 3개. 사진과 파일은 이름만 적혀 있습니다.


        ──── 2025년 12월 31일 수요일 ────

        나 · 오후 11:59
        내일 날씨 알려 줘

        오픈 피클 · 오후 11:59
        맑습니다.


        ──── 2026년 1월 1일 목요일 ────

        나 · 오전 12:00
        고마워

        """.trimIndent(),
        textOf(
            message("m1", "user", "내일 날씨 알려 줘", "2025-12-31T14:59:00Z"),
            message("m2", "assistant", "맑습니다.", "2025-12-31T14:59:30.123456Z"),
            message("m3", "user", "고마워", "2025-12-31T15:00:00Z"),
        ),
    )

    @Test
    fun `시각은 폰의 시간대로 적는다`() {
        val text = textOf(message("m1", "user", "안녕", "2026-12-28T02:00:00Z"), zone = "America/New_York")
        assertTrue(text, "2026년 12월 27일 일요일" in text && "나 · 오후 9:00" in text)
    }

    @Test
    fun `비서의 글은 표시를 빼고, 이름 붙은 링크는 주소를 모두 적는다`() {
        val reply = """## 갈 곳\n- **[미술관](https://museum.example/a/b?c=1)** 은 엽니다\n- https://park.example/x 도 봅니다\n\n""" +
            """| 곳 | 값 |\n|---|---|\n| [관](https://m.example/t) | 5,000원 |"""
        val text = textOf(message("m1", "assistant", reply, "2026-12-28T02:00:00Z"))
        assertTrue(text, text.endsWith("""
            오픈 피클 · 오전 11:00
            갈 곳
            • 미술관 (https://museum.example/a/b?c=1) 은 엽니다
            • https://park.example/x 도 봅니다

            곳 · 값
            관 (https://m.example/t) · 5,000원

        """.trimIndent()))
    }

    @Test
    fun `내가 쓴 글은 고치지 않는다`() {
        val text = textOf(message("m1", "user", "2 * 3 과 **별** 과 # 제목", "2026-12-28T02:00:00Z"))
        assertTrue(text, "\n2 * 3 과 **별** 과 # 제목\n" in text)
    }

    @Test
    fun `답장한 글과 붙인 파일을 적는다`() {
        val photo = ""","attachments":[{"id":"f1","name":"영수증.jpg","mime":"image/jpeg","size":2048,"kind":"image"}]"""
        val long = "가".repeat(59) + "😀" + "나".repeat(20)
        val text = textOf(
            message("m1", "assistant", long, "2026-12-28T02:00:00Z"),
            message("m2", "user", "", "2026-12-28T02:01:00Z", ""","reply_to_message_id":"m1"$photo"""),
        )
        assertTrue(text, text.endsWith("나 · 오전 11:01\n(\"${"가".repeat(59)}…\"에 답장)\n[사진 · 2KB] 영수증.jpg\n"))
    }

    @Test
    fun `화면에 없는 툴 기록과 빈 글은 적지 않는다`() {
        val text = textOf(
            message("m1", "tool", "메일 본문", "2026-12-28T02:00:00Z"),
            message("m2", "assistant", " ", "2026-12-28T02:00:00Z"),
        )
        assertFalse(text, "메일 본문" in text || "오픈 피클 ·" in text)
        assertTrue(text, "글 0개" in text)
    }
}
