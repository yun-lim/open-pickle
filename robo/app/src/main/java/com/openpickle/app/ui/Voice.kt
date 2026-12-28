package com.openpickle.app.ui

import android.annotation.SuppressLint
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognitionSupport
import android.speech.RecognitionSupportCallback
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.system.ErrnoException
import android.system.Os
import android.system.OsConstants
import androidx.annotation.RequiresApi
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.pm.PackageInfoCompat
import java.io.FileInputStream
import java.time.LocalDate
import kotlin.concurrent.thread
import kotlin.math.log10
import kotlin.math.sqrt

private const val LAST_WORDS_MS = 5_000L
private const val QUIET_LIMIT_MS = 60_000L
private const val RETRY_MS = 300L
private const val MAX_RETRIES = 3
private const val START_LIMIT_MS = 8_000L
private const val READ_LIMIT_MS = 3_000L
private const val SUPPORT_LIMIT_MS = 2_000L
private const val ROUTE_DAYS = 7L
private const val SAMPLE_RATE = 16_000

/** 50ms. 파이프에 한 번에 들어가거나 전혀 들어가지 않는 크기(PIPE_BUF)보다 작다. */
private const val SOUND_BYTES = 1_600

/**
 * 휴대폰에 설치된 음성 인식으로 말을 글로 옮긴다. 소리는 오픈 피클 서버로 가지 않는다.
 *
 * Android 13부터는 앱이 녹음한 소리를 인식기에 넘긴다. 인식기는 넘긴 소리가 닫힐 때까지 한 번에 듣고,
 * 마이크를 열지 않으므로 시작 소리도 내지 않는다. 그럴 수 없는 인식기는 직접 듣게 하고, 끝날 때마다 다시 듣는다.
 */
internal class VoiceInput(private val context: Context) {
    /** 앱의 소리를 읽는 기본 인식기, 기기 안 인식기, 직접 마이크를 여는 기본 인식기. */
    internal enum class Route { Default, OnDevice, OwnMicrophone }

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
    private var microphone: Microphone? = null
    private var route = Route.Default

    private val prefs = context.getSharedPreferences("dictation", Context.MODE_PRIVATE)

    /** 다음에 먼저 쓸 방법. 소리를 읽지 않는 인식기에 매번 다시 넘겨 보지 않게, 그 인식기와 함께 기기에 적어 둔다. */
    private var learned = prefs.getString("route", null)
    private var recognizing = false

    /** 인식기가 듣기 시작했는지. 시작하고도 넘긴 소리를 읽지 않아야 직접 마이크를 여는 인식기다. */
    private var started = false
    private var retries = 0
    private var words = DictatedWords()
    private var sendAfter = false

    val available: Boolean get() = SpeechRecognizer.isRecognitionAvailable(context)

    fun start() {
        if (listening) return
        if (!available) return onProblem("이 휴대폰에 음성 인식 앱이 없어 받아쓸 수 없습니다.")
        listening = true
        words = DictatedWords()
        val first = firstRoute()
        if (first != Route.OwnMicrophone) {
            microphone = openMicrophone() ?: return leave("마이크를 열지 못했습니다. 잠시 뒤 다시 눌러 주세요.")
        }
        listenBy(first)
        restartQuietLimit()
    }

    fun finish(send: Boolean) {
        if (!listening) return
        sendAfter = send
        if (finishing) return
        finishing = true
        level = 0f
        main.removeCallbacks(quietLimit)
        val microphone = microphone
        when {
            // 남은 소리를 마저 넘기고 닫으면 인식기가 마지막 글을 주고 끝난다.
            microphone != null -> microphone.finish()
            recognizing -> recognizer?.stopListening()
            else -> return end(complete = true)
        }
        restartLastWordsLimit()
    }

    /** 받아쓴 말을 버린다. */
    fun cancel() {
        main.removeCallbacksAndMessages(null)
        listening = false
        finishing = false
        sendAfter = false
        level = 0f
        microphone?.close()
        microphone = null
        dropRecognizer()
    }

