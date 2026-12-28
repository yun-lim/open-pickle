package com.openpickle.app

import android.Manifest
import android.app.NotificationManager
import android.content.Intent
import android.os.Bundle
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.node.RootForTest
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getAllSemanticsNodes
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.text.AnnotatedString
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.ConnectionSettingsStore
import com.openpickle.app.data.Notice
import com.openpickle.app.data.NoticeKind
import com.openpickle.app.data.NotificationSettingsStore
import com.openpickle.app.service.NotificationService
import com.openpickle.app.service.PhoneNotifications
import com.openpickle.app.ui.ChatServer
import java.time.Duration
import java.util.concurrent.TimeUnit
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowChoreographer
import org.robolectric.shadows.ShadowDialog

private const val FRAME = 16L

/** 설정이나 목록 창을 연 채로 알림을 눌렀을 때 창이 닫히는지. Compose 의 시험 도구를 쓰지 않는 까닭은 ChatScreenTest 에 있다. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
@OptIn(ExperimentalComposeUiApi::class)
class NoticeOverSheetTest {
    private lateinit var activity: ActivityController<MainActivity>

    @Before
    fun start() {
        val app = RuntimeEnvironment.getApplication()
        ConnectionSettingsStore(app).save(ConnectionSettings("https://127.0.0.1:1", "fixture-only"))
        NotificationSettingsStore(app).asked = true
        activity = Robolectric.buildActivity(MainActivity::class.java).setup()
        ShadowChoreographer.setPaused(true)
        ShadowChoreographer.setFrameDelay(Duration.ofMillis(FRAME))
        frames(5)
    }

    @After
    fun stop() {
        activity.close()
        shadowOf(Looper.getMainLooper()).idle()
    }

    private fun View.compose(): RootForTest? = this as? ViewRootForTest
        ?: (this as? ViewGroup)?.run { (0 until childCount).firstNotNullOfOrNull { getChildAt(it).compose() } }

    /** 앱의 화면과 그 위에 뜬 창들. */
    private fun roots() = (listOf(activity.get().window) + ShadowDialog.getShownDialogs().filter { it.isShowing }.map { it.window!! })
        .mapNotNull { it.decorView.compose() }

    private fun nodes() = roots().flatMap { it.semanticsOwner.getAllSemanticsNodes(mergingEnabled = true) }

    private fun SemanticsNode.words() = config.getOrNull(SemanticsProperties.ContentDescription).orEmpty() +
        config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text }

    private fun frames(count: Int) = repeat(count) {
        shadowOf(Looper.getMainLooper()).idleFor(FRAME, TimeUnit.MILLISECONDS)
        roots().forEach { it.measureAndLayoutForTest() }
    }

    private fun press(label: String) {
        val button = nodes().filter { label in it.words() }.firstNotNullOfOrNull { it.config.getOrNull(SemanticsActions.OnClick) }
        assertTrue("'$label' 버튼: ${nodes().flatMap { it.words() }}", button?.action?.invoke() == true)
        frames(60)
    }

    private fun fields() = nodes().filter { SemanticsActions.SetText in it.config }

    private fun write(label: String, text: String) {
        fields().first { field -> field.words().any { it.startsWith(label) } }.config[SemanticsActions.SetText].action!!(AnnotatedString(text))
        frames(5)
    }

    private fun written() = fields().mapNotNull { it.config.getOrNull(SemanticsProperties.EditableText)?.text }

    private fun openSettings() = press("설정")

    private fun tapNotice(extra: String = PhoneNotifications.EXTRA_TASK_ID) {
        activity.newIntent(Intent().putExtra(extra, "x1"))
        frames(60)
    }

    /** 누르면 채팅에서 볼 것이 있는 알림. */
    private val extras = listOf(
        PhoneNotifications.EXTRA_TASK_ID,
        PhoneNotifications.EXTRA_APPROVAL_ID,
        PhoneNotifications.EXTRA_HANDOVER_ID,
        PhoneNotifications.EXTRA_LOGIN_ID,
    )

    /** 열린 창의 제목. */
    private fun sheets() = nodes().filter { SemanticsProperties.Heading in it.config }.flatMap { it.words() } - "오픈 피클"

    @Test
    fun `답이나 승인이나 직접 확인 알림을 누르면 설정과 목록 창이 닫힌다`() {
        for (extra in extras) for (row in listOf(null, "스케줄", "맡긴 일", "기억", "규칙", "Google 연결", "볼트", "대화", "서버 연결")) {
            openSettings()
            row?.let { press(it) }
            assertEquals("$row", 1, sheets().size)
            tapNotice(extra)
            assertEquals("$extra, $row", emptyList<String>(), sheets())
        }
    }

    @Test
    fun `답이나 승인이나 직접 확인 알림을 누르면 첨부 창이 닫힌다`() {
        for (extra in extras) {
            press("파일 첨부")
            assertEquals(listOf("파일 첨부"), sheets())
            tapNotice(extra)
            assertEquals(extra, emptyList<String>(), sheets())
        }
    }

    @Test
    fun `앱을 열어도 설정 창이 채팅을 덮고 있으면 채팅이 보이지 않는 것으로 본다`() {
        assertTrue(NotificationService.chatVisible)
        openSettings()
        assertFalse(NotificationService.chatVisible)
        press("닫기")
        assertTrue(NotificationService.chatVisible)
        activity.pause().stop()
        assertFalse(NotificationService.chatVisible)
        activity.restart().resume()
        assertTrue(NotificationService.chatVisible)
    }

    @Test
    fun `채팅이 가려진 동안 온 알림은 앱을 나갔다 와도 남고, 채팅이 보이면 치운다`() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        fun posted() = app.getSystemService(NotificationManager::class.java).activeNotifications.map { it.tag }
        openSettings()
        PhoneNotifications(app).show(Notice("n1", NoticeKind.Handover, "직접 확인", "example.com", handoverId = "h1"))
        assertEquals(listOf("h1"), posted())
        activity.pause().stop().restart().resume()
        frames(5)
        assertEquals(listOf("h1"), posted())
        // 어두운 화면으로 바꾸면 화면을 새로 만든다.
        val saved = Bundle()
        activity.pause().stop().saveInstanceState(saved).destroy()
        activity = Robolectric.buildActivity(MainActivity::class.java).setup(saved)
        frames(30)
        assertEquals(listOf("설정"), sheets())
        assertEquals(listOf("h1"), posted())
        press("닫기")
        assertEquals(emptyList<String>(), posted())
    }

    private fun connect(server: ChatServer) {
        activity.pause().stop().destroy()
        ConnectionSettingsStore(RuntimeEnvironment.getApplication()).save(ConnectionSettings(server.url, "fixture-only"))
        activity = Robolectric.buildActivity(MainActivity::class.java).setup()
    }

    private fun waitFor(label: String) {
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (nodes().none { label in it.words() }) {
            assertTrue("$label: ${nodes().flatMap { it.words() }}", System.nanoTime() < until)
            frames(5)
            Thread.sleep(5)
        }
    }

    @Test
    fun `넘겨받은 화면을 보다가 폰을 돌려도 보지 못한 승인 알림은 남고, 닫으면 치운다`() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        fun posted() = app.getSystemService(NotificationManager::class.java).activeNotifications.map { it.tag }
        val server = ChatServer()
        server.handOver()
        connect(server)
        waitFor("직접 하기")
        press("직접 하기")
        PhoneNotifications(app).show(Notice("n1", NoticeKind.Approval, "승인이 필요해요", "메일", approvalId = "a1"))
        val saved = Bundle()
        activity.pause().stop().saveInstanceState(saved).destroy()
        activity = Robolectric.buildActivity(MainActivity::class.java).setup(saved)
        waitFor("대화로 돌아가기")
        frames(30)
        assertFalse(NotificationService.chatVisible)
        assertEquals(listOf("a1"), posted())
        press("대화로 돌아가기")
        assertTrue(NotificationService.chatVisible)
        assertEquals(emptyList<String>(), posted())
        // 폰을 돌리는 사이 끝났으면 채팅이 보인다.
        press("직접 하기")
        PhoneNotifications(app).show(Notice("n2", NoticeKind.Approval, "승인이 필요해요", "메일", approvalId = "a2"))
        activity.pause().stop().saveInstanceState(saved).destroy()
        server.endHandover("h1")
        activity = Robolectric.buildActivity(MainActivity::class.java).setup(saved)
        waitFor("시간이 지났거나 이미 끝난 확인입니다.")
        frames(30)
        assertTrue(NotificationService.chatVisible)
        assertEquals(emptyList<String>(), posted())
        server.close()
    }

    @Test
    fun `폰을 돌리는 사이 끝났으면 지난 글이 늦어도 채팅이 보이는 것으로 본다`() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        fun posted() = app.getSystemService(NotificationManager::class.java).activeNotifications.map { it.tag }
        val server = ChatServer()
        server.handOver()
        connect(server)
        waitFor("직접 하기")
        press("직접 하기")
        PhoneNotifications(app).show(Notice("n1", NoticeKind.Approval, "승인이 필요해요", "메일", approvalId = "a1"))
        val saved = Bundle()
        activity.pause().stop().saveInstanceState(saved).destroy()
        server.endHandover("h1")
        server.holdRecent()
        activity = Robolectric.buildActivity(MainActivity::class.java).setup(saved)
        waitFor("시간이 지났거나 이미 끝난 확인입니다.")
        frames(30)
        assertTrue(NotificationService.chatVisible)
        assertEquals(emptyList<String>(), posted())
        server.releaseRecent()
        server.close()
    }

    @Test
    fun `앱이 꺼져 있을 때 직접 확인 알림으로 열어도 보지 못한 승인 알림은 남는다`() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        fun posted() = app.getSystemService(NotificationManager::class.java).activeNotifications.map { it.tag }
        val server = ChatServer()
        server.handOver()
        activity.pause().stop().destroy()
        ConnectionSettingsStore(app).save(ConnectionSettings(server.url, "fixture-only"))
        PhoneNotifications(app).show(Notice("n1", NoticeKind.Approval, "승인이 필요해요", "메일", approvalId = "a1"))
        val tap = Intent(app, MainActivity::class.java).putExtra(PhoneNotifications.EXTRA_HANDOVER_ID, "h1")
        activity = Robolectric.buildActivity(MainActivity::class.java, tap).setup()
        waitFor("대화로 돌아가기")
        frames(30)
        assertEquals(listOf("a1"), posted())
        server.close()
    }

    @Test
    fun `직접 로그인을 고르고 화면이 오기 전에 폰을 돌려도 넘겨받은 화면이 저절로 열린다`() {
        for (answered in listOf(true, false)) {
            val server = ChatServer()
            connect(server)
            waitFor("실시간 연결됨")
            server.askLogin()
            waitFor("로그인 적기")
            press("로그인 적기")
            if (!answered) server.holdLogin()
            press("저장하지 않고 직접 로그인")
            while (server.log.none { it.endsWith("/vault/logins/l1/finish") }) frames(5)
            if (answered) server.endLogin("l1").also { waitFor("직접 로그인할 화면을 준비하고 있습니다.") }
            val saved = Bundle()
            activity.pause().stop().saveInstanceState(saved).destroy()
            activity = Robolectric.buildActivity(MainActivity::class.java).setup(saved)
            waitFor("실시간 연결됨")
            if (!answered) server.endLogin("l1")
            server.handOver(task = "t1")
            waitFor("대화로 돌아가기")
            server.releaseLogin()
            server.close()
        }
    }

    @Test
    fun `폰을 돌린 뒤 직접 로그인이나 그만두기를 알리지 못하면 새 화면에 알리고, 다시 누를 수 있다`() {
        val untold = "알리지 못했습니다. 다시 눌러 주세요."
        for (choice in listOf("저장하지 않고 직접 로그인", "그만두기")) {
            /** 누르고 [times] 번째 요청의 답이 오기 전에 폰을 돌린다. */
            fun pressAndTurn(server: ChatServer, times: Int) {
                server.holdLogin()
                press(choice)
                while (server.log.count { it.endsWith("/vault/logins/l1/finish") } < times) frames(5)
                val saved = Bundle()
                activity.pause().stop().saveInstanceState(saved).destroy()
                activity = Robolectric.buildActivity(MainActivity::class.java).setup(saved)
                waitFor(choice)
                assertTrue(nodes().none { untold in it.words() })
            }
            val direct = choice != "그만두기"
            val server = ChatServer()
            connect(server)
            waitFor("실시간 연결됨")
            server.askLogin()
            waitFor("로그인 적기")
            if (direct) press("로그인 적기")
            pressAndTurn(server, times = 1)
            server.releaseLogin(ok = false)
            waitFor(untold)
            val shown = if (direct) roots().drop(1) else roots()
            assertTrue(shown.flatMap { it.semanticsOwner.getAllSemanticsNodes(mergingEnabled = true) }.any { untold in it.words() })
            pressAndTurn(server, times = 2)
            server.endLogin("l1", if (direct) "direct" else "canceled")
            waitFor(if (direct) "직접 로그인할 화면을 준비하고 있습니다." else "로그인하지 않기로 했습니다.")
            server.releaseLogin()
            server.close()
        }
    }

    @Test
    fun `열어 보고 있는 넘겨받은 화면의 알림은 띄우지 않고 떠 있으면 치우며, 다른 화면의 알림은 띄운다`() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        fun posted() = app.getSystemService(NotificationManager::class.java).activeNotifications.map { it.tag }
        fun notice(id: String) = Notice("n-$id", NoticeKind.Handover, "직접 확인", "example.com", handoverId = id)
        val server = ChatServer()
        server.handOver()
        server.handOver(id = "h2")
        connect(server)
        waitFor("직접 하기")
        PhoneNotifications(app).show(notice("h1"))
        PhoneNotifications(app).show(notice("h2"))
        press("직접 하기")
        assertFalse(NotificationService.chatVisible)
        assertEquals("보고 있는 화면의 알림은 치운다", listOf("h2"), posted())
        assertTrue(NotificationService.onScreen(notice("h1")))
        assertFalse(NotificationService.onScreen(notice("h2")))
        activity.pause().stop()
        assertFalse("앱을 나가면 알린다", NotificationService.onScreen(notice("h1")))
        activity.restart().resume()
        assertTrue(NotificationService.onScreen(notice("h1")))
        openSettings()
        assertFalse("설정이 덮으면 알린다", NotificationService.onScreen(notice("h1")))
        server.close()
    }

    @Test
    fun `볼 것이 없는 서버 연결 알림을 누르면 창을 그대로 둔다`() {
        openSettings()
        tapNotice(PhoneNotifications.EXTRA_NOTICE_ID)
        assertEquals(listOf("설정"), sheets())
    }

    @Test
    fun `쓰던 주소가 있으면 설정 창을 닫지 않는다`() {
        openSettings()
        press("서버 연결")
        write("서버 주소", "https://other.ts.net")
        tapNotice()
        assertEquals(listOf("서버 연결"), sheets())
        assertTrue("https://other.ts.net" in written())
    }

    @Test
    fun `기억에 쓰던 글이 있으면 닫지 않고, 쓴 것이 없으면 닫는다`() {
        openSettings()
        press("기억")
        press("추가")
        write("내용", "매운 음식을 못 먹는다")
        tapNotice()
        assertEquals(listOf("기억 추가"), sheets())
        assertTrue("매운 음식을 못 먹는다" in written())
        write("내용", "")
        tapNotice()
        assertEquals(emptyList<String>(), sheets())
    }

    @Test
    fun `볼트에 쓰던 글이 있으면 닫지 않고, 쓴 것이 없으면 목록까지 닫는다`() {
        openSettings()
        press("볼트")
        press("추가")
        write("이름", "cgv-main")
        tapNotice()
        assertEquals(listOf("볼트 보안 입력"), sheets())
        write("이름", "")
        tapNotice()
        assertEquals(emptyList<String>(), sheets())
    }
}
