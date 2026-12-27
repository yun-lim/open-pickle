package com.openpickle.app.ui

import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.util.Locale

private const val LAST_WORDS_MS = 5_000L
private const val SPOKEN_MAX_CHARS = 1_200
private const val SPOKEN_CHUNK_CHARS = 300

/** 듣는 중. [heard] 는 지금까지 알아들은 말, [level] 은 0~1 의 소리 크기다. */
internal data class Listening(val heard: String = "", val level: Float = 0f)

/** 폰에 설치된 음성 인식으로 말을 글로 옮긴다. 소리는 오픈 피클 서버로 가지 않는다. */
internal class VoiceInput(private val context: Context) {
    var listening by mutableStateOf<Listening?>(null)
        private set

    /** 말이 끝나면 부른다. */
    var onHeard: (String) -> Unit = {}

    /** 듣지 못한 이유와, 그때까지 알아들은 말. */
    var onProblem: (message: String, heard: String) -> Unit = { _, _ -> }

    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null

    val available: Boolean get() = SpeechRecognizer.isRecognitionAvailable(context)

    fun start() {
        if (listening != null) return
        listening = Listening()
        val request = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ko-KR")
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            // 말하다 잠깐 생각해도 끊지 않는다. 따르지 않는 인식기도 있다.
            .putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 2_000)
            .putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, 2_000)
        recognizer = SpeechRecognizer.createSpeechRecognizer(context).apply {
            setRecognitionListener(listener)
            startListening(request)
        }
    }

    /** 말을 마쳤다. 마지막 말을 알아들을 때까지만 기다린다. */
    fun finish() {
        if (listening == null) return
        recognizer?.stopListening()
        main.postDelayed(::conclude, LAST_WORDS_MS)
    }

    /** 들은 말을 버린다. */
    fun cancel() {
        main.removeCallbacksAndMessages(null)
        listening = null
        // destroy 만 부르면 마이크를 늦게 놓는 인식기가 있다.
        recognizer?.cancel()
        recognizer?.destroy()
        recognizer = null
    }

    private fun conclude(heard: String = listening?.heard.orEmpty()) {
        if (listening == null) return
        cancel()
        if (heard.isBlank()) onProblem("말소리를 듣지 못했습니다.", "") else onHeard(heard.trim())
    }

    private val listener = object : RecognitionListener {
        override fun onPartialResults(partial: Bundle?) {
            partial.words()?.let { listening = listening?.copy(heard = it) }
        }

        override fun onResults(results: Bundle?) = conclude(results.words() ?: listening?.heard.orEmpty())

        override fun onRmsChanged(rms: Float) {
            listening = listening?.copy(level = (rms / 10f).coerceIn(0f, 1f))
        }

        override fun onError(error: Int) {
            val heard = listening?.heard ?: return
            cancel()
            onProblem(voiceProblem(error), heard)
        }

        override fun onReadyForSpeech(params: Bundle?) = Unit
        override fun onBeginningOfSpeech() = Unit
        override fun onBufferReceived(buffer: ByteArray?) = Unit
        override fun onEndOfSpeech() = Unit
        override fun onEvent(type: Int, params: Bundle?) = Unit
    }

    private fun Bundle?.words(): String? =
        this?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.takeIf { it.isNotBlank() }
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

/** 폰에 설치된 음성으로 답을 읽는다. */
internal class VoiceOutput(private val context: Context) {
    var speaking by mutableStateOf(false)
        private set
    var onProblem: (String) -> Unit = {}

