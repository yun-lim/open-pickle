package com.openpickle.app

import android.Manifest
import android.app.NotificationManager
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
import com.openpickle.app.data.NotificationSettingsStore
import com.openpickle.app.service.NotificationService
import java.io.File
import java.io.InputStream
import java.net.InetAddress
import java.net.Socket
import java.security.KeyStore
import java.security.MessageDigest
import java.time.Duration
import java.time.Instant
import java.util.Base64
import java.util.concurrent.ConcurrentSkipListMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext
import kotlin.concurrent.thread
import org.junit.After
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.android.controller.ServiceController
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowChoreographer
import org.robolectric.shadows.ShadowDialog

private const val FRAME = 16L
private const val JPEG = "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABsSFBcUERsXFhceHBsgKEIrKCUlKFE6PTBCYFVlZF9VXVtqeJmBanGQc1tdhbWGkJ6jq62rZ4C8ybqmx5moq6T/2wBDARweHigjKE4rK06kbl1upKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKT/wAARCAAQAAgDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDpqKKKAP/Z"
private const val LATER = "2099-01-01T00:00:00Z"

/** #230 검토. 앱 화면과 알림 서비스를 함께 띄워 가짜 HTTPS 서버에 붙이고, 폰에 뜬 알림을 적는다. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
@OptIn(ExperimentalComposeUiApi::class)
class RvNotice230Test {
    private val app = RuntimeEnvironment.getApplication()
    private lateinit var server: RvServer
    private lateinit var activity: ActivityController<MainActivity>
    private lateinit var service: ServiceController<NotificationService>

    @Before
    fun start() {
        server = RvServer()
        val settings = ConnectionSettings(server.url, "fixture-token")
        ConnectionSettingsStore(app).save(settings)
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        NotificationSettingsStore(app).run { asked = true; enabled = true }
        activity = Robolectric.buildActivity(MainActivity::class.java).setup()
        ShadowChoreographer.setPaused(true)
        ShadowChoreographer.setFrameDelay(Duration.ofMillis(FRAME))
        waitFor("앱 연결") { "실시간 연결됨" in shown() }
        service = Robolectric.buildService(NotificationService::class.java).create().startCommand(0, 1)
        waitFor("알림 서비스") { server.sockets() == 2 && NotificationSettingsStore(app).inbox(server.url).started }
        frames(30)
    }

    @After
    fun stop() {
        activity.close()
        service.destroy()
        server.close()
        shadowOf(Looper.getMainLooper()).idle()
    }

    private fun View.compose(): RootForTest? = this as? ViewRootForTest
        ?: (this as? ViewGroup)?.run { (0 until childCount).firstNotNullOfOrNull { getChildAt(it).compose() } }

    private fun roots() = (listOf(activity.get().window) + ShadowDialog.getShownDialogs().filter { it.isShowing }.map { it.window!! })
        .mapNotNull { it.decorView.compose() }

    private fun nodes() = roots().flatMap { it.semanticsOwner.getAllSemanticsNodes(mergingEnabled = true) }

    private fun SemanticsNode.words() = config.getOrNull(SemanticsProperties.ContentDescription).orEmpty() +
        config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text }

    private fun shown() = nodes().flatMap { it.words() }

    /** 시험의 시계를 실제 시간과 같은 빠르기로 돌린다. */
    private fun frames(count: Int) = repeat(count) {
        val began = System.nanoTime()
        shadowOf(Looper.getMainLooper()).idleFor(FRAME, TimeUnit.MILLISECONDS)
        roots().forEach { it.measureAndLayoutForTest() }
        val left = FRAME - (System.nanoTime() - began) / 1_000_000
        if (left > 0) Thread.sleep(left)
    }

    private fun waitFor(what: String, condition: () -> Boolean) {
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (!condition()) {
            assertTrue("$what: ${shown()} posted=${posted()} ${server.log.takeLast(40)}", System.nanoTime() < until)
            frames(1)
        }
    }

    private fun press(label: String) {
        val button = nodes().filter { label in it.words() }.firstNotNullOfOrNull { it.config.getOrNull(SemanticsActions.OnClick) }
        assertTrue("'$label' 버튼: ${shown()}", button?.action?.invoke() == true)
    }

    private fun field(label: String) = nodes().first { node ->
        SemanticsActions.SetText in node.config && node.words().any { it.startsWith(label) }
    }

    private fun write(label: String, text: String) {
        field(label).config[SemanticsActions.SetText].action!!(AnnotatedString(text))
        frames(5)
    }

    private fun length(label: String) = field(label).config.getOrNull(SemanticsProperties.EditableText)?.text?.length

    private val manager = app.getSystemService(NotificationManager::class.java)
    private fun notices() = manager.activeNotifications.filter { it.tag != null }
    private fun posted() = notices().map { it.tag }

    private fun say(text: String) = println("#### $text")

    private fun handoverOpen() = shown().any { it.startsWith("입력할 글") }

    private fun direct(lag: Long) {
        server.lag = lag
        val seen = (1..5).map { n ->
            server.askLogin("l$n", "t$n")
            waitFor("로그인 카드") { "로그인 적기" in shown() }
            frames(30)
            val before = posted()
            press("로그인 적기")
            waitFor("로그인 시트") { "저장하지 않고 직접 로그인" in shown() }
            frames(30)
            press("저장하지 않고 직접 로그인")
            waitFor("넘겨받은 화면") { handoverOpen() }
            frames(120)
            assertTrue(handoverOpen())
            val after = posted()
            server.endHandover("h-t$n", "done")
            waitFor("닫힘") { !handoverOpen() }
            frames(60)
            "카드 $before, 연 화면 $after, 끝난 뒤 ${posted()}"
        }
        say("직접 로그인, HTTP 답 ${lag}ms: " + seen.joinToString(" / "))
    }

    @Test fun direct0() = direct(0)
    @Test fun direct30() = direct(30)
    @Test fun direct100() = direct(100)

    @Test
    fun directWhenTheEventComesFirst() {
        server.eventFirst = true
        server.askLogin("l1", "t1")
        waitFor("로그인 카드") { "로그인 적기" in shown() }
        press("로그인 적기")
        waitFor("로그인 시트") { "저장하지 않고 직접 로그인" in shown() }
        frames(30)
        press("저장하지 않고 직접 로그인")
        waitFor("넘겨받기") { handoverOpen() || "직접 하기" in shown() }
        frames(120)
        say("직접 로그인, 이벤트가 답보다 먼저: 화면이 스스로 열림 ${handoverOpen()}, 카드만 보임 ${"직접 하기" in shown()}")
    }

    @Test
    fun openedBeforeServiceReconnects() {
        server.dropService()
        server.handOver("h1", "t1")
        waitFor("카드") { "직접 하기" in shown() }
        press("직접 하기")
        waitFor("넘겨받은 화면") { handoverOpen() }
        val before = posted()
        waitFor("서비스 다시 연결") { server.sockets() == 2 }
        frames(120)
        say("카드를 눌러 연 뒤 서비스가 다시 연결됨: 앞 $before, 뒤 ${posted()}, 화면 열림 ${handoverOpen()}")
    }

    @Test
    fun anotherHandoverWhileTyping() {
        server.handOver("h1", "t1")
        waitFor("카드") { "직접 하기" in shown() }
        press("직접 하기")
        waitFor("넘겨받은 화면") { handoverOpen() }
        write("입력할 글", "hunter2-secret")
        val typed = length("입력할 글")
        server.handOver("h2", "t2", site = "other.example")
        frames(90)
        val seen = posted()
        val notice = notices().firstOrNull { it.tag == "h2" }
        if (notice == null) return say("다른 넘겨받기: 적은 글자 $typed, 앱을 보는 동안 뜬 알림 $seen (누를 알림이 없음)")
        activity.newIntent(shadowOf(notice.notification.contentIntent).savedIntent)
        frames(90)
        val other = ("other.example" in shown()) to length("입력할 글")
        if (!other.first) return say("다른 넘겨받기: 적은 글자 $typed, 알림 $seen, 누른 뒤에도 처음 화면이고 칸의 글자 ${other.second}")
        press("대화로 돌아가기")
        waitFor("닫힘") { !handoverOpen() }
        press("직접 하기")
        waitFor("다시 엶") { handoverOpen() }
        frames(30)
        say("다른 넘겨받기: 적은 글자 $typed, 알림 $seen, 누른 뒤 (다른 사이트 화면, 칸의 글자) $other, 처음 화면으로 돌아온 뒤 ${length("입력할 글")}")
    }

    /** h1 화면에 글을 쓰다가 h2 의 알림을 눌렀다. */
    private fun queued() {
        server.handOver("h1", "t1")
        waitFor("카드") { "직접 하기" in shown() }
        press("직접 하기")
        waitFor("넘겨받은 화면") { handoverOpen() }
        write("입력할 글", "hunter2-secret")
        server.handOver("h2", "t2", site = "other.example")
        waitFor("다른 알림") { "h2" in posted() }
        activity.newIntent(shadowOf(notices().first { it.tag == "h2" }.notification.contentIntent).savedIntent)
        frames(60)
    }

    private fun opensNext() = shown().any { "닫으면 방금 누른" in it }
    private fun screen() = if (!handoverOpen()) "채팅" else if ("other.example" in shown()) "h2" else "h1"
    private fun status() = shown().filter { "확인" in it && ("시간" in it || "끝난" in it || "그만" in it || "알렸" in it) }

    @Test
    fun queuedThenClosed() {
        queued()
        val before = "${screen()} 글자 ${length("입력할 글")} 안내 ${opensNext()} 알림 ${posted()}"
        press("대화로 돌아가기")
        frames(60)
        val next = "${screen()} 글자 ${length("입력할 글")} 안내 ${opensNext()}"
        press("대화로 돌아가기")
        frames(60)
        say("줄 선 h2, 바로 닫음: 누른 뒤 $before / 닫은 뒤 $next / 또 닫은 뒤 ${screen()} 카드 ${"직접 하기" in shown()} 알림 ${posted()}")
    }

    @Test
    fun queuedThenExpired() {
        queued()
        server.endHandover("h2", "expired")
        frames(60)
        val before = "${screen()} 글자 ${length("입력할 글")} 안내가 남음 ${opensNext()}"
        press("대화로 돌아가기")
        frames(60)
        say("줄 선 h2 가 먼저 끝남: $before / 닫은 뒤 ${screen()} 안내 ${status()}")
    }

    @Test
    fun queuedThenEndedWhileOffline() {
        queued()
        server.loseApp()
        frames(10)
        server.endHandover("h2", "expired")
        press("대화로 돌아가기")
        frames(20)
        val first = screen()
        frames(150)
        val later = "${screen()} 안내 ${status()}"
        server.letAppBack()
        frames(400)
        say("줄 선 h2 가 앱이 끊긴 사이 끝남: 닫은 직후 $first, 2.4초 뒤 $later, 다시 연결된 뒤 ${screen()} 카드 ${"직접 하기" in shown()} 안내 ${status()}")
    }

    @Test
    fun queuedThenRotated() {
        queued()
        val saved = Bundle()
        activity.pause().stop().saveInstanceState(saved).destroy()
        activity = Robolectric.buildActivity(MainActivity::class.java).setup(saved)
        waitFor("다시 열림") { handoverOpen() }
        frames(60)
        val before = "${screen()} 안내 ${opensNext()} 알림 ${posted()}"
        press("대화로 돌아가기")
        frames(60)
        say("줄 선 뒤 폰을 돌림: $before / 닫은 뒤 ${screen()} 카드 ${"직접 하기" in shown()}")
    }

    @Test
    fun finishedThenNext() {
        queued()
        server.endHandover("h1", "done")
        frames(60)
        say("보던 h1 이 끝남: ${screen()} 글자 ${length("입력할 글")} 알림 ${posted()}")
    }

    @Test
    fun clearedNoticeAfterLeaving() {
        press("설정")
        frames(60)
        server.handOver("h1", "t1")
        waitFor("알림") { "h1" in posted() }
        activity.newIntent(shadowOf(notices().first().notification.contentIntent).savedIntent)
        waitFor("넘겨받은 화면") { handoverOpen() }
        frames(30)
        val open = posted()
        press("대화로 돌아가기")
        frames(30)
        val chat = "${posted()} 카드 ${"직접 하기" in shown()}"
        press("설정")
        frames(60)
        server.dropService()
        waitFor("서비스 다시 연결") { server.sockets() == 2 }
        frames(60)
        say("알림을 치운 뒤: 화면을 연 때 $open / 끝내지 않고 닫은 때 $chat / 그 뒤 설정을 열고 서비스가 다시 연결됨 ${posted()}")
    }

    @Test
    fun loginSheetWhileWriting() {
        server.askLogin("l1", "t1")
        waitFor("로그인 카드") { "로그인 적기" in shown() }
        press("로그인 적기")
        waitFor("로그인 시트") { "저장하지 않고 직접 로그인" in shown() }
        frames(30)
        write("비밀번호", "pw-123456")
        server.askLogin("l2", "t2")
        frames(90)
        val seen = posted()
        val notice = notices().firstOrNull { it.tag == "l2" } ?: return say("로그인 시트: 알림 $seen (누를 것이 없음)")
        activity.newIntent(shadowOf(notice.notification.contentIntent).savedIntent)
        frames(60)
        val after = length("비밀번호")
        press("닫기")
        frames(90)
        say("로그인 시트에 쓰는 중 다른 로그인: 알림 $seen, 누른 뒤 비밀번호 칸 $after, 닫은 뒤 시트 ${"저장하지 않고 직접 로그인" in shown()} 칸 ${length("비밀번호")}")
    }

    @Test
    fun recreatedWithHandoverOpen() {
        server.lag = 30
        server.handOver("h1", "t1")
        waitFor("카드") { "직접 하기" in shown() }
        frames(30)
        press("직접 하기")
        waitFor("넘겨받은 화면") { handoverOpen() }
        frames(30)
        server.askApproval("a1", "t9")
        frames(90)
        val before = posted()
        val saved = Bundle()
        activity.pause().stop().saveInstanceState(saved).destroy()
        val gone = posted()
        activity = Robolectric.buildActivity(MainActivity::class.java).setup(saved)
        waitFor("다시 열림") { handoverOpen() }
        frames(90)
        say("넘겨받은 화면을 보다 폰을 돌림: 앞 $before, 돌리는 중 $gone, 뒤 ${posted()}, 화면 열림 ${handoverOpen()}")
    }

    @Test
    fun endedElsewhereWhileOffline() {
        press("설정")
        frames(60)
        activity.pause().stop()
        server.handOver("h1", "t1")
        frames(90)
        val before = posted()
        server.dropService()
        server.endHandover("h1", "done")
        waitFor("서비스 다시 연결") { server.sockets() == 2 }
        frames(60)
        val after = posted()
        activity.restart().resume()
        frames(90)
        val opened = posted()
        press("닫기")
        frames(90)
        say("끊긴 사이 다른 기기에서 끝냄(설정을 연 채): 온 뒤 $before, 다시 연결된 뒤 $after, 앱을 연 뒤 $opened, 설정을 닫은 뒤 ${posted()}")
    }

    @Test
    fun findAndAttach() {
        press("지난 글 찾기")
        frames(60)
        server.answer("답변이 도착했습니다")
        frames(90)
        val finding = posted()
        val row = shown().filter { "기다리" in it || "답변" in it }
        activity.pause().stop()
        server.answer("두 번째 답변")
        frames(90)
        val away = posted()
        activity.restart().resume()
        frames(90)
        say("지난 글 찾기: 보는 동안 온 답 $finding, 화면의 안내 $row, 나간 동안 $away, 찾기를 연 채 돌아온 뒤 ${posted()}")
        press("대화로 돌아가기")
        frames(60)
        press("파일 첨부")
        frames(60)
        server.handOver("h1", "t1")
        frames(90)
        say("첨부 창: 보는 동안 온 직접 확인 ${posted()}")
    }

    @Test
    fun coveredBySettings() {
        press("설정")
        frames(60)
        server.askApproval("a1", "t1")
        server.handOver("h1", "t2")
        server.askLogin("l1", "t3")
        server.answer("답변 본문")
        frames(120)
        val first = notices().associate { it.tag to it.postTime }
        notices().forEach {
            val n = it.notification
            say("알림 ${it.tag}: ${n.extras.getCharSequence("android.title")} | ${n.extras.getCharSequence("android.text")} | 잠금 ${n.visibility} ${n.publicVersion?.extras?.getCharSequence("android.title")} ${n.publicVersion?.extras?.getCharSequence("android.text")}")
        }
        repeat(2) {
            server.dropService()
            waitFor("서비스 다시 연결") { server.sockets() == 2 }
            frames(60)
        }
        say("설정을 보는 동안: ${first.keys}, 두 번 다시 연결한 뒤 같은 알림 ${notices().associate { it.tag to it.postTime } == first}")
        server.endHandover("h1", "done")
        server.endLogin("l1", "canceled")
        server.endApproval("a1")
        frames(60)
        say("다른 기기에서 처리한 뒤: ${posted()}")
        press("닫기")
        frames(90)
        say("설정을 닫은 뒤: ${posted()}")
        press("설정")
        frames(60)
        server.dropService()
        waitFor("서비스 다시 연결") { server.sockets() == 2 }
        frames(60)
        say("설정을 다시 열고 다시 연결한 뒤: ${posted()}")
    }

    @Test
    fun rowKeepsTheDraft() {
        waitFor("사진") { "사진 바다.png" in shown() }
        val composer = nodes().first { SemanticsActions.SetText in it.config }
        composer.config[SemanticsActions.SetText].action!!(AnnotatedString("쓰던 글"))
        frames(5)
        press("사진 바다.png")
        waitFor("크게 보기") { "사진첩에 저장" in shown() }
        server.handOver("h1", "t1")
        frames(60)
        val row = shown().filter { "기다리는 일" in it }
        val during = posted()
        if (row.isEmpty()) return say("사진: 알림 $during, 줄 없음")
        press(row.first())
        waitFor("카드") { "직접 하기" in shown() }
        frames(60)
        val draft = nodes().first { SemanticsActions.SetText in it.config }.config.getOrNull(SemanticsProperties.EditableText)?.text
        say("사진: 알림 $during, 줄 $row, 누른 뒤 쓰던 글 '$draft', 알림 ${posted()}")
    }
}

