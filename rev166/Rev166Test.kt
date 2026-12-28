package com.openpickle.app.ui

import android.content.ComponentName
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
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

private const val PREPARING = "답을 준비하고 있습니다"
private const val FRAME = 16L
private const val PAGE = 50

/**
 * 채팅 화면을 가짜 서버에 붙여, 이벤트와 응답이 어떤 순서로 오거나 빠져도 화면이 맞는지 본다.
 * Compose 의 시험 도구는 서버의 응답을 받은 스레드에서 화면의 코드를 이어 돌리므로 쓰지 않는다. 앱에서는 늘 메인 스레드다.
 */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
@OptIn(ExperimentalComposeUiApi::class)
class Rev166Test {
    private val server = RevServer()
    private lateinit var activity: ActivityController<ComponentActivity>

    @Before
    fun start() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        activity = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        ShadowChoreographer.setPaused(true)
        ShadowChoreographer.setFrameDelay(Duration.ofMillis(FRAME))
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

    private fun preparing() = shown().count { it.startsWith(PREPARING) }

    private fun frames(count: Int) = repeat(count) {
        shadowOf(Looper.getMainLooper()).idleFor(FRAME, TimeUnit.MILLISECONDS)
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
        activity.get().setContent { OpenPickleTheme { ChatScreen(api, handovers, {}) } }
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

    private fun say(text: String) {
        println("#### $text")
        java.io.File("build/review").apply { mkdirs() }.resolve("said.txt").appendText("$text\n")
    }
    private val chrome = setOf("오픈 피클", "실시간 연결됨", "서버 연결 설정", "파일 첨부", "오픈 피클에게 메시지", "받아쓰기", "전송", "전송 중")
    private fun rows() = shown().filter { it !in chrome }.map { it.replace(Regex(", \\d+분 지남"), "") }
    private fun live() = rows().filter { it.startsWith(PREPARING) || it.startsWith("지금 ") || it.startsWith("승인을 기다리고") }
    private fun wrong() = rows().count { "오류" in it || "끝내지 못했습니다" in it }
    private fun y(word: String) = nodes().firstOrNull { node -> node.words().any { it.startsWith(word) } }?.boundsInRoot?.top?.toInt()
    /** 목록의 위 끝에서 잰 자리. 연결 상태 줄이 생기면 목록 전체가 내려가므로 뺀다. */
    private fun inList(word: String) = y(word)?.minus(nodes().first { it.config.getOrNull(SemanticsActions.ScrollToIndex) != null }.boundsInRoot.top.toInt())
    /** 다시 묻는 3초는 실제 시간이다. */
    private fun real(millis: Long) { val end = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(millis); while (System.nanoTime() < end) frames(1) }
    private fun asks() = server.log.filter { it.startsWith("GET /tasks/") }.map { it.removePrefix("GET /tasks/") }
    private fun old(count: Int) = server.fill(count) { "글 $it" to "g${it / 2}" }
    private fun reconnect() {
        val before = server.connections
        server.disconnect()
        waitFor("다시 연결") { server.connections > before && "실시간 연결됨" in shown() }
    }
    private fun leaveAndReturn() {
        activity.pause().stop(); shadowOf(Looper.getMainLooper()).idleFor(500, TimeUnit.MILLISECONDS)
        activity.restart().start().resume(); frames(10)
    }
    private fun picture(name: String) {
        val view = activity.get().window.decorView
        val bitmap = android.graphics.Bitmap.createBitmap(view.width, view.height, android.graphics.Bitmap.Config.ARGB_8888)
        view.draw(android.graphics.Canvas(bitmap))
        java.io.File("build/review").apply { mkdirs() }.resolve("$name.png").outputStream().use { bitmap.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }
    }
    private fun failures(running: Boolean) {
        for (i in 1..6) server.ask("f$i", "안 된 질문 $i", if (i == 3) "canceled" else "failed")
        server.ask("ok", "잘된 질문", "completed"); server.save("ok", "잘된 답")
        if (running) server.ask("run", "도는 질문", "running")
    }

    @Test fun a1_oldFailures() {
        old(40); failures(true); open(); frames(300)
        val first = rows(); say("새로 열기: 틀린 줄 ${wrong()}, 진행 ${live()}, 물은 것 ${asks()}, 끝 ${first.takeLast(9)}")
        repeat(3) { reconnect(); frames(300); say("다시 연결 ${it + 1}: 줄이 같음 ${rows() == first}, 틀린 줄 ${wrong()}, 물은 수 ${asks().size}") }
        repeat(2) { leaveAndReturn(); frames(300); say("나갔다 돌아옴 ${it + 1}: 줄이 같음 ${rows() == first}, 틀린 줄 ${wrong()}, 물은 수 ${asks().size}") }
        server.refuseTasks(100); reconnect(); real(11_000); say("계속 500: 줄이 같음 ${rows() == first}, 틀린 줄 ${wrong()}, 물은 수 ${asks().size}")
    }

    @Test fun a2_reading() {
        old(40); failures(true); open(); frames(200)
        waitFor("위로") { nodes().firstNotNullOf { it.config.getOrNull(SemanticsActions.ScrollBy) }.action!!(0f, -400f); frames(40); "글 20" in shown() && (y("글 20") ?: 0) > 600 }
        val before = inList("글 20"); val spots = linkedSetOf<Int?>()
        fun watch(count: Int) = repeat(count) { frames(1); spots += inList("글 20") }
        repeat(2) { val n = server.connections; server.disconnect(); waitFor("다시") { spots += inList("글 20"); server.connections > n && "실시간 연결됨" in shown() }; watch(300) }
        repeat(2) { leaveAndReturn(); watch(200) }
        server.answer("run", "도는 답"); watch(100)
        say("읽던 글의 자리: 처음 $before, 그 뒤 $spots")
    }

    @Test fun a3_failedNow() {
        old(6); open()
        send("첫 질문"); accepted(); server.error("n1", "모델이 답하지 못했습니다"); server.fail("n1"); frames(60)
        send("둘째 질문"); accepted(); server.cancel("n2"); frames(60)
        send("셋째 질문"); accepted(); server.answer("n3", "셋째 답"); frames(60)
        val first = rows(); say("이번에 실패하고 멈춤: ${first.takeLast(8)}")
        repeat(3) { reconnect(); frames(250); say("다시 연결 ${it + 1}: 줄이 같음 ${rows() == first}, 물은 것 ${asks()}") }
        leaveAndReturn(); frames(250); say("돌아옴: 줄이 같음 ${rows() == first} ${if (rows() == first) "" else rows().takeLast(8)}")
    }

    private fun waitingAgain(known: Boolean, refuse: Int) {
        old(6)
        if (known) { open(); send("앞 질문"); accepted(); server.run("n1"); frames(20); server.refuseTasks(refuse); reconnect(); waitFor("물음") { asks().isNotEmpty() } }
        else { server.ask("run", "앞 질문", "running"); server.refuseTasks(refuse); open(); waitFor("물음") { asks().isNotEmpty() } }
        frames(20)
    }

    @Test fun b1_answeredMeanwhile() {
        waitingAgain(true, 1); server.answer("n1", "앞 답"); real(8_000)
        say("기다리는 사이 답이 옴: 진행 ${live()}, 답 ${rows().count { it == "앞 답" }}, 물은 수 ${asks().size}")
    }
    @Test fun b2_failedMeanwhile() {
        waitingAgain(true, 1); server.error("n1", "까닭"); server.fail("n1"); real(8_000)
        say("기다리는 사이 실패: 진행 ${live()}, 틀린 줄 ${wrong()}, 물은 수 ${asks().size}")
    }
    @Test fun b3_reconnectMeanwhile() {
        waitingAgain(true, 1000)
        repeat(3) { reconnect(); frames(30); leaveAndReturn(); frames(30) }
        val now = asks().size; real(14_000); say("기다리는 사이 다시 끊기고 나갔다 옴: 물은 수 $now 에서 ${asks().size}, 진행 ${live()}")
        server.refuseTasks(0); reconnect(); frames(300); say("  서버가 나은 뒤: 진행 ${live()}"); server.answer("n1", "앞 답"); frames(300); say("  답이 온 뒤: 진행 ${live()}, 답 ${rows().count { it == "앞 답" }}")
    }
    private fun newQuestion(known: Boolean) {
        waitingAgain(known, 1); val task = if (known) "n1" else "run"; val next = if (known) "n2" else "n1"
        server.holdResponse(); server.loseEvents(); send("새 질문"); frames(20); say("새 질문을 보냄(앞 질문을 ${if (known) "앎" else "모름"}): 진행 ${live()}")
        real(4_500); say("  다시 물은 뒤: 진행 ${live()}, 물은 것 ${asks()}")
        server.hear(); server.tool(task, "앞 질문의 일"); frames(30); say("  앞 질문의 일이 옴: 진행 ${live()}")
        server.tool(next, "새 질문의 일"); frames(30); say("  새 질문의 일이 옴: 진행 ${live()}")
        server.releaseResponse(); accepted(); frames(60); say("  응답이 옴: 진행 ${live()}")
        server.answer(next, "새 답"); frames(60); server.answer(task, "앞 답"); frames(300); say("  둘 다 답함: 진행 ${live()}, 끝 ${rows().takeLast(6)}")
    }
    @Test fun b4_newQuestionKnown() = newQuestion(true)
    @Test fun b5_newQuestionUnknown() = newQuestion(false)

    /** 물은 것의 옛 상태(running)가 늦게 온다. 다시 묻기는 이벤트와 함께 돌므로 그사이 이벤트가 먼저 처리된다. */
    private fun stale(what: String, known: Boolean = true, act: (String) -> Unit) {
        waitingAgain(known, 1); val task = if (known) "n1" else "run"; val hold = CountDownLatch(1); server.held[task] = hold; val before = asks().size
        waitFor("다시 물음") { asks().size > before }; Thread.sleep(50)
        act(task); frames(40); server.held.remove(task); hold.countDown(); real(5_000)
        say("$what(${if (known) "앎" else "모름"}): 진행 ${live()}, 틀린 줄 ${wrong()}, 물은 수 ${asks().size}, 끝 ${rows().takeLast(4)}")
    }
    @Test fun c1_answered() = stale("묻는 사이 답이 끝남") { server.answer(it, "앞 답") }
    @Test fun c2_onlyAnswer() = stale("묻는 사이 답만 오고 상태는 아직") { server.complete(it, "앞 답") }
    @Test fun c3_failed() = stale("묻는 사이 실패") { server.error(it, "까닭"); server.fail(it) }
    @Test fun c4_canceled() = stale("묻는 사이 멈춤") { server.cancel(it) }
    @Test fun c5_answeredUnknown() = stale("묻는 사이 답이 끝남", false) { server.answer(it, "앞 답") }
    @Test fun c6_onlyAnswerUnknown() = stale("묻는 사이 답만 옴", false) { server.complete(it, "앞 답") }
    @Test fun c7_failedUnknown() = stale("묻는 사이 실패", false) { server.fail(it) }
    @Test fun c8_onlyErrorUnknown() = stale("묻는 사이 오류만 오고 상태는 아직", false) { server.error(it, "까닭") }
    @Test fun c9_onlyError() = stale("묻는 사이 오류만 오고 상태는 아직") { server.error(it, "까닭") }
    @Test fun d1_merged() {
        old(6); open(); send("앞 질문"); accepted(); send("더한 말"); accepted(); frames(20)
        server.refuseTasks(2); reconnect(); waitFor("물음") { asks().size == 2 }; val hold = CountDownLatch(1); server.held["n2"] = hold
        waitFor("다시 물음") { asks().size >= 4 }; Thread.sleep(50)
        server.merge("n2", into = "n1"); frames(40); server.held.remove("n2"); hold.countDown(); frames(300)
        say("묻는 사이 합쳐짐: 진행 ${live()}, 물은 것 ${asks()}"); server.answer("n1", "함께 답"); frames(300); say("  답한 뒤: 진행 ${live()}, 끝 ${rows().takeLast(4)}")
    }

    private fun mergedAndWaiting(count: Int) {
        old(count)
        server.ask("m1", "메일 보내 줘", "waiting_approval"); server.ask("m2", "참조도 넣어 줘", "completed"); server.merge("m2", "m1", told = false, ended = false)
        server.ask("bad", "안 된 질문", "failed")
        server.ask("r1", "표 찾아 줘", "running"); server.ask("r2", "두 사람이야", "completed"); server.merge("r2", "r1", told = false, ended = false)
        server.ask("ok", "날씨는?", "completed"); server.save("ok", "맑습니다."); server.card("m1"); server.taskDelay = 150
        val spots = linkedMapOf<Int, Int>(); val moves = mutableListOf<Pair<String, Int>>(); val api = RuntimeApiClient(server.url, "fixture-token"); val handovers = HandoverClient(ConnectionSettings(server.url, "fixture-token"))
        activity.get().setContent { OpenPickleTheme { ChatScreen(api, handovers, {}) } }
        repeat(700) { frames(1); y("승인 필요")?.let { spot -> spots.merge(spot, 1, Int::plus); if (moves.lastOrNull()?.second != spot) moves += server.log.last() to spot } }
        say("지난 글 $count 개, 합쳐진 말과 승인: 진행 ${live()}, 물은 것 ${asks()}, 카드의 자리(프레임 수) $spots, 인용 ${rows().filter { it.startsWith("인용") }}")
        picture("merged-$count")
        say("  카드의 자리 차례 $moves"); server.approve("m1"); frames(60); say("  승인한 뒤: 진행 ${live()}")
        server.answer("m1", "보냈습니다."); server.answer("r1", "표를 찾았습니다."); frames(200); say("  둘 다 답함: 진행 ${live()}, 틀린 줄 ${wrong()}, 끝 ${rows().takeLast(9)}")
        val last = rows(); reconnect(); frames(300); say("  다시 연결: 줄이 같음 ${rows() == last}, 물은 것 ${asks()}")
    }
    @Test fun e1_mergedShort() = mergedAndWaiting(0)
    @Test fun e2_mergedLong() = mergedAndWaiting(40)

    @Test fun f1_eventsWait() {
        old(10); failures(true); server.taskDelay = 1_000
        val api = RuntimeApiClient(server.url, "fixture-token"); val handovers = HandoverClient(ConnectionSettings(server.url, "fixture-token"))
        activity.get().setContent { OpenPickleTheme { ChatScreen(api, handovers, {}) } }
        waitFor("첫 물음") { asks().isNotEmpty() }
        val start = System.nanoTime(); fun passed() = (System.nanoTime() - start) / 1_000_000
        server.write("run", "쓰는 글"); server.card("run", tell = true)
        waitFor("글") { rows().any { "쓰는 글" in it } }; val text = passed(); val asked = asks().size
        waitFor("카드") { y("승인 필요") != null }
        say("태스크 하나에 1초 걸리는 서버: 글이 보이기까지 ${text}ms(물은 수 $asked), 카드까지 ${passed()}ms")
    }

    private fun letters(scale: Float) {
        RuntimeEnvironment.setFontScale(scale)
        activity.close(); ShadowChoreographer.setPaused(false); activity = Robolectric.buildActivity(ComponentActivity::class.java).setup(); ShadowChoreographer.setPaused(true); ShadowChoreographer.setFrameDelay(Duration.ofMillis(FRAME))
        old(2); server.ask("m1", "메일 보내 줘", "waiting_approval"); server.ask("r0", "일정 정리해 줘", "running"); server.ask("r1", "표 찾아 줘", "running"); server.card("m1")
        open(); frames(100); server.tool("r1", "웹페이지 읽기 · www.library.example.co.kr/timetable"); frames(100)
        nodes().firstNotNullOf { it.config.getOrNull(SemanticsActions.ScrollBy) }.action!!(0f, -500f); frames(60)
        say("글씨 $scale: ${live()}"); picture("font-$scale")
    }
    @Test fun g1_letters10() = letters(1f)
    @Test fun g2_letters13() = letters(1.3f)
    @Test fun g3_letters20() = letters(2f)
}

/** 채팅 화면이 쓰는 만큼만 답하는 서버. 태스크 id 는 보낸 순서대로 t1, t2 다. 지난 글은 [PAGE] 개씩 준다. */
private class RevServer {
    private class Saved(val id: String, val role: String, val text: String, val task: String, val at: Instant = Instant.now()) {
        @Volatile var answeredBy: String? = null
        fun json() = """{"id":"$id","conversation_id":"c","role":"$role","text":"$text","task_id":"$task","created_at":"$at","answered_by_task_id":${answeredBy?.let { "\"$it\"" }}}"""
    }