    /** 바로 듣기를 멈추고, 그때까지 받아쓴 글은 보내지 않고 남긴다. */
    fun leave(problem: String? = null) = end(complete = false, problem)

    private fun end(complete: Boolean, problem: String? = null) {
        if (!listening) return
        val result = dictated(words, complete, finishing, sendAfter, problem)
        cancel()
        if (result.text.isNotEmpty()) onHeard(result.text, result.send)
        result.problem?.let(onProblem)
    }

    private val lastWordsLimit = Runnable { leave() }

    private val quietLimit = Runnable { leave("1분 동안 말소리가 없어 받아쓰기를 마쳤습니다.") }

    private fun restartQuietLimit() = restart(quietLimit, QUIET_LIMIT_MS)

    private fun restartLastWordsLimit() = restart(lastWordsLimit, LAST_WORDS_MS)

    private fun restart(limit: Runnable, delayMs: Long) {
        main.removeCallbacks(limit)
        main.postDelayed(limit, delayMs)
    }

    private fun firstRoute(): Route {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return Route.OwnMicrophone
        val route = knownRoute(learned, recognizerVersion(), today())
        return if (route == Route.OnDevice && !SpeechRecognizer.isOnDeviceRecognitionAvailable(context)) Route.Default else route
    }

    /** 늦게 떠서 소리를 읽지 못한 것일 수 있으면 앱이 떠 있는 동안만 기억한다. */
    private fun learn(route: Route) {
        val recognizer = recognizerVersion()
        learned = savedRoute(route, recognizer, today())
        if (recognizer.isNotEmpty() && (started || route == Route.Default)) prefs.edit().putString("route", learned).apply()
    }

    private fun today(): Long = LocalDate.now().toEpochDay()

    /** 휴대폰에서 고른 기본 인식기와 그 앱의 버전. 알 수 없으면 빈 글이다. */
    private fun recognizerVersion(): String = runCatching {
        val service = Settings.Secure.getString(context.contentResolver, "voice_recognition_service")
        val app = context.packageManager.getPackageInfo(ComponentName.unflattenFromString(service)!!.packageName, 0)
        "$service ${PackageInfoCompat.getLongVersionCode(app)}"
    }.getOrDefault("")

    private fun listenBy(next: Route, using: SpeechRecognizer? = null) {
        if (using == null) dropRecognizer()
        route = next
        retries = 0
        val fresh = using ?: when {
            next == Route.OnDevice && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S ->
                SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
            else -> SpeechRecognizer.createSpeechRecognizer(context)
        }
        recognizer = fresh.apply { setRecognitionListener(Listener(this)) }
        recognize.run()
    }

    private fun dropRecognizer() {
        main.removeCallbacks(recognize)
        main.removeCallbacks(checkReading)
        recognizing = false
        // destroy 만 부르면 마이크를 늦게 놓는 인식기가 있다.
        recognizer?.cancel()
        recognizer?.destroy()
        recognizer = null
    }

