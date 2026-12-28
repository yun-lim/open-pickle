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
import com.openpickle.app.data.receivedFiles
import com.openpickle.app.service.PhoneNotifications
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.time.Duration
import java.util.concurrent.CopyOnWriteArrayList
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
class Review198Test {
    private val app = RuntimeEnvironment.getApplication()
    private val server = ReviewServer()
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

    private fun nextIntent(): Intent {
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (true) {
            shadowOf(activity.get()).nextStartedActivityForResult?.let { return it.intent }
            assertTrue("다른 화면이 열린다: ${shown()} ${server.log}", System.nanoTime() < until)
            frames(5)
            Thread.sleep(5)
        }
    }

    @Suppress("DEPRECATION")
    private fun share(): Uri {
        press("다른 앱으로 보내기")
        return nextIntent().getParcelableExtra<Intent>(Intent.EXTRA_INTENT)!!.getParcelableExtra(Intent.EXTRA_STREAM)!!
    }

    private fun read(uri: Uri) = runCatching { app.contentResolver.openInputStream(uri)!!.use { it.readBytes().decodeToString() } }

    @Test
    fun `보낸 뒤 모두 지우면 받는 앱이 나중에 읽을 수 있는지`() {
        open()
        openConversation()
        val stream = share()
        println("REVIEW 지우기 전: ${read(stream)}")
        waitFor("대화 모두 지우기")
        press("대화 모두 지우기")
        press("모두 지우기")
        waitFor("대화를 모두 지웠습니다.")
        println("REVIEW 지운 뒤: ${read(stream)}")
    }

    @Test
    fun `보낸 뒤 다시 내보내면 앞서 보낸 파일을 읽을 수 있는지`() {
        open()
        openConversation()
        val stream = share()
        press("파일로 저장")
        nextIntent()
        println("REVIEW 다시 내보낸 뒤: $stream ${read(stream).isSuccess} ${File(app.receivedFiles(), "export").list()?.toList()}")
    }
}

/** 채팅의 기록을 내주고 지우는 서버. 실시간 연결은 없다. [deleteStatus] 가 0 이면 지우라는 요청에 답하지 않고 끊는다. */
private class ReviewServer {
    private val socket = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    val url = "http://127.0.0.1:${socket.localPort}"
    val export = """{"message_count":1,"messages":[{"id":"m1","text":"안녕"}]}"""
    val log = CopyOnWriteArrayList<String>()
    @Volatile var deleteStatus = 204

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
        val status = if (method == "DELETE") deleteStatus else if ("/ws/" in path) 503 else 200
        val body = when {
            path.endsWith("/conversations/main") -> """{"id":"c"}"""
            path.endsWith("/export") -> export
            else -> """{"items":[]}"""
        }.takeIf { status != 204 }.orEmpty().toByteArray()
        call.getOutputStream().write(
            "HTTP/1.1 $status OK\r\nContent-Type: application/json\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n".toByteArray() + body,
        )
    }
}
