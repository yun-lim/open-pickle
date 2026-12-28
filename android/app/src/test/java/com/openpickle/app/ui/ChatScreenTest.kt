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
import java.util.concurrent.ConcurrentSkipListMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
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
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
@OptIn(ExperimentalComposeUiApi::class)
class ChatScreenTest {
    private val server = ChatServer()
    private lateinit var activity: ActivityController<ComponentActivity>
    private var tapped by mutableStateOf<String?>(null)
    private var openTask by mutableStateOf<String?>(null)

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

    private fun open(wait: Boolean = true) {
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
        if (wait) waitFor("연결") { "실시간 연결됨" in shown() }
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

    @Test
    fun `새 답이 오는 동안 앞의 답과 표를 다시 그리지 않는다`() {
        server.fill(2) { (if (it == 0) "비교해 줘" else "앞의 답\\n\\n| 이름 | 값 |\\n|---|---|\\n| 가 | 하나 |") to "old" }
        val first = drawnDuring { open(); waitFor("앞의 답") { "하나" in shown() } }
        assertTrue("$first", "ReplyTable" in first && "AssistantReplyText" in first)
        send("표 찾아 줘")
        accepted()
        server.write("t1", "새 답")
        waitFor("받던 글") { "새 답" in shown() }
        frames(60)
        val drawn = drawnDuring {
            for (n in 1..10) { server.write("t1", " $n"); waitFor("조각 $n") { shown().any { it.endsWith(" $n") } } }
            frames(10)
        }
        assertEquals("새 답만 조각마다 그린다", 10, drawn.count { it == "AssistantReplyText" })
        assertEquals(0, drawn.count { it == "ReplyTable" })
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
    fun `응답이 늦는 사이 연결이 끊겨 실패한 것을 놓쳐도 준비 중으로 남지 않는다`() {
        open()
        server.holdResponse()
        server.loseEvents()
        send("표 찾아 줘")
        server.fail("t1")
        server.disconnect()
        // 다시 연결하면서 상태를 물을 때는 아직 어느 말풍선의 태스크인지 모른다.
        waitFor("다시 연결") { "GET /tasks/t1" in server.log }
        frames(30)
        server.releaseResponse()
        waitFor("실패를 보임") { "답을 끝내지 못했습니다." in shown() }
        assertEquals(0, preparing())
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
        finishFirst()
        assertNothingLeft()
    }

    /** 서버는 하던 답이 끝난 뒤에야 합쳐졌다고 알릴 수도 있다. */
    @Test
    fun `앞의 답이 끝난 뒤에 합쳐졌다고 들어도 말풍선만 없어지고 답은 그대로다`() {
        open()
        send("표 찾아 줘")
        accepted()
        send("두 사람이야")
        accepted()
        finishFirst()
        assertEquals(1, preparing())
        server.merge("t2", into = "t1", ended = false)
        waitFor("합쳐짐") { preparing() == 0 }
        assertNothingLeft()
    }

    @Test
    fun `응답이 늦는 사이 앞의 답이 끝나고 나서 합쳐져도 말풍선이 남지 않는다`() {
        sendSecondWithSlowResponse()
        finishFirst()
        server.merge("t2", into = "t1")
        waitFor("합쳐짐") { preparing() == 0 }
        server.releaseResponse()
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

    private fun asked(task: String) = server.log.count { it == "GET /tasks/$task" }

    @Test
    fun `다시 연결한 직후 태스크를 읽지 못하면 잠시 뒤 다시 묻는다`() {
        open()
        send("표 찾아 줘")
        accepted()
        server.loseEvents()
        server.fail("t1")
        server.refuseTasks(1)
        server.disconnect()
        waitFor("실패를 보임") { "답을 끝내지 못했습니다." in shown() }
        assertEquals(2, asked("t1"))
        assertEquals(0, preparing())
    }

    @Test
    fun `다시 묻기를 기다리는 동안에도 이벤트는 바로 보인다`() {
        open()
        send("표 찾아 줘")
        accepted()
        server.refuseTasks(100)
        server.disconnect()
        waitFor("다시 연결") { asked("t1") == 1 }
        server.write("t1", "찾는 중")
        waitFor("받던 글") { "찾는 중" in shown() }
        assertTrue(server.log.toString(), asked("t1") < 3)
        waitFor("두 번 더 물음") { asked("t1") == 3 }
    }

    @Test
    fun `태스크를 묻는 동안에도 이벤트는 바로 보인다`() {
        open()
        send("표 찾아 줘")
        accepted()
        server.holdTasks()
        server.disconnect()
        waitFor("다시 연결") { asked("t1") == 1 }
        val from = System.nanoTime()
        server.write("t1", "찾는 중")
        waitFor("받던 글") { "찾는 중" in shown() }
        assertTrue("응답을 기다리지 않는다", System.nanoTime() - from < TimeUnit.SECONDS.toNanos(5))
        server.releaseTasks()
        server.answer("t1", "표를 찾았습니다.")
        waitFor("답") { preparing() == 0 && "표를 찾았습니다." in shown() }
    }

    @Test
    fun `앱을 새로 열면 답이 없는 질문마다 진행이 보인다`() {
        server.ask("t1", "메일 보내 줘", "waiting_approval")
        server.ask("t2", "전에 실패한 질문", "failed")
        server.ask("t3", "표 찾아 줘", "running")
        server.ask("t4", "두 사람이야", "completed")
        server.merge("t4", into = "t3", told = false, ended = false)
        server.ask("t5", "날씨 알려 줘", "completed")
        server.answer("t5", "맑습니다.")
        open()
        waitFor("둘 다 보임") { preparing() == 1 && "승인을 기다리고 있습니다." in shown() }
        assertEquals(0, asked("t4") + asked("t5"))
        frames(60)
        assertEquals("전에 끝난 일은 지금 알리지 않는다", 1, preparing())
        assertTrue(shown().none { "끝내지 못했습니다" in it })
        server.answer("t3", "두 사람 표를 찾았습니다.")
        waitFor("답") { preparing() == 0 && "두 사람 표를 찾았습니다." in shown() }
        assertTrue("승인을 기다리고 있습니다." in shown())
    }

    private fun waitForStop(label: String) {
        waitFor("멈추기") { label in shown() }
        press(label)
        waitFor("멈추는 중") { shown().any { "멈추고 있습니다." in it } && label !in shown() }
    }

    @Test
    fun `쓰던 답을 멈추면 그때까지의 글이 남고 멈춘 것이 보인다`() {
        open()
        send("표 찾아 줘")
        accepted()
        server.write("t1", "표를 찾는")
        waitFor("받던 글") { "표를 찾는" in shown() }
        server.holdTasks()
        waitForStop("답 멈추기")
        server.releaseTasks()
        waitFor("멈춤") { shown().joinToString("\n").let { "표를 찾는" in it && "멈췄습니다." in it } }
        assertEquals(1, server.log.count { it == "POST /tasks/t1/cancel" })
        assertTrue(shown().toString(), shown().none { "멈추고 있습니다" in it || it == "답 멈추기" })
    }

    @Test
    fun `이벤트가 닿지 않아도 멈춘 것이 보인다`() {
        open()
        send("표 찾아 줘")
        accepted()
        server.loseEvents()
        waitFor("멈추기") { "답 멈추기" in shown() }
        press("답 멈추기")
        waitFor("멈춤") { "멈췄습니다." in shown() }
        assertEquals(0, preparing())
    }

    @Test
    fun `멈추지 못하면 알리고 다시 누를 수 있다`() {
        open()
        send("표 찾아 줘")
        accepted()
        server.refuseTasks(1)
        waitFor("멈추기") { "답 멈추기" in shown() }
        press("답 멈추기")
        waitFor("못 멈춤") { "멈추지 못했습니다. 다시 눌러 주세요." in shown() && "답 멈추기" in shown() }
        press("답 멈추기")
        waitFor("멈춤") { "멈췄습니다." in shown() && preparing() == 0 }
    }

    private fun jobs() = shown().filter { it.startsWith("맡긴 일 ") }

    @Test
    fun `맡긴 일 둘은 앱을 새로 열어도 보이고 하나를 멈춰도 다른 하나는 이어진다`() {
        server.ask("t0", "둘 다 비교해 줘", "completed")
        server.startJob("j1", "청소기 비교", "웹 검색")
        server.startJob("j2", "숙소 비교")
        open()
        waitFor("둘 다 보임") { jobs() == listOf("맡긴 일 청소기 비교, 지금 웹 검색", "맡긴 일 숙소 비교, 준비하고 있습니다") }
        server.step("j2", "웹페이지 읽기")
        waitFor("지금 하는 일") { "맡긴 일 숙소 비교, 지금 웹페이지 읽기" in jobs() }
        send("고마워")
        server.answer("t1", "네")
        waitFor("답") { "네" in shown() }
        assertEquals("맡긴 일은 새 말보다 앞에 있다", 2, jobs().size)
        assertTrue(shown().indexOf(jobs().last()) < shown().indexOf("고마워"))

        server.holdTasks()
        press("맡긴 일 청소기 비교, 지금 웹 검색")
        waitForStop("청소기 비교 멈추기")
        server.releaseTasks()
        waitFor("멈춤") { "맡기신 일을 멈췄습니다: 청소기 비교" in shown() }
        assertEquals(listOf("맡긴 일 숙소 비교, 지금 웹페이지 읽기"), jobs())
        server.answer("j2", "맡기신 일을 마쳤습니다: 숙소 비교")
        waitFor("결과") { "맡기신 일을 마쳤습니다: 숙소 비교" in shown() }
        assertEquals(emptyList<String>(), jobs())
    }

    @Test
    fun `맡긴 일을 읽지 못하면 잠시 뒤 다시 묻고 끊긴 사이 끝난 일은 없앤다`() {
        server.startJob("j1", "청소기 비교")
        server.refuseTasks(1, "/tasks")
        open()
        waitFor("다시 물음") { jobs().size == 1 }
        server.loseEvents()
        server.answer("j1", "맡기신 일을 마쳤습니다: 청소기 비교")
        server.disconnect()
        waitFor("결과") { "맡기신 일을 마쳤습니다: 청소기 비교" in shown() && jobs().isEmpty() }
    }

    @Test
    fun `끊긴 사이 결과 글 없이 끝난 맡긴 일도 없앤다`() {
        server.startJob("j1", "청소기 비교")
        open()
        waitFor("보임") { jobs().size == 1 }
        server.loseEvents()
        server.fail("j1")
        server.disconnect()
        waitFor("없앰") { jobs().isEmpty() }
    }

    @Test
    fun `인용으로 옮기는 사이 지난 글이 붙어도 그 질문으로 간다`() {
        server.fill(100) { if (it == 52) "찾을 질문" to "far" else if (it == 67) "먼 답" to "far" else "글 $it" to "g${it / 2}" }
        server.holdOlder()
        open()
        waitFor("인용") {
            nodes().firstNotNullOf { it.config.getOrNull(SemanticsActions.ScrollBy) }.action!!(0f, -300f)
            frames(30)
            "인용: 찾을 질문" in shown()
        }
        press("인용: 찾을 질문")
        waitFor("지난 글을 부름") { server.olderAsked }
        frames(3)
        server.releaseOlder()
        frames(150)
        assertTrue(shown().toString(), "찾을 질문" in shown())
    }

    /** 앱이 뒤에 있는 동안. 이벤트를 받아 화면의 상태는 바뀌지만 목록은 그려지지 않는다. */
    private fun away(events: () -> Unit) {
        activity.pause().stop()
        events()
        activity.restart().resume()
        frames(60)
    }

    private fun whileAway(event: () -> Unit) {
        event()
        repeat(10) {
            shadowOf(Looper.getMainLooper()).idleFor(FRAME, TimeUnit.MILLISECONDS)
            Thread.sleep(2)
        }
    }

    private fun tops(label: String) = nodes().filter { label in it.words() && it.boundsInRoot.height > 0 }.map { it.boundsInRoot.top }

    @Test
    fun `맡긴 일의 결과 알림을 누르면 끊긴 사이 남은 진행 줄이 아니라 결과로 간다`() {
        server.startJob("j1", "청소기 비교")
        open()
        waitFor("보임") { jobs().size == 1 }
        away {
            server.loseEvents()
            server.answer("j1", "맡기신 일을 마쳤습니다: 청소기 비교")
            repeat(20) { server.ask("m$it", "다음 말 $it", "completed") }
            whileAway { server.disconnect() }
            openTask = "j1"
        }
        waitFor("알림 처리") { openTask == null }
        frames(20)
        assertTrue(shown().toString(), tops("맡기신 일을 마쳤습니다: 청소기 비교").isNotEmpty())
        assertEquals(emptyList<String>(), jobs())
    }

    @Test
    fun `승인 카드를 보다가 답 알림을 누르면 맡긴 일의 진행이 바뀌는 중에도 그 답으로 간다`() {
        server.fill(40) { if (it == 21) "찾을 답" to "far" else "글 $it" to "g${it / 2}" }
        server.startJob("j1", "청소기 비교")
        open()
        server.ask("메일")
        waitFor("카드") { tops("메일 하기").isNotEmpty() && jobs().size == 1 }
        // 실제 화면은 옮긴 목록을 다음 프레임에야 그린다. 여기서는 두 프레임에 한 번만 그려 그 사이에도 진행이 바뀌게 한다.
        fun slowFrames(count: Int) = repeat(count) {
            repeat(2) {
                shadowOf(Looper.getMainLooper()).idleFor(FRAME, TimeUnit.MILLISECONDS)
                Thread.sleep(3)
            }
            root().measureAndLayoutForTest()
        }
        val working = AtomicBoolean(true)
        val steps = thread { while (working.get()) { server.step("j1", "읽기"); Thread.sleep(1) } }
        repeat(8) {
            openTask = "far"
            while (openTask != null) slowFrames(1)
            slowFrames(4)
            assertTrue("$it: ${shown()}", tops("찾을 답").isNotEmpty())
            tapped = "apr-메일"
            while (tapped != null) slowFrames(1)
            slowFrames(4)
            assertCard("메일")
        }
        working.set(false)
        steps.join()
    }

    private fun assertCard(name: String) {
        val summary = tops("$name 하기").singleOrNull()
        assertTrue("$name 의 버튼이 보인다: ${shown()}", summary != null && tops("승인").any { it > summary })
    }

    /** 앱이 뒤에 있는 동안 승인이 셋 오고, 열기 전에 첫째가 다른 곳에서 끝났다. [notice] 는 눌러서 연 알림의 승인이다. */
    private fun openAfterFirstEnded(notice: String?) {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        open()
        frames(20)
        away {
            listOf("메일", "일정", "송금").forEach { whileAway { server.ask(it) } }
            whileAway { server.reject("메일") }
            tapped = notice?.let { "apr-$it" }
        }
    }

    @Test
    fun `앱이 뒤에 있는 동안 온 승인 가운데 첫째가 먼저 끝나도 열면 남은 카드가 보인다`() {
        openAfterFirstEnded(notice = null)
        assertCard("일정")
    }

    @Test
    fun `첫째 승인이 먼저 끝난 뒤 둘째의 알림을 눌러 열면 둘째 카드가 보인다`() {
        openAfterFirstEnded(notice = "일정")
        assertCard("일정")
    }

    @Test
    fun `첫째 승인이 먼저 끝난 뒤 셋째의 알림을 눌러 열면 셋째 카드가 보인다`() {
        openAfterFirstEnded(notice = "송금")
        assertCard("송금")
    }

    @Test
    fun `승인 알림을 누르면 여러 카드 가운데 그 카드가 보인다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        open()
        server.ask("메일")
        waitFor("첫 카드") { "메일 하기" in shown() }
        frames(20)
        away {
            listOf("일정", "송금", "예매", "삭제").forEach { whileAway { server.ask(it) } }
            tapped = "apr-삭제"
        }
        assertCard("삭제")
        assertEquals("보여 준 뒤에는 비운다", null, tapped)
    }

    /** 화면보다 긴 답. 이 시험의 글꼴은 긴 문단도 한 줄로 재므로 문단을 여럿 둔다. */
    private val found = (listOf("표를 찾았습니다.") + (1..60).map { "표 $it" }).joinToString("\\n\\n")

    /** 찾은 답이 첫 줄부터 보이는지. 카드로 옮겨 갔으면 답의 앞부분이 화면 위로 밀려나 있다. */
    private fun assertAnswer() {
        waitFor("알림 처리") { openTask == null }
        frames(60)
        val answer = nodes().filter { node -> node.boundsInRoot.height > 0 && node.words().any { it.startsWith("표를 찾았습니다.") } }
        assertTrue("답의 첫 줄이 보인다: ${shown().map { it.take(20) }}", answer.any { it.positionInRoot.y >= it.boundsInRoot.top - 1 })
    }

    /** 옮긴 뒤 그리기 전에 글이 바뀌게, 다른 답을 쉬지 않고 쓴다. */
    @Test
    fun `답 알림을 누른 사이 다른 글이 계속 와도 그사이 온 승인 카드가 아니라 답으로 간다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        open()
        frames(20)
        val writing = AtomicBoolean(true)
        away {
            whileAway { server.answer("t9", found) }
            whileAway { server.ask("메일") }
            openTask = "t9"
            thread(isDaemon = true) { while (writing.get()) { server.write("t8", "글 "); Thread.sleep(1) } }
        }
        waitFor("알림 처리") { openTask == null }
        frames(20)
        writing.set(false)
        assertAnswer()
    }

    @Test
    fun `먼저 온 승인 카드가 있어도 답 알림을 누르면 마지막에 온 답으로 간다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        open()
        frames(20)
        away {
            whileAway { server.ask("메일") }
            whileAway { server.answer("t9", found) }
            openTask = "t9"
        }
        assertAnswer()
    }

    @Test
    fun `답 알림으로 연 뒤 승인 목록이 늦게 와도 답이 보인다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.ask("메일")
        server.holdApprovals()
        openTask = "t9"
        open(wait = false)
        waitFor("승인 목록을 물음") { "GET /approvals" in server.log }
        frames(60)
        server.releaseApprovals()
        assertAnswer()
    }

    @Test
    fun `넘겨받은 화면에서 쓰던 중에 답 알림을 눌러도 그 화면을 닫지 않는다`() {
        server.handOver()
        open()
        waitFor("직접 확인 카드") { "직접 하기" in shown() }
        press("직접 하기")
        waitFor("넘겨받은 화면") { "대화로 돌아가기" in shown() }
        openTask = "t1"
        waitFor("알림 처리") { openTask == null }
        frames(20)
        assertTrue(shown().toString(), "대화로 돌아가기" in shown())
    }
}

/** 채팅 화면이 쓰는 만큼만 답하는 서버. 태스크 id 는 보낸 순서대로 t1, t2 다. 지난 글은 [PAGE] 개씩 준다. */
private class ChatServer {
    private class Saved(val id: String, val role: String, val text: String, val task: String, val at: Instant = Instant.now()) {
        @Volatile var answeredBy: String? = null
        fun json() = """{"id":"$id","conversation_id":"c","role":"$role","text":"$text","task_id":"$task","created_at":"$at","answered_by_task_id":${answeredBy?.let { "\"$it\"" }}}"""
    }

