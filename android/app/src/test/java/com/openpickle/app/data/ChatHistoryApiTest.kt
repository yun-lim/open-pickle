package com.openpickle.app.data

import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.UUID
import kotlin.concurrent.thread
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatHistoryApiTest {
    private data class RecordedRequest(val line: String, val headers: String, val body: String)

    private fun withJsonServer(payload: String, block: (RuntimeApiClient, () -> List<RecordedRequest>) -> Unit) {
        val requests = mutableListOf<RecordedRequest>()
        val snapshot: () -> List<RecordedRequest> = { synchronized(requests) { requests.toList() } }
        ServerSocket(0, 10, InetAddress.getByName("127.0.0.1")).use { server ->
            val fixture = thread(name = "loopback-chat-history", isDaemon = true) {
                runCatching {
                    while (!server.isClosed) {
                        server.accept().use { call -> respond(call, payload, requests) }
                    }
                }
            }
            try {
                val api = RuntimeApiClient("http://127.0.0.1:${server.localPort}", "fixture-token")
                block(api, snapshot)
            } finally {
                server.close()
                fixture.join(2_000)
            }
        }
    }

    private fun readLine(input: java.io.InputStream): String {
        val bytes = mutableListOf<Byte>()
        while (true) {
            val next = input.read()
            if (next < 0 || next == '\n'.code) break
            if (next != '\r'.code) bytes += next.toByte()
        }
        return String(bytes.toByteArray(), Charsets.US_ASCII)
    }

    private fun respond(call: Socket, payload: String, requests: MutableList<RecordedRequest>) {
        call.soTimeout = 2_000
        val input = call.getInputStream()
        val line = readLine(input)
        var length = 0
        val headers = StringBuilder()
        while (true) {
            val header = readLine(input)
            if (header.isEmpty()) break
            headers.append(header).append('\n')
            if (header.startsWith("Content-Length:", ignoreCase = true)) {
                length = header.substringAfter(':').trim().toInt()
            }
        }
        val bytesBuffer = ByteArray(length)
        var read = 0
        while (read < length) {
            val count = input.read(bytesBuffer, read, length - read)
            if (count < 0) break
            read += count
        }
        val body = String(bytesBuffer, 0, read, Charsets.UTF_8)
        synchronized(requests) { requests += RecordedRequest(line, headers.toString(), body) }
        val bytes = payload.toByteArray(Charsets.UTF_8)
        call.getOutputStream().write(
            ("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${bytes.size}\r\nConnection: close\r\n\r\n")
                .toByteArray(Charsets.US_ASCII) + bytes,
        )
    }

    @Test
    fun `messages are fetched from the runtime chat endpoint with conversation and limit`() {
        val payload = """
            {"items":[
              {"id":"msg_1","conversation_id":"conv_a","role":"user","text":"안녕","task_id":"task_1","created_at":"2026-12-27T01:00:00Z"},
              {"id":"msg_2","conversation_id":"conv_a","role":"assistant","text":"안녕하세요"}
            ],"next_cursor":null}
        """.trimIndent()
        withJsonServer(payload) { api, requests ->
            val page = runBlocking { api.listMessages("conv_a", limit = 50) }
            val sent = requests()
            assertEquals(
                "GET /api/v1/chat/messages?conversation_id=conv_a&limit=50 HTTP/1.1",
                sent.single().line,
            )
            assertTrue(sent.single().headers.contains("Authorization: Bearer fixture-token"))
            assertEquals(listOf("msg_1", "msg_2"), page.items.map { it.id })
            assertEquals("user", page.items.first().role)
            assertEquals("안녕", page.items.first().text)
            assertEquals("task_1", page.items.first().taskId)
            assertEquals(null, page.nextCursor)
        }
    }

    @Test
    fun `each chat send carries a client message id and a retry reuses it`() {
        val payload =
            """{"message_id":"msg_u","conversation_id":"conv_new","run_id":"run_1","task_id":"task_1","status":"queued","created_at":"2026-12-27T01:00:00Z"}"""
        withJsonServer(payload) { api, requests ->
            val first = runBlocking { api.sendMessage("안녕") }
            assertEquals("conv_new", first.conversationId)
            assertEquals("msg_u", first.messageId)
            runBlocking { api.sendMessage("안녕", null, "retry-id-1") }

            val sent = requests()
            assertEquals(2, sent.size)
            assertTrue(sent.all { it.line == "POST /api/v1/chat/messages HTTP/1.1" })
            val generated = Json.parseToJsonElement(sent[0].body).jsonObject
                .getValue("client_message_id").jsonPrimitive.content
            assertEquals(generated, UUID.fromString(generated).toString())
            assertEquals("안녕", Json.parseToJsonElement(sent[0].body).jsonObject.getValue("text").jsonPrimitive.content)
            val retried = Json.parseToJsonElement(sent[1].body).jsonObject
            assertEquals("retry-id-1", retried.getValue("client_message_id").jsonPrimitive.content)
        }
    }
}