    private val recognize = Runnable {
        recognizing = true
        started = false
        val request = request()
        val microphone = microphone
        if (microphone != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            request
                .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, microphone.connect())
                .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, 1)
                .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
                .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, SAMPLE_RATE)
                .putExtra(RecognizerIntent.EXTRA_SEGMENTED_SESSION, RecognizerIntent.EXTRA_AUDIO_SOURCE)
            restart(checkReading, START_LIMIT_MS)
        }
        recognizer?.startListening(request)
    }

    private fun request() = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ko-KR")
        .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)

    /** [replay] 면 글이 되지 않은 소리를 다시 들려준다. 직접 듣는 인식기에는 들려줄 소리가 없다. */
    private fun recognizeAgain(delayMs: Long, replay: Boolean = false) {
        recognizing = false
        main.removeCallbacks(checkReading)
        if (replay && microphone != null) words.forgetUnsettled() else settle()
        microphone?.disconnect()
        if (finishing && microphone?.empty != false) return end(complete = !replay || microphone != null)
        if (!replay && words.unheard) words.freeze()
        restart(recognize, delayMs)
    }

    private fun settle() {
        // 파이프를 읽지 않고 알아들었으면 직접 들은 말이다. 그 소리를 다시 들려주면 같은 말이 또 붙는다.
        val heardItself = words.unsettled && microphone?.wasRead == false
        words.settle()
        if (heardItself) microphone?.clear() else microphone?.settle()
    }

    private val checkReading = Runnable { if (microphone?.wasRead == false) stopOffering() }

    /** 넘긴 소리를 읽지 않는 인식기는 오류를 내지 않고 직접 마이크를 연다. */
    private fun stopOffering() {
        if (route == Route.OnDevice) letRecognizerListen() else tryOnDevice(remember = true, otherwise = ::letRecognizerListen)
    }

    private fun letRecognizerListen() {
        learn(Route.OwnMicrophone)
        words.freeze()
        microphone?.close()
        microphone = null
        if (finishing) leave() else listenBy(Route.OwnMicrophone)
    }

    /**
     * 기기 안 인식기에 한국어가 설치돼 있으면 아직 글이 되지 않은 소리부터 다시 들려준다.
     * 기본 인식기를 먼저 쓰는 까닭은 한국어를 받아쓰는 것이 확인됐고, 기기 안 인식기는 언어를 따로 받아야 하기 때문이다.
     */
    private fun tryOnDevice(remember: Boolean, otherwise: () -> Unit) {
        val microphone = microphone
        if (microphone == null || route == Route.OnDevice || Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            !SpeechRecognizer.isOnDeviceRecognitionAvailable(context)
        ) return otherwise()
        dropRecognizer()
        if (finishing) restartLastWordsLimit()
        val candidate = SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
        recognizer = candidate
        askKorean(candidate) { korean ->
            if (korean) {
                if (remember) learn(Route.OnDevice)
                if (finishing) restartLastWordsLimit()
                words.forgetUnsettled()
                listenBy(Route.OnDevice, candidate)
            } else otherwise()
        }
    }

    @RequiresApi(Build.VERSION_CODES.TIRAMISU)
    private fun askKorean(candidate: SpeechRecognizer, then: (Boolean) -> Unit) {
        var waiting = true
        fun answer(korean: Boolean) {
            if (!waiting) return
            waiting = false
            if (recognizer === candidate) then(korean)
        }
        candidate.checkRecognitionSupport(request(), context.mainExecutor, object : RecognitionSupportCallback {
            override fun onSupportResult(support: RecognitionSupport) =
                answer(support.installedOnDeviceLanguages.any { it.startsWith("ko") })

            override fun onError(error: Int) = answer(false)
        })
        main.postDelayed({ answer(false) }, SUPPORT_LIMIT_MS)
    }

    @SuppressLint("MissingPermission") // 화면이 먼저 허용을 받는다. 없으면 열리지 않는다.
    private fun openMicrophone(): Microphone? {
        val format = AudioFormat.ENCODING_PCM_16BIT
        val channel = AudioFormat.CHANNEL_IN_MONO
        val size = maxOf(AudioRecord.getMinBufferSize(SAMPLE_RATE, channel, format), SOUND_BYTES * 20)
        val record = runCatching { AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, SAMPLE_RATE, channel, format, size) }
            .getOrNull() ?: return null
        runCatching { record.startRecording() }
        if (record.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
            record.release()
            return null
        }
        return Microphone(record).apply {
            onLevel = { main.post { if (microphone === this && !finishing) level = it } }
            onLost = { main.post { if (microphone === this) leave("마이크가 끊겼습니다. 다시 눌러 주세요.") } }
            start()
        }
    }

    private inner class Listener(private val source: SpeechRecognizer) : RecognitionListener {
        private val current: Boolean get() = recognizer === source && recognizing

        override fun onReadyForSpeech(params: Bundle?) {
            if (!current) return
            started = true
            if (microphone?.wasRead == false) restart(checkReading, READ_LIMIT_MS)
        }

        override fun onPartialResults(partial: Bundle?) = hear(partial)

        override fun onSegmentResults(segment: Bundle) {
            if (!current) return
            hear(segment)
            settle()
            retries = 0
        }

        override fun onEndOfSegmentedSession() {
            if (current) recognizeAgain(RETRY_MS)
        }

        override fun onResults(results: Bundle?) {
            if (!current) return
            hear(results)
            retries = 0
            // 앱이 녹음하는 동안에는 늦게 이어도 빠지는 말이 없다.
            recognizeAgain(if (microphone == null) 0 else RETRY_MS)
        }

        private fun hear(results: Bundle?) {
            val heard = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
            if (!current || heard.isNullOrBlank()) return
            started = true
            if (words.hear(heard) && !finishing) restartQuietLimit()
        }

        override fun onRmsChanged(rms: Float) {
            if (current && microphone == null) level = (rms / 10f).coerceIn(0f, 1f)
        }

        override fun onError(error: Int) {
            if (!current) return
            val quiet = error == SpeechRecognizer.ERROR_NO_MATCH || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT
            val network = error == SpeechRecognizer.ERROR_NETWORK || error == SpeechRecognizer.ERROR_NETWORK_TIMEOUT ||
                error == SpeechRecognizer.ERROR_SERVER
            val refused = error == SpeechRecognizer.ERROR_CLIENT || error == SpeechRecognizer.ERROR_AUDIO
            val passing = refused || error == SpeechRecognizer.ERROR_RECOGNIZER_BUSY ||
                error == SpeechRecognizer.ERROR_SERVER_DISCONNECTED
            when {
                network -> tryOnDevice(remember = false) { leave(voiceProblem(error)) }
                passing && retries++ < MAX_RETRIES -> recognizeAgain(RETRY_MS, replay = true)
                (quiet || refused) && microphone?.wasRead == false -> stopOffering()
                quiet -> recognizeAgain(RETRY_MS)
                else -> {
                    if (route == Route.OnDevice) learn(Route.Default)
                    leave(voiceProblem(error))
                }
            }
        }

        override fun onBeginningOfSpeech() = Unit
        override fun onBufferReceived(buffer: ByteArray?) = Unit
        override fun onEndOfSpeech() = Unit
        override fun onEvent(type: Int, params: Bundle?) = Unit
    }
}