    private val socket = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    private val saved = CopyOnWriteArrayList<Saved>()
    private val approvals = CopyOnWriteArrayList<String>()
    @Volatile private var handovers = ""
    private val status = ConcurrentHashMap<String, String>()
    /** 맡긴 일의 제목과 지금까지 한 일. */
    private val jobs = ConcurrentSkipListMap<String, Pair<String, List<String>>>()
    private val written = ConcurrentHashMap<String, String>()
    @Volatile private var live: Socket? = null
    @Volatile private var slow: CountDownLatch? = null
    @Volatile private var older: CountDownLatch? = null
    @Volatile private var tasks: CountDownLatch? = null
    @Volatile private var cards: CountDownLatch? = null
    @Volatile private var silent = false
    private val refusals = AtomicInteger()
    @Volatile private var refused = "/tasks/"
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
        releaseApprovals()
        socket.close()
        live?.close()
    }

    fun holdResponse() { slow = CountDownLatch(1) }
    fun releaseResponse() { slow?.countDown() }
    fun holdOlder() { older = CountDownLatch(1) }
    fun releaseOlder() { older?.countDown() }
    fun holdTasks() { tasks = CountDownLatch(1) }
    fun releaseTasks() { tasks?.countDown() }
    fun holdApprovals() { cards = CountDownLatch(1) }
    fun releaseApprovals() { cards?.countDown() }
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

