package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.material3.Text
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.unit.Density
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import com.openpickle.app.ui.theme.OpenPickleTheme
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
import org.robolectric.shadows.ShadowDialog

/** 폰을 가로로 들면 키보드가 화면을 거의 다 가린다. 그때도 시트의 쓰는 칸과 버튼이 보여야 한다. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = LOW_PHONE)
class LowSheetTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()

    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private var asking by mutableStateOf(false)

    private fun open(fontScale: Float = 1f, singleLine: Boolean = true) {
        compose.setContent {
            val density = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(density.density, fontScale)) {
                OpenPickleTheme {
                    OpenPickleSheet(
                        onDismiss = {},
                        confirm = if (asking) SheetConfirm(QUESTION, "지우기", true, {}, {}) else null,
                        actions = {
                            SecondaryButton("취소", {}, Modifier.weight(1f))
                            PrimaryButton("저장", {}, Modifier.weight(1.4f))
                        },
                    ) {
                        var text by remember { mutableStateOf("답은 세 줄 안으로") }
                        SheetTitle("규칙 고치기")
                        Text("비서가 다음 답부터 이대로 합니다. 저장할 때 지킬 수 있는 규칙인지 확인하느라 20초쯤 걸릴 수 있습니다.")
                        SheetField(text, { text = it }, "규칙", singleLine = singleLine, minLines = if (singleLine) 1 else 3)
                        Text("내가 한 말")
                    }
                }
            }
        }
        compose.waitForIdle()
    }

    /** 칸을 누르고 높이가 [dp] 인 키보드를 띄운다. 그 위 끝의 자리를 돌려준다. */
    private fun type(dp: Int): Float {
        compose.onNode(hasSetTextAction()).performSemanticsAction(SemanticsActions.RequestFocus)
        val density = compose.density.density
        val window = ShadowDialog.getLatestDialog().window!!.decorView
        val insets = WindowInsetsCompat.Builder()
            .setInsets(WindowInsetsCompat.Type.statusBars(), Insets.of(0, (24 * density).toInt(), 0, 0))
            .setInsets(WindowInsetsCompat.Type.ime(), Insets.of(0, 0, 0, (dp * density).toInt()))
            .setVisible(WindowInsetsCompat.Type.ime(), true)
            .build()
        compose.runOnUiThread { ViewCompat.dispatchApplyWindowInsets(window, insets) }
        compose.waitForIdle()
        return window.height - dp * density
    }

    private fun seen(matcher: SemanticsMatcher): Rect = compose.onNode(matcher).fetchSemanticsNode().boundsInWindow

    private fun whole(matcher: SemanticsMatcher): Rect = compose.onNode(matcher).fetchSemanticsNode().let {
        Rect(it.positionInWindow, Size(it.size.width.toFloat(), it.size.height.toFloat()))
    }

    private fun assertWhole(what: String, matcher: SemanticsMatcher, above: Float) {
        val (part, all) = seen(matcher) to whole(matcher)
        assertTrue("$what $all 가운데 $part 만 보인다", all.height > 0 && part == all)
        assertTrue("$what $all 이 키보드($above) 위에 있다", all.bottom <= above)
    }

    private fun assertTypable(fontScale: Float = 1f, keyboard: Int = 239) {
        open(fontScale)
        val top = type(keyboard)
        listOf("쓰는 칸" to hasSetTextAction(), "취소" to hasText("취소"), "저장" to hasText("저장")).forEach { (what, it) -> assertWhole(what, it, top) }
    }

    @Test
    fun `가로에서 글을 쓰는 동안 쓰는 칸과 버튼이 다 보인다`() = assertTypable()

    @Test
    fun `가로에서 여러 줄을 쓰는 칸도 쓰는 줄이 보인다`() {
        open(singleLine = false)
        val top = type(239)
        val part = seen(hasSetTextAction())
        assertTrue("쓰는 칸은 $part 만 보인다", part.height >= 44 * compose.density.density && part.bottom <= top)
        listOf("취소", "저장").forEach { assertWhole(it, hasText(it), top) }
    }

    @Test
    fun `가로에서 묻는 말은 버튼 위에 다 보인다`() {
        open()
        asking = true
        compose.waitForIdle()
        val bottom = ShadowDialog.getLatestDialog().window!!.decorView.height.toFloat()
        listOf(hasText(QUESTION), hasText("그만두기"), hasText("지우기")).forEach { assertWhole("$it", it, bottom) }
        assertTrue(whole(hasText(QUESTION)).bottom <= whole(hasText("지우기")).top)
    }

    @Test
    @Config(qualifiers = "w411dp-h914dp-420dpi")
    fun `세로에서는 버튼이 본문 아래에 폭을 다 쓰고 있다`() {
        open()
        val field = whole(hasSetTextAction())
        assertTrue(whole(hasText("취소")).top >= field.bottom && whole(hasText("취소")).left == field.left && whole(hasText("저장")).right == field.right)
    }

    @Test
    @Config(qualifiers = "w1280dp-h800dp-land-xhdpi")
    fun `태블릿처럼 높이가 넉넉하면 가로에서도 버튼이 본문 아래에 있다`() {
        open()
        assertTrue(whole(hasText("저장")).top >= whole(hasSetTextAction()).bottom)
    }

    private companion object {
        const val QUESTION = "이 규칙을 지울까요? 잘못 지웠으면 바로 채팅에서 \"방금 지운 규칙 되돌려 줘\"라고 말해 주세요."
    }
}

/** 가로로 들면 높이가 360dp 인 폰(갤럭시 S25). */
private const val LOW_PHONE = "w780dp-h360dp-land-xxhdpi"
