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
    fun `다시 듣기를 끝내지 못하면 앞서 들은 말을 쓴다`() {
        val words = DictatedWords()
        words.hear("장보기 목록에")
        words.settle()
        words.hear("두부하고 우유")
        words.forgetUnsettled()
        assertEquals("장보기 목록에 두부하고 우유", words.text)
        words.hear("두부")
        assertEquals("장보기 목록에 두부하고 우유", words.text)
        words.forgetUnsettled()
        assertEquals("장보기 목록에 두부하고 우유", words.text)
        words.hear("두부하고 우유도 사기")
        assertEquals("장보기 목록에 두부하고 우유도 사기", words.text)
    }

    @Test
    fun `다시 듣기를 끝내면 새로 들은 말만 쓴다`() {
        val words = DictatedWords()
        words.hear("두부하고 우유우유")
        words.forgetUnsettled()
        words.hear("두부하고 우유")
        words.settle()
        assertEquals("두부하고 우유", words.complete)
    }

    @Test
    fun `다시 듣고도 알아듣지 못하면 앞서 들은 말을 남기고 보내지 않는다`() {
        val words = DictatedWords()
        words.hear("두부하고 우유")
        words.forgetUnsettled()
        words.settle()
        assertTrue(words.missed)
        val result = dictated(words, complete = true, finishing = true, send = true, problem = null)
        assertEquals("두부하고 우유", result.text)
        assertFalse(result.send)
        assertTrue("확인하고 보내" in result.problem.orEmpty())

        words.freeze()
        words.hear("그리고 계란")
        assertEquals("두부하고 우유 그리고 계란", words.text)
        assertEquals("두부하고 우유 그리고 계란", words.complete)
    }

    /** 앞서 들은 말을 다시 들려주기 시작한 받아쓰기. */
    private fun replaying(kept: String) = DictatedWords().apply {
        hear(kept)
        forgetUnsettled()
    }

    @Test
    fun `바뀐 인식기가 앞부분을 놓치면 앞글과 새 말을 함께 남기고 보내지 않는다`() {
        val words = replaying("장보기 목록에 두부 넣어 줘")
        words.hear("그리고 계란도")
        words.settle()
        val result = dictated(words, complete = true, finishing = true, send = true, problem = null)
        assertEquals("장보기 목록에 두부 넣어 줘 그리고 계란도", result.text)
        assertFalse(result.send)
        assertTrue("확인하고 보내" in result.problem.orEmpty())
    }

    @Test
    fun `앞부분을 놓쳤고 새 말이 더 길어도 앞글이 남는다`() {
        val words = replaying("두부 넣어 줘")
        words.hear("우유 넣어 줘 그리고 계란도 한 판 넣어 줘")
        words.settle()
        val both = "두부 넣어 줘 우유 넣어 줘 그리고 계란도 한 판 넣어 줘"
        assertEquals(both, words.text)
        assertEquals(Dictated(both, send = false, problem = "말을 끝까지 옮기지 못했을 수 있습니다. 글을 확인하고 보내 주세요."),
            dictated(words, complete = true, finishing = true, send = true, problem = null))
    }

    @Test
    fun `다시 들은 글이 짧아도 새 말이 남는다`() {
        val words = replaying("장보기 목록에 두부 넣어 줘")
        words.hear("두부")
        words.settle()
        assertEquals("장보기 목록에 두부 넣어 줘", words.text)
        words.hear("그리고 계란도")
        val left = dictated(words, complete = false, finishing = false, send = false, problem = null)
        assertTrue(left.text, left.text.startsWith("장보기 목록에 두부 넣어 줘"))
        assertTrue(left.text, left.text.endsWith("그리고 계란도"))
    }

    @Test
    fun `인식기가 두 번 바뀌어도 앞글과 새 말이 남는다`() {
        val words = replaying("장보기 목록에 두부 넣어 줘")
        words.hear("그리고 계란도 한 판 사고")
        words.settle()
        words.hear("우유도")
        words.forgetUnsettled()
        assertEquals("장보기 목록에 두부 넣어 줘 그리고 계란도 한 판 사고 우유도", words.text)
        words.hear("우유도 사자")
        for (said in listOf("장보기 목록에 두부 넣어 줘", "그리고 계란도 한 판 사고", "우유도 사자")) assertTrue(words.text, said in words.text)
        assertTrue(words.missed)
    }

    @Test
    fun `다시 들은 글에 앞글이 모두 있으면 그대로 보낸다`() {
        val words = replaying("내일 파주 날씨 알려 줘")
        words.hear("내일 파주")
        words.settle()
        words.hear("날씨 알려줘. 우산도 챙길까?")
        words.settle()
        assertEquals(
            Dictated("내일 파주 날씨 알려줘. 우산도 챙길까?", send = true, problem = null),
            dictated(words, complete = true, finishing = true, send = true, problem = null),
        )
    }

    private fun sending(words: DictatedWords) = dictated(words, complete = true, finishing = true, send = true, problem = null)

    @Test
    fun `낱말 끝이 달라졌으면 새 글로 바꾸되 보내지 않는다`() {
        val words = replaying("내일 회의 취소하지마")
        words.hear("내일 회의 취소하고")
        words.settle()
        val result = sending(words)
        assertEquals("내일 회의 취소하고", result.text)
        assertFalse(result.send)
        assertTrue("확인하고 보내" in result.problem.orEmpty())
    }

    @Test
    fun `낱말 끝이 달라진 뒤 인식기가 또 바뀌어도 보내지 않는다`() {
        val words = replaying("내일 회의 취소하지마")
        words.hear("내일 회의 취소하고 모레로")
        words.settle()
        words.forgetUnsettled()
        words.hear("옮겨 줘")
        words.settle()
        assertEquals("내일 회의 취소하고 모레로 옮겨 줘", sending(words).text)
        assertFalse(sending(words).send)
    }

    @Test
    fun `다시 듣기를 포기한 뒤에는 이어 말해도 보내지 않는다`() {
        val words = replaying("내일 회의")
        words.settle()
        words.freeze()
        words.hear("알겠지")
        words.settle()
        val result = sending(words)
        assertEquals("내일 회의 알겠지", result.text)
        assertFalse(result.send)
        assertTrue("확인하고 보내" in result.problem.orEmpty())
    }

    @Test
    fun `말하는 중에 끊기고 다른 인식기로 넘어갔으면 보내지 않는다`() {
        val words = DictatedWords()
        words.hear("내일 회의")
        words.freeze()
        words.hear("알겠지")
        assertEquals("내일 회의 알겠지", sending(words).text)
        assertFalse(sending(words).send)
    }

    @Test
    fun `빠진 말 없이 다른 인식기로 넘어갔으면 보낸다`() {
        val words = DictatedWords()
        words.freeze()
        words.hear("내일 회의")
        words.settle()
        words.freeze()
        words.hear("취소해 줘")
        assertEquals(Dictated("내일 회의 취소해 줘", send = true, problem = null), sending(words))
    }

    @Test
    fun `끝까지 옮긴 글만 보내고 덜 옮긴 글은 확인하게 한다`() {
        val words = DictatedWords()
        words.hear("내일 회의 취소")
        assertEquals(Dictated("내일 회의 취소", send = true, problem = null), dictated(words, complete = true, finishing = true, send = true, problem = null))

        val late = dictated(words, complete = false, finishing = true, send = true, problem = null)
        assertEquals("내일 회의 취소", late.text)
        assertFalse(late.send)
        assertTrue("${late.problem}", "확인하고 보내" in late.problem.orEmpty())

        val failed = dictated(words, complete = false, finishing = true, send = true, problem = voiceProblem(SpeechRecognizer.ERROR_NETWORK))
        assertFalse(failed.send)
        assertTrue("인터넷" in failed.problem.orEmpty())

        assertEquals(Dictated("내일 회의 취소", send = false, problem = null), dictated(words, complete = false, finishing = false, send = false, problem = null))
    }

    @Test
    fun `직접 듣는 인식기라는 것은 그 인식기가 그대로일 때만 기억한다`() {
        val google = "com.google.tts/.Recognition 10"
        for (route in VoiceInput.Route.entries) assertEquals(route, knownRoute(savedRoute(route, google, 100), google, 100))
        val saved = savedRoute(VoiceInput.Route.OwnMicrophone, google, 100)
        assertEquals(VoiceInput.Route.Default, knownRoute(saved, "com.google.tts/.Recognition 11", 100))
        assertEquals(VoiceInput.Route.Default, knownRoute(saved, "com.samsung.stt/.Recognition 10", 100))
        assertEquals(VoiceInput.Route.Default, knownRoute(saved, "", 100))
        assertEquals(VoiceInput.Route.Default, knownRoute(null, google, 100))
        assertEquals(VoiceInput.Route.Default, knownRoute("Unknown 100 $google", google, 100))
    }

    @Test
    fun `받아쓰기 방법은 일주일이 지나면 다시 알아본다`() {
        val google = "com.google.tts/.Recognition 10"
        val saved = savedRoute(VoiceInput.Route.OwnMicrophone, google, 100)
        assertEquals(VoiceInput.Route.OwnMicrophone, knownRoute(saved, google, 106))
        assertEquals(VoiceInput.Route.Default, knownRoute(saved, google, 107))
        // 적은 뒤에 폰의 날짜를 앞으로 돌렸다.
        assertEquals(VoiceInput.Route.Default, knownRoute(saved, google, 99))
    }

    @Test
    fun `옮긴 글이 없으면 까닭을 알린다`() {
        val nothing = DictatedWords()
        assertEquals("말소리를 듣지 못했습니다.", dictated(nothing, complete = true, finishing = true, send = true, problem = null).problem)
        assertTrue("옮기지 못했습니다" in dictated(nothing, complete = false, finishing = true, send = true, problem = null).problem.orEmpty())
        assertEquals(null, dictated(nothing, complete = false, finishing = false, send = false, problem = null).problem)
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
