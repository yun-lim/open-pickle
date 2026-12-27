package com.openpickle.app.ui

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

private const val LAST_WORDS_MS = 5_000L
private const val QUIET_LIMIT_MS = 60_000L
private const val RETRY_MS = 300L
private const val MAX_RETRIES = 3

/**
 * 휴대폰에 설치된 음성 인식으로 말을 글로 옮긴다. 소리는 오픈 피클 서버로 가지 않는다.
 *
 * 인식기는 말이 끊기면 스스로 끝난다. 사용자가 끝낼 때까지 다시 듣고 글을 이어 붙인다.
 */
internal class VoiceInput(private val context: Context) {
    var listening by mutableStateOf(false)
        private set

    /** 중지나 전송을 누른 뒤 마지막 말을 글로 바꾸는 중. */
    var finishing by mutableStateOf(false)
        private set

    /** 0~1 의 소리 크기. */
    var level by mutableFloatStateOf(0f)
        private set

    /** 받아쓴 글과, 전송을 눌러 끝냈는지. */
    var onHeard: (text: String, send: Boolean) -> Unit = { _, _ -> }
    var onProblem: (String) -> Unit = {}

    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var recognizing = false
    private var retries = 0
    private var said = ""
    private var saying = ""
    private var sendAfter = false

    val available: Boolean get() = SpeechRecognizer.isRecognitionAvailable(context)

    fun start() {
        if (listening) return
        listening = true
        retries = 0
        said = ""
        saying = ""
        recognizer = SpeechRecognizer.createSpeechRecognizer(context).apply { setRecognitionListener(listener) }
        recognize.run()
        restartQuietLimit()
    }

    fun finish(send: Boolean) {
        if (!listening) return
        sendAfter = send
        if (finishing) return
        finishing = true
        if (!recognizing) return conclude()
        recognizer?.stopListening()
        main.postDelayed(::conclude, LAST_WORDS_MS)
    }

    /** 받아쓴 말을 버린다. */
    fun cancel() {
        main.removeCallbacksAndMessages(null)
        listening = false
        finishing = false
        recognizing = false
        sendAfter = false
        level = 0f
        // destroy 만 부르면 마이크를 늦게 놓는 인식기가 있다.
        recognizer?.cancel()
        recognizer?.destroy()
        recognizer = null
    }

    /** 바로 듣기를 멈추고, 그때까지 받아쓴 글은 보내지 않고 남긴다. */
    fun leave(problem: String? = null) {
        if (!listening) return
        val text = joinWords(said, saying)
        cancel()
        if (text.isNotEmpty()) onHeard(text, false)
        problem?.let(onProblem)
    }

    private fun conclude() {
        if (!listening) return
        val text = joinWords(said, saying)
        val send = sendAfter
        cancel()
        if (text.isEmpty()) onProblem(voiceProblem(SpeechRecognizer.ERROR_NO_MATCH)) else onHeard(text, send)
    }

    private val recognize = Runnable {
        recognizing = true
        recognizer?.startListening(
            Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ko-KR")
                .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true),
        )
    }

    private val quietLimit = Runnable { leave("1분 동안 말소리가 없어 받아쓰기를 마쳤습니다.") }

    private fun restartQuietLimit() {
        main.removeCallbacks(quietLimit)
        main.postDelayed(quietLimit, QUIET_LIMIT_MS)
    }

    private fun recognizeAgain(delayMs: Long) {
        recognizing = false
        said = joinWords(said, saying)
        saying = ""
        if (finishing) conclude() else main.postDelayed(recognize, delayMs)
    }

    private val listener = object : RecognitionListener {
        override fun onPartialResults(partial: Bundle?) {
            partial.words()?.let { hear(it) }
        }

        override fun onResults(results: Bundle?) {
            results.words()?.let { hear(it) }
            recognizeAgain(0)
        }

        private fun hear(words: String) {
            if (words != saying) restartQuietLimit()
            saying = words
            retries = 0
        }

        override fun onRmsChanged(rms: Float) {
            level = (rms / 10f).coerceIn(0f, 1f)
        }

        override fun onError(error: Int) {
            if (!listening) return
            val quiet = error == SpeechRecognizer.ERROR_NO_MATCH || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT
            val passing = error == SpeechRecognizer.ERROR_RECOGNIZER_BUSY || error == SpeechRecognizer.ERROR_CLIENT
            when {
                finishing || quiet || passing && retries++ < MAX_RETRIES -> recognizeAgain(RETRY_MS)
                else -> leave(voiceProblem(error))
            }
        }

        override fun onReadyForSpeech(params: Bundle?) = Unit
        override fun onBeginningOfSpeech() = Unit
        override fun onBufferReceived(buffer: ByteArray?) = Unit
        override fun onEndOfSpeech() = Unit
        override fun onEvent(type: Int, params: Bundle?) = Unit
    }

    private fun Bundle?.words(): String? =
        this?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim()?.takeIf { it.isNotEmpty() }
}

/** 이미 있는 글 뒤에 새로 받아쓴 말을 잇는다. */
internal fun joinWords(before: String, added: String): String = when {
    before.isBlank() -> added.trim()
    added.isBlank() -> before
    before.last().isWhitespace() -> before + added.trim()
    else -> "$before ${added.trim()}"
}

internal fun voiceProblem(error: Int): String = when (error) {
    SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "말소리를 듣지 못했습니다."
    SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT, SpeechRecognizer.ERROR_SERVER ->
        "음성 인식에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요."
    SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "휴대폰 설정에서 마이크 사용을 허용해 주세요."
    SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED, SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE ->
        "이 휴대폰의 음성 인식에 한국어가 없습니다."
    SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> "음성 인식이 다른 곳에서 쓰이고 있습니다. 잠시 뒤 다시 눌러 주세요."
    else -> "음성 인식이 멈췄습니다. 다시 눌러 주세요."
}
