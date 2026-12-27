package com.openpickle.app.data

import java.io.Closeable
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.Collections
import kotlin.concurrent.thread
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import okio.buffer
import okio.source
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** 계속 쓸 것처럼 답하고 바로 끊는 서버에도 다음 요청이 닿는지 본다. */
class RuntimeHttpTest {
    private val settings = ConnectionSettings("https://example.test", "fixture-only")

    private class HangUpServer(private val answer: (String) -> Pair<Int, String>) : Closeable {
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
            socket.getOutputStream().write("HTTP/1.1 $code Fixture\r\nContent-Length: ${bytes.size}\r\n\r\n".toByteArray() + bytes)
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
}