    private val socket = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    private val saved = CopyOnWriteArrayList<Saved>()
    private val status = ConcurrentHashMap<String, String>()
    @Volatile private var live: Socket? = null
    @Volatile private var slow: CountDownLatch? = null
    @Volatile private var older: CountDownLatch? = null
    @Volatile private var silent = false
    @Volatile var taskDelay = 0L
    val held = ConcurrentHashMap<String, CountDownLatch>()
    private val cards = CopyOnWriteArrayList<String>()
    private var turn = 0L
    private fun earlier() = Instant.now().minusSeconds(3000 - turn++)
    private fun cardJson(id: String, task: String, status: String) = """{"id":"$id","task_id":"$task","tool_name":"send_email","summary":"메일을 보냅니다: 김민수, 회의 시간 변경","risk":"high","arguments":{"to":"minsu@example.com","subject":"회의 시간 변경"},"status":"$status","expires_at":"${Instant.now().plusSeconds(3000)}"}"""
    fun card(task: String, tell: Boolean = false) { cards += cardJson("ap-$task", task, "pending"); if (tell) emit("approval.requested", """{"approval":${cards.last()}}""") }
    fun approve(task: String) { cards.clear(); emit("approval.resolved", """{"approval":${cardJson("ap-$task", task, "approved")}}"""); update(task, "running") }
    fun error(task: String, text: String) = emit("error", """{"conversation_id":"c","task_id":"$task","code":"x","message":"$text"}""")
    fun cancel(task: String) = update(task, "canceled")
    fun save(task: String, text: String) { saved += Saved("a-$task", "assistant", text, task, earlier()); status[task] = "completed" }
    fun complete(task: String, text: String) {
        saved += Saved("a-$task", "assistant", text, task)
        emit("chat.completed", """{"conversation_id":"c","task_id":"$task","message_id":"a-$task","text":"$text"}""")
    }
    fun finish(task: String) = update(task, "completed")
    fun hear() { silent = false }
    fun tool(task: String, text: String) = emit("tool.started", """{"conversation_id":"c","task_id":"$task","tool_name":"x","text":"$text"}""")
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
        held.values.forEach { it.countDown() }
        releaseResponse()
        releaseOlder()
        socket.close()
        live?.close()
    }

