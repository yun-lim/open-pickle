package com.openpickle.app.data

import java.io.File
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.file.Files
import java.time.Instant
import java.util.UUID
import kotlin.concurrent.thread
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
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
                "GET /api/v1/conversations/conv_a/messages?limit=50 HTTP/1.1",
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
    fun `하나뿐인 채팅의 id 를 묻고 앞의 글을 이어 읽는다`() {
        val conversation = """{"id":"conv_main","title":null,"created_at":"2026-12-27T01:00:00Z","updated_at":"2026-12-27T01:00:00Z"}"""
        withJsonServer(conversation) { api, requests ->
            assertEquals("conv_main", runBlocking { api.mainConversation() }.id)
            assertEquals("GET /api/v1/conversations/main HTTP/1.1", requests().single().line)
            assertTrue(requests().single().headers.contains("Authorization: Bearer fixture-token"))
        }
        withJsonServer("""{"items":[],"next_cursor":"msg_0"}""") { api, requests ->
            val page = runBlocking { api.listMessages("conv_main", 50, cursor = "msg_9") }
            assertEquals("GET /api/v1/conversations/conv_main/messages?limit=50&cursor=msg_9 HTTP/1.1", requests().single().line)
            assertEquals("msg_0", page.nextCursor)
        }
    }

    @Test
    fun `찾은 글부터 뒤로 읽고 날짜부터도 읽는다`() {
        val page = """{"items":[],"next_cursor":"msg_3","newer_cursor":"msg_9"}"""
        withJsonServer(page) { api, requests ->
            val read = runBlocking { api.messagesFrom("conv_main", "msg_3", 50) }
            assertEquals("msg_3" to "msg_9", read.nextCursor to read.newerCursor)
            runBlocking { api.messagesSince("conv_main", Instant.parse("2026-12-02T15:00:00Z"), 50) }
            assertEquals(
                listOf(
                    "GET /api/v1/conversations/conv_main/messages?limit=50&from_message_id=msg_3 HTTP/1.1",
                    "GET /api/v1/conversations/conv_main/messages?limit=50&since=2026-12-02T15%3A00%3A00Z HTTP/1.1",
                ),
                requests().map { it.line.replace("T15:00:00Z", "T15%3A00%3A00Z") },
            )
        }
    }

    @Test
    fun `찾는 말은 주소가 아니라 본문으로 보낸다`() {
        val found = """{"items":[{"id":"m1","role":"user","text":"병원 예약","created_at":"2026-12-27T01:00:00Z","found":["병원"]}],"next_cursor":"m1"}"""
        withJsonServer(found) { api, requests ->
            val page = runBlocking { api.searchMessages("conv_main", "병원", "m9") }
            assertEquals(listOf("병원"), page.items.single().found)
            assertEquals("m1", page.nextCursor)
            runBlocking { api.searchMessages("conv_main", "병원") }
            val (next, first) = requests()
            assertEquals("POST /api/v1/conversations/conv_main/messages/search HTTP/1.1", next.line)
            assertEquals("""{"text":"병원","cursor":"m9"}""", next.body)
            assertEquals("""{"text":"병원"}""", first.body)
        }
    }

    @Test
    fun `주고받은 파일은 고른 종류만 묻는다`() {
        val files = """{"items":[{"message_id":"m1","sent_at":"2026-12-27T01:00:00Z","file":{"id":"f1","name":"a.pdf","mime":"application/pdf","size":3,"kind":"pdf"}}]}"""
        withJsonServer(files) { api, requests ->
            val page = runBlocking { api.sharedFiles("conv_main", listOf("pdf", "text"), "f9") }
            assertEquals("m1" to "f1", page.items.single().run { messageId to file.id })
            assertEquals(
                "GET /api/v1/conversations/conv_main/files?kind=pdf&kind=text&cursor=f9 HTTP/1.1", requests().single().line,
            )
        }
    }

    @Test
    fun `a file is uploaded as a form and its id travels with the message`() {
        val stored = """{"id":"file_1","name":"영수증.jpg","mime":"image/jpeg","size":3,"kind":"image","created_at":"2026-12-27T01:00:00Z"}"""
        withJsonServer(stored) { api, requests ->
            val file = runBlocking { api.uploadFile("영수증.jpg", "image/jpeg", "abc".toByteArray()) }
            assertEquals(RuntimeApiClient.FileDto("file_1", "영수증.jpg", "image/jpeg", 3, "image"), file)
            val sent = requests().single()
            assertEquals("POST /api/v1/files HTTP/1.1", sent.line)
            assertTrue(sent.headers.contains("Authorization: Bearer fixture-token"))
            assertTrue(sent.headers.contains("Content-Type: multipart/form-data"))
            assertTrue(sent.body.contains("form-data; name=\"file\"; filename=\"영수증.jpg\""))
            assertTrue(sent.body.contains("Content-Type: image/jpeg") && sent.body.contains("abc"))
        }
        val accepted = """{"message_id":"m","conversation_id":"c","run_id":"r","task_id":"t","status":"queued"}"""
        withJsonServer(accepted) { api, requests ->
            runBlocking { api.sendMessage("", null, "id-1", listOf("file_1")) }
            runBlocking { api.sendMessage("안녕") }
            val (withFile, plain) = requests().map { Json.parseToJsonElement(it.body).jsonObject }
            assertEquals("""["file_1"]""", withFile.getValue("file_ids").toString())
            assertEquals("", withFile.getValue("text").jsonPrimitive.content)
            assertTrue("file_ids" !in plain)
        }
    }

    @Test
    fun `답장한 글의 id 는 답장일 때만 보낸다`() {
        val accepted = """{"message_id":"m","conversation_id":"c","run_id":"r","task_id":"t","status":"queued"}"""
        withJsonServer(accepted) { api, requests ->
            runBlocking { api.sendMessage("그거 내일로", "c", "id-1", replyTo = "msg_1") }
            runBlocking { api.sendMessage("안녕", "c", "id-2") }
            val (reply, plain) = requests().map { Json.parseToJsonElement(it.body).jsonObject }
            assertEquals("msg_1", reply.getValue("reply_to_message_id").jsonPrimitive.content)
            assertTrue("reply_to_message_id" !in plain)
        }
        val listed = """{"items":[{"id":"m2","conversation_id":"c","role":"user","text":"그거","reply_to_message_id":"m1","answered_by_task_id":"t1"}]}"""
        withJsonServer(listed) { api, _ ->
            val message = runBlocking { api.listMessages("c") }.items.single()
            assertEquals("m1" to "t1", message.replyTo to message.answeredBy)
        }
    }

    @Test
    fun `a download keeps only a complete file`() {
        val folder = Files.createTempDirectory("attachments").toFile()
        try {
            val target = File(folder, "a.txt")
            withJsonServer("내용") { api, requests ->
                runBlocking { api.downloadFile("file_1", target) }
                assertEquals("GET /api/v1/files/file_1 HTTP/1.1", requests().single().line)
            }
            assertEquals("내용", target.readText())
            assertEquals(listOf("a.txt"), folder.list()?.toList())

            val broken = File(folder, "b.txt")
            ServerSocket(0, 10, InetAddress.getByName("127.0.0.1")).use { server ->
                thread(isDaemon = true) {
                    server.accept().use { call ->
                        while (readLine(call.getInputStream()).isNotEmpty()) Unit
                        call.getOutputStream().write("HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nhalf".toByteArray())
                    }
                }
                val api = RuntimeApiClient("http://127.0.0.1:${server.localPort}", "fixture-token")
                assertThrows(IOException::class.java) { runBlocking { api.downloadFile("file_2", broken) } }
            }
            assertTrue(!broken.exists())
        } finally {
            folder.deleteRecursively()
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
