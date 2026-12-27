package com.openpickle.app.data

import java.io.Closeable
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.Collections
import kotlin.concurrent.thread
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.OkHttpClient
import okio.buffer
import okio.source
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

/** 계속 쓸 것처럼 답하고 바로 끊는 서버에도 다음 요청이 닿는지 본다. */
class RuntimeHttpTest {
    private val settings = ConnectionSettings("https://example.test", "fixture-only")

    /** [missing] 은 보내겠다고 하고 보내지 않는 바이트 수다. 0 보다 크면 답이 중간에 끊긴다. */
    private class HangUpServer(
        private val header: String = "",
        private val missing: Int = 0,
        private val answer: (String) -> Pair<Int, String>,
    ) : Closeable {
        private val server = ServerSocket(0, 5, InetAddress.getLoopbackAddress())
        val port = server.localPort
        val requests: MutableList<String> = Collections.synchronizedList(mutableListOf())

        /** 앱은 https 로 부르고, 시험에서는 이 서버로 돌린다. */
        val client = OkHttpClient.Builder().addInterceptor { chain ->
            val url = chain.request().url.newBuilder().scheme("http").host("127.0.0.1").port(port).build()
            chain.proceed(chain.request().newBuilder().url(url).build())
        }.build()

        init {
            thread(isDaemon = true) {
                while (!server.isClosed) runCatching { server.accept().use(::reply) }
            }
        }

        private fun reply(socket: Socket) {
            val input = socket.source().buffer()
            val request = input.readUtf8LineStrict().substringBeforeLast(' ')
            val headers = generateSequence { input.readUtf8LineStrict().ifEmpty { null } }.toList()
            headers.find { it.startsWith("Content-Length:", ignoreCase = true) }
                ?.let { input.skip(it.substringAfter(':').trim().toLong()) }
            requests += request
            val (code, body) = answer(request)
            val bytes = body.toByteArray()
            val head = "HTTP/1.1 $code Fixture\r\n${header}Content-Length: ${bytes.size + missing}\r\n\r\n"
            socket.getOutputStream().write(head.toByteArray() + bytes)
        }

        override fun close() = server.close()
    }

    @Test
    fun `서버가 쉬는 연결을 끊은 뒤에도 다음 요청은 새로 연결해 보낸다`() = HangUpServer { 200 to "ok" }.use { server ->
        val http = RuntimeHttp(settings, server.client)
        runBlocking {
            assertEquals(RuntimeReply.Answered(200, "ok"), http.send("GET", "/a"))
            assertEquals(RuntimeReply.Answered(200, "ok"), http.send("DELETE", "/a"))
        }
    }

    @Test
    fun `기억은 끊긴 연결 뒤에도 읽고 저장한다`() = HangUpServer {
        if (it.startsWith("GET")) 200 to """{"items":[]}""" else 201 to """{"id":"mem_1","content":"가"}"""
    }.use { server ->
        val memories = MemoryClient(settings, server.client)
        runBlocking {
            assertEquals(MemoryListState.Available(emptyList()), memories.list())
            assertEquals(MemoryWriteResult.Saved(MemoryItem("mem_1", "가")), memories.add("가"))
            assertEquals(MemoryListState.Available(emptyList()), memories.list())
        }
        assertEquals(listOf("GET", "POST", "GET"), server.requests.map { it.substringBefore(' ') })
    }

    @Test
    fun `볼트는 끊긴 연결 뒤에도 한 번씩만 저장한다`() = HangUpServer { 201 to """{"id":"vlt_1","kind":"secret"}""" }.use { server ->
        val vault = VaultInputClient(settings.runtimeUrl, settings.apiToken, server.client)
        val item = VaultItemInput.create(VaultItemKind.Secret, "fixture", "example.test", mapOf("value" to "fixture"))!!
        runBlocking { repeat(2) { assertEquals(VaultSave.Saved, vault.save(item)) } }
        assertEquals(2, server.requests.size)
    }