    private val main = Handler(Looper.getMainLooper())
    private val audio = context.getSystemService(AudioManager::class.java)
    private val voice = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_ASSISTANT)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
        .build()

    // 읽는 동안 음악 소리를 줄인다.
    private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
        .setAudioAttributes(voice)
        .setOnAudioFocusChangeListener { change -> if (change == AudioManager.AUDIOFOCUS_LOSS) stop() }
        .build()
    private var engine: TextToSpeech? = null
    private var ready = false
    private var waiting: List<String> = emptyList()
    private var turn = 0

    /** 앞서 읽던 것은 멈추고 읽는다. */
    fun speak(text: String) {
        val chunks = spokenChunks(text)
        if (chunks.isEmpty()) return
        turn++
        speaking = true
        waiting = chunks
        if (ready) read() else if (engine == null) {
            engine = TextToSpeech(context) { status -> main.post { prepare(status) } }
        }
    }

    fun stop() {
        turn++
        waiting = emptyList()
        if (!speaking) return
        engine?.stop()
        finish()
    }

    fun release() {
        stop()
        main.removeCallbacksAndMessages(null)
        engine?.shutdown()
        engine = null
        ready = false
    }

    private fun prepare(status: Int) {
        val speech = engine ?: return
        if (status != TextToSpeech.SUCCESS || speech.setLanguage(Locale.KOREA) < TextToSpeech.LANG_AVAILABLE) {
            speech.shutdown()
            engine = null
            if (speaking) onProblem("이 휴대폰에 한국어로 읽어 주는 음성이 없어 답을 읽지 못했습니다.")
            finish()
            return
        }
        speech.setAudioAttributes(voice)
        speech.setOnUtteranceProgressListener(progress)
        ready = true
        if (speaking) read()
    }

    private fun read() {
        audio?.requestAudioFocus(focus)
        waiting.forEachIndexed { index, chunk ->
            val mode = if (index == 0) TextToSpeech.QUEUE_FLUSH else TextToSpeech.QUEUE_ADD
            engine?.speak(chunk, mode, null, if (index == waiting.lastIndex) "$turn:last" else "$turn:$index")
        }
        waiting = emptyList()
    }

    private fun finish() {
        speaking = false
        audio?.abandonAudioFocusRequest(focus)
    }

    private val progress = object : UtteranceProgressListener() {
        override fun onStart(id: String?) = Unit
        override fun onDone(id: String?) {
            main.post { if (id == "$turn:last") finish() }
        }

        @Deprecated("Deprecated in Java")
        override fun onError(id: String?) = onError(id, TextToSpeech.ERROR)
        override fun onError(id: String?, code: Int) {
            main.post {
                if (id?.substringBefore(':') != "$turn") return@post
                stop()
                onProblem("답을 끝까지 읽지 못했습니다.")
            }
        }
    }
}

private const val LINK = '\u0000'
private const val LINK_LABEL_MAX_CHARS = 12
// 서버가 링크 뒤에 붙이는 표시. 주소를 읽지 않으므로 함께 뺀다.
private const val UNSEEN = "(열어 보지 못한 주소)"
private val symbols = Regex("""[\p{So}&&[^°℃]]|[\uFE0F\u200D•]""")
private val span = Regex("""(?<=[\d시분일월년])\s*[~∼]\s*(?=[\d가-힣])""")
private val sentenceEnd = Regex("""(?<=[.!?…])\s+|\n+""")

/** 화면용 답을 소리 내어 읽을 글로 바꾼다. 주소, 그림 글자, 실행 기록은 읽지 않는다. */
internal fun spokenText(reply: String): String {
    val blocks = parseReplyBlocks("\n$reply".substringBefore("\n[실행 기록]"))
    val text = blocks.joinToString("\n") { block ->
        when (block) {
            is ReplyBlock.Prose -> spoken(block.spans)
            is ReplyBlock.Table -> block.rows.joinToString("\n") { row ->
                row.map(::spoken).filter(String::isNotBlank).joinToString(", ") + "."
            }
            ReplyBlock.Rule -> ""
        }
    }
    val lines = text.replace(UNSEEN, "").replace(symbols, "").replace(span, "에서 ").lines()
        // "근거: 주소" 처럼 주소를 빼면 이름표만 남는 줄은 읽지 않는다.
        .filterNot { LINK in it && it.count(Char::isLetterOrDigit) <= LINK_LABEL_MAX_CHARS }
        .map { it.replace("$LINK", "").replace(Regex("""\(\s*\)"""), "").replace(Regex("""\s+"""), " ").trim() }
        .filter { line -> line.any(Char::isLetterOrDigit) }
    return lines.joinToString("\n")
}

private fun spoken(spans: List<ReplySpan>): String = spans.joinToString("") { span ->
    when {
        span.style != ReplyStyle.Link -> span.text
        span.text.startsWith("http", ignoreCase = true) -> "$LINK"
        else -> span.text.substringBeforeLast(" (")
    }
}

/** 읽기 엔진은 긴 글을 한 번에 받지 못한다. 문장에서 나누고, 너무 길면 나머지는 화면에 맡긴다. */
internal fun spokenChunks(text: String): List<String> {
    val chunks = mutableListOf<String>()
    var used = 0
    for (sentence in text.split(sentenceEnd).filter(String::isNotBlank)) {
        if (used > 0 && used + sentence.length > SPOKEN_MAX_CHARS) {
            chunks += "나머지는 화면에서 확인해 주세요."
            break
        }
        used += sentence.length
        for (part in sentence.chunked(SPOKEN_CHUNK_CHARS)) {
            val last = chunks.lastOrNull()
            if (last != null && last.length + part.length < SPOKEN_CHUNK_CHARS) chunks[chunks.lastIndex] = "$last\n$part"
            else chunks += part
        }
    }
    return chunks
}
