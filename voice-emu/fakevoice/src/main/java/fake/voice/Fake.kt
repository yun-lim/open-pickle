package fake.voice

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.speech.RecognitionListener
import android.speech.RecognitionService
import android.speech.RecognitionSupport
import android.speech.RecognitionSupportCallback
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import java.io.File
import java.util.Locale
import kotlin.concurrent.thread

private const val TAG = "FakeVoice"
private fun words(text: String) = Bundle().apply { putStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION, arrayListOf(text)) }

class Open : Activity() {
    override fun onCreate(state: Bundle?) { super.onCreate(state); finish() }
}

/** adb 가 시키는 말을 알아들은 것처럼 돌려준다. 넘겨받은 소리는 실제로 읽어 몇 바이트인지 남긴다. */
open class Ears : RecognitionService() {
    open val label = "ears"
    override fun onStartListening(intent: Intent, callback: Callback) {
        @Suppress("DEPRECATION")
        val audio = intent.getParcelableExtra<ParcelFileDescriptor>(RecognizerIntent.EXTRA_AUDIO_SOURCE)
        val how = listOf("CHANNEL_COUNT", "ENCODING", "SAMPLING_RATE").joinToString(",") { intent.getIntExtra("android.speech.extra.AUDIO_SOURCE_$it", -1).toString() }
        Log.i(TAG, "${label} listen lang=${intent.getStringExtra(RecognizerIntent.EXTRA_LANGUAGE)} partial=${intent.getBooleanExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)} audio=${audio != null} format=$how segmented=${intent.getStringExtra(RecognizerIntent.EXTRA_SEGMENTED_SESSION)}")
        // 마이크를 실제로 열지 않으므로, 소리를 직접 다루는 인식기처럼 권한 확인을 넘겨받는다.
        createContext(android.content.ContextParams.Builder().setNextAttributionSource(callback.callingAttributionSource).build())
        now = callback; last = ""
        if (nextError != 0) { val e = nextError; if (!stubborn) nextError = 0; now = null; Log.i(TAG, "${label} refuse $e"); callback.error(e); return }
        callback.readyForSpeech(Bundle())
        if (audio == null || !readsPipe) return
        thread {
            var total = 0L; var told = 0L; var loud = 0
            val buffer = ByteArray(3_200)
            runCatching {
                ParcelFileDescriptor.AutoCloseInputStream(audio).use { from ->
                    while (now === callback) {
                        val n = from.read(buffer)
                        if (n < 0) break
                        total += n; for (i in 0 until n) if (buffer[i].toInt() != 0) loud++
                        if (total - told >= 32_000) { told = total; Log.i(TAG, "${label} read $total") }
                    }
                }
            }.onFailure { Log.i(TAG, "${label} read failed $it") }
            Log.i(TAG, "${label} eof total=$total nonzero=$loud current=${now === callback}")
            Handler(Looper.getMainLooper()).post {
                if (now !== callback || silent) return@post
                now = null
                if (segments) { if (last.isNotEmpty()) callback.segmentResults(words(last)); callback.endOfSegmentedSession() }
                else if (last.isEmpty()) callback.error(SpeechRecognizer.ERROR_NO_MATCH) else callback.results(words(last))
            }
        }
    }
    override fun onStopListening(callback: Callback) {
        Log.i(TAG, "${label} stop last=$last")
        if (!silent) { now = null; if (last.isEmpty()) callback.error(SpeechRecognizer.ERROR_NO_MATCH) else callback.results(words(last)) }
    }
    override fun onCancel(callback: Callback) { Log.i(TAG, "${label} cancel"); if (now === callback) now = null }
    override fun onCheckRecognitionSupport(intent: Intent, support: SupportCallback) {
        Log.i(TAG, "${label} support asked")
        support.onSupportResult(RecognitionSupport.Builder().addInstalledOnDeviceLanguage("ko-KR").build())
    }
    companion object {
        @Volatile var now: Callback? = null
        @Volatile var last = ""
        var silent = false; var segments = true; var readsPipe = true; var nextError = 0; var stubborn = false
    }
}

class PhoneEars : Ears() { override val label = "phone-ears" }

class Say : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val ears = Ears.now
        Log.i(TAG, "say ${intent.extras?.keySet()?.joinToString()} listening=${ears != null}")
        intent.getStringExtra("mode")?.split(",")?.forEach {
            val (k, v) = it.split("=")
            when (k) { "silent" -> Ears.silent = v == "1"; "segments" -> Ears.segments = v == "1"; "pipe" -> Ears.readsPipe = v == "1"; "next" -> Ears.nextError = v.toInt(); "stubborn" -> Ears.stubborn = v == "1" }
        }
        intent.getStringExtra("rms")?.let { ears?.rmsChanged(it.toFloat()) }
        intent.getStringExtra("partial")?.let { Ears.last = it; ears?.partialResults(words(it)) }
        intent.getStringExtra("segment")?.let { Ears.last = ""; ears?.endOfSpeech(); ears?.segmentResults(words(it)) }
        intent.getStringExtra("final")?.let { Ears.now = null; ears?.endOfSpeech(); ears?.results(words(it)) }
        intent.getStringExtra("error")?.let { Ears.now = null; ears?.error(it.toInt()) }
    }
}