private val rvKeys: Pair<SSLContext, File> by lazy {
    val dir = File.createTempFile("rv230", "").apply { delete(); mkdirs() }
    val file = File(dir, "keys.p12")
    val tool = File(System.getProperty("java.home"), "bin/keytool").path
    val made = ProcessBuilder(
        tool, "-genkeypair", "-alias", "rv", "-keyalg", "RSA", "-keysize", "2048", "-dname", "CN=127.0.0.1", "-validity", "30",
        "-ext", "san=ip:127.0.0.1", "-ext", "bc=ca:true", "-storetype", "PKCS12", "-storepass", "changeit", "-keystore", file.path,
    ).redirectErrorStream(true).start()
    val said = made.inputStream.readBytes().decodeToString()
    check(made.waitFor() == 0) { said }
    val store = KeyStore.getInstance("PKCS12").apply { file.inputStream().use { load(it, "changeit".toCharArray()) } }
    val keys = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm()).apply { init(store, "changeit".toCharArray()) }
    SSLContext.getInstance("TLS").apply { init(keys.keyManagers, null, null) } to file
}

private class RvServer {
    private val socket = rvKeys.let { (context, file) ->
        System.setProperty("javax.net.ssl.trustStore", file.path)
        System.setProperty("javax.net.ssl.trustStorePassword", "changeit")
        System.setProperty("javax.net.ssl.trustStoreType", "PKCS12")
        context.serverSocketFactory.createServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
    }
    val url = "https://127.0.0.1:${socket.localPort}"
    val log = CopyOnWriteArrayList<String>()
    private val live = CopyOnWriteArrayList<Socket>()
    private val handovers = ConcurrentSkipListMap<String, String>()
    private val logins = ConcurrentSkipListMap<String, String>()
    private val approvals = ConcurrentSkipListMap<String, String>()
    private val outbox = CopyOnWriteArrayList<Pair<String, String>>()
    private val opened = Instant.now()