internal fun savedRoute(route: VoiceInput.Route, recognizer: String, day: Long): String = "$route $day $recognizer"

/**
 * [saved] 에 적어 둔 방법. 인식기 앱이 바뀌거나 업데이트됐으면 처음부터 다시 알아본다. 한 번 늦게 읽은 것을 잘못
 * 적었거나 기기 안 한국어를 나중에 설치했을 수 있어, 적은 지 일주일이 지나도 다시 알아본다.
 */
internal fun knownRoute(saved: String?, recognizer: String, today: Long): VoiceInput.Route =
    VoiceInput.Route.entries.find { route ->
        (0L until ROUTE_DAYS).any { saved == savedRoute(route, recognizer, today - it) }
    } ?: VoiceInput.Route.Default

/**
 * 마이크 소리를 인식기가 읽는 파이프로 흘려보낸다. 소리는 파일로 남기지 않는다.
 * 인식기를 바꿀 때 다시 들려주려고 아직 글이 되지 않은 소리만 메모리에 둔다.
 */
private class Microphone(private val record: AudioRecord) {
    var onLevel: (Float) -> Unit = {}
    var onLost: () -> Unit = {}

    private val sounds = ArrayDeque<ByteArray>()
    private var poured = 0
    private var written = 0L
    private var read: ParcelFileDescriptor? = null
    private var write: ParcelFileDescriptor? = null

    @Volatile private var recording = true

    @Volatile private var closed = false

    private val unread: Int get() = read?.let { FileInputStream(it.fileDescriptor).available() } ?: 0

