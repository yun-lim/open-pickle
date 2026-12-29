package com.openpickle.app.ui

import android.Manifest
import android.content.ComponentName
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assertIsOff
import androidx.compose.ui.test.assertIsOn
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isToggleable
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import com.openpickle.app.data.PhoneKind
import com.openpickle.app.data.PhonePermission
import com.openpickle.app.data.PhoneSettingsStore
import com.openpickle.app.ui.theme.OpenPickleTheme
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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

/** 폰의 연락처와 캘린더 찾기를 켜고 끄는 일. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class PhoneSheetTest {
    private val app = RuntimeEnvironment.getApplication()
    private val settings = PhoneSettingsStore(app)
    private val compose = createAndroidComposeRule<ComponentActivity>()

    /** 시험에서만 쓰는 빈 화면이다. 앱의 manifest 에 넣지 않으려고 여기서 알린다. */
    private val blankActivity = object : ExternalResource() {
        override fun before() {
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val chain: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    @After
    fun leave() {
        PhonePermission.show = null
    }

    private fun open() = compose.setContent { OpenPickleTheme { PhoneSheet({}, {}) } }

    private fun row(kind: PhoneKind) = compose.onNode(hasText(kind.label) and isToggleable())

    private fun press(what: SemanticsMatcher) {
        compose.onNode(what).performSemanticsAction(SemanticsActions.OnClick)
        compose.waitForIdle()
    }

    private fun has(text: String) = compose.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty()

    @Test
    fun `켜면 권한을 묻고 허용하면 켜진다`() {
        val asked = mutableListOf<String>()
        PhonePermission.show = {
            asked += it
            shadowOf(app).grantPermissions(it)
            PhonePermission.answered(true, settings)
        }
        open()
        row(PhoneKind.Contacts).assertIsOff()
        assertEquals("처음 쓸 때 물음", settings.statusText())
        press(hasText("연락처") and isToggleable())
        row(PhoneKind.Contacts).assertIsOn()
        row(PhoneKind.Calendar).assertIsOff()
        assertEquals(listOf(Manifest.permission.READ_CONTACTS), asked)
        assertEquals("연락처만", settings.statusText())

        press(hasText("연락처") and isToggleable())
        row(PhoneKind.Contacts).assertIsOff()
        press(hasText("연락처") and isToggleable())
        row(PhoneKind.Contacts).assertIsOn()
        assertEquals("이미 허용한 권한은 다시 묻지 않는다", 1, asked.size)
    }

    @Test
    fun `거절했으면 휴대폰 설정에서 켜게 안내한다`() {
        PhonePermission.show = { PhonePermission.answered(false, settings) }
        open()
        assertFalse(has("휴대폰 설정 열기"))
        press(hasText("캘린더") and isToggleable())
        row(PhoneKind.Calendar).assertIsOff()
        assertEquals("허용하지 않음", true, has("허용하지 않음"))
        press(hasText("휴대폰 설정 열기") and hasClickAction())
        val opened = shadowOf(compose.activity).nextStartedActivity
        assertEquals(Settings.ACTION_APPLICATION_DETAILS_SETTINGS to "package:${app.packageName}", opened.action to opened.dataString)
    }
}
