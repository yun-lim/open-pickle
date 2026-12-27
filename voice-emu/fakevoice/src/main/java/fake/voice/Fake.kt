package fake.voice

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.os.Bundle
import android.speech.RecognitionService
import android.speech.SpeechRecognizer
import android.speech.tts.SynthesisCallback
import android.speech.tts.SynthesisRequest
import android.speech.tts.TextToSpeech
import android.speech.tts.TextToSpeechService
import android.util.Log

private const val TAG = "FakeVoice"
private fun words(text: String) = Bundle().apply { putStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION, arrayListOf(text)) }

class Open : Activity() {
    override fun onCreate(state: Bundle?) { super.onCreate(state); finish() }
}

/** adb 가 시키는 말을 알아들은 것처럼 돌려준다. */
class Ears : RecognitionService() {
    override fun onStartListening(intent: Intent, callback: Callback) {
        Log.i(TAG, "listen lang=${intent.getStringExtra("android.speech.extra.LANGUAGE")} partial=${intent.getBooleanExtra("android.speech.extra.PARTIAL_RESULTS", false)}")
        // 마이크를 실제로 열지 않으므로, 소리를 직접 다루는 인식기처럼 권한 확인을 넘겨받는다.
        createContext(android.content.ContextParams.Builder().setNextAttributionSource(callback.callingAttributionSource).build())
        now = callback; last = ""
        callback.readyForSpeech(Bundle())
    }
    override fun onStopListening(callback: Callback) {
        Log.i(TAG, "stop last=$last")
        if (!silent) callback.results(words(last))
    }
    override fun onCancel(callback: Callback) { Log.i(TAG, "cancel"); if (now === callback) now = null }
    companion object { var now: Callback? = null; var last = ""; var silent = false }
}

class Say : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val ears = Ears.now
        Log.i(TAG, "say ${intent.extras?.keySet()} listening=${ears != null}")
        if (intent.hasExtra("silent")) Ears.silent = intent.getBooleanExtra("silent", false)
        if (intent.hasExtra("korean")) context.getSharedPreferences("f", 0).edit().putBoolean("korean", intent.getBooleanExtra("korean", true)).commit()
        intent.getStringExtra("rms")?.let { ears?.rmsChanged(it.toFloat()) }
        intent.getStringExtra("partial")?.let { Ears.last = it; ears?.partialResults(words(it)) }
        intent.getStringExtra("final")?.let { ears?.endOfSpeech(); ears?.results(words(it)) }
        intent.getStringExtra("error")?.let { ears?.error(it.toInt()) }
    }
}

/** 읽으라고 받은 글을 로그에 남기고, 글자 수만큼 조용한 소리를 낸다. */
class Mouth : TextToSpeechService() {
    @Volatile private var stopped = false
    private fun korean() = getSharedPreferences("f", 0).getBoolean("korean", true)
    override fun onIsLanguageAvailable(lang: String?, country: String?, variant: String?) =
        if (lang == "kor" && !korean()) TextToSpeech.LANG_NOT_SUPPORTED else TextToSpeech.LANG_COUNTRY_AVAILABLE
    override fun onGetLanguage() = arrayOf("kor", "KOR", "")
    override fun onLoadLanguage(lang: String?, country: String?, variant: String?) = onIsLanguageAvailable(lang, country, variant)
    override fun onStop() { stopped = true; Log.i(TAG, "hush") }
    override fun onSynthesizeText(request: SynthesisRequest, callback: SynthesisCallback) {
        stopped = false
        val text = request.charSequenceText.toString()
        Log.i(TAG, "read lang=${request.language} <<${text.replace("\n", "⏎")}>>")
        callback.start(16_000, AudioFormat.ENCODING_PCM_16BIT, 1)
        val quiet = ByteArray(3_200)
        for (i in 0 until text.length) { if (stopped) break; if (callback.audioAvailable(quiet, 0, quiet.size) != TextToSpeech.SUCCESS) break }
        callback.done()
        Log.i(TAG, "read end stopped=$stopped")
    }
}
