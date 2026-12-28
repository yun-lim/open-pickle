package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Surface
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.*
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.time.Instant
import java.util.TimeZone
import java.util.concurrent.TimeUnit
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Rule
import org.junit.Test
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowDialog

@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi")
abstract class ShotBase {
    protected open val scale get() = 1f
    protected val compose = createAndroidComposeRule<ComponentActivity>()
    private val blank = object : ExternalResource() {
        override fun before() {
            TimeZone.setDefault(TimeZone.getTimeZone("Asia/Seoul"))
            RuntimeEnvironment.setFontScale(scale)
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }
    @get:Rule val rules: RuleChain = RuleChain.outerRule(blank).around(compose)

    protected val list = """{"items":[
        {"id":"vlt_1","kind":"login","label":"naver.com","domains":["naver.com"],"fields":["password","username"],"login_host":"nid.naver.com","created_at":"2026-12-27T02:00:00Z"},
        {"id":"vlt_2","kind":"card","label":"생활비 카드","domains":["cgv.co.kr"],"fields":["number"],"created_at":"2026-12-26T02:00:00Z"}]}"""
    protected val http = OkHttpClient.Builder().addInterceptor { chain ->
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("ok").body(list.toResponseBody()).build()
    }.build()
    internal val settings = ConnectionSettings("https://pickle.example.ts.net", "fixture-only")
    protected fun type(label: String, text: String) =
        compose.onNode(hasText(label) and hasSetTextAction()).performTextInput(text)

    protected fun shoot(name: String, fill: () -> Unit = {}, content: @Composable () -> Unit) {
        val out = File(System.getenv("SHOT_DIR")!!).apply { mkdirs() }
        var look by mutableStateOf<Boolean?>(null)
        compose.setContent {
            look?.let { dark -> key(dark) { OpenPickleTheme(dark) { Surface(Modifier.fillMaxSize()) { content() } } } }
        }
        for (dark in if (scale > 1f) listOf(false) else listOf(false, true)) {
            compose.runOnIdle { look = null }
            compose.waitForIdle()
            compose.runOnIdle { look = dark }
            repeat(80) { compose.mainClock.advanceTimeByFrame(); shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS) }
            Thread.sleep(300)
            repeat(40) { compose.mainClock.advanceTimeByFrame(); shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS) }
            compose.waitForIdle()
            fill()
            compose.waitForIdle()
            val file = "$name-${if (scale > 1f) "large" else if (dark) "dark" else "light"}"
            compose.runOnUiThread {
                val base = compose.activity.window.decorView
                val image = Bitmap.createBitmap(base.width, base.height, Bitmap.Config.ARGB_8888)
                val canvas = Canvas(image)
                base.draw(canvas)
                ShadowDialog.getShownDialogs().filter { it.isShowing }.forEach { it.window!!.decorView.draw(canvas) }
                File(out, "$file.png").outputStream().use { image.compress(Bitmap.CompressFormat.PNG, 100, it) }
            }
            println("#### $file")
        }
    }
}
