package com.openpickle.app.ui

import android.app.Activity
import android.app.DatePickerDialog
import android.content.ComponentName
import android.content.DialogInterface
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Bitmap
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Looper
import android.os.SystemClock
import android.provider.MediaStore
import android.view.MotionEvent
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
import androidx.test.platform.app.InstrumentationRegistry
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.io.InputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.URLDecoder
import java.security.MessageDigest
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.util.Base64
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ConcurrentSkipListMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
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
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadows.ShadowChoreographer
import org.robolectric.shadows.ShadowDialog
import org.robolectric.shadows.ShadowMediaMetadataRetriever
import org.robolectric.shadows.util.DataSource

private const val PREPARING = "답을 준비하고 있습니다"
private const val FRAME = 16L
private const val PAGE = 50
private const val VIDEO_FILE =
    """{"id":"v1","name":"산책.mp4","mime":"video/mp4","size":900,"kind":"video","duration_ms":42000,"scenes_ms":[0,14000,28000]}"""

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
    private var openHandover by mutableStateOf<String?>(null)

    @Before
    fun start() {
        val app = RuntimeEnvironment.getApplication()
        shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        // 폰처럼 손가락으로 쓴다. 키보드로 쓰는 것으로 보면 닫힌 화면의 단추에 있던 초점이 목록의 글로 옮겨 가며 목록을 민다.
        InstrumentationRegistry.getInstrumentation().setInTouchMode(true)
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

    private fun frames(count: Int, draw: Boolean = true) = repeat(count) {
        shadowOf(Looper.getMainLooper()).idleFor(FRAME, TimeUnit.MILLISECONDS)
        if (draw) root().measureAndLayoutForTest()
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
                    openHandover = openHandover, onHandoverOpened = { openHandover = null },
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

    /** "사진·영상 고르기" 를 눌러 연 화면. */
    private fun askForVideo(): Intent {
        press("파일 첨부")
        frames(20)
        ShadowDialog.getLatestDialog().window!!.decorView.compose()!!.semanticsOwner.getAllSemanticsNodes(mergingEnabled = true)
            .first { "사진·영상 고르기" in it.words() }.config[SemanticsActions.OnClick].action!!()
        return shadowOf(activity.get()).nextStartedActivityForResult.intent
    }

    private fun pickVideo(uri: Uri) {
        val asked = askForVideo()
        shadowOf(activity.get()).receiveResult(asked, Activity.RESULT_OK, Intent().setData(uri))
    }

    @Test
    fun `사진을 고를 때 영상도 고를 수 있다`() {
        open()
        val asked = askForVideo()
        assertEquals("종류를 정하지 않으면 사진과 영상을 모두 보인다", MediaStore.ACTION_PICK_IMAGES to null, asked.action to asked.type)
    }

    @Test
    @Config(shadows = [HeldRetriever::class])
    fun `영상을 올리는 동안 몇 번째 장면인지 보이고, 빼면 남은 장면을 뽑지도 보내지도 않는다`() {
        val uri = Uri.parse("content://picked/video/7")
        Robolectric.setupContentProvider(SentVideoTest.Gallery::class.java, "picked")
        ShadowMediaMetadataRetriever.addMetadata(DataSource.toDataSource(activity.get(), uri), MediaMetadataRetriever.METADATA_KEY_DURATION, "42000")
        HeldRetriever.hold(scene = 3)
        open()
        pickVideo(uri)
        waitFor("셋째 장면") { "올리는 중, 장면 3/24" in shown() }
        press("산책.mp4 빼기")
        waitFor("빠짐") { shown().none { "산책.mp4" in it } }
        HeldRetriever.release()

        pickVideo(uri)
        waitFor("다시 고른 것은 보냄") { "POST /files/video" in server.log }
        frames(40)
        assertEquals(1, server.log.count { it == "POST /files/video" })
        assertEquals("뺀 영상은 뽑던 장면까지만 뽑는다", 3 + 24, HeldRetriever.taken.get())
    }

    @Test
    fun `이 휴대폰에 원본이 없는 영상을 누르면 보낸 장면을 보이고, 답 알림을 누르면 닫는다`() {
        server.ask("t0", "여기 어디야?", "completed", VIDEO_FILE)
        open()
        server.answer("t0", "부산입니다")
        waitFor("영상과 답") { "영상 · 0:42" in shown() && "부산입니다" in shown() }
        press("영상 · 0:42")
        waitFor("보낸 장면") { "0:00 · 장면 1/3" in shown() }
        openTask = "t0"
        waitFor("닫힘") { "0:00 · 장면 1/3" !in shown() && openTask == null }
    }

    @Test
    fun `모아 보기에서 붙인 영상은 첫 장면을 받는다`() {
        server.video = """{"message_id":"v","sent_at":"2026-12-28T05:00:00Z","file":$VIDEO_FILE}"""
        open()
        openFind()
        waitFor("첫 장면을 받음") { "GET /files/v1/scenes/0" in server.log }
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

    /** 찾기 화면은 채팅 위에 있어 뒤에 그려진다. */
    private fun scroll(by: Float) {
        nodes().mapNotNull { it.config.getOrNull(SemanticsActions.ScrollBy) }.last().action!!(0f, by)
        frames(40)
    }

    /** 가려지지 않고 보이는 "글 N" 의 번호와 위 끝. 위에서부터다. */
    private fun numbered(from: List<SemanticsNode> = nodes()): List<Pair<Int, Float>> = from.filter { it.boundsInRoot.height >= it.size.height - 1 }.mapNotNull { node ->
        node.words().firstNotNullOfOrNull { Regex("글 (\\d+)").matchEntire(it) }
            ?.let { it.groupValues[1].toInt() to node.boundsInRoot.top }
    }.sortedBy { it.second }

    private fun openFind() {
        press("지난 글 찾기")
        waitFor("찾기 화면") { "대화로 돌아가기" in shown() }
    }

    private fun find(text: String) {
        nodes().first { "찾을 말" in it.words() }.config[SemanticsActions.SetText].action!!(AnnotatedString(text))
        frames(3)
    }

    private fun waitForChat() = waitFor("찾은 자리") { "대화로 돌아가기" !in shown() && numbered().isNotEmpty() }

    /** 글 300개 가운데 [number] 번째 글을 찾아간다. 채팅은 최근 50개만 읽었다. */
    private fun goToOld(number: Int) {
        open()
        openFind()
        find("글 $number")
        waitFor("찾은 글") { "글 $number" in shown() }
        press("글 $number")
        waitForChat()
        assertEquals(number, numbered().first().first)
    }

    /** [to] 번째 글이 보일 때까지 [by] 만큼씩 옮기며, 보이는 글이 늘 이어지고 [every] 를 모두 지나는지 본다. */
    private fun assertPasses(every: IntRange, to: Int, by: Float) {
        val seen = mutableSetOf<Int>()
        repeat(150) {
            waitFor("사이의 글") { shown().none { it.startsWith("사이의 대화를") } }
            val visible = numbered().map { it.first }
            assertEquals("이어짐", (visible.first()..visible.last()).toList(), visible)
            seen += visible
            if (to in visible) return assertEquals("빠진 글", emptySet<Int>(), every.toSet() - seen)
            scroll(by)
        }
        throw AssertionError("$to 번째 글까지 가지 못함: $seen")
    }

    private fun fillNumbered(every: Long = 10) = server.fill(300, every) { "글 $it" to "g${it / 2}" }

    @Test
    fun `찾은 옛 글로 가고 아래로 내리면 지금까지 빠짐없이 이어진다`() {
        fillNumbered()
        goToOld(60)
        val at = numbered().first()
        waitFor("앞의 글을 부름") { server.olderAsked }
        frames(60)
        assertEquals("앞의 글이 위에 붙어도 그대로다", at, numbered().first { it.first == 60 })
        assertPasses(50..60, to = 50, by = -900f)
        assertPasses(60..299, to = 299, by = 900f)
        assertPasses(10..299, to = 10, by = -900f)
    }

    @Test
    fun `옛 글을 읽는 동안 새 답은 맨 아래에 오고 그 위로도 이어진다`() {
        fillNumbered()
        goToOld(60)
        frames(60)
        val reading = numbered()
        server.answer("t9", "글 300")
        frames(60)
        assertEquals("읽던 자리는 그대로다", reading, numbered())
        send("글 301")
        waitFor("보낸 글") { numbered().any { it.first == 301 } }
        assertPasses(50..301, to = 50, by = -900f)
    }

    @Test
    fun `맡긴 일이 있어도 찾은 옛 글과 지금 사이가 빠짐없이 이어진다`() {
        fillNumbered()
        server.startJob("j1", "청소기 비교", at = server.at("m100"))
        goToOld(120)
        frames(60)
        assertPasses(120..299, to = 299, by = 900f)
    }

    @Test
    fun `다른 옛 글로 가도 맡긴 일의 줄은 맡긴 자리에 있다`() {
        fillNumbered()
        server.startJob("j1", "청소기 비교", at = server.at("m60"))
        goToOld(58)
        waitFor("맡긴 일") { jobs().size == 1 }
        openFind()
        find("글 110")
        waitFor("찾은 글") { "글 110" in shown() }
        press("글 110")
        waitForChat()
        val near = mutableListOf<Int>()
        repeat(150) {
            if (jobs().isNotEmpty()) near += numbered().map { it.first }
            if (numbered().any { it.first == 50 }) return@repeat
            scroll(-300f)
        }
        assertTrue("줄이 보일 때 곁에 있던 글: $near", 60 in near && near.all { it in 40..80 })
    }

    @Test
    fun `읽어 둔 글을 찾으면 다시 부르지 않고 간다`() {
        fillNumbered()
        open()
        val read = server.log.count { it.endsWith("/messages") }
        openFind()
        find("글 260")
        waitFor("찾은 글") { "글 260" in shown() }
        press("글 260")
        waitForChat()
        assertEquals(260, numbered().first().first)
        assertEquals(read, server.log.count { it.endsWith("/messages") })
    }

    @Test
    fun `찾은 글은 새것부터 끝까지 이어 나온다`() {
        fillNumbered()
        open()
        openFind()
        find("글")
        fun found() = numbered(nodes().filter { node -> node.words().any { it == "나" || it == "오픈 피클" } })
        waitFor("찾은 글") { found().size > 5 }
        val seen = mutableSetOf<Int>()
        repeat(150) {
            if (0 in seen) return@repeat
            val visible = found().map { it.first }
            assertEquals("새것부터", (visible.first() downTo visible.last()).toList(), visible)
            seen += visible
            scroll(900f)
        }
        assertEquals("빠진 글", emptySet<Int>(), (0..299).toSet() - seen)
    }

    private fun pickDate(day: LocalDate) {
        press("날짜로 가기")
        val dialog = ShadowDialog.getLatestDialog() as DatePickerDialog
        dialog.updateDate(day.year, day.monthValue - 1, day.dayOfMonth)
        dialog.getButton(DialogInterface.BUTTON_POSITIVE).performClick()
    }

    @Test
    fun `날짜로 가면 그날의 첫 글이 날짜와 함께 보인다`() {
        fillNumbered(every = 6 * 3_600)
        val days = (0..299).map { server.at("m$it").atZone(ZoneId.systemDefault()).toLocalDate() }
        val first = (80..90).first { days[it] != days[it - 1] }
        open()
        openFind()
        pickDate(days[first])
        waitForChat()
        assertEquals(first, numbered().first().first)
        val label = dayLabel(days[first], LocalDate.now())
        assertTrue(shown().toString(), nodes().any { label in it.words() && it.boundsInRoot.height >= it.size.height - 1 })
    }

    @Test
    fun `가려는 날부터 글이 없으면 알리고 채팅은 그대로 최근 글을 따라간다`() {
        fillNumbered(every = 86_400 * 2)
        open()
        openFind()
        pickDate(LocalDate.now())
        waitFor("안내") { "그날부터 지금까지 나눈 글이 없습니다." in shown() }
        press("대화로 돌아가기")
        waitForChat()
        server.answer("t9", "글 300")
        waitFor("새 답") { numbered().any { it.first == 300 } }
    }

    @Test
    fun `주고받은 파일을 누르면 그 글로 간다`() {
        fillNumbered()
        server.file = """{"message_id":"m60","sent_at":"${server.at("m60")}","file":{"id":"f1","name":"계약서.pdf","mime":"application/pdf","size":10,"kind":"pdf"}}"""
        open()
        openFind()
        press("파일")
        waitFor("파일") { "계약서.pdf" in shown() }
        press("계약서.pdf")
        waitForChat()
        assertEquals(60, numbered().first().first)
    }

    @Test
    fun `옛 글을 읽다가 사이에 있는 답의 알림을 눌러도 그 답으로 간다`() {
        fillNumbered()
        goToOld(60)
        openTask = "g120"
        waitFor("알림의 답") { openTask == null }
        frames(60)
        assertEquals(241, numbered().first().first)
        assertPasses(241..299, to = 299, by = 900f)
    }

    @Test
    fun `찾는 동안 승인을 기다리면 알리고 누르면 카드가 보인다`() {
        fillNumbered()
        open()
        openFind()
        server.ask("메일")
        waitFor("승인 안내") { "승인을 기다리는 일이 있습니다" in shown() }
        press("승인을 기다리는 일이 있습니다")
        waitFor("승인 카드") { "대화로 돌아가기" !in shown() && "메일 하기" in shown() }
    }

    @Test
    fun `승인 카드를 두고 옛 글로 갔다가 찾기에서 승인 안내를 누르면 카드로 돌아간다`() {
        fillNumbered()
        open()
        server.ask("메일")
        waitFor("승인 카드") { "메일 하기" in shown() }
        openFind()
        find("글 60")
        waitFor("찾은 글") { "글 60" in shown() }
        press("글 60")
        waitForChat()
        assertEquals(60, numbered().first().first)
        openFind()
        press("승인을 기다리는 일이 있습니다")
        waitFor("찾기를 닫음") { "대화로 돌아가기" !in shown() }
        frames(30)
        assertCard("메일")
    }

    @Test
    fun `찾는 동안 직접 확인을 기다리면 알리고 누르면 카드가 보인다`() {
        fillNumbered()
        open()
        openFind()
        server.handOver()
        waitFor("직접 확인 안내") { "직접 확인을 기다리는 일이 있습니다" in shown() }
        press("직접 확인을 기다리는 일이 있습니다")
        waitFor("직접 확인 카드") { "대화로 돌아가기" !in shown() && "직접 하기" in shown() }
    }

    @Test
    fun `찾는 동안 로그인 카드가 오면 알리고 누르면 카드가 보인다`() {
        fillNumbered()
        open()
        openFind()
        server.askLogin()
        waitFor("로그인 안내") { "로그인을 기다리는 일이 있습니다" in shown() }
        press("로그인을 기다리는 일이 있습니다")
        waitFor("로그인 카드") { "대화로 돌아가기" !in shown() && "로그인 적기" in shown() }
    }

    /** 찾은 옛 글을 눌렀고, 서버는 아직 그 자리를 보내지 않았다. */
    private fun pressOldWithSlowResponse() {
        fillNumbered()
        open()
        openFind()
        find("글 60")
        waitFor("찾은 글") { "글 60" in shown() }
        server.holdFound()
        press("글 60")
        waitFor("옛 자리를 부름") { server.foundAsked }
    }

    @Test
    fun `옛 자리를 불러오는 사이 승인이 오면 옮기지 않고 그 카드를 보인다`() {
        pressOldWithSlowResponse()
        server.ask("메일")
        waitFor("승인 안내") { "승인을 기다리는 일이 있습니다" in shown() }
        server.releaseFound()
        waitFor("찾기를 닫음") { "대화로 돌아가기" !in shown() }
        frames(60)
        assertCard("메일")
        server.reject("메일")
        server.answer("t9", "글 300")
        waitFor("승인이 끝나면 다시 최근 글을 따라간다") { numbered().any { it.first == 300 } }
    }

    @Test
    fun `옛 자리를 불러오는 사이 직접 확인할 일이 오면 옮기지 않고 그 카드를 보인다`() {
        pressOldWithSlowResponse()
        server.handOver()
        waitFor("직접 확인 안내") { "직접 확인을 기다리는 일이 있습니다" in shown() }
        server.releaseFound()
        waitFor("찾기를 닫음") { "대화로 돌아가기" !in shown() }
        frames(60)
        assertTrue(shown().toString(), "직접 하기" in shown())
        assertEquals("최근 글에 머문다", 299, numbered().last().first)
        server.answer("t9", "글 300")
        waitFor("새 답을 따라간다") { numbered().any { it.first == 300 } }
    }

    @Test
    fun `옛 자리를 불러오는 사이 로그인 카드가 오면 옮기지 않고 그 카드를 보인다`() {
        pressOldWithSlowResponse()
        server.askLogin()
        waitFor("로그인 안내") { "로그인을 기다리는 일이 있습니다" in shown() }
        server.releaseFound()
        waitFor("찾기를 닫음") { "대화로 돌아가기" !in shown() }
        frames(60)
        assertTrue(shown().toString(), "로그인 적기" in shown())
        assertEquals("최근 글에 머문다", 299, numbered().last().first)
    }

    @Test
    fun `날짜를 고르던 중 직접 확인 알림을 누르면 날짜 창을 닫고 넘겨받은 화면을 연다`() {
        fillNumbered()
        server.handOver()
        open()
        waitFor("직접 확인 카드") { "직접 하기" in shown() }
        openFind()
        press("날짜로 가기")
        val dialog = ShadowDialog.getLatestDialog()
        assertTrue(dialog.isShowing)
        openHandover = "h1"
        waitFor("넘겨받은 화면") { openHandover == null && "찾을 말" !in shown() && "대화로 돌아가기" in shown() }
        frames(30)
        assertTrue("날짜 창이 넘겨받은 화면을 가린다", !dialog.isShowing)
    }

    @Test
    fun `찾기 화면에서 답 알림을 누르면 날짜 고르기까지 닫고 최근의 답으로 간다`() {
        fillNumbered()
        goToOld(60)
        openFind()
        find("글 7")
        waitFor("찾은 글") { "글 7" in shown() }
        find("")
        waitFor("날짜로 가기") { "날짜로 가기" in shown() }
        press("날짜로 가기")
        val dialog = ShadowDialog.getLatestDialog()
        assertTrue(dialog.isShowing)
        openTask = "g149"
        waitFor("알림의 답") { "대화로 돌아가기" !in shown() && openTask == null }
        frames(60)
        assertEquals("최근의 답에 머문다", 299, numbered().last().first)
        assertTrue("날짜 고르기도 닫는다", !dialog.isShowing)
    }

    @Test
    fun `옛 글을 찾던 중에 승인 알림을 누르면 찾기를 닫고 그 카드를 보인다`() {
        fillNumbered()
        goToOld(60)
        openFind()
        find("글 7")
        server.ask("메일")
        waitFor("승인 안내") { "승인을 기다리는 일이 있습니다" in shown() }
        tapped = "apr-메일"
        waitFor("승인 처리") { tapped == null && "대화로 돌아가기" !in shown() }
        frames(30)
        assertCard("메일")
    }

    @Test
    fun `찾기가 없는 서버면 업데이트하라고 알린다`() {
        fillNumbered()
        server.canFind = false
        open()
        openFind()
        waitFor("안내") { FIND_OLD_SERVER in shown() }
        assertTrue(shown().toString(), "날짜로 가기" !in shown())
        find("글")
        waitFor("찾을 때의 안내") { FIND_OLD_SERVER in shown() }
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

    private val emptyChat = "메시지를 입력해 대화를 시작하세요."

    @Test
    fun `대화를 모두 지우면 보이던 글이 없어지고, 이어서 보낸 말에는 답이 온다`() {
        server.fill(120) { "글 $it" to "g${it / 2}" }
        open()
        waitFor("지난 글") { "글 119" in shown() }
        server.clear()
        waitFor("빈 채팅") { emptyChat in shown() }
        assertTrue("실시간 연결됨" in shown())
        send("새로 시작하자")
        accepted()
        server.answer("t1", "네, 새로 시작합니다.")
        waitFor("답") { "네, 새로 시작합니다." in shown() }
        frames(60)
        assertEquals(emptyList<String>(), shown().filter { it.startsWith("글 ") || "앞의 대화" in it })
    }

    @Test
    fun `대화를 모두 지운 뒤 서버의 글을 다시 읽지 못해도 지운 글은 바로 없어진다`() {
        server.fill(120) { "글 $it" to "g${it / 2}" }
        open()
        waitFor("지난 글") { "글 119" in shown() }
        server.refuseTasks(100, "/conversations/c/messages")
        server.clear()
        waitFor("다시 읽지 못함") { shown().any { "실시간 연결됨 · " in it } || server.log.count { it.endsWith("/messages") } > 1 }
        frames(60)
        assertEquals(emptyList<String>(), shown().filter { it.startsWith("글 ") || "앞의 대화" in it })
    }

    @Test
    fun `연결이 끊긴 사이 대화를 지웠어도 다시 연결되면 지운 글이 남지 않는다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        open()
        waitFor("지난 글") { "글 7" in shown() }
        server.clear(told = false)
        server.disconnect()
        waitFor("빈 채팅") { emptyChat in shown() }
    }

    @Test
    fun `연결이 끊긴 사이 지우고 새로 쓴 글이 있으면 그 글만 보인다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        open()
        waitFor("지난 글") { "글 7" in shown() }
        server.clear(told = false)
        server.ask("t9", "다른 기기에서 쓴 글", "completed")
        server.disconnect()
        waitFor("새 글") { "다른 기기에서 쓴 글" in shown() }
        assertEquals(emptyList<String>(), shown().filter { it.startsWith("글 ") })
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
        frames(10, draw = false)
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
    private fun answerInView() = nodes()
        .filter { node -> node.boundsInRoot.height > 0 && node.words().any { it.startsWith("표를 찾았습니다.") } }
        .any { it.positionInRoot.y >= it.boundsInRoot.top - 1 }

    private fun assertAnswer() {
        waitFor("알림 처리") { openTask == null }
        frames(60)
        assertTrue("답의 첫 줄이 보인다: ${shown().map { it.take(20) }}", answerInView())
    }

    /** 손가락으로 목록을 [distance] 만큼 끌어 내린다. */
    private fun drag(distance: Float) {
        val view = activity.get().window.decorView
        val start = SystemClock.uptimeMillis()
        fun touch(action: Int, moved: Float) = MotionEvent
            .obtain(start, SystemClock.uptimeMillis(), action, view.width / 2f, view.height / 3f + moved, 0)
            .let { event -> view.dispatchTouchEvent(event).also { event.recycle() } }
        touch(MotionEvent.ACTION_DOWN, 0f)
        repeat(10) {
            frames(1)
            touch(MotionEvent.ACTION_MOVE, distance * (it + 1) / 10)
        }
        // 떼기 전에 멈춰 있어 놓은 뒤에 더 흐르지 않는다.
        frames(20)
        touch(MotionEvent.ACTION_UP, distance)
        frames(30)
    }

    /**
     * 카드가 보이는 채로 답 알림이 처리되는 동안 목록을 쉬지 않고 바꾼다. 못 본 글을 읽은 뒤 스무 번은 화면을 그리지 않아,
     * 답으로 옮기고 나서 그리기 전에 목록이 여러 번 바뀐다.
     */
    private fun changeWhileGoing(change: () -> Unit) {
        assertCard("메일")
        assertTrue("아직 옮기지 않았다", openTask != null)
        server.releaseRecent()
        repeat(40) {
            change()
            frames(1, draw = it >= 20)
        }
        assertAnswer()
    }

    @Test
    fun `앱이 뒤에 있는 동안 답과 승인이 오고 답 알림을 눌러 열면, 글이 계속 와도 카드가 아니라 답으로 간다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        open()
        frames(20)
        away {
            whileAway { server.answer("t9", found) }
            whileAway { server.ask("메일") }
            server.holdRecent()
            openTask = "t9"
        }
        changeWhileGoing { server.write("t8", "글 ") }
    }

    @Test
    fun `승인 카드를 보다가 답 알림을 누르면, 하던 일의 진행이 계속 바뀌어도 답으로 간다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        open()
        server.answer("t9", found)
        server.ask("메일")
        waitFor("카드") { "메일 하기" in shown() }
        frames(60)
        server.holdRecent()
        openTask = "t9"
        frames(20)
        var step = 0
        changeWhileGoing { server.step("t8", "찾는 중 ${step++}") }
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
    fun `승인 목록이 늦으면 답으로 먼저 가고, 그사이 손으로 옮긴 자리는 목록이 와도 그대로 둔다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.holdApprovals()
        openTask = "t9"
        open(wait = false)
        waitFor("승인 목록이 오기 전에 답으로 감") { answerInView() }
        drag(400f)
        // 연결되면 위의 연결 상태 줄이 사라져 목록 전체가 올라가므로, 목록 안의 자리를 견준다.
        fun place() = nodes().single { SemanticsProperties.VerticalScrollAxisRange in it.config }.boundsInRoot.top
            .let { list -> tops("글 7").map { it - list } }
        val held = place()
        assertTrue("손으로 옮겼다: ${shown().map { it.take(20) }}", held.isNotEmpty())
        server.releaseApprovals()
        waitFor("연결") { "실시간 연결됨" in shown() }
        waitFor("알림 처리") { openTask == null }
        frames(60)
        assertEquals(held, place())
    }

    @Test
    fun `승인 목록이 늦는 사이 옛 글을 찾아갔으면 목록이 와도 답으로 되돌아가지 않는다`() {
        fillNumbered()
        server.answer("t9", found)
        server.ask("메일")
        server.holdApprovals()
        openTask = "t9"
        open(wait = false)
        waitFor("승인 목록이 오기 전에 답으로 감") { answerInView() }
        openFind()
        find("글 60")
        waitFor("찾은 글") { "글 60" in shown() }
        press("글 60")
        waitForChat()
        server.releaseApprovals()
        waitFor("알림 처리") { openTask == null }
        frames(60)
        assertFalse(shown().toString(), answerInView())
    }

    @Test
    fun `순서 글 0 승인 0`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 0) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 1`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 1) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 2`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 2) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 3`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 3) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 4`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 4) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 5`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 5) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 6`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 6) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 7`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 7) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 8`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 8) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 9`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 9) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 10`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 10) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 11`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 11) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 12`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 12) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 13`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 13) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 14`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 14) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 15`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 15) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 16`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 16) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 17`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 17) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 18`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 18) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 19`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 19) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 20`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 20) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 21`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 21) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 22`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 22) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 23`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 23) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 24`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 24) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 25`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 25) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 26`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 26) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 27`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 27) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 28`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 28) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 29`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 29) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 30`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 30) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 0 승인 31`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 0) server.releaseRecent()
            if (it == 31) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 0`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 0) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 1`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 1) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 2`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 2) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 3`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 3) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 4`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 4) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 5`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 5) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 6`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 6) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 7`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 7) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 8`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 8) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 9`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 9) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 10`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 10) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 11`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 11) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 12`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 12) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 13`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 13) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 14`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 14) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 15`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 15) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 16`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 16) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 17`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 17) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 18`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 18) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 19`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 19) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 20`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 20) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 21`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 21) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 22`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 22) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 23`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 23) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 24`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 24) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 25`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 25) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 26`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 26) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 27`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 27) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 28`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 28) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 29`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 29) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 30`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 30) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 3 승인 31`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 3) server.releaseRecent()
            if (it == 31) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 0`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 0) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 1`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 1) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 2`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 2) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 3`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 3) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 4`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 4) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 5`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 5) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 6`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 6) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 7`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 7) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 8`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 8) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 9`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 9) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 10`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 10) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 11`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 11) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 12`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 12) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 13`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 13) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 14`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 14) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 15`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 15) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 16`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 16) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 17`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 17) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 18`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 18) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 19`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 19) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 20`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 20) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 21`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 21) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 22`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 22) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 23`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 23) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 24`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 24) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 25`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 25) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 26`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 26) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 27`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 27) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 28`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 28) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 29`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 29) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 30`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 30) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 6 승인 31`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 6) server.releaseRecent()
            if (it == 31) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 0`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 0) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 1`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 1) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 2`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 2) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 3`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 3) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 4`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 4) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 5`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 5) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 6`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 6) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 7`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 7) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 8`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 8) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 9`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 9) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 10`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 10) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 11`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 11) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 12`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 12) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 13`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 13) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 14`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 14) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 15`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 15) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 16`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 16) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 17`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 17) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 18`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 18) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 19`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 19) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 20`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 20) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 21`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 21) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 22`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 22) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 23`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 23) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 24`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 24) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 25`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 25) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 26`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 26) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 27`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 27) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 28`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 28) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 29`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 29) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 30`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 30) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `순서 글 12 승인 31`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        server.holdRecent()
        openTask = "t9"
        open(wait = false)
        repeat(40) {
            if (it == 12) server.releaseRecent()
            if (it == 31) server.releaseApprovals()
            frames(1)
            Thread.sleep(3)
        }
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    @Test
    fun `승인 목록을 읽지 못해도 답 알림을 누르면 답으로 간다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        openTask = "t9"
        open(wait = false)
        assertAnswer()
        assertTrue(shown().toString(), shown().any { "승인 목록 확인 실패" in it })
    }

    /** 연결 상태 줄이 사라지면 목록 전체가 올라가므로, 목록 안의 자리로 견준다. */
    private fun placeOf(label: String): List<Float> {
        val list = nodes().single { SemanticsProperties.VerticalScrollAxisRange in it.config }.boundsInRoot.top
        return tops(label).map { it - list }
    }

    /**
     * 글 예순 개와 기다리는 카드가 있는 채팅을 켠다. 글과 승인 목록이 거의 함께 와, 다 올 때까지 화면을 그리지 못한다.
     * [first] 가 먼저 오고, 비어 있으면 둘을 한꺼번에 보낸다.
     */
    private fun openWaiting(first: String?) {
        server.fill(60) { "지난 글 $it" to "g${it / 2}" }
        server.ask("메일")
        if (first != "메일 하기") server.holdApprovals()
        if (first != "지난 글 11") server.holdRecent()
        open(wait = false)
        fun undrawn(what: String, condition: () -> Boolean) {
            val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
            while (!condition()) {
                assertTrue("$what: ${shown()} ${server.log}", System.nanoTime() < until)
                frames(1, draw = false)
            }
        }
        undrawn("둘 다 물음") { "GET /approvals" in server.log && "GET /conversations/c/messages" in server.log }
        if (first != null) undrawn("먼저 온 것") { first in shown() }
        server.releaseApprovals()
        server.releaseRecent()
        undrawn("연결") { "실시간 연결됨" in shown() }
        frames(60)
    }

    @Test
    fun `껐다 켤 때 승인 카드가 글보다 바로 먼저 와도 카드가 보인다`() {
        openWaiting(first = "메일 하기")
        assertCard("메일")
    }

    @Test
    fun `껐다 켤 때 옛 글을 스치지 않고 바로 카드를 보인다`() {
        openWaiting(first = "메일 하기")
        assertCard("메일")
        assertFalse("맨 위가 한 번이라도 보였으면 앞의 글을 더 불러온다", server.olderAsked)
    }

    @Test
    fun `껐다 켤 때 글이 승인 카드보다 바로 먼저 와도 카드가 보인다`() {
        openWaiting(first = "지난 글 11")
        assertCard("메일")
    }

    @Test
    fun `껐다 켤 때 글과 승인 카드가 한꺼번에 와도 카드가 보인다`() {
        openWaiting(first = null)
        assertCard("메일")
    }

    @Test
    fun `껐다 켠 뒤 손으로 옮긴 자리는 글이 더 와도 그대로 둔다`() {
        openWaiting(first = "메일 하기")
        assertCard("메일")
        drag(1200f)
        val held = placeOf("지난 글 50")
        assertTrue("손으로 옮겼다: ${shown().map { it.take(20) }}", held.isNotEmpty() && "승인" !in shown())
        server.answer("t9", "새로 온 답")
        frames(60)
        assertEquals(held, placeOf("지난 글 50"))
    }

    @Test
    fun `답을 본 뒤 연결이 끊긴 사이 손으로 옮긴 자리는 다시 연결돼도 그대로 둔다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.holdApprovals()
        openTask = "t9"
        open(wait = false)
        waitFor("먼저 답으로 감") { answerInView() }
        // 다시 연결돼도 글을 읽지 못한 채로 두어, 손으로 옮긴 다음에 맞추게 한다.
        server.holdRecent()
        server.disconnect()
        // 앱은 승인 목록을 다 읽은 뒤에야 끊긴 것을 안다.
        frames(10)
        server.releaseApprovals()
        waitFor("끊김") { shown().any { it.startsWith("연결 끊김") } }
        drag(400f)
        val held = placeOf("글 7")
        assertTrue("손으로 옮겼다: ${shown().map { it.take(20) }}", held.isNotEmpty())
        server.releaseRecent()
        waitFor("연결") { "실시간 연결됨" in shown() }
        waitFor("알림 처리") { openTask == null }
        frames(60)
        assertEquals(held, placeOf("글 7"))
    }

    @Test
    fun `답을 보고 바로 말을 보냈으면 늦은 카드가 와도 답으로 되돌아가지 않는다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.ask("메일")
        server.holdApprovals()
        openTask = "t9"
        open(wait = false)
        waitFor("먼저 답으로 감") { answerInView() }
        frames(20)
        send("고마워")
        frames(60)
        server.releaseApprovals()
        waitFor("연결") { "실시간 연결됨" in shown() }
        waitFor("알림 처리") { openTask == null }
        frames(60)
        assertFalse("답으로 되돌아갔다", answerInView())
    }

    @Test
    fun `답을 보고 보내지 못한 말을 다시 보냈으면 늦은 카드가 와도 답으로 되돌아가지 않는다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        open()
        server.answer("t9", found)
        server.refuseTasks(1, "/chat/messages")
        nodes().firstNotNullOf { it.config.getOrNull(SemanticsActions.SetText) }.action!!(AnnotatedString("고마워"))
        frames(3)
        press("전송")
        waitFor("보내지 못함") { "재시도" in shown() }
        server.ask("메일")
        server.holdApprovals()
        server.loseEvents()
        server.disconnect()
        waitFor("다시 연결") { server.log.count { it == "GET /approvals" } == 2 }
        openTask = "t9"
        waitFor("먼저 답으로 감") { answerInView() }
        frames(20)
        press("재시도")
        frames(60)
        server.releaseApprovals()
        waitFor("연결") { "실시간 연결됨" in shown() }
        waitFor("알림 처리") { openTask == null }
        frames(60)
        assertFalse("답으로 되돌아갔다", answerInView())
    }

    @Test
    fun `답을 본 뒤 승인 알림을 누르면 늦게 온 그 카드로 가고 답으로 되돌아가지 않는다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.ask("메일")
        server.ask("일정")
        server.holdApprovals()
        openTask = "t9"
        open(wait = false)
        waitFor("먼저 답으로 감") { answerInView() }
        frames(20)
        openTask = null
        tapped = "apr-일정"
        frames(20)
        server.releaseApprovals()
        waitFor("연결") { "실시간 연결됨" in shown() }
        waitFor("알림 처리") { tapped == null }
        frames(60)
        assertCard("일정")
    }

    @Test
    fun `승인 카드가 없으면 목록이 늦게 와도 긴 답의 첫 줄에 머문다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.holdApprovals()
        openTask = "t9"
        open(wait = false)
        waitFor("먼저 답으로 감") { answerInView() }
        frames(60)
        server.releaseApprovals()
        waitFor("연결") { "실시간 연결됨" in shown() }
        assertAnswer()
    }

    @Test
    fun `답으로 간 뒤에 승인 목록을 읽지 못한 것을 알아도 긴 답의 첫 줄에 머문다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", found)
        server.refuseTasks(100, "/approvals")
        server.holdApprovals()
        openTask = "t9"
        open(wait = false)
        waitFor("먼저 답으로 감") { answerInView() }
        frames(60)
        server.releaseApprovals()
        waitFor("읽지 못함") { shown().any { "승인 목록 확인 실패" in it } }
        assertAnswer()
    }

    @Test
    fun `답 알림으로 간 짧은 답이 끝까지 보이면 그 뒤에 온 답을 따라간다`() {
        server.fill(8) { "글 $it" to "g${it / 2}" }
        server.answer("t9", "짧은 답")
        openTask = "t9"
        open()
        waitFor("알림 처리") { openTask == null }
        frames(60)
        repeat(40) {
            server.answer("n$it", "새 소식 $it")
            waitFor("새 소식 $it 이 보인다") { tops("새 소식 $it").isNotEmpty() }
        }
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

    private fun sentences(numbers: IntRange) = numbers.joinToString(" ") { "${it}번째 문장입니다." }

    private fun answers() = shown().filter { "번째 문장입니다." in it }.map { it.trim() }

    /** 셋째 문장까지 보일 때 [reopen] 을 한다. 그사이 서버는 두 문장을 더 쓰고, 다시 이은 뒤 끝까지 쓴다. */
    private fun assertNothingMissing(reopen: (meanwhile: () -> Unit) -> Unit) {
        server.fill(4) { "지난 글 $it" to "g${it / 2}" }
        server.ask("t9", "길게 써 줘", "running")
        open()
        server.write("t9", sentences(1..3))
        waitFor("셋째 문장") { answers() == listOf(sentences(1..3)) }
        reopen { server.write("t9", " " + sentences(4..5)) }
        waitFor("다시 연결") { "실시간 연결됨" in shown() }
        server.write("t9", " " + sentences(6..6))
        waitFor("여섯째 문장") { answers().any { "6번째" in it } }
        assertEquals("쓰는 중", listOf(sentences(1..6)), answers())
        assertTrue(shown().toString(), "답 멈추기" in shown())
        server.answer("t9", sentences(1..14))
        waitFor("다 씀") { answers().any { "14번째" in it } }
        frames(40)
        assertEquals("다 쓴 뒤", listOf(sentences(1..14)), answers())
    }

    @Test
    fun `답을 쓰는 중에 앱을 껐다 켜도 첫 문장부터 보인다`() = assertNothingMissing { meanwhile ->
        server.disconnect()
        activity.get().setContent {}
        frames(10, draw = false)
        meanwhile()
        open()
    }

    @Test
    fun `답을 쓰는 중에 어두운 화면으로 바꿔도 첫 문장부터 보인다`() = assertNothingMissing { meanwhile ->
        val light = activity.get()
        val dark = Configuration(light.resources.configuration).apply {
            uiMode = uiMode and Configuration.UI_MODE_NIGHT_MASK.inv() or Configuration.UI_MODE_NIGHT_YES
        }
        server.disconnect()
        activity.configurationChange(dark).visible()
        assertTrue("화면을 다시 만든다", activity.get() !== light)
        assertTrue("어두운 화면이다", activity.get().resources.configuration.isNightModeActive)
        frames(10, draw = false)
        meanwhile()
        open()
    }

    @Test
    fun `답을 쓰는 중에 홈에 갔다 와도 첫 문장부터 보인다`() = assertNothingMissing { meanwhile ->
        away { whileAway(meanwhile) }
        assertEquals("연결은 그대로다", 1, server.connections)
    }

    @Test
    fun `답을 쓰는 중에 연결이 끊겼다 이어져도 첫 문장부터 보인다`() = assertNothingMissing { meanwhile ->
        server.disconnect()
        meanwhile()
        waitFor("둘째 연결") { server.connections == 2 }
    }

    @Test
    fun `끊긴 사이 다 쓴 답을 쓰다 만 글로 덮지 않는다`() {
        server.ask("t9", "길게 써 줘", "running")
        open()
        server.write("t9", sentences(1..3))
        waitFor("셋째 문장") { answers() == listOf(sentences(1..3)) }
        server.disconnect()
        server.answer("t9", sentences(1..14))
        waitFor("다시 연결") { server.connections == 2 && "실시간 연결됨" in shown() }
        frames(40)
        assertEquals(listOf(sentences(1..14)), answers())
    }

    @Test
    fun `막히는 로그인은 카드와 넘겨받은 화면에 보이고 막힌 뒤에는 다른 길로 바뀐다`() {
        server.handOver("구글 로그인은 막힙니다")
        open()
        waitFor("직접 확인 카드") { "직접 하기" in shown() }
        assertEquals(1, shown().count { it == "구글 로그인은 막힙니다" })
        press("직접 하기")
        waitFor("넘겨받은 화면") { "대화로 돌아가기" in shown() }
        assertEquals("카드와 화면", 2, shown().count { it == "구글 로그인은 막힙니다" })
        server.changeNote("비밀번호로 로그인하세요")
        waitFor("다른 길") { shown().count { it == "비밀번호로 로그인하세요" } == 2 }
        assertTrue(shown().toString(), "구글 로그인은 막힙니다" !in shown() && "대화로 돌아가기" in shown())
    }
}