    @Test
    fun `채팅은 끊긴 연결 뒤에도 한 번씩만 보낸다`() = HangUpServer {
        if (it.startsWith("GET")) 200 to """{"id":"conv_1"}"""
        else 202 to """{"message_id":"msg_1","conversation_id":"conv_1","run_id":"run_1","task_id":"task_1","status":"queued"}"""
    }.use { server ->
        val api = RuntimeApiClient("http://127.0.0.1:${server.port}", settings.apiToken)
        runBlocking {
            assertEquals("conv_1", api.mainConversation().id)
            repeat(2) { assertEquals("msg_1", api.sendMessage("안녕", "conv_1").messageId) }
            assertEquals("conv_1", api.mainConversation().id)
        }
        assertEquals(listOf("GET", "POST", "POST", "GET"), server.requests.map { it.substringBefore(' ') })
    }

    @Test
    fun `승인은 끊긴 연결 뒤에도 한 번만 보낸다`() = HangUpServer {
        val approval = """{"id":"apr_1","task_id":"task_1","tool_name":"demo","summary":"fixture","risk":"high","status":"approved","expires_at":""}"""
        200 to if (it.startsWith("GET")) """{"items":[]}""" else """{"approval":$approval,"task":{"id":"task_1","status":"queued"}}"""
    }.use { server ->
        val api = RuntimeApiClient("http://127.0.0.1:${server.port}", settings.apiToken)
        runBlocking {
            assertTrue(api.listPendingApprovals().items.isEmpty())
            assertEquals("approved", api.decideApproval("apr_1", "approve").approval.status)
        }
        assertEquals(listOf("GET", "POST"), server.requests.map { it.substringBefore(' ') })
    }

    @Test
    fun `답이 중간에 끊겨도 기다리지 않고 끝난다`() = HangUpServer(missing = 10) { 201 to "{" }.use { server ->
        val item = VaultItemInput.create(VaultItemKind.Secret, "fixture", "example.test", mapOf("value" to "fixture"))!!
        val api = RuntimeApiClient("http://127.0.0.1:${server.port}", settings.apiToken)
        runBlocking {
            withTimeout(5_000) {
                assertEquals(RuntimeReply.NoAnswer, RuntimeHttp(settings, server.client).send("POST", "/a"))
                assertEquals(VaultSave.Unconfirmed, VaultInputClient(settings.runtimeUrl, settings.apiToken, server.client).save(item))
                assertEquals(HandoverReply.Unconfirmed, HandoverClient(settings, server.client).finish("a", done = true))
                assertThrows(IOException::class.java) { runBlocking { api.sendMessage("안녕") } }
                assertEquals(MemoryWriteResult.Unconfirmed, MemoryClient(settings, server.client).add("가"))
            }
        }
    }

    @Test
    fun `서버가 바로 다시 보내라고 해도 쓰기는 한 번만 보낸다`() = HangUpServer(
        // 끊는다고 알려야 OkHttp 가 새로 연결해 다시 보낸다.
        header = "Retry-After: 0\r\nConnection: close\r\n",
    ) { 503 to "" }.use { server ->
        val memories = MemoryClient(settings, server.client)
        val schedules = ScheduleListClient(settings, server.client)
        val google = ConnectorClient(settings, server.client)
        val body = ScheduleWriteBody(title = "날씨", prompt = "알려 줘", scheduleType = SCHEDULE_DAILY, dailyTime = "09:00", timezone = "Asia/Seoul")
        runBlocking {
            memories.add("가")
            memories.update("m", "나")
            memories.delete("m")
            schedules.create(body, emptySet(), emptyList())
            schedules.setEnabled("s", false)
            schedules.run("s")
            schedules.delete("s")
            google.authorize()
            google.disconnect()
        }
        assertEquals(
            listOf(
                "POST /api/v1/memories", "PATCH /api/v1/memories/m", "DELETE /api/v1/memories/m",
                "POST /api/v1/schedules", "PATCH /api/v1/schedules/s", "POST /api/v1/schedules/s/run", "DELETE /api/v1/schedules/s",
                "POST /api/v1/connectors/google/authorize", "DELETE /api/v1/connectors/google",
            ),
            server.requests.filterNot { it.startsWith("GET") },
        )
    }
}
