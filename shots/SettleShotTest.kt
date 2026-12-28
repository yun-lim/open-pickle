package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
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
class SettleShotTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val blank = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }
    @get:Rule val rules: RuleChain = RuleChain.outerRule(blank).around(compose)

    private data class Shot(val scene: List<ChatBubble>, val dark: Boolean, val scale: Float)

    private val at = java.time.Instant.parse("2026-12-28T06:00:00Z")
    private fun user(text: String) = ChatBubble("u$text", true, text, createdAt = at)
    private fun answer(task: String, text: String) = ChatBubble("a$task", false, text, createdAt = at, taskId = task)
    private fun item(id: String, task: String, summary: String, settled: String?) = com.openpickle.app.data.RuntimeApiClient.ApprovalDto(
        id, task, "gmail_send", summary, "HIGH", status = "approved", expiresAt = "2026-12-28T06:10:00Z", execution = "unknown", settled = settled,
    )
    private val said = "됐는지 확인하지 못했습니다. $UNSURE_SAID"
    private val items = listOf(
        item("1", "t1", "김대리에게 메일 보내기", null), item("2", "t2", "김대리에게 메일 보내기", "done"),
        item("3", "t3", "박과장에게 메일 보내기", "not_done"), item("4", "t3", "12월 30일 오후 3시 '주간 회의' 일정을 참석자 다섯 명에게 알리며 등록하기", null),
    ).groupBy { it.taskId }
    private fun scenes() = listOf(
        "one" to listOf(user("김대리에게 회의 자료 메일 보내 줘"), answer("t1", "김대리에게 메일 보내기\n$said"), user("내일 서울 날씨는?"), answer("t9", "내일 서울은 맑고 낮 최고 기온은 4도입니다.")),
        "told" to listOf(user("김대리에게 회의 자료 메일 보내 줘"), answer("t2", "김대리에게 메일 보내기\n$said"), user("고마워"), answer("t8", "네, 더 필요한 것이 있으면 말해 주세요.")),
        "two" to listOf(user("박과장에게 메일 보내고 주간 회의도 잡아 줘"), answer("t3", "두 가지 모두 됐는지 확인하지 못했습니다. 메일함과 일정을 직접 확인해 주세요.")),
    )

    @Test fun shoot() {
        var shot by mutableStateOf<Shot?>(null)
        compose.mainClock.autoAdvance = false
        compose.setContent {
            shot?.let {
                OpenPickleTheme(it.dark) {
                    CompositionLocalProvider(LocalDensity provides Density(LocalDensity.current.density, it.scale)) {
                        Surface(Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(horizontal = 20.dp, vertical = 8.dp)) {
                                it.scene.forEach { bubble ->
                                    BubbleRow(bubble)
                                    UnsureActions(unsureUnder(bubble, items), emptySet()) { _, _ -> }
                                }
                            }
                        }
                    }
                }
            }
        }
        val out = File("build/shots/settle").apply { deleteRecursively(); mkdirs() }
        scenes().forEach { (name, scene) ->
            listOf(Triple("light", false, 1f), Triple("dark", true, 1f), Triple("big", false, 1.6f)).forEach { (kind, dark, scale) ->
                shot = Shot(scene, dark, scale)
                repeat(60) {
                    compose.mainClock.advanceTimeByFrame()
                    shadowOf(android.os.Looper.getMainLooper()).idleFor(16, java.util.concurrent.TimeUnit.MILLISECONDS)
                }
                val view = compose.activity.window.decorView
                val height = compose.onRoot().fetchSemanticsNode().children.maxOf { it.boundsInRoot.bottom }.toInt()
                val image = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
                compose.runOnUiThread { view.draw(Canvas(image)) }
                Bitmap.createBitmap(image, 0, 0, view.width, minOf(view.height, height + 24))
                    .compress(Bitmap.CompressFormat.PNG, 100, File(out, "$name-$kind.png").outputStream())
            }
        }
    }
}