    fun startJob(id: String, title: String, vararg steps: String) {
        jobs[id] = title to steps.toList()
        run(id)
    }

    /** 맡긴 일은 따로 만든 대화에서 한다. */
    fun step(job: String, text: String) {
        jobs.computeIfPresent(job) { _, (title, steps) -> title to steps + text }
        emit("tool.started", """{"conversation_id":"work","task_id":"$job","tool_name":"tool","text":"$text"}""")
    }

    private fun cancel(task: String): String {
        if (status[task] !in setOf("completed", "canceled")) {
            val text = jobs[task]?.let { "맡기신 일을 멈췄습니다: ${it.first}" } ?: listOfNotNull(written[task], "멈췄습니다.").joinToString("\\n\\n")
            save(task, text)
            update(task, "canceled")
        }
        return taskJson(task)
    }

    /** 태스크를 묻거나 멈추는 요청 [count] 번에 오류로 답한다. */
    fun refuseTasks(count: Int, path: String = "/tasks/") {
        refused = path
        refusals.set(count)
    }

    /** 다시 연결할 때까지 보내는 이벤트가 앱에 닿지 않는다. */
    fun loseEvents() { silent = true }

    fun run(task: String) = update(task, "running")

    fun fail(task: String) = update(task, "failed")

    fun write(task: String, delta: String) {
        written.merge(task, delta, String::plus)
        emit("chat.delta", """{"conversation_id":"c","task_id":"$task","message_id":"a-$task","delta":"$delta"}""")
    }

