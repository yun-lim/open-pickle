package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.hasScrollToIndexAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performScrollToIndex
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.Closeable
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.time.Instant
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread
import kotlinx.coroutines.test.StandardTestDispatcher
import okio.BufferedSink
import okio.ByteString.Companion.encodeUtf8
import okio.buffer
import okio.sink
import okio.source
import org.junit.After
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

/** 알림을 눌러 앱이 열린 뒤 그 답이 화면에 보이는지. */
@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class OpenTaskTest {
    /** 앱처럼 다른 스레드에서 온 답을 화면 스레드에서 받는다. 기본값이면 답이 온 스레드가 상태를 바꿔, 그리는 중에 온 답이 화면에 나오지 않는다. */
    private val compose = createAndroidComposeRule<ComponentActivity>(StandardTestDispatcher())

    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    /** 글 목록과 웹소켓만 있는 서버. */
    private class ChatServer : Closeable {
        private val server = ServerSocket(0, 5, InetAddress.getLoopbackAddress())
        val url = "http://127.0.0.1:${server.localPort}"
        private val messages = CopyOnWriteArrayList<String>()
        @Volatile private var socket: BufferedSink? = null
        private var made = 0L

        init {
            thread(isDaemon = true) {
                while (!server.isClosed) {
                    runCatching { server.accept() }.onSuccess { thread(isDaemon = true) { runCatching { serve(it) } } }
                }
            }
        }

        private fun serve(connection: Socket) {
            val input = connection.source().buffer()
            val output = connection.sink().buffer()
            while (true) {
                val path = input.readUtf8LineStrict().split(' ')[1]
                val headers = generateSequence { input.readUtf8LineStrict().ifEmpty { null } }.toList()
                if (path == "/ws/chat") {
                    val key = headers.first { it.startsWith("Sec-WebSocket-Key:", ignoreCase = true) }.substringAfter(':').trim()
                    val accept = (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encodeUtf8().sha1().base64()
                    output.writeUtf8("HTTP/1.1 101 Switching\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n")
                    output.writeUtf8("Sec-WebSocket-Accept: $accept\r\n\r\n").flush()
                    socket = output
                    send("session.ready", "{}")
                    while (!input.exhausted()) input.skip(1)
                    return
                }
                val body = when {
                    path.endsWith("/conversations/main") -> """{"id":"main"}"""
                    "/messages" in path -> """{"items":[${messages.joinToString()}]}"""
                    else -> """{"items":[]}"""
                }.encodeUtf8()
                output.writeUtf8("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${body.size}\r\n\r\n")
                output.write(body).flush()
            }
        }

        private fun send(type: String, data: String) = socket!!.let { out ->
            val event = """{"type":"$type","ts":"${at(500)}","data":$data}""".encodeUtf8()
            out.writeByte(0x81).writeByte(126).writeShort(event.size).write(event).flush()
        }

        private fun at(millis: Long) = Instant.parse("2026-12-28T00:00:00Z").plusSeconds(made).plusMillis(millis)

        fun store(text: String, task: String? = null) {
            made++
            val taskId = task?.let { "\"$it\"" }
            messages += """{"id":"m$made","conversation_id":"main","role":"assistant","text":"$text","task_id":$taskId,"created_at":"${at(0)}"}"""
        }

        /** 예약 실행이 끝났다. 앱이 화면 뒤에 있어도 웹소켓으로 답이 온다. */
        fun finish(task: String) {
            store("$task 의 답", task)
            send("chat.completed", """{"conversation_id":"main","task_id":"$task","message_id":"m$made","text":"$task 의 답"}""")
        }

        override fun close() = server.close()
    }

    private val server = ChatServer()

    @After
    fun close() = server.close()

    private fun waitFor(text: String) = compose.waitUntil("'$text' 가 보인다", 10_000) {
        compose.onAllNodes(hasText(text)).fetchSemanticsNodes().any { it.boundsInRoot.height > 0 }
    }

    @Test
    fun `맨 위의 날짜 줄이 보이던 화면에서도 여러 답 가운데 누른 답으로 간다`() = opensFrom(row = 0)

    @Test
    fun `지난 글을 읽던 화면에서도 여러 답 가운데 누른 답으로 간다`() = opensFrom(row = 5)

    /** [row] 번째 줄이 맨 위에 보이던 채팅에서, 뒤에 온 답 셋 가운데 가장 오래된 것의 알림을 누른다. */
    private fun opensFrom(row: Int) {
        (1..40).forEach { server.store("지난 글 $it") }
        val settings = ConnectionSettings(server.url, "fixture-only")
        var open by mutableStateOf<String?>(null)
        compose.setContent {
            OpenPickleTheme {
                ChatScreen(
                    apiClient = remember { RuntimeApiClient(settings.runtimeUrl, settings.apiToken) },
                    handoverClient = remember { HandoverClient(settings) },
                    onOpenSettings = {},
                    openTask = open,
                    onTaskOpened = { open = null },
                )
            }
        }
        waitFor("지난 글 40")
        compose.onNode(hasScrollToIndexAction()).performScrollToIndex(row)
        waitFor("지난 글 ${row + 1}")

        (1..3).forEach { server.finish("예약 $it") }
        (41..80).forEach { server.store("지난 글 $it") }
        Thread.sleep(500)
        compose.waitForIdle()
        open = "예약 1"
        waitFor("예약 1 의 답")
        compose.waitUntil("다 옮긴다", 10_000) { open == null }
        compose.waitForIdle()
        waitFor("예약 1 의 답")
    }
}
