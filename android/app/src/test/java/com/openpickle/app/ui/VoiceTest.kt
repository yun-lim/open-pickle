package com.openpickle.app.ui

import android.speech.SpeechRecognizer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceTest {
    @Test
    fun `꾸밈과 주소는 빼고 읽는다`() {
        val reply = "**내일 오후 3시**에 비가 옵니다 ☔\n\n- 우산을 챙기세요\n- [기상청 날씨누리](https://www.weather.go.kr/w/index.do)에서 더 볼 수 있습니다\n\n근거: https://www.weather.go.kr/w/index.do"
        val spoken = spokenText(reply)
        assertTrue(spoken, spoken.startsWith("내일 오후 3시에 비가 옵니다"))
        assertTrue(spoken, "우산을 챙기세요" in spoken)
        assertTrue(spoken, "기상청 날씨누리에서 더 볼 수 있습니다" in spoken)
        listOf("http", "weather.go.kr", "*", "☔", "근거").forEach { assertFalse("$it: $spoken", it in spoken) }
    }

    @Test
    fun `열어 보지 못한 주소라는 표시는 주소와 함께 뺀다`() {
        val spoken = spokenText("[민원24](https://www.gov.kr/a) (열어 보지 못한 주소)에서 신청하세요.\n근거: https://www.gov.kr/a (열어 보지 못한 주소)")
        assertEquals("민원24 에서 신청하세요.", spoken)
    }

    @Test
    fun `실행 기록은 읽지 않는다`() {
        assertEquals("일정을 넣었습니다.", spokenText("일정을 넣었습니다.\n\n[실행 기록]\n- 일정 추가: 완료"))
        assertEquals("", spokenText("[실행 기록]\n- 일정 추가: 완료"))
    }

    @Test
    fun `표는 줄마다 끊어 읽는다`() {
        val spoken = spokenText("| 가게 | 영업시간 |\n|---|---|\n| 하나카페 | 10:00~22:00 |")
        assertEquals("가게, 영업시간.\n하나카페, 10:00에서 22:00.", spoken)
    }

    @Test
    fun `범위 표시는 말로 읽고 온도와 날짜는 그대로 둔다`() {
        assertEquals("3월 2일에서 5일, 낮 12시에서 1시는 쉽니다. 기온은 -3°C입니다.", spokenText("3월 2일~5일, 낮 12시~1시는 쉽니다. 기온은 -3°C입니다."))
    }

    @Test
    fun `긴 답은 문장에서 나누고 나머지는 화면에 맡긴다`() {
        val sentence = "이 문장은 길이를 재려고 넣은 글입니다."
        val short = spokenChunks(List(20) { sentence }.joinToString(" "))
        assertTrue(short.all { it.length <= 300 && it.endsWith(".") })
        assertEquals(20, short.sumOf { chunk -> chunk.lines().size })

        val long = spokenChunks(List(200) { sentence }.joinToString(" "))
        assertEquals("나머지는 화면에서 확인해 주세요.", long.last())
        assertTrue(long.sumOf(String::length) < 1_300)

        assertTrue(spokenChunks("가".repeat(1_000)).all { it.length <= 300 })
        assertTrue(spokenChunks("  \n ").isEmpty())
    }

    @Test
    fun `듣지 못한 이유를 알려 준다`() {
        assertEquals("말소리를 듣지 못했습니다.", voiceProblem(SpeechRecognizer.ERROR_NO_MATCH))
        assertTrue("인터넷" in voiceProblem(SpeechRecognizer.ERROR_NETWORK))
        assertTrue("마이크" in voiceProblem(SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS))
        assertTrue("다시" in voiceProblem(-1))
    }
}
