package com.openpickle.app.ui

import android.content.ComponentName
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.runtime.Composer
import androidx.compose.runtime.CompositionTracer
import androidx.compose.runtime.InternalComposeTracingApi
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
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
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.InputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.time.Duration
import java.time.Instant
import java.util.Base64
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread
import org.junit.After
import org.junit.Assert.assertEquals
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

private const val REV_PREPARING = "답을 준비하고 있습니다"
private const val REV_FRAME = 16L
private const val REV_PAGE = 50

/**
 * 채팅 화면을 가짜 서버에 붙여, 이벤트와 응답이 어떤 순서로 오거나 빠져도 화면이 맞는지 본다.
 * Compose 의 시험 도구는 서버의 응답을 받은 스레드에서 화면의 코드를 이어 돌리므로 쓰지 않는다. 앱에서는 늘 메인 스레드다.
 */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
@OptIn(ExperimentalComposeUiApi::class)
class RevScreenTest {
    private val server = RevServer()
    private lateinit var activity: ActivityController<ComponentActivity>
    private var tapped by mutableStateOf<String?>(null)
    private var openTask by mutableStateOf<String?>(null)

    @Before
    fun start() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        activity = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        ShadowChoreographer.setPaused(true)
        ShadowChoreographer.setFrameDelay(Duration.ofMillis(REV_FRAME))
    }

    @After
    fun stop() {
        activity.close()
        server.close()
        shadowOf(Looper.getMainLooper()).idle()
    }

    private fun View.compose(): RootForTest? = this as? ViewRootForTest
        ?: (this as? ViewGroup)?.run { (0 until childCount).firstNotNullOfOrNull { getChildAt(it).compose() } }

    private fun root() = activity.get().window.decorView.compose()!!

    private fun nodes() = root().semanticsOwner.getAllSemanticsNodes(mergingEnabled = true)

    private fun SemanticsNode.words() = config.getOrNull(SemanticsProperties.ContentDescription).orEmpty() +
        config.getOrNull(SemanticsProperties.Text).orEmpty().map { it.text }

    private fun shown(): List<String> = nodes().flatMap { it.words() }

    private fun press(label: String) =
        nodes().filter { label in it.words() }.firstNotNullOf { it.config.getOrNull(SemanticsActions.OnClick) }.action!!()

    private fun preparing() = shown().count { it.startsWith(REV_PREPARING) }

    private fun frames(count: Int) = repeat(count) {
        shadowOf(Looper.getMainLooper()).idleFor(REV_FRAME, TimeUnit.MILLISECONDS)
        root().measureAndLayoutForTest()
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
        val api = RuntimeApiClient(server.url, "fixture-token")
        val handovers = HandoverClient(ConnectionSettings(server.url, "fixture-token"))
        activity.get().setContent {
            OpenPickleTheme {
                ChatScreen(
                    api, handovers, {},
                    openTask = openTask, onTaskOpened = { openTask = null },
                    openApproval = tapped, onApprovalOpened = { tapped = null },
                )
            }
        }
        waitFor("연결") { "실시간 연결됨" in shown() }
    }

    private fun send(text: String) {
        val before = server.sent.size
        nodes().firstNotNullOf { it.config.getOrNull(SemanticsActions.SetText) }.action!!(AnnotatedString(text))
        frames(3)
        press("전송")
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
        repeat(40) {
            assertEquals("${shown()} ${server.log}", 0, preparing())
            frames(3)
        }
        assertTrue(shown().toString(), shown().containsAll(listOf("표 찾아 줘", "두 사람이야", "두 사람 표를 찾았습니다.")))
        assertEquals("합쳐진 답에는 인용이 없다", emptyList<String>(), shown().filter { it.startsWith("인용: ") })
    }

    /** [work] 를 하는 동안 다시 그린 Composable 의 이름. */
    @OptIn(InternalComposeTracingApi::class)
    private fun drawnDuring(work: () -> Unit): List<String> {
        val drawn = mutableListOf<String>()
        var tracing = true
        Composer.setTracer(object : CompositionTracer {
            override fun traceEventStart(key: Int, dirty1: Int, dirty2: Int, info: String) {
                drawn += info.substringBefore(" (").substringAfterLast('.')
            }
            override fun traceEventEnd() = Unit
            override fun isTraceInProgress() = tracing
        })
        try { work() } finally { tracing = false }
        return drawn
    }

    private fun count(what: String, block: () -> Unit) {
        frames(20); ReviewCount.clear(); val from = System.nanoTime(); block(); frames(10)
        println("#### COUNT $what $ReviewCount")
    }

    /** 200줄짜리 답이 화면에 있을 때, 그 답과 상관없는 일이 그 답을 다시 그리게 하는지. */
    @Test
    fun revRecompose() {
        server.fill(6) { (if (it == 5) RevCases.long.replace("\n", "\\n") else "글 $it") to "g${it / 2}" }
        open()
        waitFor("긴 답") { shown().any { "긴 답 끝입니다." in it } }
        count("가만히") { frames(30) }
        count("입력 칸에 열 글자") {
            repeat(10) { n -> nodes().firstNotNullOf { it.config.getOrNull(SemanticsActions.SetText) }.action!!(AnnotatedString("가".repeat(n + 1))); frames(2) }
        }
        count("스크롤") { repeat(20) { nodes().firstNotNullOf { it.config.getOrNull(SemanticsActions.ScrollBy) }.action!!(0f, if (it < 10) -200f else 200f); frames(2) } }
        count("말을 보냄") { send("다음 질문"); accepted() }
        assertTrue(shown().any { "긴 답 끝입니다." in it })
        count("비서가 일하는 단계") { server.run("t1"); frames(20) }
        count("다른 답이 서른 조각으로 옴") { repeat(30) { server.write("t1", "조각$it "); frames(4) }; waitFor("조각") { shown().any { "조각29" in it } } }
        println("#### COUNT 긴 답이 아직 화면에 있나 ${shown().any { "긴 답 끝입니다." in it }}")
        count("다른 답이 끝남") { server.answer("t1", "다 됐습니다."); waitFor("답") { "다 됐습니다." in shown() } }
        println("#### COUNT 긴 답이 아직 화면에 있나 ${shown().any { "긴 답 끝입니다." in it }}")
    }

    /** 답이 오는 동안과 끝난 뒤, 그리고 그 답이 고쳐진 뒤에 답장하면 무엇에 답장하는지. */
    @Test
    fun revReplyTarget() {
        server.fill(4) { (if (it % 2 == 0) "물음 $it" else "지난 답 $it\\n\\n| 가 | 나 |\\n|---|---|\\n| 다 | 라$it |") to "g${it / 2}" }
        open(); frames(30)
        fun actions() = nodes().flatMap { n -> n.config.getOrNull(SemanticsActions.CustomActions).orEmpty().filter { it.label == "답장" }.map { n to it } }
        fun near(n: androidx.compose.ui.semantics.SemanticsNode) = n.words().joinToString("/").replace("\n", "⏎").takeLast(30)
        fun target(what: String, a: androidx.compose.ui.semantics.CustomAccessibilityAction) {
            val before = shown().toSet(); a.action(); frames(20)
            println("#### TARGET $what → 새로 보이는 글 ${(shown().toSet() - before).map { it.replace("\n", "⏎").take(60) }}")
        }
        println("#### TARGET 동작 ${actions().map { near(it.first) }}")
        val held = actions()
        target("처음, 첫 동작", held.first().second); target("처음, 끝 동작", held.last().second)
        send("다음 물음"); accepted()
        server.write("t1", "새 답의 앞부분"); waitFor("조각") { shown().any { "새 답의 앞부분" in it } }; frames(20)
        println("#### TARGET 오는 동안 동작 ${actions().map { near(it.first) }}")
        target("오는 동안, 전에 붙든 끝 동작", held.last().second); target("오는 동안, 전에 붙든 첫 동작", held.first().second)
        server.answer("t1", "다 쓴 새 답입니다."); waitFor("답") { "다 쓴 새 답입니다." in shown() }; frames(30)
        println("#### TARGET 끝난 뒤 동작 ${actions().map { near(it.first) }}")
        target("끝난 뒤, 새 답의 동작", actions().last { "다 쓴 새 답" in near(it.first) }.second)
    }
}

