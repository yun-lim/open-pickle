package com.openpickle.app.data

import java.io.IOException
import kotlinx.coroutines.runBlocking
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ConnectorClientTest {
    private val requests = mutableListOf<Request>()

    /** null 이면 연결이 끊긴다. */
    private fun client(code: Int?, text: String = "", url: String = "https://example.test") = ConnectorClient(
        ConnectionSettings(url, "fixture-only"),
        OkHttpClient.Builder().addInterceptor { chain ->
            requests += chain.request()
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1)
                .code(code ?: throw IOException("fixture")).message("fixture")
                .body(text.toResponseBody("application/json".toMediaType())).build()
        }.build(),
    )

    private fun items(fields: String) = """{"items":[{"name":"other","configured":true,"connected":true},{"name":"google","title":"Google",$fields}]}"""

    @Test
    fun `계정과 빠진 권한을 읽는다`() = runBlocking {
        val connected = client(200, items(""""configured":true,"connected":true,"account":"me@example.com",
            "missing_scopes":["https://www.googleapis.com/auth/tasks"],"connected_at":"2026-12-27T00:00:00Z"""")).google()
        val google = (connected as ConnectorState.Available).google
        assertEquals("me@example.com", google.account)
        assertEquals(listOf("할 일 보기와 고치기"), google.missingScopes.map(::scopeText))
        assertEquals("Bearer fixture-only", requests.single().header("Authorization"))

        val empty = client(200, items(""""configured":false,"connected":false,"account":null,"connected_at":null""")).google()
        assertFalse((empty as ConnectorState.Available).google.configured)
    }

    @Test
    fun `읽지 못한 이유를 나눈다`() = runBlocking {
        assertEquals(ConnectorState.Unsupported, client(404).google())
        assertEquals(ConnectorState.Unsupported, client(200, """{"items":[]}""").google())
        assertEquals(ConnectorState.SignInRequired, client(401).google())
        assertEquals(ConnectorState.Unavailable, client(500).google())
        assertEquals(ConnectorState.Unavailable, client(null).google())
        requests.clear()
        assertEquals(ConnectorState.InsecureConnection, client(200, url = "http://example.ts.net").google())
        assertTrue(requests.isEmpty())
    }

    @Test
    fun `연결 주소는 HTTPS 만 열고 글로 남기지 않는다`() = runBlocking {
        val url = "https://example.test/api/v1/connectors/google/start?state=secret-state"
        val link = client(200, """{"url":"$url","expires_at":"2026-12-27T00:10:00Z"}""").authorize()
        assertEquals(url, (link as ConnectorOutcome.Link).url)
        assertFalse(link.toString().contains("secret-state"))
        assertFalse(RuntimeReply.Answered(200, url).toString().contains("secret-state"))
        assertEquals("POST /api/v1/connectors/google/authorize", requests.single().let { "${it.method} ${it.url.encodedPath}" })

        assertEquals(ConnectorOutcome.UnsafeLink, client(200, """{"url":"http://localhost:8000/start"}""").authorize())
        assertEquals(ConnectorOutcome.UnsafeLink, client(200, """{"url":"intent://x"}""").authorize())
        assertEquals(
            ConnectorOutcome.Rejected("서버에 설정되지 않았습니다"),
            client(409, """{"error":{"code":"conflict","message":"서버에 설정되지 않았습니다"}}""").authorize(),
        )
    }

    @Test
    fun `해제는 Google 쪽 권한까지 취소했는지 알려 준다`() = runBlocking {
        assertEquals(ConnectorOutcome.Disconnected(true), client(200, """{"revoked":true}""").disconnect())
        assertEquals("DELETE /api/v1/connectors/google", requests.single().let { "${it.method} ${it.url.encodedPath}" })
        assertEquals(ConnectorOutcome.Disconnected(false), client(200, """{"revoked":false}""").disconnect())
        assertEquals(ConnectorOutcome.NotConnected, client(404, "{}").disconnect())
        assertEquals(ConnectorOutcome.Unavailable, client(null).disconnect())
    }

    @Test
    fun `모르는 권한은 이름을 그대로 보인다`() {
        assertEquals("메일 읽기", scopeText("https://www.googleapis.com/auth/gmail.readonly"))
        assertEquals("드라이브 파일 보기", scopeText("https://www.googleapis.com/auth/drive.readonly"))
        assertEquals("drive.file", scopeText("https://www.googleapis.com/auth/drive.file"))
    }
}
