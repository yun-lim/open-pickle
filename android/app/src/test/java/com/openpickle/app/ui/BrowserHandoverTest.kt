package com.openpickle.app.ui

import android.content.ComponentName
import android.graphics.Bitmap
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onRoot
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
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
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

/** 넘겨받은 화면에서 페이지와 단추가 놓이는 자리. 글자 크기를 재려면 글꼴이 있어야 해서 NATIVE 로 그린다. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34])
class BrowserHandoverTest {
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

    private fun open(fontScale: Float = 1f, site: String = SITE, waitMillis: Long = 0) {
        val picture = ByteArrayOutputStream().also {
            Bitmap.createBitmap(420, 800, Bitmap.Config.ARGB_8888).compress(Bitmap.CompressFormat.JPEG, 50, it)
        }.toByteArray()
        val http = OkHttpClient.Builder().addInterceptor { chain ->
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(200).message("fixture")
                .header("X-Handover-Site", site).header("X-Handover-Wait-Ms", "$waitMillis")
                .body(picture.toResponseBody()).build()
        }.build()
        val client = HandoverClient(ConnectionSettings("https://example.test", "fixture-only"), http)
        val handovers = BrowserHandovers(client, mutableStateOf("h1"), HandoverSessions(scope), {})
        val until = Instant.now().plusSeconds(600).toString()
        handovers.update(
            Handover("h1", site, "로그인 버튼까지 눌러 로그인해 주세요", "waiting", 420, 800, until),
        )
        compose.setContent {
            val density = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(density.density, fontScale)) {
                OpenPickleTheme { HandoverScreen(handovers) }
            }
        }
        compose.waitUntil("페이지", 20_000) { compose.onAllNodes(PAGE).fetchSemanticsNodes().isNotEmpty() }
    }

    /** 높이가 [dp] 인 키보드를 띄운다. 그 위 끝의 자리를 돌려준다. */
    private fun showKeyboard(dp: Int): Float {
        val tall = (dp * compose.density.density).toInt()
        val insets = WindowInsetsCompat.Builder()
            .setInsets(WindowInsetsCompat.Type.ime(), Insets.of(0, 0, 0, tall))
            .setVisible(WindowInsetsCompat.Type.ime(), true)
            .build()
        compose.runOnUiThread {
            val content = compose.activity.findViewById<ViewGroup>(android.R.id.content)
            ViewCompat.dispatchApplyWindowInsets(content.getChildAt(0), insets)
        }
        compose.waitUntil("글을 쓰는 동안", 5_000) { compose.onAllNodes(hasText("끝났어요")).fetchSemanticsNodes().isEmpty() }
        return window().bottom - tall
    }

    /** 글을 쓰는 줄의 높이. */
    private fun typedLine() = compose.onNode(hasText("화면에서 칸을 누른 뒤 쓰세요"), useUnmergedTree = true).fetchSemanticsNode().size.height

    private fun window() = compose.onRoot().fetchSemanticsNode().boundsInRoot

    /** 놓인 자리. 화면이나 미는 칸에 가려진 곳도 센다. */
    private fun at(matcher: SemanticsMatcher): Rect = compose.onNode(matcher).fetchSemanticsNode().let {
        Rect(it.positionInRoot, Size(it.size.width.toFloat(), it.size.height.toFloat()))
    }

    /** 가려진 곳 없이 다 보여야 한다. */
    private fun assertSeen(what: String, matcher: SemanticsMatcher): Rect {
        val spot = at(matcher)
        val seen = compose.onNode(matcher).fetchSemanticsNode().boundsInRoot
        assertTrue("$what 의 자리 $spot 가운데 $seen 만 보인다", spot.height > 0 && seen == spot)
        return spot
    }

    private fun assertBeside() {
        val all = window()
        val page = at(PAGE)
        assertTrue("페이지 $page 가 화면 $all 의 높이를 다 쓴다", page.height >= all.height * 0.95f)
        listOf("입력 칸" to hasSetTextAction(), "입력" to hasText("입력"), "그만두기" to hasText("그만두기"), "끝났어요" to hasText("끝났어요"))
            .forEach { (what, matcher) ->
                val spot = assertSeen(what, matcher)
                assertTrue("$what $spot 이 페이지 $page 옆에 있다", spot.left >= page.right)
            }
        assertSeen("주소", hasText(SITE))
    }

    @Test
    @Config(qualifiers = WIDE)
    fun `가로로 들면 페이지가 높이를 다 쓰고 입력과 끝내기는 옆에 보인다`() {
        open()
        assertBeside()
        listOf("뒤로 가기", "위로", "아래로", "다음 칸", "엔터", "지우기").forEach { assertSeen(it, hasText(it)) }
    }

    @Test
    @Config(qualifiers = "w640dp-h360dp-land-xhdpi")
    fun `작은 폰을 가로로 들고 글자를 크게 써도 입력과 끝내기가 보인다`() {
        open(fontScale = 2f)
        assertBeside()
    }

    @Test
    @Config(qualifiers = WIDE)
    fun `가로에서 글을 쓰는 동안에도 주소와 입력 칸이 보인다`() = assertTypable(fontScale = 1f, keyboard = 285)

    @Test
    @Config(qualifiers = WIDE)
    fun `글자를 크게 하고 가로에서 글을 쓰는 동안에도 주소와 입력 칸이 보인다`() = assertTypable(fontScale = 2f, keyboard = 285)

    @Test
    @Config(qualifiers = LOW)
    fun `높이가 낮은 폰을 가로로 들고 글을 쓰는 동안에도 주소와 입력 칸이 보인다`() = assertTypable(fontScale = 1f, keyboard = 272)

    @Test
    @Config(qualifiers = LOW)
    fun `높이가 낮은 폰에서 글자를 조금 키워도 주소와 입력 칸이 보인다`() = assertTypable(fontScale = 1.4f, keyboard = 272)

    @Test
    @Config(qualifiers = LOW)
    fun `높이가 낮은 폰에서 글자를 두 배로 키워도 주소와 입력 칸이 보인다`() = assertTypable(fontScale = 2f, keyboard = 272)

    /** 긴 주소는 뒤쪽에 진짜 도메인이 있다. */
    @Test
    @Config(qualifiers = LOW)
    fun `높이가 낮은 폰에서 긴 주소도 끝까지 보인다`() = assertTypable(fontScale = 1f, keyboard = 272, site = LONG_SITE)

    @Test
    @Config(qualifiers = LOW)
    fun `높이가 낮은 폰에서 글자를 조금 키워도 긴 주소가 끝까지 보인다`() = assertTypable(fontScale = 1.4f, keyboard = 272, site = LONG_SITE)

    @Test
    @Config(qualifiers = "w1280dp-h800dp-land-xhdpi")
    fun `태블릿처럼 자리가 남으면 글을 쓰는 동안에도 다음 칸과 엔터가 보인다`() {
        open()
        val top = showKeyboard(350)
        listOf("다음 칸", "엔터", "뒤로 가기").forEach {
            val spot = assertSeen(it, hasText(it))
            assertTrue("$it $spot 이 키보드($top) 위에 있다", spot.bottom <= top)
        }
        assertSeen("입력 칸", hasSetTextAction())
    }

    /** 비밀번호를 쓰는 동안 어느 사이트인지 늘 보여야 한다. [keyboard] 에는 위아래 줄의 높이도 들어 있다. */
    private fun assertTypable(fontScale: Float, keyboard: Int, site: String = SITE) {
        open(fontScale, site)
        val line = typedLine()
        val top = showKeyboard(keyboard)
        listOf("주소" to hasText(site), "입력 칸" to hasSetTextAction(), "페이지" to PAGE).forEach { (what, matcher) ->
            val spot = assertSeen(what, matcher)
            assertTrue("$what $spot 이 키보드($top) 위에 있다", spot.bottom <= top)
        }
        assertEquals("쓰는 줄이 눌리지 않는다", line, typedLine())
    }

    @Test
    @Config(qualifiers = "w411dp-h914dp-420dpi")
    fun `세로에서는 페이지가 폭을 다 쓰고 단추는 그 아래에 있다`() {
        open()
        val page = at(PAGE)
        assertTrue("$page", page.width == window().width && page.height >= window().height * 0.6f)
        assertTrue(at(hasText("뒤로 가기")).top >= page.bottom && at(hasText("끝났어요")).top >= page.bottom)
    }

    /** 창에 답한 직후에 누른 것은 서버가 버린다. 모르면 고장 난 줄 알고 계속 누른다. */
    @Test
    @Config(qualifiers = "w411dp-h914dp-420dpi")
    fun `눌러도 아직 받지 않는 동안에는 잠시 뒤 누르라고 보인다`() {
        open(waitMillis = 1_500)
        assertSeen("안내", hasText("잠시 뒤 눌러 주세요."))
        assertSeen("주소", hasText(SITE))
    }

    @Test
    @Config(qualifiers = LOW)
    fun `가로에서 글을 쓰는 동안에도 잠시 뒤 누르라는 안내가 입력 칸과 함께 보인다`() {
        open(waitMillis = 1_500)
        val top = showKeyboard(272)
        listOf("안내" to hasText("잠시 뒤 눌러 주세요."), "주소" to hasText(SITE), "입력 칸" to hasSetTextAction(), "페이지" to PAGE)
            .forEach { (what, matcher) ->
                val spot = assertSeen(what, matcher)
                assertTrue("$what $spot 이 키보드($top) 위에 있다", spot.bottom <= top)
            }
    }

    @Test
    @Config(qualifiers = "w411dp-h380dp-land-420dpi")
    fun `화면을 위아래로 나눠 쓰면 나란히 두지 않는다`() {
        open()
        assertTrue(at(PAGE).width == window().width)
        assertSeen("끝났어요", hasText("끝났어요"))
    }

    private companion object {
        const val SITE = "accounts.shop.example"
        const val LONG_SITE = "accounts.google.com.secure-login.shop-payment.example"
        const val WIDE = "w914dp-h411dp-land-420dpi"

        /** 가로로 들면 높이가 360dp 인 폰(갤럭시 S25). */
        const val LOW = "w780dp-h360dp-land-xxhdpi"
        val PAGE = hasContentDescription("누른 자리가 그대로 눌립니다", substring = true)
    }
}