    /** HTTP 답이 늦는 시간. 이벤트는 바로 간다. */
    @Volatile var lag = 0L
    @Volatile private var closed = false

    /** 직접 로그인하겠다는 요청의 답보다 이벤트가 먼저 닿는다. */
    @Volatile var eventFirst = false

    init {
        thread(isDaemon = true) {
            runCatching { while (true) socket.accept().let { call -> thread(isDaemon = true) { runCatching { serve(call) } } } }
        }
    }

    fun sockets() = live.size

    fun close() {
        closed = true
        socket.close()
        live.forEach { runCatching { it.close() } }
    }

    /** 앱의 연결을 끊고 다시 연결하지 못하게 한다. */
    @Volatile private var refuseApp = false
    fun loseApp() {
        refuseApp = true
        val chat = live.first()
        live -= chat
        runCatching { chat.close() }
    }
    fun letAppBack() { refuseApp = false }

    /** 앱이 먼저, 알림 서비스가 나중에 연결했다. */
    fun dropService() {
        val service = live.last()
        live -= service
        runCatching { service.close() }
    }

    private fun handoverJson(id: String, task: String, site: String, status: String) =
        """{"id":"$id","task_id":"$task","site":"$site","reason":"로그인해 주세요","status":"$status","width":400,"height":800,"note":"","expires_at":"$LATER"}"""