/** 장면을 뽑는 데 오래 걸리는 영상. [hold] 로 정한 장면에서 [release] 할 때까지 멈춘다. */
@Implements(MediaMetadataRetriever::class)
class HeldRetriever : ShadowMediaMetadataRetriever() {
    private var scene = 0

    @Implementation
    override fun getScaledFrameAtTime(time: Long, option: Int, width: Int, height: Int): Bitmap {
        taken.incrementAndGet()
        scene += 1
        if (scene >= held) gate.await(20, TimeUnit.SECONDS)
        return Bitmap.createBitmap(64, 36, Bitmap.Config.ARGB_8888)
    }

    companion object {
        val taken = AtomicInteger()
        @Volatile private var held = 0
        @Volatile private var gate = CountDownLatch(1)

        fun hold(scene: Int) {
            taken.set(0)
            held = scene
            gate = CountDownLatch(1)
        }

        fun release() = gate.countDown()
    }
}

/** 채팅 화면이 쓰는 만큼만 답하는 서버. 태스크 id 는 보낸 순서대로 t1, t2 다. 지난 글은 [PAGE] 개씩 준다. */
private class ChatServer {
    private class Saved(val id: String, val role: String, val text: String, val task: String, val at: Instant = Instant.now(), val files: String = "") {
        @Volatile var answeredBy: String? = null
        fun json() = """{"id":"$id","conversation_id":"c","role":"$role","text":"$text","task_id":"$task","created_at":"$at","attachments":[$files],"answered_by_task_id":${answeredBy?.let { "\"$it\"" }}}"""
    }