/** 채팅 화면이 쓰는 만큼만 답하는 서버. 태스크 id 는 보낸 순서대로 t1, t2 다. 지난 글은 [REV_PAGE] 개씩 준다. */
private class RevServer {
    private class Saved(val id: String, val role: String, val text: String, val task: String, val at: Instant = Instant.now()) {
        @Volatile var answeredBy: String? = null
        fun json() = """{"id":"$id","conversation_id":"c","role":"$role","text":"$text","task_id":"$task","created_at":"$at","answered_by_task_id":${answeredBy?.let { "\"$it\"" }}}"""
    }

    private val socket = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    private val saved = CopyOnWriteArrayList<Saved>()
    private val approvals = CopyOnWriteArrayList<String>()
    @Volatile private var handovers = ""
    private val status = ConcurrentHashMap<String, String>()
    @Volatile private var live: Socket? = null
    @Volatile private var slow: CountDownLatch? = null
    @Volatile private var older: CountDownLatch? = null
    @Volatile private var tasks: CountDownLatch? = null
    @Volatile private var silent = false
    private val refusals = AtomicInteger()
    @Volatile var olderAsked = false
        private set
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
        releaseOlder()
        releaseTasks()
        socket.close()
        live?.close()
    }

    fun holdResponse() { slow = CountDownLatch(1) }
    fun releaseResponse() { slow?.countDown() }
    fun holdOlder() { older = CountDownLatch(1) }
    fun releaseOlder() { older?.countDown() }
    fun holdTasks() { tasks = CountDownLatch(1) }
    fun releaseTasks() { tasks?.countDown() }
    fun disconnect() { live?.close(); live = null }

    /** 묻고 답한 지난 글 [count] 개. [message] 는 몇 번째 글의 내용과 태스크다. */
    fun fill(count: Int, message: (Int) -> Pair<String, String>) = repeat(count) {
        val (text, task) = message(it)
        saved += Saved("m$it", if (it % 2 == 0) "user" else "assistant", text, task, Instant.now().minusSeconds(10L * (count - it)))
    }

    /** 앱을 열기 전에 보낸 질문. */
    fun ask(task: String, text: String, state: String) {
        saved += Saved("q-$task", "user", text, task)
        status[task] = state
    }

    /** 태스크를 묻는 요청 [count] 번에 오류로 답한다. */
    fun refuseTasks(count: Int) { refusals.set(count) }

    /** 다시 연결할 때까지 보내는 이벤트가 앱에 닿지 않는다. */
    fun loseEvents() { silent = true }

    fun run(task: String) = update(task, "running")

    fun fail(task: String) = update(task, "failed")

    fun write(task: String, delta: String) =
        emit("chat.delta", """{"conversation_id":"c","task_id":"$task","message_id":"a-$task","delta":"$delta"}""")

    fun answer(task: String, text: String) {
        saved += Saved("a-$task", "assistant", text, task)
        emit("chat.completed", """{"conversation_id":"c","task_id":"$task","message_id":"a-$task","text":"$text"}""")
        update(task, "completed")
    }

    /** 다른 기기에서 보낸 말이 승인을 기다린다. */
    fun ask(name: String) {
        saved += Saved("q-$name", "user", "$name 해 줘", name)
        emit("chat.accepted", """{"conversation_id":"c","task_id":"$name","message_id":"q-$name"}""")
        update(name, "waiting_approval")
        approvals += name
        emit("approval.requested", """{"approval":${approvalJson(name, "pending")}}""")
    }

    fun handOver() {
        handovers = """{"id":"h1","site":"example.com","reason":"로그인","status":"waiting","width":400,"height":800,"expires_at":"2099-01-01T00:00:00Z"}"""
    }

    fun reject(name: String) {
        approvals -= name
        emit("approval.resolved", """{"approval":${approvalJson(name, "rejected")}}""")
        update(name, "canceled")
    }

    private fun approvalJson(name: String, status: String) =
        """{"id":"apr-$name","task_id":"$name","tool_name":"demo","summary":"$name 하기","risk":"HIGH","status":"$status","expires_at":"2099-01-01T00:00:00Z"}"""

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
        if (!silent) live?.getOutputStream()?.run { write(byteArrayOf(0x81.toByte()) + size + payload); flush() }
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
            path.endsWith("/messages") -> messages(Regex("[?&]cursor=(\\d+)").find(target)?.groupValues?.get(1)?.toInt())
            path == "/browser/handovers" -> """{"items":[$handovers]}"""
            path == "/approvals" -> """{"items":[${approvals.joinToString(",") { approvalJson(it, "pending") }}]}"""
            path.startsWith("/tasks/") -> {
                tasks?.await(30, TimeUnit.SECONDS)
                taskJson(path.removePrefix("/tasks/"))
            }
            else -> """{"items":[]}"""
        }.toByteArray()
        val refused = path.startsWith("/tasks/") && refusals.getAndDecrement() > 0
        call.getOutputStream().run {
            write("HTTP/1.1 ${if (refused) "500 Error" else "200 OK"}\r\nContent-Type: application/json\r\nContent-Length: ${answer.size}\r\nConnection: close\r\n\r\n".toByteArray() + answer)
            flush()
        }
        call.close()
    }

    private fun messages(cursor: Int?): String {
        if (cursor != null) {
            olderAsked = true
            older?.await(30, TimeUnit.SECONDS)
        }
        val all = saved.toList()
        val end = cursor ?: all.size
        val from = maxOf(0, end - REV_PAGE)
        return """{"items":[${all.subList(from, end).joinToString(",") { it.json() }}],"next_cursor":${if (from > 0) "\"$from\"" else null}}"""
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
        silent = false
        connections++
        emit("session.ready", "{}")
        while (call.getInputStream().read() >= 0) Unit
    }
}
