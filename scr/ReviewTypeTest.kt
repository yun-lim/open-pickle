package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.activity.ComponentActivity
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.SemanticsNodeInteraction
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isEnabled
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.click
import androidx.compose.ui.test.hasAnyDescendant
import androidx.compose.ui.test.hasScrollAction
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.text.TextLayoutResult
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.LoginClient
import com.openpickle.app.data.LoginRequest
import com.openpickle.app.data.MemoryClient
import com.openpickle.app.data.RuleClient
import com.openpickle.app.data.ScheduleListClient
import com.openpickle.app.data.VaultInputClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.File
import java.time.Instant
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Rule
import org.junit.Test
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowDialog

/** 사람처럼 칸을 찾아 눌러 자판을 띄우고 한 글자를 적은 뒤, 쓰는 칸이 얼마나 보이는지 잰다. */
@OptIn(ExperimentalTestApi::class, ExperimentalCoroutinesApi::class)
@RunWith(ParameterizedRobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34])
class ReviewTypeTest(private val device: String, private val font: Float, private val sheet: String) {
    private val compose = createAndroidComposeRule<ComponentActivity>(StandardTestDispatcher())
    private val ready = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
            RuntimeEnvironment.setQualifiers(DEVICES.getValue(device).first)
            RuntimeEnvironment.setFontScale(font)
        }
    }

    @get:Rule
    val chain: RuleChain = RuleChain.outerRule(ready).around(compose)

    private val settings = ConnectionSettings("https://example.test", "fixture-only")
    private val http = OkHttpClient.Builder().addInterceptor { chain ->
        val rules = chain.request().url.encodedPath.contains("rule")
        val body = if (rules) """{"items":[{"id":"r1","instruction":"$RULE","said":"앞으로 짧게 답해 줘","enabled":true}]}""" else """{"items":[]}"""
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("fixture").body(body.toResponseBody()).build()
    }.build()

    private fun has(m: SemanticsMatcher) = compose.onAllNodes(m).fetchSemanticsNodes().isNotEmpty()
    private fun button(label: String) = hasText(label) and hasClickAction()
    private fun press(m: SemanticsMatcher) { compose.onNode(m).performSemanticsAction(SemanticsActions.OnClick); compose.waitForIdle() }
    private fun wait(what: String, m: SemanticsMatcher) = compose.waitUntil(what, 20_000) { has(m) }

    private fun seen(node: SemanticsNodeInteraction): String {
        val n = node.fetchSemanticsNode()
        val d = compose.density.density
        val (h, all) = n.boundsInWindow.height / d to n.size.height / d
        return "%.0f/%.0f".format(h, all) + if (h < all - 1) "!" else ""
    }

    private fun seen(label: String): String {
        if (!has(button(label))) return "$label 없음"
        val out = mutableListOf<TextLayoutResult>()
        compose.onNode(hasText(label), useUnmergedTree = true).performSemanticsAction(SemanticsActions.GetTextLayoutResult) { it(out) }
        return "$label " + seen(compose.onNode(button(label))) + if (out.any { it.isLineEllipsized(0) }) "(말줄임)" else ""
    }

    private fun keyboard(dp: Int) {
        val d = compose.density.density
        val insets = WindowInsetsCompat.Builder()
            .setInsets(WindowInsetsCompat.Type.statusBars(), Insets.of(0, (24 * d).toInt(), 0, 0))
            .setInsets(WindowInsetsCompat.Type.ime(), Insets.of(0, 0, 0, (dp * d).toInt()))
            .setVisible(WindowInsetsCompat.Type.ime(), dp > 0).build()
        compose.runOnUiThread { ViewCompat.dispatchApplyWindowInsets(ShadowDialog.getLatestDialog().window!!.decorView, insets) }
        compose.waitForIdle()
    }

    private fun shoot(name: String, key: Int) = compose.runOnUiThread {
        val view = ShadowDialog.getLatestDialog().window!!.decorView
        val picture = Bitmap.createBitmap(view.width / 2, view.height / 2, Bitmap.Config.ARGB_8888)
        Canvas(picture).apply {
            scale(0.5f, 0.5f)
            drawColor(0xFF999999.toInt()); view.draw(this)
            val top = view.height - key * compose.density.density
            drawRect(0f, top, view.width.toFloat(), view.height.toFloat(), android.graphics.Paint().apply { color = 0xFF445566.toInt() })
        }
        File("build/pictures").apply { mkdirs() }.resolve("$device-x$font-$sheet-$name.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun open(): List<String> {
        val logins = LoginCards(LoginClient(settings, http), mutableStateOf("lgn_1"), {})
        logins.update(
            LoginRequest(
                "lgn_1", "naver.com", "nid.naver.com", "waiting", Instant.now().plusSeconds(600).toString(),
                action = "'아이디', '비밀번호' 칸에 넣고 '로그인' 을(를) 누릅니다",
            ),
        )
        compose.mainClock.autoAdvance = false
        compose.setContent {
            OpenPickleTheme {
                when (sheet) {
                    "rule" -> RuleSheet(RuleClient(settings, http), {}, {})
                    "memory" -> MemorySheet(MemoryClient(settings, http), {}, {})
                    "schedule" -> ScheduleListDialog(ScheduleListClient(settings, http), {}, {})
                    "server" -> ConnectionSettingsDialog(null, {}, {}, {})
                    "vault" -> VaultInputDialog(VaultInputClient("https://example.test", "fixture-only", http)) {}
                    else -> LoginSheet(logins)
                }
            }
        }
        // 폰에서는 시트의 창이 처음 그려질 때부터 상태 표시줄의 높이를 안다.
        repeat(3) { compose.mainClock.advanceTimeByFrame(); org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper()).idle() }
        val d = compose.density.density
        val bar = WindowInsetsCompat.Builder().setInsets(WindowInsetsCompat.Type.statusBars(), Insets.of(0, (24 * d).toInt(), 0, 0)).build()
        ShadowDialog.getLatestDialog()?.window?.decorView?.let { compose.runOnUiThread { ViewCompat.dispatchApplyWindowInsets(it, bar) } }
        compose.mainClock.autoAdvance = true
        compose.waitForIdle()
        println("#### 연 뒤 $device x$font $sheet 버튼 " + compose.onAllNodes(hasText(if (sheet == "server") "취소" else "닫기") and hasClickAction()).fetchSemanticsNodes().map { it.boundsInWindow.height > 0 })
        when (sheet) {
            "rule" -> { wait("목록", hasText(RULE) and hasClickAction()); press(hasText(RULE) and hasClickAction()); wait("고치기", hasText("규칙 고치기")) }
            "memory" -> { wait("추가", button("추가") and isEnabled()); press(button("추가")); wait("기억 추가", hasText("기억 추가")) }
            "schedule" -> { wait("추가", button("추가") and isEnabled()); press(button("추가")); wait("칸", hasSetTextAction()) }
        }
        compose.waitForIdle()
        return when (sheet) {
            "vault" -> listOf("닫기", "볼트에 저장")
            "login" -> listOf("닫기", "저장하고 로그인")
            else -> listOf("취소", "저장")
        }
    }

    private fun line(): String {
        val node = compose.onNode(androidx.compose.ui.test.isFocused() and hasSetTextAction())
        if (!has(androidx.compose.ui.test.isFocused() and hasSetTextAction())) return "고른 칸 없음"
        return "칸 " + seen(node)
    }

    /** 사람이 밀어 칸의 위 끝을 본문의 가운데쯤에 둔다. */
    private fun bring(field: SemanticsNodeInteraction) {
        val body = compose.onAllNodes(hasScrollAction() and hasAnyDescendant(hasSetTextAction()), useUnmergedTree = true)
        if (body.fetchSemanticsNodes().isEmpty()) return
        val view = body[0].fetchSemanticsNode()
        val by = field.fetchSemanticsNode().positionInRoot.y - view.positionInRoot.y - view.size.height * 0.3f
        body[0].performSemanticsAction(SemanticsActions.ScrollBy) { it(0f, by) }
        compose.waitForIdle()
    }

    @Test
    fun type() {
        open()
        keyboard(0)
        val key = DEVICES.getValue(device).second
        val fields = compose.onAllNodes(hasSetTextAction())
        val count = fields.fetchSemanticsNodes().size
        val said = StringBuilder()
        for (i in 0 until count) {
            keyboard(0)
            bring(fields[i])
            compose.waitForIdle()
            fields[i].performSemanticsAction(SemanticsActions.RequestFocus)
            compose.waitForIdle()
            val before = line()
            keyboard(key)
            val up = line()
            shoot("tap${i + 1}", key)
            println("## $device x$font $sheet 칸 ${i + 1}: 누름 $before, 자판 $up")
            fields[i].performTextInput("1")
            compose.waitForIdle()
            said.append(" | 칸 ${i + 1}: 누름 $before, 자판 $up, 한 글자 ${line()}")
            shoot("one${i + 1}", key)
        }
        println("#### 눌러 쓰기 $device x$font $sheet$said")
        val moved = StringBuilder()
        for (i in 0 until count) {
            fields[i].performSemanticsAction(SemanticsActions.RequestFocus)
            compose.waitForIdle()
            moved.append(" | 칸 ${i + 1}: ${line()}")
        }
        println("#### 자판이 뜬 채 옮기기 $device x$font $sheet$moved")
    }

    companion object {
        private const val RULE = "답은 세 줄 안으로"
        private val DEVICES = mapOf(
            "s25" to ("ko-w780dp-h360dp-land-xxhdpi" to 239),
            "plus" to ("ko-w914dp-h411dp-land-420dpi" to 262),
        )

        @JvmStatic
        @ParameterizedRobolectricTestRunner.Parameters(name = "{0} x{1} {2}")
        fun cases() = DEVICES.keys.flatMap { d ->
            listOf(System.getenv("REVIEW_FONT").toFloat()).flatMap { f -> listOf("rule", "schedule", "server", "vault", "login").map { arrayOf<Any>(d, f, it) } }
        }
    }
}
