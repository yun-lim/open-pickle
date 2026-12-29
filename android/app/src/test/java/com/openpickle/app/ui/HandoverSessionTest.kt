package com.openpickle.app.ui

import androidx.compose.runtime.mutableStateOf
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.Handover
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.HandoverInput
import com.openpickle.app.data.PageKey
import java.io.IOException
import java.util.concurrent.AbstractExecutorService
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import okhttp3.Dispatcher
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class HandoverSessionTest {
    /** 답을 붙잡아 둘 때 여기에 모은다. null 이면 바로 답한다. */
    private var held: MutableList<Runnable>? = null

    /** 가짜 시계와 맞도록 요청을 그 자리에서 처리한다. */
    private val inline = object : AbstractExecutorService() {
        override fun execute(command: Runnable) {
            held?.add(command) ?: command.run()
        }
        override fun shutdown() = Unit
        override fun shutdownNow(): List<Runnable> = emptyList()
        override fun isShutdown() = false
        override fun isTerminated() = false
        override fun awaitTermination(timeout: Long, unit: TimeUnit) = true
    }

    /** 서버가 받은 것. "screen" 이나 요청 본문이 순서대로 쌓인다. */
    private val seen = mutableListOf<String>()
    private var status: (String) -> Int = { 200 }
    private var listed = "[]"
    private var site: String? = null
    private var wait: () -> Long? = { null }
    private var screen: String? = null
    private val numbers = mutableListOf<String?>()

    private val http =
        OkHttpClient.Builder().dispatcher(Dispatcher(inline)).addInterceptor { chain ->
            val request = chain.request()
            val what = when (request.url.pathSegments.last()) {
                "screen" -> "screen"
                "handovers" -> "list"
                else -> Buffer().also { request.body!!.writeTo(it) }.readUtf8()
            }
            seen += what
            if (what.startsWith("{\"type")) numbers += request.header("X-Handover-Screen")
            val code = status(what)
            if (code == 0) throw IOException("offline")
            val body = when {
                what == "list" -> """{"items":$listed}"""
                what.contains("result") -> handoverJson("hov_1", if (what.contains("done")) "done" else "canceled")
                else -> "picture"
            }
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(code).message("fixture")
                .apply { site?.let { header("X-Handover-Site", it) } }
                .apply { wait()?.let { header("X-Handover-Wait-Ms", "$it") } }
                .apply { screen?.let { header("X-Handover-Screen", it) } }
                .body(body.toResponseBody()).build()
        }.build()

    private fun clientFor(url: String = "https://example.test", token: String = "fixture-only") =
        HandoverClient(ConnectionSettings(url, token), http)

    private val client = clientFor()

    private val ends = mutableListOf<Handover?>()
    private val session = HandoverSession(client, "hov_1") { ends += it }

    private fun handoverJson(id: String, status: String = "waiting", site: String = "example.com") =
        """{"id":"$id","site":"$site","reason":"로그인","status":"$status",
            "width":420,"height":800,"expires_at":"2026-12-27T12:10:00Z"}"""

    private fun TestScope.open() {
        backgroundScope.launch { session.watch() }
        backgroundScope.launch { session.work() }
        runCurrent()
    }

    private fun inputs() = seen.filter { it != "screen" }

    @Test fun `the screen refreshes every second and right after an input`() = runTest {
        open()
        assertEquals(listOf("screen"), seen)
        assertTrue(session.ready)
        advanceTimeBy(3_001)
        assertEquals(4, seen.size)
        session.send(HandoverInput.Back)
        runCurrent()
        assertEquals(listOf("""{"type":"back"}""", "screen"), seen.drop(4))
    }

    @Test fun `a lost connection is told, blocks input, and recovers by itself`() = runTest {
        open()
        status = { 0 }
        advanceTimeBy(1_001)
        assertNotNull(session.problem)
        assertNotNull(session.frame)
        assertFalse(session.send(HandoverInput.Back))
        runCurrent()
        assertTrue(inputs().isEmpty())
        status = { 200 }
        advanceTimeBy(1_000)
        assertNull(session.problem)
        assertTrue(session.ready)
    }

    @Test fun `a second tap waits for a screen requested after the first one was done`() = runTest {
        open()
        val requests = mutableListOf<Runnable>().also { held = it }
        assertTrue(session.send(HandoverInput.Tap(0.5f, 0.5f)))
        advanceTimeBy(1_001)
        assertEquals(2, requests.size)
        assertFalse(session.send(HandoverInput.Tap(0.5f, 0.5f)))
        assertNotNull(session.notice)

        // 누르기가 끝나기 전에 청한 그림은 옛 화면일 수 있다.
        requests[1].run()
        runCurrent()
        assertFalse(session.send(HandoverInput.Drag(0.1f, 0.5f, 0.9f, 0.5f)))
        requests[0].run()
        runCurrent()
        assertFalse(session.send(HandoverInput.Tap(0.5f, 0.5f)))
        assertEquals(1, inputs().size)

        requests.last().run()
        runCurrent()
        assertNull(session.notice)
        assertTrue(session.send(HandoverInput.Tap(0.5f, 0.5f)))
    }

    @Test fun `a tap counts for the screen seen when the finger went down`() = runTest {
        open()
        val before = session.frame
        session.send(HandoverInput.Key(PageKey.Enter))
        runCurrent()
        assertTrue(session.isCurrent(session.frame))
        assertFalse(session.send(HandoverInput.Tap(0.5f, 0.5f), before))
        val now = session.frame
        advanceTimeBy(1_001)
        assertTrue(session.send(HandoverInput.Tap(0.5f, 0.5f), now))
    }

    @Test fun `taps work again after inputs were dropped`() = runTest {
        open()
        status = { if (it.contains("text")) 0 else 200 }
        session.send(HandoverInput.Text("fixture"))
        session.send(HandoverInput.Key(PageKey.Enter))
        runCurrent()
        assertTrue(session.send(HandoverInput.Tap(0.5f, 0.5f)))
    }

    @Test fun `the screen behind an answered dialog says to wait until taps count`() = runTest {
        val tap = HandoverInput.Tap(0.5f, 0.5f)
        var counts = 1_500L
        wait = { maxOf(0, counts - testScheduler.currentTime) }
        open()
        assertEquals("잠시 뒤 눌러 주세요.", session.trouble)
        advanceTimeBy(1_400)
        // 서버가 버릴지 정하므로 누른 것은 보낸다. 서버는 연달아 누르면 다시 센다.
        counts = 2_900
        assertTrue(session.send(tap))
        assertEquals("잠시 뒤 눌러 주세요.", session.trouble)
        advanceTimeBy(1_499)
        assertEquals("잠시 뒤 눌러 주세요.", session.trouble)
        // 다음 새로 고침까지 기다리지 않고, 눌러도 되는 때에 지운다.
        advanceTimeBy(2)
        assertNull(session.trouble)
        assertEquals(1, inputs().size)
        assertTrue(session.send(tap))
    }

    @Test fun `a tap says which screen the finger went down on`() = runTest {
        screen = "1"
        open()
        val before = session.frame
        screen = "2"
        advanceTimeBy(1_001)
        // 손을 댄 뒤 새 페이지가 왔다. 서버가 그것을 알고 누르지 않게 앞 그림의 번호를 보낸다.
        status = { if (it.contains("tap")) 412 else 200 }
        assertTrue(session.send(HandoverInput.Tap(0.5f, 0.5f), before))
        assertTrue(session.send(HandoverInput.Text("fixture")))
        runCurrent()
        assertEquals(listOf("1"), numbers)
        assertEquals("화면이 바뀌어 누르지 않았습니다. 다시 눌러 주세요.", session.trouble)
        // 새 화면을 보고 누를 때까지 남긴다.
        advanceTimeBy(1_001)
        assertNotNull(session.trouble)
        status = { 200 }
        assertTrue(session.send(HandoverInput.Tap(0.5f, 0.5f)))
        runCurrent()
        assertEquals(listOf("1", "2"), numbers)
        assertNull(session.trouble)
    }

    @Test fun `what was written is kept while taps do not count`() = runTest {
        wait = { 1_500 }
        open()
        assertFalse(session.send(HandoverInput.Text("fixture")))
        assertFalse(session.send(HandoverInput.Key(PageKey.Enter)))
        assertTrue(session.send(HandoverInput.Scroll(0.6f)))
        runCurrent()
        assertEquals(1, inputs().size)
        assertEquals("잠시 뒤 눌러 주세요.", session.trouble)
        wait = { 0 }
        advanceTimeBy(1_001)
        assertTrue(session.send(HandoverInput.Text("fixture")))
    }

    @Test fun `a more urgent reason is shown instead of waiting`() = runTest {
        wait = { 1_500 }
        open()
        status = { 0 }
        advanceTimeBy(1_001)
        assertEquals(session.problem, session.trouble)
        assertNotNull(session.problem)
    }

    @Test fun `a late screen blocks input until it comes`() = runTest {
        open()
        val requests = mutableListOf<Runnable>().also { held = it }
        advanceTimeBy(4_900)
        assertTrue(session.ready)
        advanceTimeBy(200)
        assertNotNull(session.problem)
        assertFalse(session.send(HandoverInput.Back))
        requests.single().run()
        runCurrent()
        assertNull(session.problem)
        assertTrue(session.ready)
    }

    @Test fun `coming back to the app blocks input until a new screen comes`() = runTest {
        val away = backgroundScope.launch { session.watch() }
        runCurrent()
        assertTrue(session.ready)
        away.cancel()
        runCurrent()
        val requests = mutableListOf<Runnable>().also { held = it }
        backgroundScope.launch { session.watch() }
        runCurrent()
        assertNotNull(session.problem)
        assertFalse(session.send(HandoverInput.Tap(0.5f, 0.5f)))
        requests.single().run()
        runCurrent()
        assertTrue(session.send(HandoverInput.Tap(0.5f, 0.5f)))
    }

    @Test fun `the site changes together with the picture`() = runTest {
        open()
        assertNull(session.frame?.site)
        site = "login.example.com"
        assertNull(session.frame?.site)
        advanceTimeBy(1_001)
        assertEquals("login.example.com", session.frame?.site)
    }

    @Test fun `nothing is sent before the first screen`() = runTest {
        session.send(HandoverInput.Tap(0.5f, 0.5f))
        open()
        assertTrue(inputs().isEmpty())
    }

    @Test fun `finishing waits for the inputs before it`() = runTest {
        open()
        session.send(HandoverInput.Text("fixture"))
        session.send(HandoverInput.Key(PageKey.Enter))
        session.finish(done = true)
        session.finish(done = false)
        session.send(HandoverInput.Back)
        assertTrue(session.finishing)
        runCurrent()
        assertEquals(
            listOf("""{"type":"text","text":"fixture"}""", """{"type":"key","key":"Enter"}""", """{"result":"done"}"""),
            inputs(),
        )
        assertEquals("done", ends.single()?.status)
    }

    @Test fun `an unconfirmed input is not repeated and stops what follows`() = runTest {
        open()
        status = { if (it.contains("text")) 0 else 200 }
        session.send(HandoverInput.Text("fixture"))
        session.send(HandoverInput.Key(PageKey.Enter))
        session.finish(done = true)
        runCurrent()
        assertEquals(1, inputs().size)
        assertNotNull(session.notice)
        assertFalse(session.finishing)
        assertTrue(ends.isEmpty())
        session.send(HandoverInput.Back)
        assertNull(session.notice)
        runCurrent()
        assertEquals("""{"type":"back"}""", inputs().last())
    }

    @Test fun `a handover that ended elsewhere closes once`() = runTest {
        open()
        status = { 410 }
        advanceTimeBy(5_000)
        assertEquals(listOf<Handover?>(null), ends)
        assertEquals(2, seen.size)
    }

    @Test fun `events and the list decide which handovers are waiting`() = runTest {
        fun event(json: String) = Json.parseToJsonElement("""{"handover":$json}""").jsonObject
        val told = mutableListOf<String>()
        val handovers = BrowserHandovers(client, mutableStateOf("hov_1"), told::add)
        assertNull(handovers.opened)
        listed = "[${handoverJson("hov_1")}]"
        handovers.sync()
        assertEquals("hov_1", handovers.opened?.id)

        handovers.onEvent(event(handoverJson("hov_2")))
        handovers.onEvent(event(handoverJson("hov_1", site = "login.example.com")))
        assertEquals(listOf("hov_1", "hov_2"), handovers.waiting.map { it.id })
        assertEquals("login.example.com", handovers.opened?.site)
        assertTrue(told.isEmpty())

        repeat(2) { handovers.onEvent(event(handoverJson("hov_1", "expired"))) }
        assertEquals(listOf("직접 확인할 시간이 지났습니다."), told)
        assertNull(handovers.opened)

        handovers.onEvent(null)
        status = { 503 }
        handovers.sync()
        assertEquals(listOf("hov_2"), handovers.waiting.map { it.id })
        assertEquals(1, told.size)
    }

    @Test fun `a request that arrives while the list is read is not lost`() = runTest {
        val handovers = BrowserHandovers(client, mutableStateOf(null)) {}
        var reads = 0
        status = {
            when (++reads) {
                1 -> handovers.onEvent(Json.parseToJsonElement("""{"handover":${handoverJson("hov_1")}}""").jsonObject)
                else -> listed = "[${handoverJson("hov_1")}]"
            }
            200
        }
        handovers.sync()
        assertEquals(2, reads)
        assertEquals(listOf("hov_1"), handovers.waiting.map { it.id })
    }

    @Test fun `a notification opens its handover once the list confirms it`() = runTest {
        val told = mutableListOf<String>()
        val handovers = BrowserHandovers(client, mutableStateOf(null), told::add)
        handovers.open("hov_2")
        status = { 0 }
        handovers.sync()
        assertNull(handovers.opened)
        assertEquals(listOf("직접 확인할 화면을 불러오지 못했습니다. 앱을 나갔다가 다시 열어 주세요."), told)
        status = { 200 }
        listed = "[${handoverJson("hov_1")},${handoverJson("hov_2")}]"
        handovers.sync()
        assertEquals("hov_2", handovers.opened?.id)
        assertEquals(1, told.size)
    }

    @Test fun `a notification for a handover that already ended says so once`() = runTest {
        val told = mutableListOf<String>()
        val handovers = BrowserHandovers(client, mutableStateOf(null), told::add)
        handovers.open("hov_1")
        repeat(2) { handovers.sync() }
        assertNull(handovers.opened)
        assertEquals(listOf("시간이 지났거나 이미 끝난 확인입니다."), told)
    }

    @Test fun `another handover from a notification waits until the opened one is closed`() = runTest {
        fun event(json: String) = Json.parseToJsonElement("""{"handover":$json}""").jsonObject
        val sessions = HandoverSessions(backgroundScope)
        val handovers = Chat(this, sessions, opened = null).handovers
        for (id in listOf("hov_1", "hov_2", "hov_3")) handovers.onEvent(event(handoverJson(id)))
        handovers.open("hov_1")
        val screen = Screen(this, sessions)
        handovers.open("hov_2")
        assertEquals("hov_1", handovers.opened?.id)
        assertEquals("이 화면을 닫으면 방금 누른 직접 확인이 열립니다.", screen.session.notice)
        handovers.open("hov_1")
        handovers.close()
        assertEquals("hov_2", handovers.opened?.id)
        handovers.open("hov_3")
        handovers.onEvent(event(handoverJson("hov_2", "done")))
        assertEquals("hov_3", handovers.opened?.id)
        // 기다리던 것이 먼저 끝나면 열지 않는다.
        handovers.open("hov_1")
        handovers.onEvent(event(handoverJson("hov_1", "expired")))
        handovers.close()
        assertNull(handovers.opened)
        handovers.open("hov_3")
        handovers.open("hov_1")
        listed = "[${handoverJson("hov_3")}]"
        handovers.sync()
        handovers.close()
        handovers.sync()
        assertNull(handovers.opened)
    }

    /** 채팅 화면 하나. 폰을 돌리면 새로 만들어진다. */
    private inner class Chat(
        scope: TestScope,
        val sessions: HandoverSessions,
        opened: String? = "hov_1",
        client: HandoverClient = clientFor(),
    ) {
        val told = mutableListOf<String>()
        val handovers = BrowserHandovers(client, mutableStateOf(opened), sessions, told::add)
        private val listening = scope.backgroundScope.launch { handovers.listen() }

        fun destroy() = listening.cancel()
    }

    /** 연 화면. 닫으면 그림은 더 받지 않는다. */
    private inner class Screen(scope: TestScope, private val sessions: HandoverSessions) {
        val session = sessions.find(client, "hov_1").also(sessions::show)
        private val watching = scope.backgroundScope.launch { session.watch() }

        fun close() {
            watching.cancel()
            sessions.hide(session)
        }
    }

    private suspend fun TestScope.chatWaiting(sessions: HandoverSessions): Chat {
        listed = "[${handoverJson("hov_1")}]"
        return Chat(this, sessions).also {
            it.handovers.sync()
            seen.clear()
        }
    }

    @Test fun `closing right after finishing still tells the server`() = runTest {
        val sessions = HandoverSessions(backgroundScope)
        val chat = chatWaiting(sessions)
        val screen = Screen(this, sessions)
        runCurrent()
        val requests = mutableListOf<Runnable>().also { held = it }
        screen.session.send(HandoverInput.Text("fixture"))
        screen.session.finish(done = true)
        runCurrent()
        chat.handovers.close()
        screen.close()
        assertTrue(sessions.finishing("hov_1"))
        held = null
        requests.forEach(Runnable::run)
        runCurrent()
        assertEquals(listOf("""{"type":"text","text":"fixture"}""", """{"result":"done"}"""), inputs())
        assertEquals(listOf("끝났다고 알렸습니다. 비서가 이어서 합니다."), chat.told)
        assertTrue(chat.handovers.waiting.isEmpty())
        assertFalse(sessions.finishing("hov_1"))
    }

    @Test fun `closing without finishing drops what was not sent yet`() = runTest {
        val sessions = HandoverSessions(backgroundScope)
        val screen = Screen(this, sessions)
        runCurrent()
        val requests = mutableListOf<Runnable>().also { held = it }
        screen.session.send(HandoverInput.Text("fixture"))
        screen.session.send(HandoverInput.Key(PageKey.Enter))
        runCurrent()
        screen.close()
        held = null
        requests.forEach(Runnable::run)
        runCurrent()
        assertFalse(inputs().any { it.contains("Enter") })
        assertFalse(sessions.find(client, "hov_1") === screen.session)
    }

    @Test fun `a finish that fails after closing is told and can be tried again`() = runTest {
        val sessions = HandoverSessions(backgroundScope)
        val chat = chatWaiting(sessions)
        val screen = Screen(this, sessions)
        runCurrent()
        status = { 0 }
        screen.session.finish(done = true)
        chat.handovers.close()
        screen.close()
        advanceTimeBy(10_000)
        assertEquals(3, inputs().size)
        assertEquals(listOf("끝났다고 알리지 못했습니다. '직접 하기'를 눌러 화면을 보고 다시 알려 주세요."), chat.told)
        assertEquals(listOf("hov_1"), chat.handovers.waiting.map { it.id })
        assertFalse(sessions.finishing("hov_1"))

        status = { 200 }
        val again = Screen(this, sessions)
        runCurrent()
        assertTrue(again.session.ready)
        again.session.finish(done = true)
        runCurrent()
        assertEquals("끝났다고 알렸습니다. 비서가 이어서 합니다.", chat.told.last())
    }

    @Test fun `an input that fails before the finish is told after closing`() = runTest {
        val sessions = HandoverSessions(backgroundScope)
        val chat = chatWaiting(sessions)
        val screen = Screen(this, sessions)
        runCurrent()
        status = { if (it.contains("text")) 401 else 200 }
        screen.session.send(HandoverInput.Text("fixture"))
        screen.session.finish(done = true)
        screen.close()
        runCurrent()
        assertEquals(1, inputs().size)
        assertEquals(listOf("끝났다고 알리지 못했습니다. 서버 연결 인증을 확인하세요."), chat.told)
    }

    @Test fun `a short disconnection does not lose the finish`() = runTest {
        open()
        var left = 2
        status = { if (it.contains("result") && left-- > 0) 0 else 200 }
        session.finish(done = true)
        advanceTimeBy(4_001)
        assertEquals("done", ends.single()?.status)
        assertNull(session.notice)
    }

    @Test fun `turning the phone keeps the finish and its result`() = runTest {
        val sessions = HandoverSessions(backgroundScope)
        val before = chatWaiting(sessions)
        val screen = Screen(this, sessions)
        runCurrent()
        val requests = mutableListOf<Runnable>().also { held = it }
        screen.session.finish(done = true)
        runCurrent()
        screen.close()
        before.destroy()

        // 결과를 받을 화면이 없는 사이에 답이 왔다.
        held = null
        requests.forEach(Runnable::run)
        runCurrent()
        assertTrue(before.told.isEmpty())
        val after = Chat(this, sessions)
        runCurrent()
        assertEquals(listOf("끝났다고 알렸습니다. 비서가 이어서 합니다."), after.told)
        assertNull(after.handovers.opened)
        listed = "[]"
        after.handovers.sync()
        assertEquals(1, after.told.size)
    }

    @Test fun `opening again while finishing shows the same screen and does not send twice`() = runTest {
        val sessions = HandoverSessions(backgroundScope)
        val chat = chatWaiting(sessions)
        val screen = Screen(this, sessions)
        runCurrent()
        val requests = mutableListOf<Runnable>().also { held = it }
        screen.session.send(HandoverInput.Text("fixture"))
        screen.session.finish(done = true)
        runCurrent()
        screen.close()
        val again = Screen(this, sessions)
        assertTrue(again.session === screen.session)
        assertFalse(again.session.send(HandoverInput.Back))
        held = null
        requests.toList().forEach(Runnable::run)
        runCurrent()
        assertEquals(listOf("""{"type":"text","text":"fixture"}""", """{"result":"done"}"""), inputs())
        assertEquals(1, chat.told.size)
    }

    @Test fun `giving up drops the inputs that were not sent yet`() = runTest {
        val sessions = HandoverSessions(backgroundScope)
        val chat = chatWaiting(sessions)
        val screen = Screen(this, sessions)
        runCurrent()
        val requests = mutableListOf<Runnable>().also { held = it }
        screen.session.send(HandoverInput.Text("fixture"))
        runCurrent()
        screen.session.send(HandoverInput.Key(PageKey.Enter))
        screen.session.finish(done = false)
        chat.handovers.close()
        screen.close()
        held = null
        requests.forEach(Runnable::run)
        runCurrent()
        assertEquals(listOf("""{"type":"text","text":"fixture"}""", """{"result":"canceled"}"""), inputs())
        assertEquals(listOf("직접 확인을 그만두었습니다."), chat.told)
    }

    @Test fun `giving up is told even when the input before it failed`() = runTest {
        open()
        status = { if (it.contains("text")) 0 else 200 }
        val requests = mutableListOf<Runnable>().also { held = it }
        session.send(HandoverInput.Text("fixture"))
        runCurrent()
        session.finish(done = false)
        held = null
        requests.forEach(Runnable::run)
        runCurrent()
        assertEquals("""{"result":"canceled"}""", inputs().last())
        assertEquals("canceled", ends.single()?.status)
        assertNull(session.notice)
    }

    @Test fun `giving up right after an input sends only that`() = runTest {
        open()
        session.send(HandoverInput.Back)
        session.finish(done = false)
        runCurrent()
        assertEquals(listOf("""{"result":"canceled"}"""), inputs())
    }

    @Test fun `changing the server or the token stops what was being sent`() = runTest {
        for (next in listOf(clientFor(url = "https://other.test"), clientFor(token = "other-fixture"))) {
            val sessions = HandoverSessions(backgroundScope)
            val before = chatWaiting(sessions)
            val screen = Screen(this, sessions)
            runCurrent()
            val requests = mutableListOf<Runnable>().also { held = it }
            screen.session.send(HandoverInput.Text("fixture"))
            screen.session.send(HandoverInput.Key(PageKey.Enter))
            screen.session.finish(done = true)
            runCurrent()
            screen.close()
            before.destroy()
            val after = Chat(this, sessions, opened = null, client = next)
            runCurrent()
            held = null
            requests.forEach(Runnable::run)
            advanceTimeBy(10_000)
            assertFalse(inputs().any { it.contains("Enter") || it.contains("result") })
            assertFalse(sessions.finishing("hov_1"))
            assertTrue(after.told.isEmpty())
            after.destroy()
        }
    }

    @Test fun `a result left from the previous server is not told`() = runTest {
        val sessions = HandoverSessions(backgroundScope)
        val before = chatWaiting(sessions)
        val screen = Screen(this, sessions)
        runCurrent()
        status = { 401 }
        screen.session.finish(done = true)
        screen.close()
        before.destroy()
        runCurrent()
        for (next in listOf(clientFor(url = "https://other.test"), clientFor())) {
            val after = Chat(this, sessions, opened = null, client = next)
            runCurrent()
            assertTrue(after.told.isEmpty())
            after.destroy()
        }
    }

    @Test fun `giving up from the card removes it only when the server knows`() = runTest {
        listed = "[${handoverJson("hov_1")}]"
        val told = mutableListOf<String>()
        val handovers = BrowserHandovers(client, mutableStateOf(null), told::add)
        handovers.sync()
        val waiting = handovers.waiting.single()
        status = { 0 }
        handovers.cancel(waiting)
        assertEquals("그만둔다고 알리지 못했습니다. 다시 눌러 주세요.", told.last())
        assertEquals(listOf(waiting), handovers.waiting)
        status = { 200 }
        handovers.cancel(waiting)
        assertEquals("직접 확인을 그만두었습니다.", told.last())
        assertTrue(handovers.waiting.isEmpty())
    }
}
