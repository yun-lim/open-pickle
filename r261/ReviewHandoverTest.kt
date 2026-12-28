package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.click
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.unit.Density
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.Handover
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.ByteArrayOutputStream
import java.time.Instant
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.math.min
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.After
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
@Config(sdk = [34])
class ReviewHandoverTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val scope = MainScope()
    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    @After
    fun stop() = scope.cancel()

    private val short = "accounts.shop.example"
    private val long = "accounts.google.com.secure-login.shop-payment.example"
    private var font by mutableStateOf(1f)
    @Volatile private var site = short
    private val sent = CopyOnWriteArrayList<String>()

    private fun open() {
        val picture = ByteArrayOutputStream().also {
            Bitmap.createBitmap(420, 800, Bitmap.Config.ARGB_8888).compress(Bitmap.CompressFormat.JPEG, 50, it)
        }.toByteArray()
        val http = OkHttpClient.Builder().addInterceptor { chain ->
            val body = chain.request().body
            val b = Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("fixture")
            if (body != null) {
                sent += Buffer().also { body.writeTo(it) }.readUtf8()
                b.body("""{"ok":true}""".toResponseBody()).build()
            } else {
                b.header("X-Handover-Site", site).body(picture.toResponseBody()).build()
            }
        }.build()
        val client = HandoverClient(ConnectionSettings("https://example.test", "fixture-only"), http)
        val handovers = BrowserHandovers(client, mutableStateOf("h1"), HandoverSessions(scope), {})
        handovers.update(Handover("h1", short, "로그인 버튼까지 눌러 로그인해 주세요", "waiting", 420, 800, Instant.now().plusSeconds(600).toString()))
        compose.setContent {
            val density = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(density.density, font)) {
                OpenPickleTheme { HandoverScreen(handovers) }
            }
        }
        compose.waitUntil("페이지", 20_000) { compose.onAllNodes(PAGE).fetchSemanticsNodes().isNotEmpty() }
    }

    private fun px(dp: Float) = (dp * compose.density.density).toInt()

    /** 위 24dp 는 상태 표시줄이다. */
    private fun keyboard(dp: Float) {
        val insets = WindowInsetsCompat.Builder()
            .setInsets(WindowInsetsCompat.Type.statusBars(), Insets.of(0, px(24f), 0, 0))
            .setInsets(WindowInsetsCompat.Type.ime(), Insets.of(0, 0, 0, px(dp)))
            .setVisible(WindowInsetsCompat.Type.ime(), dp > 0)
            .build()
        compose.runOnUiThread {
            val content = compose.activity.findViewById<ViewGroup>(android.R.id.content)
            ViewCompat.dispatchApplyWindowInsets(content.getChildAt(0), insets)
        }
        compose.waitUntil("키보드", 5_000) { compose.onAllNodes(hasText("끝났어요")).fetchSemanticsNodes().isEmpty() == (dp > 0) }
        compose.waitForIdle()
    }

    private fun show(name: String) {
        site = name
        compose.waitUntil("주소", 10_000) { compose.onAllNodes(hasText(name)).fetchSemanticsNodes().isNotEmpty() }
        compose.waitForIdle()
    }

    /** 보이는 높이 / 놓인 높이 (dp) */
    private fun seen(matcher: SemanticsMatcher): String {
        val n = compose.onAllNodes(matcher).fetchSemanticsNodes().firstOrNull() ?: return "-"
        val d = compose.density.density
        val b = n.boundsInRoot
        return "%.0f/%.0f".format(b.height / d, n.size.height / d) + if (b.height / d < n.size.height / d - 1) "!" else ""
    }

    private fun matrix(name: String, high: Float, keyboards: List<Float>) {
        open()
        for (address in listOf(short, long)) {
            show(address)
            for (f in listOf(1f, 1.15f, 1.3f, 1.45f, 1.5f, 1.7f, 2f)) {
                compose.runOnUiThread { font = f }
                compose.waitForIdle()
                for (k in listOf(0f) + keyboards) {
                    keyboard(high * k)
                    val p = compose.onNode(PAGE).fetchSemanticsNode()
                    println(
                        "#### $name ${if (address == short) "짧은" else "긴"} x$f 자판 ${(high * k).toInt()} | 주소 ${seen(hasText(address))} 입력칸 ${seen(hasSetTextAction())} " +
                            "입력 ${seen(hasText("입력"))} 끝 ${seen(hasText("끝났어요"))} 페이지 ${(p.size.width / compose.density.density).toInt()}x${(p.boundsInRoot.height / compose.density.density).toInt()}",
                    )
                }
                keyboard(0f)
            }
        }
    }

    @Test @Config(qualifiers = "w640dp-h360dp-land-xhdpi") fun small() = matrix("작은폰 640x360", 360f, listOf(0.5f, 0.6f, 0.69f))
    @Test @Config(qualifiers = "w780dp-h360dp-land-xxhdpi") fun s25() = matrix("S25 780x360", 360f, listOf(0.5f, 0.6f, 0.69f))
    @Test @Config(qualifiers = "w914dp-h411dp-land-420dpi") fun pixel() = matrix("폰 914x411", 411f, listOf(0.5f, 0.6f, 0.69f))
    @Test @Config(qualifiers = "w1280dp-h800dp-land-xhdpi") fun tablet() = matrix("태블릿 1280x800", 800f, listOf(0.45f))
    @Test @Config(qualifiers = "w841dp-h673dp-land-420dpi") fun fold() = matrix("접는폰 841x673", 673f, listOf(0.45f))
    @Test @Config(qualifiers = "w673dp-h841dp-port-420dpi") fun foldTall() = matrix("접는폰 673x841 세로", 841f, listOf(0.4f))
    @Test @Config(qualifiers = "w600dp-h480dp-land-xhdpi") fun window() = matrix("창 600x480", 480f, listOf(0.5f))
    @Test @Config(qualifiers = "w360dp-h780dp-port-xxhdpi") fun s25Tall() = matrix("S25 세로 360x780", 780f, listOf(0.38f))

    /** 누른 자리가 페이지의 어디로 가는지. 자판을 띄우고 내리고 글자를 키운 뒤에도 본다. */
    @Test @Config(qualifiers = "w780dp-h360dp-land-xxhdpi")
    fun taps() {
        open()
        for (f in listOf(1f, 2f)) for (k in listOf(0f, 0.6f, 0f)) {
            compose.runOnUiThread { font = f }
            keyboard(360f * k)
            val n = compose.onNode(PAGE).fetchSemanticsNode()
            val area = Size(n.size.width.toFloat(), n.size.height.toFloat())
            for (spot in listOf(Offset(0.5f, 0.5f), Offset(0.5f, 0.1f), Offset(0.42f, 0.9f))) {
                val at = Offset(area.width * spot.x, area.height * spot.y)
                val before = sent.size
                Thread.sleep(1500)
                compose.waitForIdle()
                compose.onNode(PAGE).performTouchInput { click(at) }
                runCatching { compose.waitUntil("보냄", 3_000) { sent.size > before } }
                val fit = min(area.width / 420, area.height / 800)
                val x = (at.x - (area.width - 420 * fit) / 2) / (420 * fit)
                val y = (at.y - (area.height - 800 * fit) / 2) / (800 * fit)
                println("#### 누름 x$f 자판 ${(360 * k).toInt()} 칸 ${area.width.toInt()}x${area.height.toInt()} 자리 $spot | 보낸 것 ${sent.drop(before)} | 다 보일 때의 값 %.3f %.3f".format(x, y))
            }
        }
    }

    /** 옆을 밀어 두면 주소가 보이는지. */
    @Test @Config(qualifiers = "w640dp-h360dp-land-xhdpi")
    fun scrolled() {
        open()
        for (f in listOf(1f, 1.3f, 2f)) {
            compose.runOnUiThread { font = f }
            keyboard(0f)
            compose.onNode(hasText("지우기")).performScrollTo()
            compose.waitForIdle()
            println("#### 밀어 둔 뒤 x$f 주소 ${seen(hasText(short))} 지우기 ${seen(hasText("지우기"))}")
        }
    }

    private companion object {
        val PAGE = hasContentDescription("누른 자리가 그대로 눌립니다", substring = true)
    }
}