    fun handOver(id: String, task: String, site: String = "example.com") {
        handovers[id] = handoverJson(id, task, site, "waiting")
        emit("browser.handover.requested", """{"handover":${handovers[id]}}""")
        notify("browser_handover", "직접 확인해 주세요", "$site: 로그인해 주세요", """"handover_id":"$id"""")
    }

    fun endHandover(id: String, status: String) {
        val json = handovers.remove(id)!!.replace(""""status":"waiting"""", """"status":"$status"""")
        emit("browser.handover.updated", """{"handover":$json}""")
    }

    fun askLogin(id: String, task: String) {
        logins[id] = """{"id":"$id","task_id":"$task","site":"example.com","host":"example.com","status":"waiting","expires_at":"$LATER"}"""
        emit("vault.login.requested", """{"login":${logins[id]}}""")
        notify("vault_login", "로그인이 필요해요", "example.com 의 아이디와 비밀번호를 적어 주세요", """"login_id":"$id"""")
    }

    fun endLogin(id: String, status: String): String {
        val json = logins.remove(id)!!.replace(""""status":"waiting"""", """"status":"$status"""")
        emit("vault.login.updated", """{"login":$json}""")
        return json
    }

    fun askApproval(id: String, task: String) {
        approvals[id] = """{"id":"$id","task_id":"$task","tool_name":"demo","summary":"메일 보내기","risk":"HIGH","status":"pending","expires_at":"$LATER"}"""
        emit("approval.requested", """{"approval":${approvals[id]}}""")
        notify("approval_requested", "승인이 필요해요", "메일 보내기", """"approval_id":"$id"""", """"$id"""")
    }

    fun endApproval(id: String) {
        val json = approvals.remove(id)!!.replace(""""status":"pending"""", """"status":"approved"""")
        emit("approval.resolved", """{"approval":$json}""")
    }

    fun answer(text: String) = notify("chat_completed", "답변이 왔어요", text, """"task_id":"t-answer","conversation_id":"c"""")

    private fun notify(kind: String, title: String, body: String, payload: String, approval: String = "null") {
        val id = "ob_%06d".format(outbox.size + 1)
        outbox += id to """{"id":"$id","device_id":"d","kind":"$kind","title":"$title","body":"$body","approval_id":$approval,"payload":{$payload},"created_at":"${Instant.now()}"}"""
        emit("notification.created", """{"notification":${outbox.last().second}}""")
    }

    private fun emit(type: String, data: String) {
        log += type
        live.forEach { runCatching { send(it, type, data) } }
    }

    private fun send(call: Socket, type: String, data: String) = synchronized(call) {
        val payload = """{"type":"$type","ts":"${Instant.now()}","data":$data}""".toByteArray()
        val size = if (payload.size < 126) byteArrayOf(payload.size.toByte()) else byteArrayOf(126, (payload.size shr 8).toByte(), payload.size.toByte())
        call.getOutputStream().run { write(byteArrayOf(0x81.toByte()) + size + payload); flush() }
    }

    private fun line(input: InputStream): String = buildString {
        while (true) {
            val next = input.read()
            if (next < 0 || next == '\n'.code) break
            if (next != '\r'.code) append(next.toChar())
        }
    }

    private fun serve(call: Socket) {
        val input = call.getInputStream()
        val (method, target) = line(input).split(' ')
        val headers = generateSequence { line(input).ifEmpty { null } }.associate { it.substringBefore(':').lowercase() to it.substringAfter(':').trim() }
        val path = target.removePrefix("/api/v1").substringBefore('?')
        log += "$method $path"
        if (path.endsWith("/ws/chat") && refuseApp) return call.close()
        if (path.endsWith("/ws/chat")) return stream(call, headers.getValue("sec-websocket-key"))
        val body = String(input.readNBytes(headers["content-length"]?.toInt() ?: 0))
        if (lag > 0) Thread.sleep(lag)
        var gone = false
        val reply: String? = when {
            path == "/conversations/main" -> """{"id":"c","updated_at":"$opened"}"""
            path == "/conversations/c/messages" -> """{"items":[{"id":"m1","conversation_id":"c","role":"assistant","text":"","task_id":"gp","created_at":"$opened","attachments":[{"id":"f1","name":"바다.png","mime":"image/png","kind":"image","size":1,"width":600,"height":400}],"answered_by_task_id":null}],"next_cursor":null,"newer_cursor":null}"""
            path.endsWith("/notifications/outbox") -> {
                val since = Regex("since_id=([^&]+)").find(target)?.groupValues?.get(1)
                """{"items":[${outbox.filter { since == null || it.first > since }.joinToString(",") { it.second }}],"next_cursor":null}"""
            }
            path == "/browser/handovers" -> """{"items":[${handovers.values.joinToString(",")}]}"""
            path.startsWith("/files/") -> {
                while (!closed) Thread.sleep(50)
                null
            }
            path.startsWith("/browser/handovers/") -> if (path.split('/')[3] in handovers) null else {
                gone = true
                """{"detail":"ended"}"""
            }
            path == "/vault/logins" -> """{"items":[${logins.values.joinToString(",")}]}"""
            path.startsWith("/vault/logins/") -> {
                check("direct" in body) { body }
                val id = path.split('/')[3]
                val json = logins.remove(id)!!.replace(""""status":"waiting"""", """"status":"direct"""")
                val told = """{"login":$json}"""
                if (eventFirst) {
                    emit("vault.login.updated", told)
                    Thread.sleep(150)
                } else {
                    thread(isDaemon = true) { Thread.sleep(50); emit("vault.login.updated", told) }
                }
                val task = Regex("\"task_id\":\"([^\"]+)\"").find(json)!!.groupValues[1]
                // 서버는 창을 폰 크기로 맞춘 뒤에 화면을 넘긴다.
                thread(isDaemon = true) { Thread.sleep(400); handOver("h-$task", task) }
                json
            }
            path == "/approvals" -> """{"items":[${approvals.values.joinToString(",")}]}"""
            else -> """{"items":[]}"""
        }
        // 화면 그림을 받고 있을 때의 위 줄을 본다.
        if (path.endsWith("/screen") && !gone) {
            val jpeg = Base64.getDecoder().decode(JPEG)
            call.getOutputStream().run {
                write("HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: ${jpeg.size}\r\nConnection: close\r\n\r\n".toByteArray() + jpeg)
                flush()
            }
            return call.close()
        }
        val answer = reply.orEmpty().toByteArray()
        call.getOutputStream().run {
            write("HTTP/1.1 ${if (gone) "410 Gone" else if (reply == null) "500 Error" else "200 OK"}\r\nContent-Type: application/json\r\nContent-Length: ${answer.size}\r\nConnection: close\r\n\r\n".toByteArray() + answer)
            flush()
        }
        call.close()
    }

    private fun stream(call: Socket, key: String) {
        val proof = MessageDigest.getInstance("SHA-1").digest((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").toByteArray())
        call.getOutputStream().run {
            write("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${Base64.getEncoder().encodeToString(proof)}\r\n\r\n".toByteArray())
            flush()
        }
        send(call, "session.ready", "{}")
        live += call
        try {
            while (call.getInputStream().read() >= 0) Unit
        } finally {
            live -= call
        }
    }
}
