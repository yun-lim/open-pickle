package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.platform.ClipboardManager
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performKeyInput
import androidx.compose.ui.test.performMouseInput
import androidx.compose.ui.test.pressKey
import androidx.compose.ui.test.withKeyDown
import com.openpickle.app.ui.theme.OpenPickleTheme
import org.junit.Assert.assertEquals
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
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class ReplyCopyTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()

    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    /** [first] 로 시작해 [last] 로 끝나는 답을 모두 끌어 복사한 글. [upward] 면 [last] 에서 [first] 로 끈다. */
    @OptIn(ExperimentalTestApi::class)
    private fun copied(reply: String, first: String, last: String, upward: Boolean = false): String? {
        lateinit var clipboard: ClipboardManager
        compose.setContent {
            clipboard = LocalClipboardManager.current
            OpenPickleTheme { BubbleRow(ChatBubble("a", false, reply), onReply = {}) }
        }
        val from = compose.onNode(hasText(first), useUnmergedTree = upward).fetchSemanticsNode().boundsInRoot
        val to = compose.onNode(hasText(last), useUnmergedTree = upward).fetchSemanticsNode().boundsInRoot
        val path = listOf(from.topLeft + Offset(0f, 1f), to.bottomRight - Offset(1f, 1f))
        compose.onRoot().performMouseInput {
            moveTo(if (upward) to.centerRight - Offset(1f, 0f) else path.first())
            press()
            moveTo(if (upward) from.centerLeft else path.last())
            release()
        }
        compose.onRoot().performKeyInput { withKeyDown(Key.CtrlLeft) { pressKey(Key.C) } }
        return compose.runOnIdle { clipboard.getText()?.text }
    }

    @Test fun `quotes stay on their own lines when a whole reply is copied`() = assertEquals(
        "이렇게 왔습니다.\n내일 봅시다.\n열 시입니다.\n답을 보낼까요?",
        copied("이렇게 왔습니다.\n> 내일 봅시다.\n> 열 시입니다.\n답을 보낼까요?", "이렇게 왔습니다.", "답을 보낼까요?"),
    )

    @Test fun `table cells and rows stay apart when a whole reply is copied`() = assertEquals(
        "두 건입니다.\n받는 분\t도착\n김**\t12월 29일\n이**님\t12월 31일\n끝입니다.",
        copied(
            "두 건입니다.\n\n| 받는 분 | 도착 |\n|---|---|\n| 김** | 12월 29일 |\n| 이**님 | 12월 31일 |\n\n끝입니다.",
            "두 건입니다.", "끝입니다.",
        ),
    )

    @Test fun `table cells and rows stay apart when selected from the bottom up`() = assertEquals(
        "김**\t12월 29일\n이**님\t12월 31일",
        copied(
            "| 받는 분 | 도착 |\n|---|---|\n| 김** | 12월 29일 |\n| 이**님 | 12월 31일 |",
            "김**", "12월 31일", upward = true,
        ),
    )
}
