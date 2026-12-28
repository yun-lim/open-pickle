package com.openpickle.app.ui

import android.content.Context
import android.os.Looper
import android.view.ActionMode
import android.view.Menu
import android.view.View
import android.view.Window
import android.widget.Magnifier
import android.widget.PopupMenu
import androidx.activity.ComponentActivity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import com.openpickle.app.data.*
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.time.Instant
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.random.Random
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.*
import org.junit.*
import org.junit.Assert.*
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements

@Implements(Magnifier::class)
class QuietMagnifier {
    @Implementation fun show(x: Float, y: Float) {}
    @Implementation fun show(x: Float, y: Float, a: Float, b: Float) {}
    @Implementation fun update() {}
    @Implementation fun dismiss() {}
}

@OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@org.robolectric.annotation.GraphicsMode(org.robolectric.annotation.GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi", shadows = [QuietMagnifier::class])
class RevQuote {
    @OptIn(ExperimentalTestApi::class) @get:Rule val compose = createAndroidComposeRule<ComponentActivity>(if (System.getenv("REV_LOOSE") == "1") kotlinx.coroutines.test.UnconfinedTestDispatcher() else kotlinx.coroutines.test.StandardTestDispatcher())
    private val server = MockWebServer()

    private data class Msg(val id: String, val role: String, val text: String, val task: String?, val reply: String? = null, @Volatile var by: String? = null, val at: Instant = Instant.now())
    private data class Post(val text: String, val client: String, val reply: String?)
    private val msgs = CopyOnWriteArrayList<Msg>()
    private val posts = CopyOnWriteArrayList<Post>()
    private val tasks = java.util.concurrent.ConcurrentHashMap<String, String>()
    private val approvals = CopyOnWriteArrayList<String>()
    @Volatile private var socket: WebSocket? = null
    @Volatile private var down = false
    @Volatile private var holdOlder = CountDownLatch(0)
    @Volatile private var olderAsked = 0
    @Volatile private var hold = CountDownLatch(0)
    @Volatile private var failNext = 0
    @Volatile private var quietAccept = false
    @Volatile private var n = 0

    private fun q(s: String?) = s?.let { "\"$it\"" }
    private fun emit(type: String, data: String) { socket?.send("""{"type":"$type","ts":"${Instant.now()}","data":$data}""") }
    private fun json(m: Msg) = """{"id":"${m.id}","conversation_id":"c","role":"${m.role}","text":"${m.text}","task_id":${q(m.task)},"reply_to_message_id":${q(m.reply)},"answered_by_task_id":${q(m.by)},"created_at":"${m.at}"}"""
    private fun state(id: String, status: String, error: String? = null, kind: String = "chat") = """{"id":"$id","kind":"$kind","status":"$status","conversation_id":"c","error":${q(error)}}""".also { tasks[id] = it }
    private fun update(id: String, status: String, error: String? = null, kind: String = "chat") { val s = state(id, status, error, kind); emit("task.updated", """{"task":$s}""") }
    private fun step(id: String, text: String) = emit("tool.started", """{"conversation_id":"c","task_id":"$id","tool_name":"x","text":"$text"}""")
    private fun delta(id: String, text: String) = emit("chat.delta", """{"conversation_id":"c","task_id":"$id","message_id":"a-$id","delta":"$text"}""")
    private fun complete(id: String, text: String) { msgs += Msg("a-$id", "assistant", text, id); emit("chat.completed", """{"conversation_id":"c","task_id":"$id","message_id":"a-$id","text":"$text"}""") }
    private fun done(id: String, text: String) { complete(id, text); update(id, "completed") }
    private fun merge(id: String, into: String) {
        val m = msgs.first { it.role == "user" && it.task == id }; m.by = into; state(id, "completed")
        emit("chat.merged", """{"conversation_id":"c","task_id":"$id","message_id":"${m.id}","answered_by_task_id":"$into"}""")
    }
    private fun card(id: String, task: String, status: String = "pending") =
        """{"id":"$id","task_id":"$task","tool_name":"t","summary":"메일 보내기","risk":"high","arguments":{},"status":"$status","expires_at":"${Instant.now().plusSeconds(3000)}"}"""

    @Before fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.requestUrl!!.encodedPath
                fun ok(body: String, code: Int = 200) = MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body)
                return when {
                    path == "/ws/chat" -> if (down) MockResponse().setResponseCode(503) else MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                        override fun onOpen(webSocket: WebSocket, response: Response) { socket = webSocket; emit("session.ready", "{}") }
                    })
                    path.endsWith("/conversations/main") -> ok("""{"id":"c","updated_at":"${Instant.now()}"}""")
                    path.endsWith("/messages") && request.method == "GET" -> {
                        val cursor = request.requestUrl!!.queryParameter("cursor")?.toInt()
                        if (cursor != null) { olderAsked++; holdOlder.await() }
                        val end = cursor ?: msgs.size; val from = maxOf(0, end - 50)
                        ok("""{"items":[${msgs.subList(from, end).joinToString(",") { json(it) }}],"next_cursor":${if (from > 0) "\"$from\"" else "null"}}""")
                    }
                    path.endsWith("/approvals") -> ok("""{"items":[${approvals.joinToString(",")}]}""")
                    "/tasks/" in path -> tasks[path.substringAfterLast("/")]?.let { ok(it) } ?: ok("{}", 404)
                    path.endsWith("/chat/messages") -> {
                        val body = request.body.readUtf8()
                        fun field(name: String) = Regex("\"$name\":\"([^\"]*)\"").find(body)?.groupValues?.get(1)
                        val post = Post(field("text")!!, field("client_message_id")!!, field("reply_to_message_id")); posts += post
                        if (failNext > 0) { failNext--; return ok("{}", 503) }
                        val id = "t${++n}"; val m = Msg("q-$id", "user", post.text, id, post.reply); msgs += m; state(id, "queued")
                        if (!quietAccept) { emit("chat.accepted", """{"conversation_id":"c","task_id":"$id","message_id":"q-$id"}"""); update(id, "running") }
                        hold.await()
                        ok("""{"message_id":"q-$id","conversation_id":"c","run_id":"r","task_id":"$id","status":"queued","created_at":"${m.at}"}""", 202)
                    }
                    else -> ok("{}", 404)
                }
            }
        }
        server.start()
    }
    @After fun stop() { hold.countDown(); holdOlder.countDown(); runCatching { socket?.cancel() }; runCatching { server.shutdown() } }

    private fun frames(count: Int) = repeat(count) { compose.mainClock.advanceTimeByFrame(); shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS) }
    private fun rest(times: Int = 5) = repeat(times) { Thread.sleep(15); frames(5) }
    private fun until(what: String, check: () -> Boolean) { repeat(4000) { if (check()) return; Thread.sleep(3); frames(1) }; fail("오지 않음: $what / ${seen()}") }
    private fun all() = compose.onAllNodes(!isRoot(), useUnmergedTree = true).fetchSemanticsNodes()
    private fun words(node: SemanticsNode) = node.config.getOrNull(SemanticsProperties.ContentDescription)?.joinToString() ?: node.config.getOrNull(SemanticsProperties.Text)?.joinToString { it.text }
    private val chrome = setOf("파일 첨부", "오픈 피클에게 메시지", "받아쓰기", "전송", "실시간 연결됨", "서버 연결 설정", "Open Pickle", "Gemini")
    private fun seen() = all().mapNotNull(::words).filter { it !in chrome }
    private fun shown(text: String) = all().any { words(it)?.contains(text) == true }
    private fun times(text: String) = all().count { words(it) == text }
    private fun y(text: String) = all().firstOrNull { words(it)?.contains(text) == true }?.positionOnScreen?.y
    private fun say(text: String) = println("#### ${text.replace("\n", " ").take(700)}")
    private val ready = "답을 준비하고 있습니다"

    @androidx.compose.runtime.Composable private fun screen() {
        val url = server.url("/").toString()
        OpenPickleTheme { ChatScreen(androidx.compose.runtime.remember { RuntimeApiClient(url, "fixture-only") }, HandoverClient(ConnectionSettings(url, "fixture-only")), {}) }
    }
    private fun connected() { until("연결") { shown("실시간 연결됨") && all().any { it.config.contains(SemanticsActions.SetText) } }; rest(8) }
    private fun open() { compose.mainClock.autoAdvance = false; compose.setContent { screen() }; connected() }
    private fun type(text: String) {
        compose.onNode(hasSetTextAction()).performSemanticsAction(SemanticsActions.SetText) { it(androidx.compose.ui.text.AnnotatedString(text)) }
        until("전송 버튼") { compose.onAllNodes(hasContentDescription("전송") and isEnabled()).fetchSemanticsNodes().isNotEmpty() }
        compose.onNode(hasContentDescription("전송")).performSemanticsAction(SemanticsActions.OnClick)
    }
    private fun ask(text: String): String { val before = n; type(text); until("접수") { n > before }; rest(); return "t$n" }
    private fun cut() { down = true; socket!!.close(1001, null); until("끊김") { !shown("실시간 연결됨") } }
    private fun back() { val old = socket; down = false; until("다시 연결") { socket !== old && shown("실시간 연결됨") }; rest(8) }
    private fun reply(text: String) {
        val node = compose.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().first { it.config.contains(SemanticsActions.CustomActions) }
        compose.runOnUiThread { node.config[SemanticsActions.CustomActions].first { it.label == "답장" }.action() }; rest()
    }
    private fun list() = compose.onNode(hasScrollToIndexAction())

    @Test fun quoteTargets() {
        var at = Instant.now().minusSeconds(900); fun t() = at.also { at = at.plusSeconds(10) }
        msgs += Msg("q1", "user", "우산 챙길까", "x1", at = t()); msgs += Msg("j1", "assistant", "조사 결과입니다", "job1", at = t()); msgs += Msg("b1", "assistant", "아침 브리핑입니다", "sched1", at = t())
        msgs += Msg("a1", "assistant", "챙기세요", "x1", at = t()); msgs += Msg("p1", "user", "브리핑해 줘(예약)", null, at = t()); msgs += Msg("b2", "assistant", "예약 답", "sched2", at = t())
        listOf("x1", "job1", "sched1", "sched2").forEach { state(it, "completed") }
        open(); say("기록에서: ${seen()}")
        val t1 = ask("첫 질문"); update("job2", "running", kind = "background"); complete("job2", "뒤에서 끝난 일"); update("job2", "completed", kind = "background"); rest()
        say("질문 뒤에 맡긴 일이 끝남: ${seen().takeLast(5)}")
        done(t1, "첫 답"); rest(10); say("첫 답: ${seen().takeLast(6)}")
        val t2 = ask("둘째 질문"); val t3 = ask("셋째 질문"); update(t2, "failed", "까닭"); emit("error", """{"task_id":"$t2","code":"x","message":"까닭"}"""); rest(10)
        say("둘째는 실패: ${seen().takeLast(6)}"); done(t3, "셋째 답"); rest(10); say("셋째 답: ${seen().takeLast(7)}")
        emit("error", """{"task_id":null,"code":"x","message":"어느 일도 아닌 오류"}"""); val t4 = ask("넷째"); done(t4, "넷째 답"); rest(10); say("태스크 없는 오류 뒤: ${seen().takeLast(4)}")
        cut(); back(); say("다시 연결: ${seen().takeLast(12)}")
    }

    @Test fun olderPage() {
        var at = Instant.now().minusSeconds(90_000); fun t() = at.also { at = at.plusSeconds(10) }
        repeat(18) { msgs += Msg("o$it", if (it % 2 == 0) "user" else "assistant", "옛 글 $it", "old${it / 2}", at = t()) }
        msgs += Msg("qb", "user", "경계 질문", "tb", at = t()); msgs += Msg("jb", "assistant", "사이에 낀 결과", "job", at = t())
        msgs += Msg("ab", "assistant", "경계 답", "tb", at = t())
        repeat(49) { msgs += Msg("m$it", if (it % 2 == 0) "user" else "assistant", "새 글 $it", "new${it / 2}", at = t()) }
        holdOlder = CountDownLatch(1); open()
        until("맨 위") { list().performTouchInput { swipeDown(durationMillis = 80) }; frames(30); shown("경계 답") && olderAsked > 0 }; rest(10)
        val mark = listOf("경계 답", "새 글 0", "새 글 3", "새 글 8"); val before = mark.map(::y)
        say("앞의 글을 기다림: ${seen().take(5)} 자리 $before 인용 ${seen().count { it.startsWith("인용") }}")
        holdOlder.countDown(); until("앞의 글") { shown("사이에 낀 결과") || shown("인용: 경계 질문") || y("경계 답") != before[0] }; rest(10)
        say("앞의 글이 붙은 뒤: ${seen().take(6)} 자리 ${mark.map(::y)} 인용 ${seen().filter { it.startsWith("인용") }}")
    }

    @Test fun quoteTap() {
        for ((round, wait) in listOf(0, 4, 8, 12, 20, 40).withIndex()) {
            if (round == 0) {
                var at = Instant.now().minusSeconds(900_000); fun t() = at.also { at = at.plusSeconds(10) }
                repeat(400) { i ->
                    val k = i % 50
                    msgs += when (k) { 2 -> Msg("q$i", "user", "찾을 질문 $i", "f${i / 50}", at = t()); 14 -> Msg("a$i", "assistant", "먼 답 $i", "f${i / 50}", at = t()); else -> Msg("m$i", if (k % 2 == 0) "user" else "assistant", "글 $i", "g${i / 50}-${k / 2}", at = t()) }
                }
                open()
            }
            // 불러온 것의 맨 위 가까이에 질문이 있는 답까지 올린다.
            val block = 7 - round; val answer = "먼 답 ${block * 50 + 14}"; val question = "찾을 질문 ${block * 50 + 2}"
            holdOlder = CountDownLatch(1)
            var tries = 0; until(answer) { if (!shown(answer) && tries++ < 400) { list().performTouchInput { swipeDown(startY = height * 0.4f, endY = height * 0.55f, durationMillis = 200) }; frames(20) }; shown(answer) }
            rest(6)
            compose.onNode(hasContentDescription("인용: $question") and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)
            val asked = olderAsked; frames(wait); holdOlder.countDown(); rest(4); frames(120); rest(4)
            say("누르고 $wait 프레임 뒤 앞의 글이 옴(눌러서 부름 ${olderAsked - asked}): $question 의 자리 ${y(question)}, 화면 맨 위 ${seen().take(3)}")
        }
    }


    private inner class Menus {
        val open = mutableListOf<Menu>()
        fun titles() = open.map { shown -> (0 until shown.size()).map { shown.getItem(it).title.toString() } }
        fun choose(title: String) { val shown = open.last(); compose.runOnUiThread { shown.performIdentifierAction((0 until shown.size()).map(shown::getItem).first { it.title == title }.itemId, 0) }; rest() }
        init {
            compose.runOnUiThread {
                val window = compose.activity.window; val usual = window.callback
                window.callback = object : Window.Callback by usual {
                    override fun onWindowStartingActionMode(callback: ActionMode.Callback, type: Int): ActionMode = Mode(compose.activity, callback)
                    override fun onWindowStartingActionMode(callback: ActionMode.Callback): ActionMode = Mode(compose.activity, callback)
                }
            }
        }
        inner class Mode(private val context: Context, private val callback: ActionMode.Callback) : ActionMode() {
            private val items = PopupMenu(context, compose.activity.window.decorView).menu
            init { callback.onCreateActionMode(this, items); callback.onPrepareActionMode(this, items); open += items }
            override fun finish() { if (open.remove(items)) callback.onDestroyActionMode(this) }
            override fun invalidate() { callback.onPrepareActionMode(this, items) }
            override fun getMenu() = items
            override fun setTitle(title: CharSequence?) = Unit
            override fun setTitle(resId: Int) = Unit
            override fun setSubtitle(subtitle: CharSequence?) = Unit
            override fun setSubtitle(resId: Int) = Unit
            override fun setCustomView(view: View?) = Unit
            override fun getTitle(): CharSequence = ""
            override fun getSubtitle(): CharSequence = ""
            override fun getCustomView(): View? = null
            override fun getMenuInflater() = PopupMenu(context, compose.activity.window.decorView).menuInflater
        }
    }
    private fun press(text: String) { compose.onNode(hasText(text, substring = true), useUnmergedTree = true).performTouchInput { longClick(percentOffset(0.3f, 0.5f)) }; rest() }
    private fun tapAway() { list().performTouchInput { click(percentOffset(0.5f, 0.97f)) }; rest() }

    @Test fun menus() {
        val long = "가나다라 마바사".repeat(12)
        repeat(4) { msgs += Msg("m$it", if (it % 2 == 0) "user" else "assistant", "지난 $it $long", "x${it / 2}") }; state("x0", "completed"); state("x1", "completed")
        open(); val menus = Menus()
        press("지난 1"); say("저장된 답: ${menus.titles()}"); menus.choose("답장"); say("답장을 고르면 메뉴 ${menus.titles()}, ${seen().filter { "답장할" in it }.map { it.take(20) }}")
        press("지난 2"); say("저장된 내 글: ${menus.titles()}"); tapAway(); say("바깥을 누르면 ${menus.titles()}")
        press("지난 3"); val before = menus.titles(); list().performTouchInput { swipeDown(durationMillis = 100) }; frames(60); say("메뉴를 띄우고 목록을 밀면 $before -> ${menus.titles()}"); tapAway()
        val t1 = ask("질문"); delta(t1, "쓰는 중 $long"); until("글") { shown("쓰는 중") }; rest()
        press("쓰는 중"); say("쓰는 중인 답: ${menus.titles()}"); tapAway(); say("바깥을 누르면 ${menus.titles()}")
        press("쓰는 중"); done(t1, "쓰는 중 $long"); rest(10); say("고른 채로 답이 끝나면: ${menus.titles()}"); tapAway(); say("그 뒤 바깥을 누르면: ${menus.titles()}")
        press("쓰는 중"); say("그 뒤 다시 꾹 누르면: ${menus.titles()}"); tapAway(); tapAway(); say("바깥을 두 번 누르면: ${menus.titles()}")
        val t2 = ask("실패할 질문"); update(t2, "failed", "까닭 $long"); rest(10); press("까닭"); say("오류: ${menus.titles()}")
    }

    @Test fun approvalStays() {
        repeat(30) { msgs += Msg("m$it", if (it % 2 == 0) "user" else "assistant", "지난 $it", "x${it / 2}") }
        open(); val t1 = ask("메일 보내 줘"); update(t1, "waiting_approval"); approvals += card("p1", t1); emit("approval.requested", """{"approval":${card("p1", t1)}}"""); until("카드") { shown("거절") }; frames(60)
        val t2 = ask("둘째"); val t3 = ask("셋째"); val t4 = ask("넷째"); frames(60)
        val spots = linkedMapOf<Float?, String>(); var now = "시작"
        fun watch(name: String, act: () -> Unit) { now = name; act(); repeat(60) { Thread.sleep(2); frames(1); spots.putIfAbsent(y("거절"), now) } }
        watch("가만히") {}; watch("인용이 붙은 답이 나오기 시작") { delta(t2, "둘째 답 앞부분") }; watch("이어짐") { delta(t2, " 뒷부분") }; watch("답이 끝남") { done(t2, "둘째 답 앞부분 뒷부분") }
        watch("셋째 답 시작") { delta(t3, "셋째 답") }; watch("넷째가 셋째에 합쳐짐(인용이 없어짐)") { merge(t4, t3); update(t4, "completed") }; watch("셋째 끝") { done(t3, "셋째 답 끝") }
        watch("맡긴 일의 결과") { complete("job", "맡긴 일의 결과"); update("job", "completed", kind = "background") }
        say("거절 버튼의 자리와 처음 본 때: $spots / ${seen().takeLast(14)}")
        val y0 = y("거절"); reply("둘째 답"); frames(60); val y1 = y("거절"); compose.onNode(hasContentDescription("답장 취소")).performSemanticsAction(SemanticsActions.OnClick); frames(60); say("답장 줄이 뜨기 전, 뜬 뒤, 취소한 뒤: $y0 $y1 ${y("거절")}")
    }

    @Test fun readingStays() {
        repeat(10) { msgs += Msg("m$it", if (it % 2 == 0) "user" else "assistant", "지난 $it", "x${it / 2}") }
        open(); val t1 = ask("긴 답 줘"); val body = (0..60).joinToString("\\n\\n") { "문단 $it 끝" }; delta(t1, body); until("글") { shown("문단 60") }; rest()
        val t2 = ask("그리고 이것도"); rest(10); say("둘째 말을 보낸 뒤: ${seen().take(4)}")
        list().performTouchInput { swipeUp(startY = height * 0.7f, endY = height * 0.3f, durationMillis = 300) }; frames(90); rest()
        val mark = seen().first { it.startsWith("문단") && it != seen().first() }; val others = seen().filter { it.startsWith("문단") }.takeLast(2); val before = (listOf(mark) + others).map(::y)
        merge(t2, t1); update(t2, "completed"); rest(10); say("읽는 중에 합쳐져 인용이 없어짐: $mark $others $before -> ${(listOf(mark) + others).map(::y)}")
        complete("job", "맡긴 일의 결과"); rest(10); say("맡긴 일의 결과가 사이에 낌: ${(listOf(mark) + others).map(::y)}")
        done(t1, body); rest(10); say("답이 끝남: ${(listOf(mark) + others).map(::y)}")
    }

}
