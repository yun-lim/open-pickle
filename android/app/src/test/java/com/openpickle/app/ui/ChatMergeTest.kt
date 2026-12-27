package com.openpickle.app.ui

import android.content.ComponentName
import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.isRoot
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.text.AnnotatedString
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.InputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.time.Instant
import java.util.Base64
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread
import org.junit.Assert.assertEquals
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

private const val PREPARING = "답을 준비하고 있습니다"

/** 하던 답에 합쳐진 말의 말풍선이, 이벤트와 응답이 어떤 순서로 오거나 빠져도 남지 않는지 채팅 화면에서 본다. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class ChatMergeTest {
    private val compose = createAndroidComposeRule<ComponentActivity>()
    private val server = ChatServer()

    private val setUp = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
        override fun after() = server.close()
    }

    @get:Rule
    val rules: RuleChain = RuleChain.outerRule(setUp).around(compose)

    private fun shown(): List<String> = compose.onAllNodes(!isRoot()).fetchSemanticsNodes().flatMap { node ->
        node.config.getOrNull(SemanticsProperties.ContentDescription).orEmpty() +
            node.config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text }
    }

    private fun preparing() = shown().count { it.startsWith(PREPARING) }

    private fun frames(count: Int) = repeat(count) {
        compose.mainClock.advanceTimeByFrame()
        shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS)
        Thread.sleep(2)
    }

    private fun waitFor(what: String, condition: () -> Boolean) {
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (!condition()) {
            assertTrue("$what: ${shown()} ${server.log}", System.nanoTime() < until)
            frames(5)
        }
    }

    private fun open() {
        compose.mainClock.autoAdvance = false
        val url = server.url
        compose.setContent {
            OpenPickleTheme { ChatScreen(RuntimeApiClient(url, "fixture-token"), HandoverClient(ConnectionSettings(url, "fixture-token")), {}) }
        }
        waitFor("연결") { "실시간 연결됨" in shown() }
    }

    private fun send(text: String) {
        val before = server.sent.size
        compose.onNode(hasSetTextAction()).performSemanticsAction(SemanticsActions.SetText) { it(AnnotatedString(text)) }
        frames(3)
        compose.onNode(hasContentDescription("전송")).performSemanticsAction(SemanticsActions.OnClick)
        waitFor("전송") { server.sent.size > before }
    }

    private fun accepted() = waitFor("접수") { "전송" in shown() }

    /** 첫 질문의 답을 준비하는 중에 둘째 말을 보냈고, 서버의 응답은 아직이다. */
    private fun sendSecondWithSlowResponse() {
        open()
        send("표 찾아 줘")
        accepted()
        server.run("t1")
        server.holdResponse()
        send("두 사람이야")
        server.run("t2")
        waitFor("둘 다 준비 중") { preparing() == 2 }
    }

    private fun finishFirst() {
        server.answer("t1", "두 사람 표를 찾았습니다.")
        waitFor("첫 답") { "두 사람 표를 찾았습니다." in shown() }
    }

    private fun assertNothingLeft() {
        accepted()
        frames(120)
        assertEquals(shown().toString(), 0, preparing())
        assertTrue(shown().toString(), shown().containsAll(listOf("표 찾아 줘", "두 사람이야", "두 사람 표를 찾았습니다.")))
        assertEquals("합쳐진 답에는 인용이 없다", emptyList<String>(), shown().filter { it.startsWith("인용: ") })
    }

    @Test
    fun `응답이 늦는 사이 앞의 답에 합쳐지고 둘 다 끝나면 말풍선이 남지 않는다`() {
        sendSecondWithSlowResponse()
        server.merge("t2", into = "t1")
        waitFor("합쳐짐") { preparing() == 1 }
        finishFirst()
        server.releaseResponse()
        assertNothingLeft()
    }

    @Test
    fun `응답이 늦는 사이 연결이 끊겨 이벤트를 모두 놓쳐도 말풍선이 남지 않는다`() {
        sendSecondWithSlowResponse()
        server.disconnect()
        server.merge("t2", into = "t1")
        server.answer("t1", "두 사람 표를 찾았습니다.")
        waitFor("다시 연결") { server.connections == 2 && "두 사람 표를 찾았습니다." in shown() }
        server.releaseResponse()
        assertNothingLeft()
    }

    @Test
    fun `합쳐지면 받던 글까지 바로 없어지고 하던 답은 이어진다`() {
        open()
        send("표 찾아 줘")
        accepted()
        send("두 사람이야")
        accepted()
        server.write("t2", "두 사람이면")
        waitFor("받던 글") { "두 사람이면" in shown() }
        server.merge("t2", into = "t1", ended = false)
        waitFor("합쳐짐") { "두 사람이면" !in shown() }
        assertEquals(1, preparing())
        server.answer("t1", "두 사람 표를 찾았습니다.")
        assertNothingLeft()
    }

    @Test
    fun `합쳐졌다는 이벤트를 놓쳐도 다시 읽은 글을 보고 받던 글을 없앤다`() {
        open()
        send("표 찾아 줘")
        accepted()
        send("두 사람이야")
        accepted()
        server.write("t2", "두 사람이면")
        waitFor("받던 글") { "두 사람이면" in shown() }
        server.merge("t2", into = "t1", told = false)
        waitFor("합쳐짐") { "두 사람이면" !in shown() }
        assertEquals(1, preparing())
        finishFirst()
        assertNothingLeft()
    }
}