    /** 지금 파이프에서 인식기가 한 번이라도 읽었는지. */
    val wasRead: Boolean @Synchronized get() = unread < written

    /** 녹음이 끝났고 글로 바꿀 소리도 남지 않았는지. */
    val empty: Boolean @Synchronized get() = !recording && sounds.isEmpty()

    fun start() {
        thread(name = "dictation") {
            val sound = ByteArray(SOUND_BYTES)
            while (recording) {
                val size = record.read(sound, 0, sound.size)
                if (size <= 0) {
                    if (recording) onLost()
                    break
                }
                onLevel(soundLevel(sound, size))
                pour(sound.copyOf(size))
            }
            record.release()
            while (!closed) {
                pour(null)
                Thread.sleep(20)
            }
            disconnect()
        }
    }

    /** 새 파이프를 만들어 인식기가 읽을 쪽을 준다. 글이 되지 않은 소리부터 넣는다. */
    @RequiresApi(Build.VERSION_CODES.R)
    @Synchronized
    fun connect(): ParcelFileDescriptor {
        disconnect()
        val (out, into) = ParcelFileDescriptor.createPipe()
        // 인식기가 읽지 않아도 녹음이 막히지 않게 한다.
        Os.fcntlInt(into.fileDescriptor, OsConstants.F_SETFL, OsConstants.O_NONBLOCK)
        read = out
        write = into
        written = 0
        return out
    }

    @Synchronized
    fun disconnect() {
        read?.close()
        write?.close()
        read = null
        write = null
        poured = 0
    }

    @Synchronized
    private fun pour(sound: ByteArray?) {
        if (sound != null) sounds += sound
        val into = write ?: return
        try {
            while (poured < sounds.size) {
                val next = sounds[poured]
                Os.write(into.fileDescriptor, next, 0, next.size)
                poured++
                written += next.size
            }
        } catch (_: ErrnoException) {
            // 가득 찼다. 다음 차례에 이어 넣는다.
            return
        }
        if (!recording) {
            into.close()
            write = null
        }
    }

    /** 인식기가 읽은 소리는 글이 됐다. 읽지 않은 소리는 다음 파이프에 다시 넣게 둔다. */
    @Synchronized
    fun settle() {
        val waiting = minOf(poured, (unread + SOUND_BYTES - 1) / SOUND_BYTES)
        repeat(poured - waiting) { sounds.removeFirst() }
        poured = waiting
    }

    /** 지금까지의 소리를 다시 들려주지 않는다. */
    @Synchronized
    fun clear() {
        sounds.clear()
        poured = 0
    }

    /** 마이크를 놓고, 남은 소리를 마저 넘긴 뒤 파이프를 닫는다. */
    fun finish() {
        recording = false
    }

    fun close() {
        recording = false
        closed = true
        runCatching { record.stop() }
    }
}

/** 받아쓴 글. 확정된 말 뒤에 아직 바뀔 수 있는 말을 붙인다. */
internal class DictatedWords {
    private var before = ""
    private var settled = ""
    private var saying = ""

    /** 소리를 다시 들려주기 전에 들은 말. */
    private var kept = ""

    /** 빠지거나 달라졌을 수 있는 말을 확정한 적이 있는지. 받아쓰기가 끝날 때까지 남는다. */
    private var cut = false

    private val heard: String get() = joinWords(settled, saying)

    val unsettled: Boolean get() = saying.isNotEmpty()

    /** 다시 들은 말이 아직 앞서 들은 말을 따라가는 중이고 새 말은 없다. */
    private val behind: Boolean get() = heard.length < kept.length && repeats(heard, kept)

    /** 다시 들은 말과 앞서 들은 말. 서로 다르면 어느 쪽도 버리지 않는다. */
    private val both: String get() = when {
        behind -> kept
        missed -> joinWords(kept, heard)
        else -> heard
    }

    /** 지금까지의 글. */
    val text: String get() = joinWords(before, both)

    /** 다시 들려준 소리까지 끝까지 들은 뒤의 글. */
    val complete: String get() = joinWords(before, if (missed) both else heard)

