package com.openpickle.app

import android.content.Intent
import android.os.Looper
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.text.AnnotatedString
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.ConnectionSettingsStore
import com.openpickle.app.data.NotificationSettingsStore
import com.openpickle.app.service.PhoneNotifications
import java.util.concurrent.TimeUnit
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode

/** 설정이나 목록 창을 연 채로 알림을 눌렀을 때 창이 닫히는지. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class NoticeOverSheetTest {
    private val compose = createEmptyComposeRule()

    /** 화면을 치우며 맡긴 일이 남은 채 끝나면 같은 프로세스에서 도는 다음 시험의 화면이 멈춘다. */
    private val leftovers = object : ExternalResource() {
        override fun after() = shadowOf(Looper.getMainLooper()).idleFor(1, TimeUnit.SECONDS)
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(leftovers).around(compose)

    private lateinit var activity: ActivityController<MainActivity>

    @Before
    fun start() {
        val app = RuntimeEnvironment.getApplication()
        ConnectionSettingsStore(app).save(ConnectionSettings("https://127.0.0.1:1", "fixture-only"))
        NotificationSettingsStore(app).asked = true
        activity = Robolectric.buildActivity(MainActivity::class.java).setup()
    }

    @After
    fun stop() {
        activity.close()
    }

    private fun press(target: SemanticsMatcher) {
        compose.onNode(target and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)
        compose.waitForIdle()
    }

    private fun write(label: String, text: String) {
        compose.onNode(hasText(label, substring = true) and hasSetTextAction())
            .performSemanticsAction(SemanticsActions.SetText) { it(AnnotatedString(text)) }
        compose.waitForIdle()
    }

    private fun openSettings() = press(hasContentDescription("서버 연결 설정"))

    private fun tapNotice(extra: String = PhoneNotifications.EXTRA_TASK_ID) {
        activity.newIntent(Intent().putExtra(extra, "x1"))
        compose.waitForIdle()
    }

    /** 열린 창의 제목. */
    private fun sheets() = compose.onAllNodes(SemanticsMatcher.keyIsDefined(SemanticsProperties.Heading))
        .fetchSemanticsNodes().map { it.config[SemanticsProperties.Text].joinToString() }.filter { it != "오픈 피클" }

    @Test
    fun `답이나 승인이나 직접 확인 알림을 누르면 설정과 목록 창이 닫힌다`() {
        val extras = listOf(PhoneNotifications.EXTRA_TASK_ID, PhoneNotifications.EXTRA_APPROVAL_ID, PhoneNotifications.EXTRA_HANDOVER_ID)
        for (extra in extras) for (row in listOf(null, "저장된 서버의 스케줄", "기억 관리", "Google 연결", "볼트")) {
            openSettings()
            row?.let { press(hasText(it)) }
            assertEquals("$row", 1, sheets().size)
            tapNotice(extra)
            assertEquals("$extra, $row", emptyList<String>(), sheets())
        }
    }

    @Test
    fun `볼 것이 없는 서버 연결 알림을 누르면 창을 그대로 둔다`() {
        openSettings()
        tapNotice(PhoneNotifications.EXTRA_NOTICE_ID)
        assertEquals(listOf("서버 연결"), sheets())
    }

    @Test
    fun `쓰던 주소가 있으면 설정 창을 닫지 않는다`() {
        openSettings()
        write("서버 주소", "https://other.ts.net")
        tapNotice()
        assertEquals(listOf("서버 연결"), sheets())
        compose.onNode(hasText("https://other.ts.net") and hasSetTextAction()).assertExists()
    }

    @Test
    fun `기억에 쓰던 글이 있으면 닫지 않고, 쓴 것이 없으면 닫는다`() {
        openSettings()
        press(hasText("기억 관리"))
        press(hasText("추가"))
        write("내용", "매운 음식을 못 먹는다")
        tapNotice()
        assertEquals(listOf("기억 추가"), sheets())
        compose.onNode(hasText("매운 음식을 못 먹는다") and hasSetTextAction()).assertExists()
        write("내용", "")
        tapNotice()
        assertEquals(emptyList<String>(), sheets())
    }

    @Test
    fun `볼트에 쓰던 글이 있으면 닫지 않고, 쓴 것이 없으면 목록까지 닫는다`() {
        openSettings()
        press(hasText("볼트"))
        press(hasText("추가"))
        write("이름", "cgv-main")
        tapNotice()
        assertEquals(listOf("볼트 보안 입력"), sheets())
        write("이름", "")
        tapNotice()
        assertEquals(emptyList<String>(), sheets())
    }
}
