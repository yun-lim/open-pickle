package com.openpickle.app.machub

import com.openpickle.app.data.ConnectionSettings
import java.io.IOException
import kotlinx.coroutines.runBlocking
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MacHubClientTest {
    private val requests = mutableListOf<Request>()

    private fun client(status: Int, body: String, url: String = "https://example.test/runtime") = MacHubClient(
        ConnectionSettings(url, "fixture-only"),
        OkHttpClient.Builder().addInterceptor { chain ->
            requests += chain.request()
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(status).message("Synthetic fixture")
                .body(body.toResponseBody("application/json".toMediaType())).build()
        }.build(),
    )

    private fun failure(block: suspend () -> Unit): IOException? = runBlocking {
        try {
            block()
            null
        } catch (error: IOException) {
            error
        }
    }

    private fun sentBody() = Buffer().also { requests.single().body!!.writeTo(it) }.readUtf8()

    @Test fun `prepare sends the pairing token but never the enrollment secret`() = runBlocking {
        val ticket = EnrollTicket("https://mac.example.test", "enr_x", utf8("top-secret"), "nd_a", "xk_a", "pair", "nd_b")
        client(200, "{}").prepareEnroll(ticket)
        assertEquals("https://example.test/runtime/api/v1/machub/enroll/prepare", requests.single().url.toString())
        assertEquals("Bearer fixture-only", requests.single().header("Authorization"))
        assertEquals(
            """{"commander_node_id":"nd_b","executor_key_id":"xk_a","executor_node_id":"nd_a","origin":"https://mac.example.test","pairing_token":"pair"}""",
            sentBody(),
        )
        assertFalse(sentBody().contains(b64uEncode(ticket.secret)))
    }

    @Test fun `submit sends proofs as base64url strings`() = runBlocking {
        client(200, """{"status":"pending_local_confirmation"}""").submitEnroll("{}", byteArrayOf(1), byteArrayOf(2))
        assertEquals("""{"bind_tag":"AQ","device_sig":"Ag","statement_canonical":"{}"}""", sentBody())
    }

    @Test fun `relay separates a refusal from an unknown result`() {
        assertEquals(mapOf("a" to 1L), runBlocking { client(200, """{"result":{"a":1}}""").relay("m", emptyMap()) })
        assertTrue(failure { client(200, """{"error":{"code":-32001,"symbol":"X"}}""").relay("m", emptyMap()) } is MacHubRefused)
        val uncertain = """{"error":{"code":-32011,"symbol":"X","detail":"uncertain_effect"}}"""
        assertTrue(failure { client(200, uncertain).relay("m", emptyMap()) } is MacHubUnreachable)
        assertTrue(failure { client(200, """{"result":{"a":1.5}}""").relay("m", emptyMap()) } is MacHubUnreachable)
        assertTrue(failure { client(200, "not json").relay("m", emptyMap()) } is MacHubUnreachable)
    }

    @Test fun `http failure keeps the status and the server's message`() {
        val error = failure { client(409, """{"error":{"code":"X","message":"이미 연결됨"}}""").status() } as MacHubRefused
        assertEquals(409, error.status)
        assertEquals("이미 연결됨", error.detail)
        assertTrue(failure { client(302, "").status() } is MacHubRefused)
        fun isUncertain(code: String) =
            (failure { client(502, """{"error":{"code":"$code","message":"m"}}""").status() } as MacHubRefused).isUncertain
        assertTrue(isUncertain("machub_outcome_unknown"))
        assertFalse(isUncertain("machub_unreachable") || error.isUncertain)
    }

    @Test fun `cleartext to a public host sends nothing`() {
        assertTrue(failure { client(200, "{}", "http://example.com").status() } is MacHubUnreachable)
        assertTrue(requests.isEmpty())
    }
}