    private val socket = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))
    private val saved = CopyOnWriteArrayList<Saved>()
    private val approvals = CopyOnWriteArrayList<String>()
    @Volatile private var handovers = ""
    @Volatile private var logins = ""

    /** 앱이 연결하면서 그릴 수 있다고 알린 카드. */
    @Volatile private var appCards = ""
    private val status = ConcurrentHashMap<String, String>()
    /** 맡긴 일의 제목과 지금까지 한 일. */
    private val jobs = ConcurrentSkipListMap<String, Pair<String, List<String>>>()
    private val written = ConcurrentHashMap<String, String>()
    @Volatile private var live: Socket? = null
    @Volatile private var slow: CountDownLatch? = null
    @Volatile private var older: CountDownLatch? = null
    @Volatile private var found: CountDownLatch? = null
    @Volatile private var recent: CountDownLatch? = null
    @Volatile private var tasks: CountDownLatch? = null
    @Volatile private var cards: CountDownLatch? = null
    @Volatile private var silent = false
    @Volatile private var gone = false
    private val refusals = AtomicInteger()
    @Volatile private var refused = "/tasks/"
    @Volatile var olderAsked = false
        private set
    @Volatile var foundAsked = false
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
        releaseFound()
        releaseTasks()
        releaseApprovals()
        releaseRecent()
        socket.close()
        live?.close()
    }

    fun holdResponse() { slow = CountDownLatch(1) }
    fun releaseResponse() { slow?.countDown() }
    fun holdOlder() { older = CountDownLatch(1) }
    fun releaseOlder() { older?.countDown() }
    fun holdFound() { found = CountDownLatch(1) }
    fun releaseFound() { found?.countDown() }
    fun holdTasks() { tasks = CountDownLatch(1) }
    fun releaseTasks() { tasks?.countDown() }
    fun holdRecent() { recent = CountDownLatch(1) }
    fun releaseRecent() { recent?.countDown() }
    fun holdApprovals() { cards = CountDownLatch(1) }
    fun releaseApprovals() { cards?.countDown() }
    fun disconnect() { live?.close(); live = null }

    /** 묻고 답한 지난 글 [count] 개. [message] 는 몇 번째 글의 내용과 태스크다. */
    fun fill(count: Int, every: Long = 10, message: (Int) -> Pair<String, String>) = repeat(count) {
        val (text, task) = message(it)
        saved += Saved("m$it", if (it % 2 == 0) "user" else "assistant", text, task, Instant.now().minusSeconds(every * (count - it)))
    }

    fun at(id: String): Instant = saved.first { it.id == id }.at

    /** 주고받은 PDF 하나. 비어 있으면 없다. */
    @Volatile var file = ""
    /** 주고받은 영상 하나. 비어 있으면 없다. */
    @Volatile var video = ""
    /** 거짓이면 찾기와 파일 목록이 없던 서버다. */
    @Volatile var canFind = true


    /** 앱을 열기 전에 보낸 질문. */
    fun ask(task: String, text: String, state: String, files: String = "") {
        saved += Saved("q-$task", "user", text, task, files = files)
        status[task] = state
    }

    /** 대화를 모두 지운다. 채팅은 앱이 다시 열 때까지 없다. [told] 가 아니면 지웠다는 이벤트를 보내지 않는다. */
    fun clear(told: Boolean = true) {
        saved.clear()
        gone = true
        if (told) emit("conversation.deleted", """{"conversation_id":"c","messages":1,"files":0}""")
    }

    fun startJob(id: String, title: String, vararg steps: String, at: Instant = opened) {
        jobs[id] = title to steps.toList()
        jobAt[id] = at
        run(id)
    }

    /** 툴을 쓰기 시작한다. 맡긴 일은 따로 만든 대화에서 한다. */
    fun step(task: String, text: String) {
        jobs.computeIfPresent(task) { _, (title, steps) -> title to steps + text }
        val conversation = if (task in jobs) "work" else "c"
        emit("tool.started", """{"conversation_id":"$conversation","task_id":"$task","tool_name":"tool","text":"$text"}""")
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

    @Synchronized
    fun write(task: String, delta: String) {
        written.merge(task, delta, String::plus)
        emit("chat.delta", """{"conversation_id":"c","task_id":"$task","message_id":"a-$task","delta":"$delta"}""")
    }

    /** 서버는 새로 연결한 앱에, 쓰고 있는 답마다 여기까지의 글을 한 번 보낸다. */
    @Synchronized
    private fun greet(call: Socket) {
        live = call
        silent = false
        connections++
        emit("session.ready", "{}")
        written.filterKeys { !ended(it) }.forEach { (task, text) ->
            emit("chat.delta", """{"conversation_id":"c","task_id":"$task","message_id":"a-$task","delta":"$text","replace":true}""")
        }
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

    fun handOver(note: String = "") {
        handovers = """{"id":"h1","site":"example.com","reason":"로그인","status":"waiting","width":400,"height":800,"note":"$note","expires_at":"2099-01-01T00:00:00Z"}"""
        emit("browser.handover.requested", """{"handover":$handovers}""")
    }

    fun changeNote(note: String) {
        handovers = handovers.replace(Regex(""""note":"[^"]*""""), """"note":"$note"""")
        emit("browser.handover.updated", """{"handover":$handovers}""")
    }

    fun askLogin() {
        check(appCards == "login") { "서버는 그릴 수 있다고 알린 앱에만 로그인 카드를 띄운다: $appCards" }
        logins = """{"id":"l1","task_id":"t1","site":"example.com","host":"example.com","status":"waiting","expires_at":"2099-01-01T00:00:00Z"}"""
        emit("vault.login.requested", """{"login":$logins}""")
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
    private val jobAt = ConcurrentHashMap<String, Instant>()

    private fun taskJson(task: String): String {
        val job = jobs[task]
        val steps = job?.second.orEmpty().joinToString(",") { "\"$it\"" }
        return """{"id":"$task","kind":"${if (job == null) "chat" else "background"}","status":"${status[task]}","conversation_id":"c","title":"${job?.first}","steps":[$steps],"created_at":"${jobAt[task] ?: opened}"}"""
    }

    private fun ended(task: String) = status[task] in setOf("completed", "canceled", "failed")

    private fun unfinished() = jobs.keys.filterNot(::ended).joinToString(",", transform = ::taskJson)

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
        if (path == "/ws/chat") appCards = headers["x-app-cards"].orEmpty()
        if (path == "/ws/chat") return stream(call, headers.getValue("sec-websocket-key"))
        val body = String(input.readNBytes(headers["content-length"]?.toInt() ?: 0))
        if (path == "/conversations/main" || path == "/chat/messages") gone = false
        val missing = gone && path.startsWith("/conversations/") || !canFind && (path.endsWith("/search") || path.endsWith("/files"))
        val reply = when {
            path.startsWith(refused) && refusals.getAndDecrement() > 0 -> {
                if (path == "/approvals") cards?.await(30, TimeUnit.SECONDS)
                null
            }
            path == "/conversations/main" -> """{"id":"c","updated_at":"${Instant.now()}"}"""
            path == "/chat/messages" -> accept(body)
            path.endsWith("/messages") -> messages(
                target.substringAfter('?').split('&').associate { it.substringBefore('=') to URLDecoder.decode(it.substringAfter('='), "UTF-8") },
            )
            path.endsWith("/messages/search") -> search(body)
            path.endsWith("/files") -> """{"items":[${if ("kind=pdf" in target) file else if ("kind=video" in target) video else ""}]}"""
            "/scenes/" in path -> null
            path == "/files/video" -> VIDEO_FILE
            path == "/browser/handovers" -> """{"items":[$handovers]}"""
            path == "/vault/logins" -> """{"items":[$logins]}"""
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
            write("HTTP/1.1 ${if (refused) "500 Error" else if (missing) "404 Not Found" else "200 OK"}\r\nContent-Type: application/json\r\nContent-Length: ${answer.size}\r\nConnection: close\r\n\r\n".toByteArray() + answer)
            flush()
        }
        call.close()
    }

    private fun messages(query: Map<String, String>): String {
        val cursor = query["cursor"]
        if (cursor != null) {
            olderAsked = true
            older?.await(30, TimeUnit.SECONDS)
        } else {
            recent?.await(30, TimeUnit.SECONDS)
        }
        if ("from_message_id" in query) {
            foundAsked = true
            found?.await(30, TimeUnit.SECONDS)
        }
        val all = saved.toList()
        fun place(id: String) = all.indexOfFirst { it.id == id }
        val first = query["from_message_id"]?.let(::place)
            ?: query["since"]?.let { since -> all.count { it.at < Instant.parse(since) } }
        val end = if (first != null) minOf(all.size, first + PAGE) else cursor?.let(::place) ?: all.size
        val from = first ?: maxOf(0, end - PAGE)
        val next = if (from in 1 until end) "\"${all[from].id}\"" else null
        val newer = if (first != null && end < all.size) "\"${all[end].id}\"" else null
        return """{"items":[${all.subList(from, end).joinToString(",") { it.json() }}],"next_cursor":$next,"newer_cursor":$newer}"""
    }

    /** 찾는 말이 든 글을 새것부터 30개씩. */
    private fun search(body: String): String {
        fun field(name: String) = Regex("\"$name\":\"([^\"]*)\"").find(body)?.groupValues?.get(1)
        val text = field("text")!!
        val all = saved.filter { Regex("$text(?!\\d)").containsMatchIn(it.text) }.reversed()
        val from = field("cursor")?.let { id -> all.indexOfFirst { it.id == id } + 1 } ?: 0
        val page = all.drop(from).take(30)
        val next = if (from + page.size < all.size) "\"${page.last().id}\"" else null
        val items = page.joinToString(",") {
            """{"id":"${it.id}","role":"${it.role}","text":"${it.text}","created_at":"${it.at}","found":["$text"]}"""
        }
        return """{"items":[$items],"next_cursor":$next}"""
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
        greet(call)
        while (call.getInputStream().read() >= 0) Unit
    }
}
