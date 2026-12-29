package com.openpickle.app.data

import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Test

class RuleClientTest {
    private val requests = mutableListOf<String>()

    /** 서버가 아무 답이 없을 때 기다리는 시간과, 답을 다 받을 때까지의 시간(초). */
    private var waits = 0 to 0L
    private val rule = """{"id":"rule_1","instruction":"답은 짧게","said":"앞으로 짧게 답해 줘","message_id":"msg_1","enabled":true}"""

    /** 한 요청에 [code] 와 [body] 로 답한다. [code] 가 null 이면 연결이 끊긴다. */
    private fun client(code: Int?, body: String = ""): RuleClient {
        requests.clear()
        return RuleClient(
            ConnectionSettings("https://example.test", "fixture-only"),
            OkHttpClient.Builder().addInterceptor { chain ->
                val request = chain.request()
                waits = chain.readTimeoutMillis() / 1000 to TimeUnit.NANOSECONDS.toSeconds(chain.call().timeout().timeoutNanos())
                val sent = Buffer().also { request.body?.writeTo(it) }.readUtf8()
                requests += "${request.method} ${request.url.encodedPath} $sent".trim()
                Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(code ?: throw IOException("fixture"))
                    .message("fixture").body(body.toResponseBody("application/json".toMediaType())).build()
            }.build(),
        )
    }

    @Test
    fun `목록을 읽고, 규칙이 없던 때의 서버를 가려낸다`() = runBlocking {
        val listed = client(200, """{"items":[$rule,{"id":"rule_2","instruction":"존댓말","said":"","message_id":null,"enabled":false}]}""").list()
        assertEquals(
            RuleListState.Available(
                listOf(RuleItem("rule_1", "답은 짧게", "앞으로 짧게 답해 줘"), RuleItem("rule_2", "존댓말", enabled = false)),
            ),
            listed,
        )
        assertEquals(RuleListState.Unsupported, client(404).list())
        assertEquals(RuleListState.SignInRequired, client(401).list())
        assertEquals(RuleListState.Unavailable, client(500).list())
        assertEquals(RuleListState.Unavailable, client(null).list())
    }

    @Test
    fun `글과 켜짐은 바꾼 것만 보낸다`() = runBlocking {
        assertEquals("rule_1", (client(200, rule).update("rule_1", "답은 짧게") as RuleWriteResult.Saved).rule.id)
        assertEquals(listOf("""PATCH /api/v1/rules/rule_1 {"instruction":"답은 짧게"}"""), requests)
        client(200, rule).setEnabled("rule_1", false)
        assertEquals(listOf("""PATCH /api/v1/rules/rule_1 {"enabled":false}"""), requests)
        assertEquals(RuleWriteResult.Deleted, client(204).delete("rule_1"))
        assertEquals(listOf("DELETE /api/v1/rules/rule_1"), requests)
    }

    @Test
    fun `모델에 물어 확인하는 고치기만 오래 기다린다`() = runBlocking {
        client(200, rule).update("rule_1", "답은 짧게")
        assertEquals(60 to 60L, waits)
        client(200, rule).setEnabled("rule_1", false)
        assertEquals(10 to 20L, waits)
        client(204).delete("rule_1")
        assertEquals(10 to 20L, waits)
        client(200, "{}").list()
        assertEquals(10 to 20L, waits)
    }

    @Test
    fun `저장할 수 없는 까닭은 서버의 말 그대로이고, 모르면 모른다고 한다`() = runBlocking {
        val full = """{"error":{"code":"conflict","message":"켜 둔 규칙이 30개입니다."}}"""
        assertEquals(RuleWriteResult.Rejected("켜 둔 규칙이 30개입니다."), client(409, full).setEnabled("rule_1", true))
        val refused = """{"error":{"code":"validation_error","message":"승인 없이 하라는 규칙은 저장하지 않습니다."}}"""
        assertEquals(RuleWriteResult.Rejected("승인 없이 하라는 규칙은 저장하지 않습니다."), client(422, refused).update("rule_1", "묻지 마"))
        // 404 의 까닭은 영어로 온다.
        assertEquals(RuleWriteResult.NotFound, client(404, """{"error":{"message":"rule not found"}}""").update("rule_1", "가"))
        assertEquals(RuleWriteResult.NotFound, client(404).delete("rule_1"))
        assertEquals(RuleWriteResult.Unconfirmed, client(null).update("rule_1", "가"))
        assertEquals(RuleWriteResult.Unconfirmed, client(200, "{").update("rule_1", "가"))
        assertEquals(RuleWriteResult.Unavailable, client(500).update("rule_1", "가"))
    }
}
