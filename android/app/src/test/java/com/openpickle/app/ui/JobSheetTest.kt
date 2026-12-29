package com.openpickle.app.ui

import android.content.ComponentName
import androidx.activity.ComponentActivity
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.performSemanticsAction
import androidx.lifecycle.Lifecycle
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.time.Instant
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread
import kotlinx.coroutines.test.StandardTestDispatcher
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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

/** 맡긴 일 시트에서 하고 있는 일을 보고 멈추고, 끝난 일의 결과를 여는 일. */
@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@GraphicsMode(GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class JobSheetTest {
    /** 앱처럼 다른 스레드에서 온 답을 화면 스레드에서 받는다. 기본값이면 답이 온 스레드가 상태를 바꿔, 그리는 중에 온 답이 화면에 나오지 않는다. */
    private val compose = createAndroidComposeRule<ComponentActivity>(StandardTestDispatcher())

    /** 시험에서만 쓰는 빈 화면이다. 앱의 manifest 에 넣지 않으려고 여기서 알린다. */
    private val blankActivity = object : ExternalResource() {
        override fun before() {
            val app = RuntimeEnvironment.getApplication()
            shadowOf(app.packageManager).addActivityIfNotPresent(ComponentName(app, ComponentActivity::class.java))
        }
    }

    @get:Rule
    val chain: RuleChain = RuleChain.outerRule(blankActivity).around(compose)

    private data class Job(
        val id: String, val title: String, val status: String, val line: String? = null, val message: String? = null,
        val asks: Boolean = false, val undone: Boolean = false, val steps: List<String> = emptyList(), val at: Instant = Instant.now(),
    ) {
        private fun text(value: String?) = value?.let { "\"$it\"" }
        fun json() = """{"id":"$id","title":"$title","status":"$status","asks":$asks,"undone":$undone,"line":${text(line)},"steps":[${steps.joinToString { "\"$it\"" }}],"message_id":${text(message)},"created_at":"$at","updated_at":"$at"}"""
    }

    private val jobs = CopyOnWriteArrayList<Job>()
    private val stops = CopyOnWriteArrayList<String>()
    @Volatile private var reads = 0
    private val results = CopyOnWriteArrayList<String>()
    @Volatile private var listing = 200
    @Volatile private var stopping = 200
    private val socket = ServerSocket(0, 10, InetAddress.getByName("127.0.0.1"))

    /** 멈추라는 요청을 받으면 서버의 일이 바뀐다. */
    @Volatile private var onStop: (Job) -> Job = { it.copy(status = "canceled", message = "r-${it.id}") }

    private fun change(id: String, next: (Job) -> Job) = jobs.replaceAll { if (it.id == id) next(it) else it }

    private fun answer(method: String, path: List<String>): Pair<Int, String> {
        if (method == "GET") reads++
        if (method == "GET") return listing to """{"items":[${jobs.joinToString { it.json() }}]}"""
        val id = path[path.size - 2]
        stops += "$id ${path.last()}"
        if (stopping != 200) return stopping to "{}"
        change(id, onStop)
        return 200 to """{"id":"$id","status":"${jobs.first { it.id == id }.status}"}"""
    }

    private fun serve(call: Socket) {
        val lines = call.getInputStream().bufferedReader()
        val (method, path) = lines.readLine().split(' ')
        while (lines.readLine().isNotEmpty()) Unit
        val (code, text) = answer(method, path.split('/'))
        val body = text.toByteArray()
        call.getOutputStream().write("HTTP/1.1 $code OK\r\nContent-Length: ${body.size}\r\nConnection: close\r\n\r\n".toByteArray() + body)
    }

    private fun open(vararg given: Job) {
        jobs += given
        thread(isDaemon = true) { runCatching { while (true) socket.accept().use(::serve) } }
        val api = RuntimeApiClient("http://127.0.0.1:${socket.localPort}", "fixture-only")
        compose.setContent { OpenPickleTheme { JobSheet(api, { results += it }, {}, {}) } }
    }

    @After
    fun stop() = socket.close()

    private fun matcher(text: String): SemanticsMatcher = hasText(text, substring = true) or hasContentDescription(text, substring = true)

    private fun has(text: String) = compose.onAllNodes(matcher(text)).fetchSemanticsNodes().isNotEmpty()

    private fun waitFor(text: String) = compose.waitUntil("'$text'", 20_000) { has(text) }

    /** 끝난 일의 제목이 나올 때까지. 시트의 설명에도 같은 말이 있어 글 전체로 견준다. */
    private fun waitForEnded() = compose.waitUntil("끝난 일", 20_000) { compose.onAllNodes(hasText("끝난 일")).fetchSemanticsNodes().isNotEmpty() }

    private fun press(text: String) = compose.onNode(matcher(text) and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)

    /** 목록을 스스로 다시 읽을 때까지 기다린다. */
    private fun reread() = compose.mainClock.advanceTimeBy(5_100)

    private val doing = Job("j1", "청소기 비교", "running", steps = listOf("웹 검색", "페이지 읽기"))

    @Test
    fun `하고 있는 일은 펼쳐야 멈출 수 있고, 멈추면 끝난 일로 옮겨 간다`() {
        open(doing)
        waitFor("맡긴 일 청소기 비교, 지금 페이지 읽기")
        assertFalse("펼치기 전에는 멈추기가 없다", has("청소기 비교 멈추기"))
        press("맡긴 일 청소기 비교")
        waitFor("웹 검색")
        press("청소기 비교 멈추기")
        waitForEnded()
        assertEquals(listOf("j1 cancel"), stops)
        assertFalse(has("지금 하는 일"))
        press("청소기 비교")
        assertEquals(listOf("r-j1"), results)
    }

    @Test
    fun `승인받은 일을 하는 중이라 바로 멈추지 못하면 멈추는 중으로 보인다`() {
        onStop = { it }
        open(doing)
        waitFor("맡긴 일 청소기 비교")
        press("맡긴 일 청소기 비교")
        press("청소기 비교 멈추기")
        waitFor("멈추고 있습니다.")
        assertFalse(has("청소기 비교 멈추기"))
        change("j1") { it.copy(status = "canceled") }
        reread()
        waitForEnded()
    }

    @Test
    fun `앱을 나가 있는 동안에는 다시 읽지 않고, 돌아오면 이어서 읽는다`() {
        open(doing)
        waitFor("맡긴 일 청소기 비교")
        compose.activityRule.scenario.moveToState(Lifecycle.State.CREATED)
        compose.waitForIdle()
        val before = reads
        repeat(3) { reread() }
        Thread.sleep(300)
        assertEquals(before, reads)
        change("j1") { it.copy(status = "completed", line = "A 가 가볍습니다.") }
        compose.activityRule.scenario.moveToState(Lifecycle.State.RESUMED)
        compose.waitForIdle()
        reread()
        waitForEnded()
    }

    @Test
    fun `멈추지 못하면 알리고 다시 누를 수 있다`() {
        open(doing)
        waitFor("맡긴 일 청소기 비교")
        press("맡긴 일 청소기 비교")
        stopping = 409
        press("청소기 비교 멈추기")
        waitFor("멈추지 못했습니다. 다시 눌러 주세요.")
        stopping = 200
        press("청소기 비교 멈추기")
        waitForEnded()
        assertFalse(has("멈추지 못했습니다."))
        assertEquals(2, stops.size)
    }

    @Test
    fun `끝난 일은 어떻게 끝났는지 적고, 누르면 그 결과를 연다`() {
        open(
            Job("a", "숙소 찾기", "completed", "**강릉** 호텔이 가장 쌉니다.", "r-a"),
            Job("b", "여행 일정", "completed", "예산은 얼마까지인가요?", "r-b", asks = true),
            Job("c", "환율 정리", "failed", "사이트가 열리지 않았습니다", "r-c"),
            Job("d", "표 만들기", "canceled"),
            Job("e", "메일 보내기", "completed", "⚠️ 메일 보내기: 승인하지 않아 하지 않음", "r-e", undone = true),
        )
        waitFor("숙소 찾기")
        assertFalse(has("지금 하는 일"))
        for ((title, ending) in listOf("숙소 찾기" to "마침", "여행 일정" to "물어보고 멈춤", "환율 정리" to "끝내지 못함", "표 만들기" to "멈춤", "메일 보내기" to "못 한 일 있음")) {
            val told = compose.onAllNodes(hasText(ending, substring = true)).fetchSemanticsNodes().size
            assertTrue("$title: $ending", told > 0)
        }
        waitFor("강릉 호텔이 가장 쌉니다.")
        assertEquals("'마침' 은 숙소 찾기뿐이다", 1, compose.onAllNodes(hasText("마침", substring = true)).fetchSemanticsNodes().size)
        press("여행 일정")
        press("환율 정리")
        assertEquals(listOf("r-b", "r-c"), results)
        val stopped = compose.onAllNodes(hasText("표 만들기") and hasClickAction()).fetchSemanticsNodes()
        assertEquals("결과의 글이 없으면 누를 수 없다", 0, stopped.size)
    }

    @Test
    fun `열어 둔 사이 끝나면 스스로 옮겨 가고, 읽지 못하는 동안은 연결하는 중으로 보인다`() {
        open(doing, Job("j2", "먼저 끝난 일", "completed", "됐습니다", "r2"))
        waitFor("지금 페이지 읽기")
        listing = 503
        reread()
        waitFor("서버에 연결하고 있습니다.")
        assertTrue("읽어 둔 목록은 그대로다", has("먼저 끝난 일"))
        listing = 200
        change("j1") { it.copy(status = "completed", line = "가장 가벼운 것은 A 입니다.", message = "r1") }
        reread()
        waitFor("가장 가벼운 것은 A 입니다.")
        assertFalse(has("지금 하는 일"))
    }

    @Test
    fun `맡긴 일이 없으면 없다고 하고, 읽지 못했으면 없다고 하지 않는다`() {
        listing = 503
        open()
        waitFor("맡긴 일을 확인하지 못했습니다.")
        assertFalse(has("맡긴 일이 없습니다."))
        listing = 200
        press("새로고침")
        waitFor("맡긴 일이 없습니다.")
    }
}
