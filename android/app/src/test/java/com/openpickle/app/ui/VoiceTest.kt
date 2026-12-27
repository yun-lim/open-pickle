package com.openpickle.app.ui

import android.speech.SpeechRecognizer
import org.junit.Assert.assertEquals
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
}