    fun holdResponse() { slow = CountDownLatch(1) }
    fun releaseResponse() { slow?.countDown() }
    fun holdOlder() { older = CountDownLatch(1) }
    fun releaseOlder() { older?.countDown() }
    fun disconnect() { live?.close(); live = null }

    /** 묻고 답한 지난 글 [count] 개. [message] 는 몇 번째 글의 내용과 태스크다. */
    fun fill(count: Int, message: (Int) -> Pair<String, String>) = repeat(count) {
        val (text, task) = message(it)
        saved += Saved("m$it", if (it % 2 == 0) "user" else "assistant", text, task, earlier())
    }

    /** 앱을 열기 전에 보낸 질문. */
    fun ask(task: String, text: String, state: String) {
        saved += Saved("q-$task", "user", text, task, earlier())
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
            path == "/approvals" -> """{"items":[${cards.joinToString(",")}]}"""
            path == "/nothing" -> """{"items":[{"id":"ap","task_id":"t1","tool_name":"send_email","summary":"메일을 보냅니다: 김민수, 회의 시간 변경","risk":"high","arguments":{"to":"minsu@example.com","subject":"회의 시간 변경"},"status":"pending","expires_at":"${Instant.now().plusSeconds(3000)}"}]}"""
            path.startsWith("/tasks/") -> taskJson(path.removePrefix("/tasks/"))
            else -> """{"items":[]}"""
        }.toByteArray()
        if (path.startsWith("/tasks/")) {
            Thread.sleep(taskDelay)
            held[path.removePrefix("/tasks/")]?.await(30, TimeUnit.SECONDS)
        }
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
        val from = maxOf(0, end - PAGE)
        return """{"items":[${all.subList(from, end).joinToString(",") { it.json() }}],"next_cursor":${if (from > 0) "\"$from\"" else null}}"""
    }

    private fun accept(body: String): String {
        val text = Regex("\"text\":\"([^\"]*)\"").find(body)!!.groupValues[1]
        val task = "n${sent.size + 1}"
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