/** 이 휴대폰의 진짜 인식기에 앱과 같은 방식으로 소리를 넘겨 본다. */
class Probe : Activity() {
    private lateinit var tts: TextToSpeech
    private var held: ParcelFileDescriptor? = null
    // 놓치면 정리되면서 듣기가 취소된다.
    private val kept = mutableListOf<SpeechRecognizer>()
    private fun note(text: String) { Log.i(TAG, "probe $text") }
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val onDevice = intent.getBooleanExtra("ondevice", false)
        ask(onDevice)
        val given = File(getExternalFilesDir(null), "speech.wav")
        if (given.exists()) { note("using the given speech"); return listen(onDevice, given, given) }
        val one = File(filesDir, "one.wav"); val two = File(filesDir, "two.wav")
        tts = TextToSpeech(this, { status ->
            note("tts status=$status korean=${tts.setLanguage(Locale.KOREA)} voice=${tts.voice?.name}")
            tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(id: String?) = Unit
                override fun onDone(id: String?) { note("tts done $id"); if (id == "two") runOnUiThread { listen(onDevice, one, two) } }
                @Deprecated("") override fun onError(id: String?) { note("tts failed $id") }
            })
            tts.synthesizeToFile("내일 날씨 알려 줘", null, one, "one"); tts.synthesizeToFile("우산도 챙겨야 할까", null, two, "two")
        }, "com.google.android.tts")
    }
    private fun request() = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ko-KR").putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
    private fun ask(onDevice: Boolean) {
        note("on-device available=${SpeechRecognizer.isOnDeviceRecognitionAvailable(this)}")
        for (which in listOf("default", "on-device")) runCatching {
            val r = if (which == "default") SpeechRecognizer.createSpeechRecognizer(this) else SpeechRecognizer.createOnDeviceSpeechRecognizer(this)
            kept += r
            r.checkRecognitionSupport(request(), mainExecutor, object : RecognitionSupportCallback {
                override fun onSupportResult(s: RecognitionSupport) = note("support $which installed=${s.installedOnDeviceLanguages} pending=${s.pendingOnDeviceLanguages} online=${s.onlineLanguages.filter { it.startsWith("ko") }} supported=${s.supportedOnDeviceLanguages.filter { it.startsWith("ko") }} of ${s.supportedOnDeviceLanguages.size}")
                override fun onError(e: Int) = note("support $which error=$e")
            })
        }.onFailure { note("support $which failed $it") }
    }
    /** WAV 에서 샘플레이트와 소리만 꺼낸다. */
    private fun pcm(file: File): Pair<Int, ByteArray> {
        val b = file.readBytes()
        fun int(at: Int) = (0..3).sumOf { (b[at + it].toInt() and 255) shl (8 * it) }
        var at = 12
        while (String(b, at, 4) != "data") at += 8 + int(at + 4)
        val raw = b.copyOfRange(at + 8, minOf(b.size, at + 8 + int(at + 4).let { if (it <= 0) b.size else it }))
        // 앱처럼 16kHz 로 넘긴다.
        val step = int(24) / 16_000
        fun sample(i: Int) = if (2 * i + 1 < raw.size) (raw[2 * i + 1].toInt() shl 8) or (raw[2 * i].toInt() and 255) else 0
        val out = ByteArray(raw.size / 2 / step * 2)
        for (i in 0 until out.size / 2) { val v = (0 until step).sumOf { sample(i * step + it) } / step; out[2 * i] = v.toByte(); out[2 * i + 1] = (v shr 8).toByte() }
        return int(24) / step to out
    }
    private fun listen(onDevice: Boolean, one: File, two: File) {
        val (rate, first) = pcm(one); val second = pcm(two).second
        note("speech rate=$rate bytes=${first.size},${second.size} case=${intent.getStringExtra("case")}")
        val (read, write) = ParcelFileDescriptor.createPipe(); held = read
        val r = if (onDevice) SpeechRecognizer.createOnDeviceSpeechRecognizer(this) else SpeechRecognizer.createSpeechRecognizer(this)
        kept += r
        val from = System.currentTimeMillis()
        fun at() = "%.1fs".format((System.currentTimeMillis() - from) / 1000.0)
        fun Bundle?.said() = this?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
        r.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(p: Bundle?) = note("${at()} ready")
            override fun onBeginningOfSpeech() = note("${at()} begin")
            override fun onRmsChanged(v: Float) = Unit
            override fun onBufferReceived(b: ByteArray?) = Unit
            override fun onEndOfSpeech() = note("${at()} end of speech")
            override fun onError(e: Int) = note("${at()} error $e")
            override fun onResults(b: Bundle?) = note("${at()} results ${b.said()}")
            override fun onPartialResults(b: Bundle?) = note("${at()} partial ${b.said()}")
            override fun onSegmentResults(b: Bundle) = note("${at()} segment ${b.said()}")
            override fun onEndOfSegmentedSession() = note("${at()} end of session")
            override fun onEvent(t: Int, p: Bundle?) = Unit
        })
        r.startListening(request().putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, read).putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, 1)
            .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT).putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, rate)
            .apply { if (intent.getStringExtra("case") != "plain") putExtra(RecognizerIntent.EXTRA_SEGMENTED_SESSION, RecognizerIntent.EXTRA_AUDIO_SOURCE) })
        thread {
            var written = 0L; var told = 0
            runCatching { ParcelFileDescriptor.AutoCloseOutputStream(write).use { out ->
                val step = rate / 10
                fun play(sound: ByteArray) { for (i in sound.indices step step * 2) { val n = minOf(step * 2, sound.size - i); out.write(sound, i, n); written += n; if (told++ % 20 == 0) note("${at()} written=$written unread=${java.io.FileInputStream(read.fileDescriptor).available()}"); Thread.sleep(100) } }
                play(ByteArray(rate * 2)); play(first); note("${at()} first spoken"); play(ByteArray(rate * 2 * 32)); play(second); note("${at()} second spoken"); play(ByteArray(rate * 2 * 2))
            } }.onFailure { note("${at()} write failed $it") }
            note("${at()} closed")
        }
    }
}
