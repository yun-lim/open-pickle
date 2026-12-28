package com.openpickle.app.ui

import android.os.Looper
import androidx.activity.ComponentActivity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import com.openpickle.app.data.*
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.time.Instant
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.*
import org.junit.*
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import org.junit.Assert.*
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode

@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@org.robolectric.annotation.GraphicsMode(org.robolectric.annotation.GraphicsMode.Mode.LEGACY)
@Config(sdk = [34], qualifiers = "w411dp-h914dp-420dpi")
class ImageScreenTest {
    @get:Rule val compose = createAndroidComposeRule<ComponentActivity>()
    private val server = MockWebServer()
    @Volatile private var socket: WebSocket? = null
    @Volatile private var down = false
    @Volatile private var accept = CountDownLatch(0)
    @Volatile private var reject = false
    private val rows = java.util.concurrent.CopyOnWriteArrayList<String>()
    private val tasks = java.util.concurrent.ConcurrentHashMap<String, String>()
    private val approvals = java.util.concurrent.CopyOnWriteArrayList<String>()
    @Volatile private var n = 0
    private val landed = java.util.concurrent.ConcurrentHashMap<String, String>()
    @Volatile private var early: (() -> Unit)? = null

    private fun ts() = Instant.now().toString()
    private fun row(id: String, role: String, text: String, task: String? = null) =
        """{"id":"$id","conversation_id":"c","role":"$role","text":"$text","task_id":${task?.let { "\"$it\"" }},"created_at":"${ts()}"}"""
    private fun emit(type: String, data: String) { socket!!.send("""{"type":"$type","ts":"${ts()}","data":$data}""") }
    private fun task(id: String, status: String, error: String? = null, kind: String = "chat"): String =
        """{"id":"$id","kind":"$kind","status":"$status","conversation_id":"c","error":${error?.let { "\"$it\"" }}}""".also { tasks[id] = it }
    private fun update(id: String, status: String, error: String? = null, kind: String = "chat") = emit("task.updated", """{"task":${task(id, status, error, kind)}}""")
    private fun step(id: String, text: String) = emit("tool.started", """{"conversation_id":"c","task_id":"$id","tool_name":"x","text":"$text"}""")
    private fun delta(id: String, text: String) = emit("chat.delta", """{"conversation_id":"c","task_id":"$id","message_id":"a-$id","delta":"$text"}""")
    private fun done(id: String, text: String) {
        rows += row("a-$id", "assistant", text, id)
        emit("chat.completed", """{"conversation_id":"c","task_id":"$id","message_id":"a-$id","text":"$text"}"""); update(id, "completed")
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
                        override fun onOpen(webSocket: WebSocket, response: Response) { socket = webSocket; webSocket.send("""{"type":"session.ready","ts":"${ts()}","data":{}}""") }
                    })
                    path.endsWith("/conversations/main") -> ok("""{"id":"c","updated_at":"${ts()}"}""")
                    path.endsWith("/messages") && request.method == "GET" -> ok("""{"items":[${rows.takeLast(50).joinToString(",")}],"next_cursor":null}""")
                    path.endsWith("/approvals") -> ok("""{"items":[${approvals.joinToString(",")}]}""")
                    "/files/" in path -> { hold.await(); if (filesDown) ok("{}", 503) else MockResponse().setBody(okio.Buffer().write(pixels[path.substringAfterLast("/")]!!)) }
                    "/tasks/" in path -> tasks[path.substringAfterLast("/")]?.let { ok(it) } ?: ok("{}", 404)
                    path.endsWith("/chat/messages") -> {
                        val body = request.body.readUtf8()
                        val text = Regex("\"text\":\"([^\"]*)\"").find(body)!!.groupValues[1]
                        val client = Regex("\"client_message_id\":\"([^\"]*)\"").find(body)!!.groupValues[1]
                        landed[client]?.let { return ok(it, 202) }
                        val id = "t${++n}"; val saved = ts(); early?.invoke(); accept.await()
                        if (reject) {
                            landed[client] = """{"message_id":"q-$id","conversation_id":"c","run_id":"r","task_id":"$id","status":"completed","created_at":"$saved"}"""
                            return ok("{}", 503)
                        }
                        rows += """{"id":"q-$id","conversation_id":"c","role":"user","text":"$text","task_id":"$id","created_at":"$saved"}"""
                        if (tasks[id] == null) { emit("chat.accepted", """{"conversation_id":"c","task_id":"$id","message_id":"q-$id"}"""); update(id, "running") }
                        ok("""{"message_id":"q-$id","conversation_id":"c","run_id":"r","task_id":"$id","status":"queued","created_at":"$saved"}""", 202)
                    }
                    else -> ok("{}", 404)
                }
            }
        }
        server.start()
    }
    @After fun stop() { runCatching { socket?.cancel() }; runCatching { server.shutdown() } }

    private fun frames(count: Int) = repeat(count) { compose.mainClock.advanceTimeByFrame(); shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.MILLISECONDS) }
    private fun until(what: String, check: () -> Boolean) {
        repeat(600) { if (check()) return; Thread.sleep(4); frames(1) }
        fail("기다렸지만 오지 않음: $what / ${texts()}")
    }
    private fun nodes(m: SemanticsMatcher) = compose.onAllNodes(m).fetchSemanticsNodes()
    private fun shown(text: String) = nodes(hasText(text, substring = true) or hasContentDescription(text, substring = true)).isNotEmpty()
    private fun y(text: String) = nodes(hasText(text, substring = true) or hasContentDescription(text, substring = true)).firstOrNull()?.positionOnScreen?.y
    private fun texts() = nodes(SemanticsMatcher("any") { true }).mapNotNull { node -> node.config.getOrNull(SemanticsProperties.ContentDescription)?.joinToString() ?: node.config.getOrNull(SemanticsProperties.Text)?.joinToString { it.text } }.takeLast(14)
    private fun count(text: String) = nodes(hasContentDescription(text, substring = true)).size
    private fun say(text: String) = println("#### $text")

    /** 화면이 없어졌다가 저장한 상태로 다시 만들어지는 것(회전, 프로세스가 꺼진 뒤 돌아옴)을 흉내 낸다. */
    private var alive by androidx.compose.runtime.mutableStateOf(true)
    private var registry by androidx.compose.runtime.mutableStateOf(androidx.compose.runtime.saveable.SaveableStateRegistry(emptyMap()) { true })
    private fun openRestorable() {
        compose.mainClock.autoAdvance = false
        val url = server.url("/").toString()
        compose.setContent {
            if (alive) androidx.compose.runtime.CompositionLocalProvider(androidx.compose.runtime.saveable.LocalSaveableStateRegistry provides registry) {
                OpenPickleTheme { ChatScreen(remember2(url), HandoverClient(ConnectionSettings(url, "fixture-only")), {}) }
            }
        }
        until("연결") { shown("실시간 연결됨") && nodes(hasSetTextAction()).isNotEmpty() }; frames(20)
    }
    private fun again() {
        val saved = registry.performSave(); alive = false; frames(5); assertTrue(nodes(hasSetTextAction()).isEmpty())
        socket = null; registry = androidx.compose.runtime.saveable.SaveableStateRegistry(saved) { true }; alive = true
        until("다시 만들어진 뒤 연결") { socket != null && shown("실시간 연결됨") && nodes(hasSetTextAction()).isNotEmpty() }; repeat(10) { Thread.sleep(15); frames(5) }
    }

    private fun open(history: Int = 0) {
        repeat(history) { rows += row("h$it", if (it % 2 == 0) "user" else "assistant", "지난 글 $it") }
        compose.mainClock.autoAdvance = false
        val url = server.url("/").toString()
        compose.setContent { OpenPickleTheme { ChatScreen(remember2(url), HandoverClient(ConnectionSettings(url, "fixture-only")), {}) } }
        until("연결") { shown("실시간 연결됨") && nodes(hasSetTextAction()).isNotEmpty() && (history == 0 || shown("지난 글 ${history - 1}")) }
        frames(20)
    }
    @androidx.compose.runtime.Composable private fun remember2(url: String) = androidx.compose.runtime.remember { RuntimeApiClient(url, "fixture-only") }
    private fun send(text: String) {
        compose.onNode(hasSetTextAction()).performSemanticsAction(SemanticsActions.SetText) { it(androidx.compose.ui.text.AnnotatedString(text)) }
        until("전송 버튼") { nodes(hasContentDescription("전송") and isEnabled()).isNotEmpty() }
        compose.onNode(hasContentDescription("전송")).performSemanticsAction(SemanticsActions.OnClick)
    }
    private val ready = "답을 준비하고 있습니다"


    @Volatile private var hold = CountDownLatch(0)
    @Volatile private var filesDown = false
    private val pixels = java.util.concurrent.ConcurrentHashMap<String, ByteArray>()
    private fun png(w: Int, h: Int): ByteArray {
        val out = java.io.ByteArrayOutputStream(); val data = java.io.DataOutputStream(out)
        fun chunk(type: String, body: ByteArray) {
            data.writeInt(body.size); val all = type.toByteArray() + body; data.write(all)
            data.writeInt(java.util.zip.CRC32().apply { update(all) }.value.toInt())
        }
        data.write(byteArrayOf(-119, 80, 78, 71, 13, 10, 26, 10))
        chunk("IHDR", java.nio.ByteBuffer.allocate(13).putInt(w).putInt(h).put(8).put(0).put(0).put(0).put(0).array())
        val raw = java.io.ByteArrayOutputStream(); java.util.zip.DeflaterOutputStream(raw).use { it.write(ByteArray((w + 1) * h)) }
        chunk("IDAT", raw.toByteArray()); chunk("IEND", ByteArray(0))
        return out.toByteArray()
    }
    private fun file(id: String, w: Int, h: Int, sized: Boolean = true): String {
        pixels[id] = png(w, h)
        return """{"id":"$id","name":"$id.png","mime":"image/png","size":1000,"kind":"image","created_at":"${ts()}"${if (sized) ",\"width\":$w,\"height\":$h" else ""}}"""
    }
    private fun answer(id: String, text: String, vararg files: String) {
        val list = files.joinToString(",")
        rows += row("a-$id", "assistant", text, id).dropLast(1) + ""","attachments":[$list]}"""
        emit("chat.completed", """{"conversation_id":"c","task_id":"$id","message_id":"a-$id","text":"$text","attachments":[$list]}""")
    }
    private fun box(id: String) = nodes(hasContentDescription("사진 $id.png")).firstOrNull()?.let { node ->
        // 자리는 누를 수 있는 바깥 칸이다. 설명은 그 안의 그림이나 아이콘에 있다.
        val b = generateSequence(node) { it.parent }.first { it.config.contains(SemanticsActions.OnClick) }.boundsInRoot
        val d = compose.density.density
        listOf(b.left / d, b.top / d, b.width / d, b.height / d).map { Math.round(it * 10) / 10f }
    }
    private fun settle() = repeat(12) { Thread.sleep(15); frames(4) }
    private fun loaded(id: String) = nodes(hasContentDescription("사진 $id.png") and SemanticsMatcher.expectValue(SemanticsProperties.Role, Role.Image)).isNotEmpty()

    private fun arrives(id: String, w: Int, h: Int, sized: Boolean): Pair<List<Float>, List<Float>> {
        hold = CountDownLatch(1); answer(id, "만들었습니다 $id", file(id, w, h, sized)); until("자리") { box(id) != null }; settle()
        val before = box(id)!!; val textBefore = y("만들었습니다 $id")
        hold.countDown(); settle(); until("그림") { box(id) != null }
        val after = box(id)!!; say("$id ${w}x$h sized=$sized 자리 $before → $after, 글 $textBefore → ${y("만들었습니다 $id")}")
        assertEquals(before, after); assertEquals(textBefore, y("만들었습니다 $id"))
        return before to after
    }
    @Test fun a_frames() {
        open(20)
        arrives("banner", 1600, 400, true).first.let { assertEquals(4f, it[2] / it[3], 0.05f); assertTrue(it[2] > 360) }
        arrives("wide", 1344, 768, true).first.let { assertEquals(1.75f, it[2] / it[3], 0.02f); assertTrue(it[2] > 360) }
        arrives("square", 1024, 1024, true).first.let { assertEquals(it[2], it[3], 0.5f); assertTrue(it[2] > 360) }
        arrives("tall", 768, 1344, true).first.let { assertEquals(457f, it[3], 1f); assertEquals(768f / 1344, it[2] / it[3], 0.01f) }
        arrives("strip", 100, 4000, true).first.let { assertEquals(457f, it[3], 1f); assertTrue(it[2] >= 48) }
        arrives("ribbon", 4000, 100, true).first.let { assertTrue(it[3] >= 48) }
        arrives("old", 1600, 400, false).first.let { assertEquals(4f / 3, it[2] / it[3], 0.02f) }
    }
    @Test fun b_several() {
        open(); answer("m", "세 장", file("p1", 1600, 400), file("p2", 400, 1600), file("p3", 500, 500)); until("그림") { box("p3") != null }; settle()
        listOf("p1", "p2", "p3").forEach { say("$it ${box(it)}"); box(it)!!.drop(2).forEach { side -> assertEquals(132f, side, 0.5f) } }
        val mine = file("mine", 1600, 400)
        rows += row("u1", "user", "내 사진").dropLast(1) + ""","attachments":[$mine]}"""
        emit("chat.accepted", """{"conversation_id":"c","task_id":"x","message_id":"u1"}"""); until("내 사진") { box("mine") != null }
        say("내 사진 ${box("mine")}"); box("mine")!!.drop(2).forEach { side -> assertEquals(132f, side, 0.5f) }
    }
    @Test fun c_retry() {
        open(); filesDown = true; answer("r", "그림", file("late", 1024, 768)); until("실패") { shown("사진을 받지 못했습니다") }
        val before = compose.onNode(hasText("받지 못했습니다", substring = true)).fetchSemanticsNode().let { n -> generateSequence(n) { it.parent }.first { it.config.contains(SemanticsActions.OnClick) }.boundsInRoot }
        filesDown = false; compose.onNode(hasText("받지 못했습니다", substring = true)).performClick(); until("다시 받음") { box("late") != null && !shown("받지 못했습니다") }; settle()
        say("다시 받은 뒤 $before → ${box("late")}"); assertFalse(shown("받지 못했습니다")); assertFalse(shown("대화로 돌아가기"))
    }
    private fun press(description: String) { compose.onNode(hasContentDescription(description)).performClick(); frames(3) }
    @Test fun d_viewer() {
        openRestorable(); answer("v", "배너입니다", file("big", 1600, 900)); until("그림") { box("big") != null }; settle()
        compose.onNode(hasContentDescription("사진 big.png")).performClick(); until("크게") { shown("대화로 돌아가기") && loaded("big") }
        say("크게 보기: ${texts()}")
        again(); until("다시 만들어져도") { shown("대화로 돌아가기") }
        compose.runOnUiThread { compose.activity.onBackPressedDispatcher.onBackPressed() }; frames(5); assertFalse(shown("대화로 돌아가기")); assertTrue(shown("배너입니다"))
        compose.onNode(hasContentDescription("사진 big.png")).performClick(); until("크게") { shown("대화로 돌아가기") }
        press("대화로 돌아가기"); assertFalse(shown("대화로 돌아가기"))
    }
    @Test fun e_saveAndSend() {
        val media = org.robolectric.Robolectric.setupContentProvider(Media::class.java, "media")
        open(); answer("s", "배너입니다", file("keep", 1600, 900)); until("그림") { box("keep") != null }; settle()
        compose.onNode(hasContentDescription("사진 keep.png")).performClick(); until("크게") { shown("대화로 돌아가기") && loaded("keep") }
        press("사진첩에 저장"); press("사진첩에 저장"); until("저장") { shown("사진첩에 저장했습니다.") }
        press("사진첩에 저장"); settle()
        say("사진첩: ${media.rows}, 바이트 ${media.target.length()} / ${pixels["keep"]!!.size}")
        assertEquals(1, media.rows.size); assertArrayEquals(pixels["keep"], media.target.readBytes()); assertEquals(0, media.rows[0].getAsInteger("is_pending"))
        press("다른 앱으로 보내기"); settle()
        val sent = shadowOf(compose.activity.application).nextStartedActivity; assertEquals(android.content.Intent.ACTION_CHOOSER, sent.action)
        val inner = sent.getParcelableExtra(android.content.Intent.EXTRA_INTENT, android.content.Intent::class.java)!!
        say("보내기: ${inner.action} ${inner.type} ${inner.getParcelableExtra(android.content.Intent.EXTRA_STREAM, android.net.Uri::class.java)}")
        assertEquals("image/png", inner.type)
    }
    @Test fun f_saveFails() {
        val media = org.robolectric.Robolectric.setupContentProvider(Media::class.java, "media"); media.broken = true
        open(); answer("s", "배너입니다", file("keep", 1600, 900)); until("그림") { box("keep") != null }; settle()
        compose.onNode(hasContentDescription("사진 keep.png")).performClick(); until("크게") { shown("대화로 돌아가기") && loaded("keep") }
        press("사진첩에 저장"); until("실패") { shown("사진첩에 저장하지 못했습니다.") }; say("실패 뒤 남은 줄 ${media.rows}"); assertTrue(media.rows.isEmpty())
        media.broken = false; press("사진첩에 저장"); until("저장") { shown("사진첩에 저장했습니다.") }; assertEquals(1, media.rows.size)
    }
    @Test fun g_savedStaysSaved() {
        val media = org.robolectric.Robolectric.setupContentProvider(Media::class.java, "media")
        openRestorable(); answer("s", "배너입니다", file("keep", 1600, 900)); until("그림") { box("keep") != null }; settle()
        compose.onNode(hasContentDescription("사진 keep.png")).performClick(); until("크게") { shown("대화로 돌아가기") && loaded("keep") }
        press("사진첩에 저장"); until("저장") { shown("사진첩에 저장했습니다.") }
        again(); until("다시 만들어져도") { shown("대화로 돌아가기") }; settle(); say("돌린 뒤 글 ${shown("사진첩에 저장했습니다.")}")
        assertTrue(shown("사진첩에 저장했습니다.")); press("사진첩에 저장"); settle(); say("또 누른 뒤 사진첩 ${media.rows.size}장"); assertEquals(1, media.rows.size)
        // 닫았다가 다시 열면 새로 저장할 수 있다.
        press("대화로 돌아가기"); compose.onNode(hasContentDescription("사진 keep.png")).performClick(); until("크게") { shown("대화로 돌아가기") }; settle(); assertFalse(shown("사진첩에 저장했습니다."))
    }
    @Test fun h_failsTwice() {
        val media = org.robolectric.Robolectric.setupContentProvider(Media::class.java, "media"); media.broken = true
        open(); answer("s", "배너입니다", file("keep", 1600, 900)); until("그림") { box("keep") != null }; settle()
        compose.onNode(hasContentDescription("사진 keep.png")).performClick(); until("크게") { shown("대화로 돌아가기") && loaded("keep") }
        press("사진첩에 저장"); until("실패") { shown("사진첩에 저장하지 못했습니다.") }
        compose.onNode(hasContentDescription("사진첩에 저장")).performSemanticsAction(SemanticsActions.OnClick); compose.mainClock.advanceTimeByFrame()
        say("다시 누른 직후 실패 글 ${shown("사진첩에 저장하지 못했습니다.")}"); assertFalse(shown("사진첩에 저장하지 못했습니다.")); until("또 실패") { shown("사진첩에 저장하지 못했습니다.") }
    }
    @Test fun i_brokenFile() {
        org.robolectric.shadows.ShadowBitmapFactory.setAllowInvalidImageData(false)
        open(); val f = file("cut", 1600, 900); val whole = pixels["cut"]!!; pixels["cut"] = "깨진 파일".toByteArray()
        answer("s", "배너입니다", f); until("실패") { shown("사진을 받지 못했습니다") }
        val kept = java.io.File(compose.activity.cacheDir, "attachments/cut/cut.png"); say("읽지 못한 뒤 파일이 남았는지 ${kept.exists()}"); assertFalse(kept.exists())
        pixels["cut"] = whole; compose.onNode(hasText("받지 못했습니다", substring = true)).performClick(); until("다시 받음") { box("cut") != null }; settle(); assertFalse(shown("받지 못했습니다")); assertEquals(whole.size.toLong(), kept.length())
    }
    class Media : android.content.ContentProvider() {
        val rows = java.util.concurrent.CopyOnWriteArrayList<android.content.ContentValues>()
        val target = java.io.File.createTempFile("media", ".png")
        @Volatile var broken = false
        override fun onCreate() = true
        override fun query(u: android.net.Uri, p: Array<String>?, s: String?, a: Array<String>?, o: String?): android.database.Cursor? = null
        override fun getType(u: android.net.Uri) = "image/png"
        override fun insert(u: android.net.Uri, v: android.content.ContentValues?): android.net.Uri { rows += android.content.ContentValues(v); return android.content.ContentUris.withAppendedId(u, rows.size.toLong()) }
        override fun delete(u: android.net.Uri, s: String?, a: Array<String>?): Int { rows.removeAt(rows.size - 1); return 1 }
        override fun update(u: android.net.Uri, v: android.content.ContentValues?, s: String?, a: Array<String>?): Int { rows.last().putAll(v!!); return 1 }
        override fun openFile(u: android.net.Uri, mode: String): android.os.ParcelFileDescriptor {
            // 쓸 수 없는 파일을 주어 쓰다가 실패하게 한다.
            if (broken) return android.os.ParcelFileDescriptor.open(target, android.os.ParcelFileDescriptor.MODE_READ_ONLY)
            return android.os.ParcelFileDescriptor.open(target, android.os.ParcelFileDescriptor.MODE_WRITE_ONLY or android.os.ParcelFileDescriptor.MODE_TRUNCATE)
        }
    }
}
