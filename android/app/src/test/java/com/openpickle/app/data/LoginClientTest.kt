package com.openpickle.app.data

import java.io.IOException
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class LoginClientTest {
    private val requests = mutableListOf<Request>()
    private val card = """{"id":"lgn_1","conversation_id":"conv","task_id":"task_1","site":"naver.com","host":"nid.naver.com",
        "caution":null,"action":"'아이디' 칸에 넣고 '로그인' 을(를) 누릅니다","item_label":null,"status":"waiting","log_in":false,
        "created_at":"2026-12-28T12:00:00Z","expires_at":"2026-12-28T12:10:00Z"}"""

    /** null 이면 연결이 끊긴다. */
    private fun client(code: Int?, text: String = card, url: String = "https://example.test") = LoginClient(
        ConnectionSettings(url, "fixture-only"),
        OkHttpClient.Builder().addInterceptor { chain ->
            requests += chain.request()
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1)
                .code(code ?: throw IOException("fixture")).message("fixture").body(text.toResponseBody()).build()
        }.build(),
    )

    private fun sent() = requests.last().let { request ->
        "${request.method} ${request.url.encodedPath}" to
            Json.parseToJsonElement(Buffer().also { request.body!!.writeTo(it) }.readUtf8())
    }

    @Test
    fun `기다리는 카드의 사이트와 주소와 할 일을 읽는다`() = runBlocking {
        val login = client(200, """{"items":[$card]}""").waiting().single()
        assertEquals(listOf("naver.com", "nid.naver.com", "task_1"), listOf(login.site, login.host, login.taskId))
        assertEquals("'아이디' 칸에 넣고 '로그인' 을(를) 누릅니다", login.action)
        assertTrue(login.waiting)
        assertEquals("https://example.test/api/v1/vault/logins", requests.single().url.toString())
    }

    @Test
    fun `읽지 못한 목록은 빈 목록이 아니고 이 기능이 없는 서버면 비어 있다`() {
        for (code in listOf(200, 401, 500, null)) {
            assertThrows(IOException::class.java) { runBlocking { client(code, "{}").waiting() } }
        }
        assertEquals(emptyList<LoginRequest>(), runBlocking { client(404, "{}").waiting() })
    }

    @Test
    fun `적은 값은 저장할 때만 한 번 보내고 비운 아이디는 보내지 않는다`() = runBlocking {
        val saved = client(200, card.replace("waiting", "saved")).save("a/b", "fixture-user", "비밀 1!\"", logIn = true)
        assertEquals("saved", (saved as LoginReply.Ok).login.status)
        assertEquals(
            "POST /api/v1/vault/logins/a%2Fb/save" to
                Json.parseToJsonElement("""{"username":"fixture-user","password":"비밀 1!\"","log_in":true}"""),
            sent(),
        )
        client(200).save("lgn_1", "", "fixture", logIn = false)
        assertEquals(Json.parseToJsonElement("""{"password":"fixture","log_in":false}"""), sent().second)
        assertEquals(2, requests.size)
        client(200).save("lgn_1", "fixture", "fixture", logIn = false, site = "github.com")
        assertEquals(
            Json.parseToJsonElement("""{"site":"github.com","username":"fixture","password":"fixture","log_in":false}"""), sent().second,
        )
        client(200).finish("lgn_1", direct = true)
        assertEquals("POST /api/v1/vault/logins/lgn_1/finish" to Json.parseToJsonElement("""{"result":"direct"}"""), sent())
        client(200).finish("lgn_1", direct = false)
        assertEquals(Json.parseToJsonElement("""{"result":"canceled"}"""), sent().second)
    }

    @Test
    fun `저장하지 못한 까닭을 나눈다`() = runBlocking {
        suspend fun save(code: Int?) = client(code).save("lgn_1", "fixture", "fixture", logIn = true)
        for (code in listOf(404, 409, 410)) assertEquals(LoginReply.Ended, save(code))
        assertEquals(LoginReply.Rejected(null), save(422))
        val told = client(422, """{"error":{"code":"validation_error","message":"사이트를 적어 주세요"}}""")
        assertEquals(LoginReply.Rejected("사이트를 적어 주세요"), told.save("lgn_1", "fixture", "fixture", logIn = false, site = "a"))
        assertEquals(LoginReply.SignInRequired, save(401))
        for (code in listOf(302, 500, 503, null)) assertEquals(LoginReply.Unconfirmed, save(code))
        assertEquals(LoginReply.Unconfirmed, client(200, "{}").save("lgn_1", "fixture", "fixture", logIn = true))
    }

    @Test
    fun `HTTPS 가 아니면 값은 보내지 않지만 카드를 보고 그만둘 수는 있다`() = runBlocking {
        val plain = client(200, card.replace("waiting", "canceled"), url = "http://pickle.example.ts.net")
        assertFalse(plain.secure)
        assertEquals(LoginReply.InsecureConnection, plain.save("lgn_1", "fixture", "fixture", logIn = true))
        assertTrue(requests.isEmpty())
        assertTrue(plain.finish("lgn_1", direct = false) is LoginReply.Ok)
    }
}
