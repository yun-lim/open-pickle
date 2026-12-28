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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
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
class QuietMagnifierTwo {
    @Implementation fun show(x: Float, y: Float) {}
    @Implementation fun show(x: Float, y: Float, a: Float, b: Float) {}
    @Implementation fun update() {}
    @Implementation fun dismiss() {}
}

@OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@org.robolectric.annotation.GraphicsMode(org.robolectric.annotation.GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "ko-w411dp-h914dp-420dpi", shadows = [QuietMagnifierTwo::class])
class RevQuoteTwo {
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




    @Test fun replyKept() {
        msgs += Msg("q0", "user", "내일 날씨", "x0"); msgs += Msg("a0", "assistant", "내일 비가 옵니다", "x0"); msgs += Msg("q9", "user", "고마워", "x9"); msgs += Msg("a9", "assistant", "네", "x9"); state("x0", "completed"); state("x9", "completed")
        compose.mainClock.autoAdvance = false
        
        var registry by androidx.compose.runtime.mutableStateOf(androidx.compose.runtime.saveable.SaveableStateRegistry(null) { true }); var there by androidx.compose.runtime.mutableStateOf(true)
        compose.setContent { if (there) androidx.compose.runtime.CompositionLocalProvider(androidx.compose.runtime.saveable.LocalSaveableStateRegistry provides registry) { screen() } }; connected()
        reply("내일 비가"); say("답장을 고름: ${seen().filter { "답장" in it }}")
        
        val saved = compose.runOnUiThread { registry.performSave() }; there = false; rest(); socket = null
        registry = androidx.compose.runtime.saveable.SaveableStateRegistry(saved) { true }; there = true; until("다시 만듦") { socket != null }; connected()
        say("다시 만든 뒤: ${seen().filter { "답장" in it }}")
        failNext = 2; type("그거 알려 줘"); until("실패") { shown("재시도") }; rest()
        say("전송 실패: ${seen().takeLast(6)} 보낸 것 ${posts.map { it.text to it.reply }}")
        reply("고마워"); compose.onNode(hasText("재시도")).performSemanticsAction(SemanticsActions.OnClick); until("또 실패") { posts.size == 2 && shown("재시도") }; rest()
        say("다른 글을 고르고 재시도, 또 실패: ${seen().filter { "답장" in it }} 보낸 것 ${posts.map { it.text to it.reply }}")
        compose.onNode(hasText("재시도")).performSemanticsAction(SemanticsActions.OnClick); until("접수") { n == 1 }; rest(10)
        say("재시도 성공: ${seen().takeLast(5)} 같은 이름 ${posts.map { it.client }.distinct().size == 1} ${posts.map { it.reply }}")
        cut(); back(); say("다시 연결: ${seen().takeLast(5)}")
        type("이건 고마워에"); until("접수") { n == 2 }; rest(); say("고른 채 두었던 답장: ${posts.last()}")
        reply("내일 비가"); compose.onNode(hasContentDescription("답장 취소")).performSemanticsAction(SemanticsActions.OnClick); rest(); type("답장 아님"); until("접수") { n == 3 }; rest(); say("취소한 뒤: ${posts.last()} ${seen().filter { "답장할" in it }}")
        type("그냥 말"); until("접수") { n == 4 }; assertNull(posts.last().reply)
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




    @Test fun mergeOrders() {
        msgs += Msg("m0", "user", "처음", "x0"); msgs += Msg("m1", "assistant", "처음 답", "x0"); state("x0", "completed"); open()
        var bad = 0
        val from = (System.getenv("REV_FROM") ?: "1").toInt()
        val picked = System.getenv("REV_SEEDS").orEmpty().split(",").mapNotNull { it.toIntOrNull() }
        for ((round, seed) in List(100) { if (picked.isEmpty()) from + it else picked[it % picked.size] }.withIndex()) {
            val r = Random(seed); val t1 = ask("앞 질문 $seed.$round"); if (r.nextBoolean()) { delta(t1, "앞"); rest(2) }
            hold = CountDownLatch(1); quietAccept = true; val before = n; type("더한 말 $seed.$round"); until("보냄") { n > before }; val t2 = "t$n"; val into = t1; val failed = r.nextInt(5) == 0
            val events = mutableListOf<Pair<String, () -> Unit>>(
                "accepted" to { emit("chat.accepted", """{"conversation_id":"c","task_id":"$t2","message_id":"q-$t2"}""") }, "running" to { update(t2, "running") },
                "merged" to { merge(t2, into) }, "completed2" to { update(t2, "completed") }, "delta1" to { delta(t1, " 함께") },
            )
            if (r.nextInt(3) == 0) events.add(2, "delta2" to { delta(t2, "버릴 글") })
            if (failed) events += "failed1" to { update(t1, "failed", "까닭 $seed.$round") } else { events += "answer1" to { complete(t1, "함께 답 $seed.$round") }; events += "completed1" to { update(t1, "completed") } }
            val answerAt = r.nextInt(events.size + 1); val dropAt = if (r.nextInt(3) > 0) r.nextInt(events.size) else -1; val backAt = if (dropAt >= 0) r.nextInt(dropAt, events.size) + 1 else -1
            val log = mutableListOf<String>()
            events.forEachIndexed { i, (name, act) ->
                if (i == answerAt) { hold.countDown(); log += "응답"; rest(r.nextInt(3)) }
                if (i == dropAt) { cut(); log += "끊김" }
                if (i == backAt) { back(); log += "연결" }
                act(); log += name; rest(r.nextInt(3))
            }
            hold.countDown(); if (dropAt >= 0 && backAt >= events.size) { back(); log += "연결" }; quietAccept = false
            rest(12); frames(60)
            // 함께 답한 것은 한 번, 준비 중 0, 이번 두 말에 붙은 인용 0
            val now = seen(); val left = now.count { it.startsWith(ready) }; val quotes = now.filter { it == "인용: 앞 질문 $seed.$round" || it == "인용: 더한 말 $seed.$round" }
            val good = left == 0 && quotes.isEmpty() && times("앞 질문 $seed.$round") == 1 && times("더한 말 $seed.$round") == 1 && !shown("버릴 글") && (if (failed) now.count { "까닭 $seed.$round" in it } == 1 else times("함께 답 $seed.$round") == 1)
            if (!good) { bad++; say("씨앗 $seed.$round 틀림: $log -> ${now.takeLast(6)}"); cut(); back(); say("  다시 연결하면: ${seen().takeLast(5)}") }
        }
        say("합쳐지는 순서 100가지 가운데 틀린 것 $bad")
    }

    private fun tapQuote(delay: Int) {
        var at = Instant.now().minusSeconds(900_000); fun t() = at.also { at = at.plusSeconds(10) }
        repeat(100) { i -> msgs += when (i) { 52 -> Msg("q", "user", "찾을 질문", "f", at = t()); 66 -> Msg("a", "assistant", "먼 답", "f", at = t()); else -> Msg("m$i", if (i % 2 == 0) "user" else "assistant", "글 $i", "g${i / 2}", at = t()) } }
        holdOlder = CountDownLatch(1); open()
        until("먼 답") { if (!shown("인용: 찾을 질문")) { list().performTouchInput { swipeDown(startY = height * 0.45f, endY = height * 0.55f, durationMillis = 300) }; frames(25) }; shown("인용: 찾을 질문") }; rest(6)
        val before = olderAsked
        compose.onNode(hasContentDescription("인용: 찾을 질문") and hasClickAction()).performSemanticsAction(SemanticsActions.OnClick)
        var waited = 0; until("앞의 글을 부름") { waited++; olderAsked > 0 }; frames(delay); val then = y("찾을 질문"); holdOlder.countDown(); rest(6); frames(150); rest(4)
        say("$delay 프레임(${delay * 16}ms) 만에 앞의 글이 옴: 누르기 전에 부른 수 $before, 부르기까지 $waited, 올 때 자리 $then, 끝난 자리 ${y("찾을 질문")}, 화면 맨 위 ${seen().take(4)}")
    }
    @Test fun tap00() = tapQuote(0)
    @Test fun tap03() = tapQuote(3)
    @Test fun tap08() = tapQuote(8)
    @Test fun tap16() = tapQuote(16)
    @Test fun tap40() = tapQuote(40)

    @Test fun menuCloses() {
        val long = "가나다라 마바사".repeat(12)
        msgs += Msg("m0", "user", "지난 0 $long", "x0"); msgs += Msg("m1", "assistant", "지난 1 $long", "x0"); state("x0", "completed"); open(); val menus = Menus()
        fun touch(text: String) { compose.onNode(hasText(text, substring = true), useUnmergedTree = true).performTouchInput { click(percentOffset(0.3f, 0.5f)) }; rest() }
        for (text in listOf("지난 0", "지난 1")) { press(text); val was = menus.titles(); touch(text); say("$text 메뉴 $was, 글을 한 번 누르면 ${menus.titles()}") }
        val t1 = ask("질문"); delta(t1, "쓰는 중 $long"); until("글") { shown("쓰는 중") }; rest()
        press("쓰는 중"); val was = menus.titles(); touch("쓰는 중"); say("쓰는 중 메뉴 $was, 글을 한 번 누르면 ${menus.titles()}")
        press("쓰는 중"); done(t1, "쓰는 중 $long"); rest(10); val mid = menus.titles(); touch("쓰는 중"); say("고른 채로 답이 끝남 $mid, 글을 한 번 누르면 ${menus.titles()}")
        press("쓰는 중"); menus.choose("답장"); say("답장을 고르면 ${menus.titles()} ${seen().filter { "답장할" in it }.map { it.take(16) }}")
    }
}
