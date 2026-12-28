package com.openpickle.app

import android.app.Activity
import android.app.NotificationManager
import android.content.Intent
import android.content.pm.ProviderInfo
import android.net.Uri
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
import androidx.core.content.FileProvider
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.ConnectionSettingsStore
import com.openpickle.app.data.Notice
import com.openpickle.app.data.NoticeKind
import com.openpickle.app.data.NotificationSettingsStore
import com.openpickle.app.data.exportedFiles
import com.openpickle.app.data.receivedFiles
import com.openpickle.app.service.NotificationService
import com.openpickle.app.service.PhoneNotifications
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.time.Duration
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread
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

/** 설정 화면의 차례와, 대화를 내보내고 지우는 일. Compose 의 시험 도구를 쓰지 않는 까닭은 ChatScreenTest 에 있다. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
@OptIn(ExperimentalComposeUiApi::class)
class SettingsTest {
    private val app = RuntimeEnvironment.getApplication()
    private val server = RecordServer()
    private lateinit var activity: ActivityController<MainActivity>

    private fun open(connected: Boolean = true) {
        if (connected) ConnectionSettingsStore(app).save(ConnectionSettings(server.url, "fixture-only"))
        NotificationSettingsStore(app).asked = true
        activity = Robolectric.buildActivity(MainActivity::class.java).setup()
        ShadowChoreographer.setPaused(true)
        ShadowChoreographer.setFrameDelay(Duration.ofMillis(FRAME))
        frames(5)
    }

    /** FileProvider 는 처음 읽은 앱의 폴더를 계속 쓴다. 폴더가 시험마다 달라, 앞뒤의 시험과 섞이지 않게 다시 읽게 한다. */
    @Before
    fun forgetFolders() {
        val provider = ProviderInfo().apply { authority = "${app.packageName}.files"; grantUriPermissions = true }
        Robolectric.buildContentProvider(FileProvider::class.java).create(provider)
    }

    @After
    fun stop() {
        activity.close()
        server.close()
        shadowOf(Looper.getMainLooper()).idle()
        forgetFolders()
    }

    private fun View.compose(): RootForTest? = this as? ViewRootForTest
        ?: (this as? ViewGroup)?.run { (0 until childCount).firstNotNullOfOrNull { getChildAt(it).compose() } }

    private fun sheetRoots() = ShadowDialog.getShownDialogs().filter { it.isShowing }.mapNotNull { it.window!!.decorView.compose() }

    private fun roots() = listOfNotNull(activity.get().window.decorView.compose()) + sheetRoots()

    private fun List<RootForTest>.nodes() = flatMap { it.semanticsOwner.getAllSemanticsNodes(mergingEnabled = true) }

    private fun SemanticsNode.words() = config.getOrNull(SemanticsProperties.ContentDescription).orEmpty() +
        config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text } +
        listOfNotNull(config.getOrNull(SemanticsProperties.EditableText)?.text)

    private fun shown() = roots().nodes().flatMap { it.words() }

    private fun sheets() = sheetRoots().nodes().filter { SemanticsProperties.Heading in it.config }.flatMap { it.words() }

    private fun frames(count: Int) = repeat(count) {
        shadowOf(Looper.getMainLooper()).idleFor(FRAME, TimeUnit.MILLISECONDS)
        roots().forEach { it.measureAndLayoutForTest() }
    }

    private fun press(label: String) {
        val button = roots().nodes().filter { label in it.words() }.firstNotNullOfOrNull { it.config.getOrNull(SemanticsActions.OnClick) }
        assertTrue("'$label' 버튼: ${shown()}", button?.action?.invoke() == true)
        frames(60)
    }

    private fun waitFor(text: String) {
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (shown().none { text in it }) {
            assertTrue("'$text': ${shown()} ${server.log}", System.nanoTime() < until)
            frames(5)
            Thread.sleep(5)
        }
    }

    private fun openConversation() {
        press("설정")
        press("대화")
        assertEquals(listOf("대화"), sheets())
    }

    @Test
    fun `아직 연결하지 않았으면 서버 연결이 바로 뜨고, 설정을 눌러도 서버 연결만 보인다`() {
        open(connected = false)
        assertEquals(listOf("서버 연결"), sheets())
        press("취소")
        assertEquals(emptyList<String>(), sheets())
        press("설정")
        assertEquals(listOf("서버 연결"), sheets())
        assertTrue("스케줄" !in shown())
    }

    @Test
    fun `설정은 정한 차례대로 읽히고, 서버 주소는 서버 연결에 들어가야 보인다`() {
        open()
        press("설정")
        val pressed = sheetRoots().nodes().filter { SemanticsActions.OnClick in it.config }.map { it.words().first() }
        val order = listOf("알림", "스케줄", "맡긴 일", "기억", "규칙", "Google 연결", "볼트", "대화", "서버 연결", "닫기")
        assertEquals(order, pressed.filter { it in order })
        assertFalse(shown().toString(), shown().any { server.url in it })
        press("서버 연결")
        assertTrue(shown().toString(), server.url in shown())
    }

    @Test
    fun `안쪽 창을 닫으면 설정으로 돌아오고, 설정을 닫으면 채팅이다`() {
        open()
        press("설정")
        for (row in listOf("스케줄", "맡긴 일", "기억", "규칙", "Google 연결", "볼트", "대화")) {
            press(row)
            assertEquals(1, sheets().size)
            press("닫기")
            assertEquals(row, listOf("설정"), sheets())
        }
        press("닫기")
        assertEquals(emptyList<String>(), sheets())
    }

    /** 끝난 일 하나가 있고, 그 결과의 글은 최근 글보다 앞에 있다. */
    private fun openJobs() {
        server.jobs = """{"id":"j1","title":"청소기 비교","status":"completed","line":"가볍습니다","message_id":"r1","created_at":"2026-12-01T01:00:00Z","updated_at":"2026-12-01T02:00:00Z"}"""
        open()
        press("설정")
        press("맡긴 일")
        waitFor("청소기 비교")
    }

    @Test
    fun `끝난 맡긴 일을 누르면 창이 닫히고 채팅의 그 결과가 보인다`() {
        openJobs()
        assertTrue(shown().toString(), server.result !in shown())
        assertFalse("목록이 채팅을 가린 동안 온 답은 알린다", NotificationService.chatVisible)
        press("청소기 비교")
        waitFor(server.result)
        assertEquals(emptyList<String>(), sheets())
        assertTrue(NotificationService.chatVisible)
    }

    @Test
    fun `결과를 불러오는 사이 답 알림을 누르면 결과로 옮겨 가지 않는다`() {
        openJobs()
        val held = CountDownLatch(1).also { server.held = it }
        press("청소기 비교")
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (server.log.none { "from_message_id=r1" in it }) {
            assertTrue("결과를 부름: ${server.log}", System.nanoTime() < until)
            frames(5)
            Thread.sleep(5)
        }
        activity.newIntent(Intent().putExtra(PhoneNotifications.EXTRA_TASK_ID, "t1"))
        frames(5)
        held.countDown()
        repeat(40) { frames(5); Thread.sleep(5) }
        assertTrue(shown().toString(), server.result !in shown())
    }

    @Test
    fun `맡긴 일의 목록이 없는 서버면 설정에 그 줄이 없다`() {
        server.jobs = null
        assertNoRow("맡긴 일")
    }

    @Test
    fun `규칙이 없던 때의 서버면 설정에 그 줄이 없다`() {
        server.hasRules = false
        assertNoRow("규칙")
    }

    private fun assertNoRow(name: String) {
        open()
        press("설정")
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (name in shown()) {
            assertTrue("${shown()} ${server.log}", System.nanoTime() < until)
            frames(5)
            Thread.sleep(5)
        }
        assertTrue(shown().toString(), "스케줄" in shown())
    }

    @Test
    fun `모두 지우기는 남는 것을 적고 한 번 더 물은 뒤에만 지운다`() {
        open()
        val notifications = app.getSystemService(NotificationManager::class.java)
        PhoneNotifications(app).show(Notice("r1", NoticeKind.Reminder, "약 먹기", "약 먹을 시간", taskId = "t1"))
        val photo = File(app.receivedFiles(), "f1/photo.jpg").apply { parentFile!!.mkdirs(); writeText("사진") }
        openConversation()

        press("대화 모두 지우기")
        assertTrue(shown().toString(), shown().any { "기억, 스케줄, 볼트, Google 연결" in it })
        assertTrue(shown().toString(), shown().any { "며칠 더 남을 수 있습니다" in it })
        press("그만두기")
        assertTrue(server.log.none { it.startsWith("DELETE") })

        press("대화 모두 지우기")
        press("모두 지우기")
        waitFor("대화를 모두 지웠습니다.")
        assertEquals(listOf("DELETE /api/v1/conversations/c"), server.log.filter { it.startsWith("DELETE") })
        assertFalse("받아 둔 사진", photo.exists())
        assertEquals("지운 답의 알림", 0, notifications.activeNotifications.size)
    }

    @Test
    fun `하고 있는 일이 있어 서버가 거절하면 까닭을 알리고 아무것도 치우지 않는다`() {
        open()
        val photo = File(app.receivedFiles(), "f1/photo.jpg").apply { parentFile!!.mkdirs(); writeText("사진") }
        server.deleteStatus = 409
        openConversation()
        press("대화 모두 지우기")
        press("모두 지우기")
        waitFor("지우지 않았습니다. 끝난 뒤에 다시 지워 주세요.")
        assertTrue(photo.exists())
    }

    @Test
    fun `지웠다는 답을 받지 못하면 지웠다고 하지 않는다`() {
        open()
        server.deleteStatus = 0
        openConversation()
        press("대화 모두 지우기")
        press("모두 지우기")
        waitFor("지워졌는지 확인하지 못했습니다.")
        assertEquals("스스로 다시 지우지 않는다", 1, server.log.count { it.startsWith("DELETE") })
    }

    private fun nextIntent(): Intent {
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (true) {
            shadowOf(activity.get()).nextStartedActivityForResult?.let { return it.intent }
            assertTrue("다른 화면이 열린다: ${shown()} ${server.log}", System.nanoTime() < until)
            frames(5)
            Thread.sleep(5)
        }
    }

    @Test
    fun `파일로 저장하면 고른 곳에 대화가 그대로 쓰인다`() {
        open()
        openConversation()
        press("JSON")
        press("파일로 저장")
        val asked = nextIntent()
        assertEquals(Intent.ACTION_CREATE_DOCUMENT, asked.action)
        val name = asked.getStringExtra(Intent.EXTRA_TITLE)!!
        assertTrue(name, Regex("오픈피클-대화-\\d{8}-\\d{4}\\.json").matches(name))

        val target = Uri.parse("content://documents/saved.json")
        val written = ByteArrayOutputStream()
        shadowOf(app.contentResolver).registerOutputStream(target, written)
        shadowOf(activity.get()).receiveResult(asked, Activity.RESULT_OK, Intent().setData(target))
        waitFor("파일로 저장했습니다.")
        assertEquals(server.export, written.toString("UTF-8"))
        assertTrue("저장한 뒤에는 앱 안에 남기지 않는다", app.exportedFiles().walk().none { it.isFile })
    }

    /** 다른 앱으로 보내고, 그 앱이 받은 주소. */
    private fun send(type: String = "application/json"): Uri {
        press("다른 앱으로 보내기")
        val chooser = nextIntent()
        assertEquals(Intent.ACTION_CHOOSER, chooser.action)
        @Suppress("DEPRECATION")
        val send = chooser.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)!!
        assertEquals(type, send.type)
        @Suppress("DEPRECATION")
        return send.getParcelableExtra(Intent.EXTRA_STREAM)!!
    }

    private fun read(stream: Uri) = app.contentResolver.openInputStream(stream)!!.use { it.readBytes().decodeToString() }

    @Test
    fun `다른 앱으로 보내면 받은 파일을 건넨다`() {
        open()
        openConversation()
        press("JSON")
        assertEquals(server.export, read(send()))
    }

    private fun readable(id: String, text: String) =
        """{"messages":[{"id":"$id","conversation_id":"c","role":"user","text":"$text","created_at":"2026-12-28T02:00:00Z"}]}"""

    @Test
    fun `아무것도 고르지 않으면 읽을 수 있는 글로 저장한다`() {
        server.export = readable("m1", "안녕")
        open()
        openConversation()
        press("파일로 저장")
        val asked = nextIntent()
        val name = asked.getStringExtra(Intent.EXTRA_TITLE)!!
        assertTrue(name, Regex("오픈피클-대화-\\d{8}-\\d{4}\\.txt").matches(name))
        assertEquals("text/plain", asked.type)

        val target = Uri.parse("content://documents/saved.txt")
        val written = ByteArrayOutputStream()
        shadowOf(app.contentResolver).registerOutputStream(target, written)
        shadowOf(activity.get()).receiveResult(asked, Activity.RESULT_OK, Intent().setData(target))
        waitFor("파일로 저장했습니다.")
        val text = written.toString("UTF-8")
        assertTrue(text, text.startsWith("오픈 피클 대화\n") && text.endsWith("\n안녕\n"))
        assertTrue("저장한 뒤에는 앱 안에 남기지 않는다", app.exportedFiles().walk().none { it.isFile })
    }

    @Test
    fun `읽을 수 있는 글로 보내면 받은 JSON 은 남기지 않는다`() {
        server.export = readable("m1", "안녕")
        open()
        openConversation()
        assertTrue(read(send("text/plain")).endsWith("\n안녕\n"))
        assertEquals(listOf("txt"), app.exportedFiles().walk().filter { it.isFile }.map { it.extension }.toList())
    }

    @Test
    fun `보낸 뒤에 다시 보내거나 대화를 모두 지워도, 받는 앱이 보낸 파일을 읽을 수 있다`() {
        open()
        openConversation()
        press("JSON")
        val first = send()
        val sent = server.export
        server.export = """{"message_count":0,"messages":[]}"""
        val second = send()
        press("대화 모두 지우기")
        press("모두 지우기")
        waitFor("대화를 모두 지웠습니다.")
        assertEquals(listOf(sent, server.export), listOf(first, second).map(::read))
    }

    @Test
    fun `보낸 파일은 하루 지난 뒤 앱을 열면 치운다`() {
        val old = File(app.exportedFiles(), "a/old.json").apply { parentFile!!.mkdirs(); writeText("옛것"); setLastModified(System.currentTimeMillis() - 25 * 3_600_000L) }
        val fresh = File(app.exportedFiles(), "b/new.json").apply { parentFile!!.mkdirs(); writeText("새것") }
        open()
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (old.exists()) {
            assertTrue("하루 지난 파일을 치운다", System.nanoTime() < until)
            frames(5)
            Thread.sleep(5)
        }
        assertTrue(fresh.exists())
    }
}

