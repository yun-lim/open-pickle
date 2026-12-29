package com.openpickle.app.data

import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import kotlin.concurrent.thread
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class HandoverClientTest {
    private val requests = mutableListOf<Request>()
    private val base = "https://example.test/runtime/api/v1/browser/handovers"
    private val waiting = """{"id":"hov_1","conversation_id":"conv","task_id":"task","site":"www.korail.com","title":"로그인",
        "reason":"로그인이 필요합니다","status":"waiting","width":420,"height":800,
        "created_at":"2026-12-27T12:00:00Z","expires_at":"2026-12-27T12:10:00Z"}"""

    private fun client(
        status: Int = 200,
        body: ByteArray = ByteArray(0),
        url: String = "https://example.test/runtime",
        location: String? = null,
        site: String? = null,
        wait: String? = null,
        screen: String? = null,
    ) = HandoverClient(ConnectionSettings(url, "fixture-only"), OkHttpClient.Builder().addInterceptor { chain ->
        requests += chain.request()
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1)
            .code(status).message("Synthetic fixture").apply { location?.let { header("Location", it) } }
            .apply { site?.let { header("X-Handover-Site", it) } }
            .apply { wait?.let { header("X-Handover-Wait-Ms", it) } }
            .apply { screen?.let { header("X-Handover-Screen", it) } }
            .body(body.toResponseBody("application/octet-stream".toMediaType())).build()
    }.build())

    private fun Request.json() = Json.parseToJsonElement(Buffer().also { body!!.writeTo(it) }.readUtf8())

    @Test fun `waiting handovers are listed with the token`() = runBlocking {
        val items = client(body = """{"items":[$waiting]}""".toByteArray()).waiting()
        assertEquals(
            Handover("hov_1", "www.korail.com", "로그인이 필요합니다", "waiting", 420, 800, "2026-12-27T12:10:00Z"),
            items.single(),
        )
        assertEquals(base, requests.single().url.toString())
        assertEquals("Bearer fixture-only", requests.single().header("Authorization"))
    }

    @Test fun `an unreadable list is a failure and not an empty one`() {
        listOf(client(503), client(404), client(200, "{}".toByteArray())).forEach {
            assertThrows(IOException::class.java) { runBlocking { it.waiting() } }
        }
    }

    @Test fun `the screen is a picture until the handover ends`() = runBlocking {
        val picture = byteArrayOf(-1, -40, 3)
        assertArrayEquals(picture, (client(body = picture).screen("hov_1") as HandoverReply.Ok).value)
        assertEquals("$base/hov_1/screen", requests.single().url.toString())
        assertEquals(HandoverReply.Ended, client(410).screen("hov_1"))
        assertEquals(HandoverReply.Ended, client(404).screen("hov_1"))
        assertEquals(HandoverReply.SignInRequired, client(401).screen("hov_1"))
        assertEquals(HandoverReply.Unconfirmed, client(502).screen("hov_1"))
        assertEquals(HandoverReply.Unconfirmed, client(200, ByteArray(8 * 1024 * 1024 + 1)).screen("hov_1"))
    }

    @Test fun `the picture says which site it shows`() = runBlocking {
        fun site(name: String?) = runBlocking { (client(site = name).screen("hov_1") as HandoverReply.Ok).site }
        assertEquals("pay.example.com", site("pay.example.com"))
        assertEquals("", site(""))
        assertEquals(null, site(null))
    }

    @Test fun `the picture says how long to wait before a tap counts`() = runBlocking {
        fun wait(millis: String?) =
            runBlocking { (client(wait = millis).screen("hov_1") as HandoverReply.Ok).waitMillis }
        assertEquals(1_500, wait("1500"))
        listOf("0", null, "", "1.5").forEach { assertEquals(0, wait(it)) }
    }

    @Test fun `an input says which picture it was made on`() = runBlocking {
        fun screen(number: String?) = runBlocking { (client(screen = number).screen("hov_1") as HandoverReply.Ok).screen }
        assertEquals("3", screen("3"))
        assertEquals(null, screen(null))
        val tap = HandoverInput.Tap(0.5f, 0.25f)
        client(204).send("hov_1", tap, "3")
        assertEquals("3", requests.last().header("X-Handover-Screen"))
        assertEquals(HandoverReply.Moved, client(412).send("hov_1", tap, "3"))
        // 번호를 알려 주지 않는 옛 서버에는 보내지 않는다.
        client(204).send("hov_1", tap)
        assertEquals(null, requests.last().header("X-Handover-Screen"))
    }

    @Test fun `the list is read again when the server had closed the idle connection`() = runBlocking {
        ServerSocket(0, 5, InetAddress.getByName("127.0.0.1")).use { server ->
            val body = """{"items":[$waiting]}""".toByteArray()
            thread(isDaemon = true) {
                runCatching {
                    while (true) server.accept().use { socket ->
                        val lines = socket.getInputStream().bufferedReader()
                        while (lines.readLine().isNotEmpty()) Unit
                        socket.getOutputStream().apply {
                            write("HTTP/1.1 200 OK\r\nContent-Length: ${body.size}\r\n\r\n".toByteArray() + body)
                            flush()
                        }
                    }
                }
            }
            val client = HandoverClient(ConnectionSettings("http://127.0.0.1:${server.localPort}", "fixture-only"))
            repeat(5) { assertEquals("hov_1", client.waiting().single().id) }
        }
    }

    @Test fun `every input is sent in the agreed shape`() = runBlocking {
        val agreed = listOf(
            HandoverInput.Tap(0.5f, 0.25f) to """{"type":"tap","x":0.5,"y":0.25}""",
            HandoverInput.Drag(0.1f, 0.5f, 0.8f, 0.5f) to """{"type":"drag","x":0.1,"y":0.5,"to_x":0.8,"to_y":0.5}""",
            HandoverInput.Text("비밀 1!\"") to """{"type":"text","text":"비밀 1!\""}""",
            HandoverInput.Key(PageKey.Enter) to """{"type":"key","key":"Enter"}""",
            HandoverInput.Key(PageKey.Backspace) to """{"type":"key","key":"Backspace"}""",
            HandoverInput.Key(PageKey.Tab) to """{"type":"key","key":"Tab"}""",
            HandoverInput.Scroll(-0.6f) to """{"type":"scroll","dy":-0.6}""",
            HandoverInput.Back to """{"type":"back"}""",
        )
        agreed.forEach { (input, body) ->
            assertEquals(HandoverReply.Ok(Unit), client(204).send("hov_1", input))
            assertEquals("POST", requests.last().method)
            assertEquals("$base/hov_1/input", requests.last().url.toString())
            assertEquals(Json.parseToJsonElement(body), requests.last().json())
        }
        assertEquals(HandoverReply.Rejected, client(422).send("hov_1", HandoverInput.Back))
        assertEquals(HandoverReply.Unconfirmed, client(500).send("hov_1", HandoverInput.Back))
    }

    @Test fun `typed text stays out of diagnostic strings`() {
        assertFalse(HandoverInput.Text("fixture-password").toString().contains("fixture"))
    }

    @Test fun `finishing reports the result and a different earlier result means it is over`() = runBlocking {
        val done = waiting.replace("waiting", "done").toByteArray()
        val reply = client(body = done).finish("hov_1", done = true) as HandoverReply.Ok
        assertEquals("done", reply.value.status)
        assertEquals("$base/hov_1/finish", requests.last().url.toString())
        assertEquals(Json.parseToJsonElement("""{"result":"done"}"""), requests.last().json())
        assertEquals(HandoverReply.Ended, client(409).finish("hov_1", done = false))
        assertEquals(Json.parseToJsonElement("""{"result":"canceled"}"""), requests.last().json())
    }

    @Test fun `without HTTPS neither the screen nor input leaves the phone but giving up works`() = runBlocking {
        val plain = client(body = waiting.replace("waiting", "canceled").toByteArray(), url = "http://pickle.example.ts.net")
        assertFalse(plain.secure)
        assertEquals(HandoverReply.InsecureConnection, plain.screen("hov_1"))
        assertEquals(HandoverReply.InsecureConnection, plain.send("hov_1", HandoverInput.Text("fixture")))
        assertTrue(requests.isEmpty())
        assertTrue(plain.finish("hov_1", done = false) is HandoverReply.Ok)
    }

    @Test fun `a redirect is not followed`() = runBlocking {
        val moved = client(302, location = "https://other.test/")
        assertEquals(HandoverReply.Unconfirmed, moved.send("hov_1", HandoverInput.Text("fixture")))
        assertEquals("example.test", requests.single().url.host)
    }
}
