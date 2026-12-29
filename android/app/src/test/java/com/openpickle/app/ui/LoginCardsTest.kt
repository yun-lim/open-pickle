package com.openpickle.app.ui

import androidx.compose.runtime.mutableStateOf
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.LoginClient
import java.io.IOException
import java.util.concurrent.AbstractExecutorService
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import okhttp3.Dispatcher
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LoginCardsTest {
    /** 가짜 시계와 맞도록 요청을 그 자리에서 처리한다. */
    private val inline = object : AbstractExecutorService() {
        override fun execute(command: Runnable) = command.run()
        override fun shutdown() = Unit
        override fun shutdownNow(): List<Runnable> = emptyList()
        override fun isShutdown() = false
        override fun isTerminated() = false
        override fun awaitTermination(timeout: Long, unit: TimeUnit) = true
    }

    private val seen = mutableListOf<String>()
    private var answer: (String) -> Pair<Int, String> = { 200 to """{"items":[]}""" }
    private val http = OkHttpClient.Builder().dispatcher(Dispatcher(inline)).addInterceptor { chain ->
        val what = chain.request().url.pathSegments.last()
        seen += what
        val (code, body) = answer(what)
        if (code == 0) throw IOException("offline")
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(code).message("fixture")
            .body(body.toResponseBody()).build()
    }.build()

    private val settings = ConnectionSettings("https://example.test", "fixture-only")
    private val told = mutableListOf<String>()
    private val opened = mutableStateOf<String?>(null)
    private val handovers = BrowserHandovers(HandoverClient(settings, http), mutableStateOf(null)) {}
    private val logins = LoginCards(LoginClient(settings, http), opened, told::add, handovers::openNext)

    private fun card(id: String = "lgn_1", status: String = "waiting", logIn: Boolean = false) =
        """{"id":"$id","task_id":"task_1","site":"example.com","host":"www.example.com","status":"$status",
            "log_in":$logIn,"expires_at":"2026-12-28T12:10:00Z"}"""

    private fun event(card: String) = logins.onEvent(Json.parseToJsonElement("""{"login":$card}""").jsonObject)

    private fun handover(task: String) = Json.parseToJsonElement(
        """{"handover":{"id":"hov_$task","task_id":"$task","site":"example.com","reason":"로그인","status":"waiting",
            "width":420,"height":800,"expires_at":"2026-12-28T12:10:00Z"}}""",
    ).jsonObject

    @Test
    fun `카드가 끝나면 열린 시트를 닫고 한 번만 알린다`() {
        event(card())
        logins.open("lgn_1")
        assertNotNull(logins.opened)
        event(card(status = "saved", logIn = true))
        event(card(status = "saved", logIn = true))
        assertNull(opened.value)
        assertTrue(logins.waiting.isEmpty())
        assertEquals(listOf("볼트에 저장했습니다. 비서가 로그인합니다."), told)
    }

    @Test
    fun `결제 카드가 끝나면 로그인이라고 하지 않는다`() {
        fun pay(status: String, fill: Boolean = false) = card(status = status, logIn = fill).replace("{\"id\"", "{\"kind\":\"card\",\"id\"")
        for (end in listOf(pay("saved", fill = true), pay("saved"), pay("direct"), pay("canceled"), pay("expired"))) {
            event(pay("waiting"))
            assertTrue(logins.waiting.single().isCard)
            event(end)
        }
        assertEquals(
            listOf(
                "볼트에 저장했습니다. 비서가 칸에 넣습니다.", "볼트에 저장했습니다. 비서가 이어서 합니다.",
                "직접 적을 화면을 준비하고 있습니다.", "카드를 저장하지 않기로 했습니다.", "카드를 적을 시간이 지났습니다.",
            ),
            told,
        )
    }

    @Test
    fun `알림에서 열면 목록에서 찾아 열고 끝난 카드면 그렇게 알린다`() = runTest {
        logins.open("lgn_1")
        answer = { 200 to """{"items":[${card()}]}""" }
        logins.sync()
        assertEquals("lgn_1", logins.opened?.id)
        answer = { 0 to "" }
        logins.sync()
        assertEquals("lgn_1", logins.opened?.id)
        answer = { 200 to """{"items":[]}""" }
        logins.sync()
        assertNull(opened.value)
        assertEquals(listOf("시간이 지났거나 이미 끝난 로그인 카드입니다."), told)
    }

    @Test
    fun `쓰던 카드가 있으면 다른 카드는 그것을 닫은 뒤에 연다`() = runTest {
        for (id in listOf("lgn_1", "lgn_2", "lgn_3")) event(card(id))
        logins.open("lgn_1")
        logins.open("lgn_2", writing = true)
        assertEquals("lgn_1", logins.opened?.id)
        logins.close()
        assertEquals("lgn_2", logins.opened?.id)
        logins.open("lgn_3")
        assertEquals("쓰던 글이 없으면 바로 연다", "lgn_3", logins.opened?.id)
        logins.open("lgn_1", writing = true)
        event(card("lgn_1", status = "expired"))
        event(card("lgn_3", status = "saved"))
        assertNull("기다리던 것이 먼저 끝나면 열지 않는다", opened.value)
        logins.open("lgn_2")
        logins.open("lgn_3", writing = true)
        answer = { 200 to """{"items":[${card("lgn_2")}]}""" }
        logins.sync()
        logins.close()
        assertNull(opened.value)
    }

    @Test
    fun `답을 잃으면 스스로 다시 보내지 않고 다시 누르면 저장된 것으로 끝낸다`() = runTest {
        event(card())
        suspend fun save() = logins.save(logins.waiting.single(), "fixture-user", "fixture-password", logIn = false)
        answer = { 0 to "" }
        assertEquals("저장됐는지 확인하지 못했습니다. 다시 눌러도 한 번만 저장합니다.", save())
        assertEquals(listOf("save"), seen)
        answer = { 200 to card(status = "saved") }
        assertNull(save())
        assertEquals(listOf("볼트에 저장했습니다. 비서가 이어서 합니다."), told)
    }

    @Test
    fun `저장하지 못하면 카드를 남기고 까닭을 돌려준다`() = runTest {
        event(card())
        for (code in listOf(0, 401, 422, 500)) {
            answer = { code to "{}" }
            assertNotNull(logins.save(logins.waiting.single(), "fixture-user", "fixture-password", logIn = true))
        }
        assertEquals(1, logins.waiting.size)
        assertTrue(told.isEmpty())
    }

    @Test
    fun `직접 로그인을 고르면 같은 태스크가 넘긴 화면만 바로 연다`() = runTest {
        event(card())
        answer = { 200 to card(status = "direct") }
        assertNull(logins.finish(logins.waiting.single(), direct = true))
        handovers.onEvent(handover("task_2"))
        assertNull(handovers.opened)
        handovers.onEvent(handover("task_1"))
        assertEquals("hov_task_1", handovers.opened?.id)
        handovers.close()
        handovers.onEvent(handover("task_1"))
        assertNull(handovers.opened)
    }

    @Test
    fun `화면이 답보다 먼저 넘어와도 연다`() = runTest {
        event(card())
        handovers.onEvent(handover("task_1"))
        assertNull(handovers.opened)
        answer = { 200 to card(status = "direct") }
        logins.finish(logins.waiting.single(), direct = true)
        assertEquals("hov_task_1", handovers.opened?.id)
    }

    @Test
    fun `끝났다는 이벤트가 답보다 먼저 와 시트가 닫혀도 연다`() = runTest {
        event(card())
        val sheet = Job()
        answer = {
            event(card(status = "direct"))
            sheet.cancel()
            200 to card(status = "direct")
        }
        launch(sheet) { logins.finish(logins.waiting.single(), direct = true) }.join()
        handovers.onEvent(handover("task_1"))
        assertEquals("hov_task_1", handovers.opened?.id)
        assertEquals(listOf("직접 로그인할 화면을 준비하고 있습니다."), told)
    }

    @Test
    fun `직접 로그인하겠다고 알리지 못했으면 화면이 와도 저절로 열지 않는다`() = runTest {
        event(card())
        answer = { 500 to "{}" }
        assertEquals("알리지 못했습니다. 다시 눌러 주세요.", logins.finish(logins.waiting.single(), direct = true))
        handovers.onEvent(handover("task_1"))
        assertNull(handovers.opened)
    }

    @Test
    fun `직접 로그인을 골랐다가 그만두거나 저장하면 그 일이 넘긴 화면만 저절로 열지 않는다`() = runTest {
        for (save in listOf(true, false)) for (task in listOf("task_1", "task_2")) {
            event(card())
            // 폰을 돌린 뒤 알리지 못하면 고른 기억이 남는다.
            handovers.openNext(task)
            answer = { 200 to card(status = if (save) "saved" else "canceled") }
            val login = logins.waiting.single()
            assertNull(if (save) logins.save(login, "fixture-user", "fixture-password", logIn = true) else logins.finish(login, direct = false))
            handovers.onEvent(handover(task))
            assertEquals("save=$save", if (task == "task_1") null else "hov_task_2", handovers.opened?.id)
            handovers.close()
            handovers.ended("hov_$task")
        }
    }

    @Test
    fun `그만두면 화면을 열지 않는다`() = runTest {
        event(card())
        answer = { 200 to card(status = "canceled") }
        assertNull(logins.finish(logins.waiting.single(), direct = false))
        handovers.onEvent(handover("task_1"))
        assertNull(handovers.opened)
        assertEquals(listOf("로그인하지 않기로 했습니다."), told)
    }
}