    fun answer(task: String, text: String) {
        save(task, text)
        update(task, "completed")
    }

    private fun save(task: String, text: String) {
        saved += Saved("a-$task", "assistant", text, task)
        emit("chat.completed", """{"conversation_id":"c","task_id":"$task","message_id":"a-$task","text":"$text"}""")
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

    private val opened = Instant.now()

    private fun taskJson(task: String): String {
        val job = jobs[task]
        val steps = job?.second.orEmpty().joinToString(",") { "\"$it\"" }
        return """{"id":"$task","kind":"${if (job == null) "chat" else "background"}","status":"${status[task]}","conversation_id":"c","title":"${job?.first}","steps":[$steps],"created_at":"$opened"}"""
    }

    private fun unfinished() = jobs.keys.filter { status[it] !in setOf("completed", "canceled", "failed") }.joinToString(",", transform = ::taskJson)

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
        val reply = when {
            path.startsWith(refused) && refusals.getAndDecrement() > 0 -> null
            path == "/conversations/main" -> """{"id":"c","updated_at":"${Instant.now()}"}"""
            path == "/chat/messages" -> accept(body)
            path.endsWith("/messages") -> messages(Regex("[?&]cursor=(\\d+)").find(target)?.groupValues?.get(1)?.toInt())
            path == "/browser/handovers" -> """{"items":[$handovers]}"""
            path == "/approvals" -> {
                cards?.await(30, TimeUnit.SECONDS)
                """{"items":[${approvals.joinToString(",") { approvalJson(it, "pending") }}]}"""
            }
            path.startsWith("/tasks/") -> {
                tasks?.await(30, TimeUnit.SECONDS)
                val task = path.removePrefix("/tasks/")
                if (task.endsWith("/cancel")) cancel(task.removeSuffix("/cancel")) else taskJson(task)
            }
            path == "/tasks" -> """{"items":[${unfinished()}]}"""
            else -> """{"items":[]}"""
        }
        val refused = reply == null
        val answer = reply.orEmpty().toByteArray()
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