/** 채팅 화면이 쓰는 만큼만 답하는 서버. 태스크 id 는 보낸 순서대로 t1, t2 다. */
private class ChatServer {
    private class Saved(val id: String, val role: String, val text: String, val task: String, var answeredBy: String? = null) {
        val at: String = Instant.now().toString()
    }

    private val socket = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    private val saved = CopyOnWriteArrayList<Saved>()
    private val status = ConcurrentHashMap<String, String>()
    @Volatile private var live: Socket? = null
    @Volatile private var slow: CountDownLatch? = null
    @Volatile var connections = 0
        private set
    val url = "http://127.0.0.1:${socket.localPort}"
    val sent = CopyOnWriteArrayList<String>()
    val log = CopyOnWriteArrayList<String>()

    init {
        thread(isDaemon = true) {
            runCatching { while (true) socket.accept().let { call -> thread(isDaemon = true) { runCatching { serve(call) } } } }
        }
    }

    fun close() {
        releaseResponse()
        socket.close()
        live?.close()
    }

    fun holdResponse() { slow = CountDownLatch(1) }
    fun releaseResponse() { slow?.countDown() }
    fun disconnect() { live?.close(); live = null }

    fun run(task: String) = update(task, "running")

    fun write(task: String, delta: String) =
        emit("chat.delta", """{"conversation_id":"c","task_id":"$task","message_id":"a-$task","delta":"$delta"}""")

    fun answer(task: String, text: String) {
        saved += Saved("a-$task", "assistant", text, task)
        emit("chat.completed", """{"conversation_id":"c","task_id":"$task","message_id":"a-$task","text":"$text"}""")
        update(task, "completed")
    }

    /** [told] 가 아니면 chat.merged 를, [ended] 가 아니면 태스크가 끝났다는 이벤트를 보내지 않는다. */
    fun merge(task: String, into: String, told: Boolean = true, ended: Boolean = true) {
        saved.first { it.task == task }.answeredBy = into
        if (told) emit("chat.merged", """{"conversation_id":"c","task_id":"$task","message_id":"q-$task","answered_by_task_id":"$into"}""")
        if (ended) update(task, "completed") else status[task] = "completed"
    }

    private fun update(task: String, to: String) {
        status[task] = to
        emit("task.updated", """{"task":${taskJson(task)}}""")
    }

    private fun taskJson(task: String) = """{"id":"$task","kind":"chat","status":"${status[task]}","conversation_id":"c"}"""

    @Synchronized
    private fun emit(type: String, data: String) {
        val payload = """{"type":"$type","ts":"${Instant.now()}","data":$data}""".toByteArray()
        val size = if (payload.size < 126) byteArrayOf(payload.size.toByte()) else byteArrayOf(126, (payload.size shr 8).toByte(), payload.size.toByte())
        log += type
        live?.getOutputStream()?.run { write(byteArrayOf(0x81.toByte()) + size + payload); flush() }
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
        if (path == "/ws/chat") return stream(call, headers.getValue("sec-websocket-key"))
        val body = String(input.readNBytes(headers["content-length"]?.toInt() ?: 0))
        val answer = when {
            path == "/conversations/main" -> """{"id":"c","updated_at":"${Instant.now()}"}"""
            path == "/chat/messages" -> accept(body)
            path.endsWith("/messages") -> saved.joinToString(",", """{"items":[""", "]}") {
                """{"id":"${it.id}","conversation_id":"c","role":"${it.role}","text":"${it.text}","task_id":"${it.task}","created_at":"${it.at}","answered_by_task_id":${it.answeredBy?.let { by -> "\"$by\"" }}}"""
            }
            path.startsWith("/tasks/") -> taskJson(path.removePrefix("/tasks/"))
            else -> """{"items":[]}"""
        }.toByteArray()
        call.getOutputStream().run {
            write("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${answer.size}\r\nConnection: close\r\n\r\n".toByteArray() + answer)
            flush()
        }
        call.close()
    }

    private fun accept(body: String): String {
        val text = Regex("\"text\":\"([^\"]*)\"").find(body)!!.groupValues[1]
        val task = "t${sent.size + 1}"
        val message = Saved("q-$task", "user", text, task)
        saved += message
        status[task] = "queued"
        emit("chat.accepted", """{"conversation_id":"c","task_id":"$task","message_id":"q-$task"}""")
        sent += text
        slow?.await(30, TimeUnit.SECONDS)
        return """{"message_id":"q-$task","conversation_id":"c","run_id":"r","task_id":"$task","status":"queued","created_at":"${message.at}"}"""
    }

    private fun stream(call: Socket, key: String) {
        val proof = MessageDigest.getInstance("SHA-1").digest((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").toByteArray())
        call.getOutputStream().run {
            write("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${Base64.getEncoder().encodeToString(proof)}\r\n\r\n".toByteArray())
            flush()
        }
        live = call
        connections++
        emit("session.ready", "{}")
        while (call.getInputStream().read() >= 0) Unit
    }
}
