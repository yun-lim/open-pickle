package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.activity.ComponentActivity
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.Handover
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.time.Instant
import kotlinx.coroutines.MainScope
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

@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class ZzShotTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val blank = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blank).around(compose)

    private fun shot(name: String, wait: Long) {
        val picture = File("zz_page.jpg").readBytes()
        val http = OkHttpClient.Builder().addInterceptor { chain ->
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("fixture")
                .header("X-Handover-Site", "shop.example").header("X-Handover-Wait-Ms", "$wait").body(picture.toResponseBody()).build()
        }.build()
        val client = HandoverClient(ConnectionSettings("https://example.test", "fixture-only"), http)
        val handovers = BrowserHandovers(client, mutableStateOf("h1"), HandoverSessions(MainScope()), {})
        handovers.update(Handover("h1", "shop.example", "결제 버튼을 눌러 주세요", "waiting", 420, 800, Instant.now().plusSeconds(590).toString()))
        compose.setContent { OpenPickleTheme { HandoverScreen(handovers) } }
        compose.waitUntil("페이지", 20_000) {
            compose.onAllNodes(hasContentDescription("누른 자리가 그대로 눌립니다", substring = true)).fetchSemanticsNodes().isNotEmpty()
        }
        if (wait > 0) compose.waitUntil("안내", 5_000) { compose.onAllNodes(hasText("잠시 뒤 눌러 주세요.")).fetchSemanticsNodes().isNotEmpty() }
        compose.runOnUiThread {
            val view = compose.activity.window.decorView
            val image = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
            view.draw(Canvas(image))
            File("zz_$name.png").outputStream().use { image.compress(Bitmap.CompressFormat.PNG, 100, it) }
        }
    }

    @Test fun waits() = shot("wait", 1_500)

    @Test fun ready() = shot("ready", 0)
}
