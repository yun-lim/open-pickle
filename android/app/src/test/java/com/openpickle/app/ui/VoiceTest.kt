package com.openpickle.app.ui

import android.speech.SpeechRecognizer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceTest {
    @Test
    fun `쓰던 글 뒤에 받아쓴 말을 잇는다`() {
        assertEquals("내일 비 와?", joinWords("", " 내일 비 와? "))
        assertEquals("장보기 목록에 두부", joinWords("장보기 목록에", "두부"))
        assertEquals("장보기 목록에\n두부", joinWords("장보기 목록에\n", "두부"))
        assertEquals("장보기 목록에", joinWords("장보기 목록에", ""))
        assertEquals("", joinWords("", ""))
    }

    @Test
    fun `듣지 못한 이유를 알려 준다`() {
        assertEquals("말소리를 듣지 못했습니다.", voiceProblem(SpeechRecognizer.ERROR_NO_MATCH))
        assertTrue("인터넷" in voiceProblem(SpeechRecognizer.ERROR_NETWORK))
        assertTrue("마이크" in voiceProblem(SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS))
        assertTrue("다시" in voiceProblem(-1))
    }

    @Test
    fun `조각마다 확정된 글을 이어 붙인다`() {
        val words = DictatedWords()
        assertTrue(words.hear("내일"))
        assertTrue(words.hear("내일 파주"))
        assertFalse(words.hear(" 내일 파주 "))
        assertTrue(words.hear("내일 파주 날씨"))
        words.settle()
        words.hear("우산도")
        assertEquals("내일 파주 날씨 우산도", words.text)
        words.settle()
        words.settle()
        assertEquals("내일 파주 날씨 우산도", words.text)
    }

    @Test
    fun `다시 들려줄 때는 확정되지 않은 말만 버린다`() {
        val words = DictatedWords()
        words.hear("장보기 목록에")
        words.settle()
        words.hear("두")
        words.forgetUnsettled()
        words.hear("두부")
        assertEquals("장보기 목록에 두부", words.text)
    }

    @Test
    fun `소리 크기는 조용하면 0 이고 클수록 커진다`() {
        fun tone(peak: Int) = ByteArray(1_600).also { sound ->
            for (i in sound.indices step 2) {
                val sample = if (i % 4 == 0) peak else -peak
                sound[i] = sample.toByte()
                sound[i + 1] = (sample shr 8).toByte()
            }
        }
        assertEquals(0f, soundLevel(ByteArray(1_600), 1_600))
        assertEquals(0f, soundLevel(tone(20), 1_600))
        val speech = soundLevel(tone(1_500), 1_600)
        assertTrue("$speech", speech in 0.4f..0.9f)
        assertEquals(1f, soundLevel(tone(20_000), 1_600))
        assertEquals(0f, soundLevel(ByteArray(0), 0))
    }
}