/** 채팅의 기록을 내주고 지우는 서버. 실시간 연결은 없다. [deleteStatus] 가 0 이면 지우라는 요청에 답하지 않고 끊는다. */
private class RecordServer {
    private val socket = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    val url = "http://127.0.0.1:${socket.localPort}"
    @Volatile var export = """{"message_count":1,"messages":[{"id":"m1","text":"안녕"}]}"""
    val log = CopyOnWriteArrayList<String>()
    @Volatile var deleteStatus = 204

    /** 맡긴 일 하나. 비어 있으면 없고, null 이면 목록이 없던 때의 서버다. */
    @Volatile var jobs: String? = ""
    @Volatile var hasRules = true
    val result = "맡기신 일을 마쳤습니다: 청소기 비교"
    @Volatile var held: CountDownLatch? = null

    init {
        thread(isDaemon = true) {
            runCatching { while (true) socket.accept().let { call -> thread(isDaemon = true) { runCatching { call.use(::serve) } } } }
        }
    }

    fun close() = socket.close()

    private fun serve(call: Socket) {
        val lines = call.getInputStream().bufferedReader()
        val (method, path) = lines.readLine().split(' ')
        while (lines.readLine().isNotEmpty()) Unit
        log += "$method $path"
        if (method == "DELETE" && deleteStatus == 0) return
        if ("from_message_id" in path) held?.await(20, TimeUnit.SECONDS)
        val status = when {
            method == "DELETE" -> deleteStatus
            "/ws/" in path -> 503
            path.endsWith("/jobs") && jobs == null -> 404
            path.endsWith("/rules") && !hasRules -> 404
            else -> 200
        }
        val body = when {
            path.endsWith("/conversations/main") -> """{"id":"c"}"""
            path.endsWith("/export") -> export
            path.endsWith("/jobs") -> """{"items":[${jobs.orEmpty()}]}"""
            "from_message_id=r1" in path ->
                """{"items":[{"id":"r1","conversation_id":"c","role":"assistant","text":"$result","task_id":"j1","created_at":"2026-12-01T02:00:00Z"}]}"""
            else -> """{"items":[]}"""
        }.takeIf { status != 204 }.orEmpty().toByteArray()
        call.getOutputStream().write(
            "HTTP/1.1 $status OK\r\nContent-Type: application/json\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n".toByteArray() + body,
        )
    }
}
