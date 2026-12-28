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

    @OptIn(ExperimentalTestApi::class)
    @Test fun `quotes stay on their own lines when a whole reply is copied`() {
        lateinit var clipboard: ClipboardManager
        compose.setContent {
            clipboard = LocalClipboardManager.current
            OpenPickleTheme {
                BubbleRow(ChatBubble("a", false, "이렇게 왔습니다.\n> 내일 봅시다.\n> 열 시입니다.\n답을 보낼까요?"))
            }
        }
        val from = compose.onNode(hasText("이렇게 왔습니다.")).fetchSemanticsNode().boundsInRoot
        val to = compose.onNode(hasText("답을 보낼까요?")).fetchSemanticsNode().boundsInRoot
        compose.onRoot().performMouseInput {
            moveTo(from.topLeft + Offset(0f, 1f))
            press()
            moveTo(to.bottomRight - Offset(1f, 1f))
            release()
        }
        compose.onRoot().performKeyInput { withKeyDown(Key.CtrlLeft) { pressKey(Key.C) } }
        compose.runOnIdle {
            assertEquals("이렇게 왔습니다.\n내일 봅시다.\n열 시입니다.\n답을 보낼까요?", clipboard.getText()?.text)
        }
    }
}