    /** 다시 들려줬지만 앞서 들은 말이 모두 다시 나오지는 않았는지. */
    val missed: Boolean get() = !repeats(kept, heard)

    /** 빠지거나 달라진 말이 있을 수 있는지. 앞서 들은 낱말이 끝까지 그대로 다시 나와야 확인 없이 보낸다. */
    val doubtful: Boolean get() = cut || !repeats(kept, heard, endings = true)

    /** 다시 들려줬지만 하나도 알아듣지 못했는지. */
    val unheard: Boolean get() = heard.isEmpty() && kept.isNotEmpty()

    /** 앞서 들은 것과 다르면 true. */
    fun hear(words: String): Boolean {
        val changed = words.trim() != saying
        saying = words.trim()
        return changed
    }

    /** 최종 결과를 비워 보내는 인식기가 있어, 마지막으로 들은 말을 확정한다. */
    fun settle() {
        settled = heard
        saying = ""
    }

    /** 확정되지 않은 말을 처음부터 다시 듣는다. */
    fun forgetUnsettled() {
        if (!behind) {
            if (missed) {
                kept = both
            } else {
                cut = doubtful
                before = joinWords(before, settled)
                kept = saying
            }
            settled = ""
        }
        saying = ""
    }

    /** 더 다시 듣지 않는다. 지금까지의 글을 확정한다. */
    fun freeze() {
        cut = doubtful || unsettled
        before = text
        settled = ""
        saying = ""
        kept = ""
    }
}

/**
 * [words] 의 낱말이 [heard] 에 순서대로 모두 나오는지. 인식기마다 띄어쓰기와 문장 부호, 낱말 끝이 달라
 * 붙여 놓고 낱말의 앞 절반만 견준다. [endings] 면 낱말 끝까지 견준다.
 */
private fun repeats(words: String, heard: String, endings: Boolean = false): Boolean {
    val all = heard.filter(Char::isLetterOrDigit)
    var from = 0
    return words.split(' ').map { it.filter(Char::isLetterOrDigit) }.filter(String::isNotEmpty).all { word ->
        val stem = if (endings) word else word.take(maxOf(2, (word.length + 1) / 2))
        val at = all.indexOf(stem, from, ignoreCase = true)
        from = at + stem.length
        at >= 0
    }
}

internal data class Dictated(val text: String, val send: Boolean, val problem: String?)

/** 받아쓰기를 마칠 때 남길 글과 안내. 끝까지 옮긴 글만 보내고, 덜 옮겼으면 사용자가 확인하고 보내게 한다. */
internal fun dictated(words: DictatedWords, complete: Boolean, finishing: Boolean, send: Boolean, problem: String?): Dictated {
    val whole = complete && !words.doubtful
    val text = if (complete) words.complete else words.text
    return Dictated(
        text = text,
        send = whole && send && text.isNotEmpty(),
        problem = when {
            problem != null -> problem
            whole -> if (text.isEmpty()) voiceProblem(SpeechRecognizer.ERROR_NO_MATCH) else null
            !finishing -> null
            text.isEmpty() -> "말을 글로 옮기지 못했습니다. 다시 눌러 주세요."
            else -> "말을 끝까지 옮기지 못했을 수 있습니다. 글을 확인하고 보내 주세요."
        },
    )
}

/** 16비트 소리의 크기를 0~1 로 바꾼다. 조용한 방은 0, 가까이서 하는 말은 1 에 가깝다. */
internal fun soundLevel(sound: ByteArray, size: Int): Float {
    var sum = 0.0
    for (i in 0 until size - 1 step 2) {
        val sample = (sound[i + 1].toInt() shl 8) or (sound[i].toInt() and 0xff)
        sum += sample.toDouble() * sample
    }
    val rms = sqrt(sum / (size / 2).coerceAtLeast(1))
    return if (rms < 1) 0f else ((20 * log10(rms / 32_768) + 55) / 40).toFloat().coerceIn(0f, 1f)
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
