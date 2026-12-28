package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.activity.ComponentActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.time.Instant
import java.util.TimeZone
import kotlinx.serialization.json.JsonPrimitive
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
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi")
class ApprovalShots {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val blank = object : ExternalResource() {
        override fun before() {
            TimeZone.setDefault(TimeZone.getTimeZone("Asia/Seoul"))
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }
    @get:Rule val rules: RuleChain = RuleChain.outerRule(blank).around(compose)

    private data class Shot(val name: String, val dark: Boolean, val scale: Float)

    private val now = Instant.parse("2026-12-28T10:40:19Z")
    private fun card(expires: String) = ApprovalDto(
        "a", "t", "gmail_send", "메일 보내기 · 김대리 <kim@example.com>", "high",
        mapOf("subject" to JsonPrimitive("주간 보고"), "body" to JsonPrimitive("이번 주에 한 일을 정리해 보냅니다.")), "pending", expires,
    )

    @Test fun shoot() {
        var shot by mutableStateOf<Shot?>(null)
        compose.setContent {
            shot?.let {
                key(it) {
                    CompositionLocalProvider(LocalDensity provides Density(LocalDensity.current.density, it.scale)) {
                        OpenPickleTheme(it.dark) {
                            Column(
                                Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.background).padding(16.dp),
                                verticalArrangement = Arrangement.spacedBy(16.dp),
                            ) {
                                ApprovalCard(card("2026-12-28T22:38:30Z"), ApprovalAvailability.Actionable, now, {}, {})
                                ApprovalCard(card("2026-12-28T10:40:00Z"), ApprovalAvailability.Expired, now, {}, {})
                            }
                        }
                    }
                }
            }
        }
        val out = File(System.getenv("SHOT_DIR")!!).apply { mkdirs() }
        for (next in listOf(Shot("light", false, 1f), Shot("dark", true, 1f), Shot("large", false, 2f))) {
            compose.runOnIdle { shot = next }
            compose.mainClock.advanceTimeBy(1_000)
            compose.waitForIdle()
            val size = compose.onRoot().fetchSemanticsNode().size
            compose.runOnIdle {
                val view = compose.activity.window.decorView
                val image = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
                view.draw(Canvas(image))
                File(out, "${next.name}.png").outputStream().use { image.compress(Bitmap.CompressFormat.PNG, 100, it) }
            }
            println("#### ${next.name} ${size.width}x${size.height}")
        }
    }
}
