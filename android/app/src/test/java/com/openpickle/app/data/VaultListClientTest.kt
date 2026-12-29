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

class VaultListClientTest {
    private val requests = mutableListOf<Request>()
    private val disabled = """{"error":{"code":"vault_disabled","message":"볼트를 쓸 수 없습니다"}}"""

    /** null 이면 연결이 끊긴다. */
    private fun client(code: Int?, text: String = "", url: String = "https://example.test") = VaultListClient(
        ConnectionSettings(url, "fixture-only"),
        OkHttpClient.Builder().addInterceptor { chain ->
            requests += chain.request()
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1)
                .code(code ?: throw IOException("fixture")).message("fixture")
                .body(text.toResponseBody("application/json".toMediaType())).build()
        }.build(),
    )

    @Test
    fun `이름 유형 호스트 만든 날만 읽고 값이 와도 버린다`() = runBlocking {
        val state = client(200, """{"items":[
            {"id":"vlt_1","kind":"login","label":"cgv-main","domains":["cgv.co.kr","m.cgv.co.kr"],
             "fields":["username","password"],"created_at":"2026-12-27T00:00:00Z","value":"fixture-secret"},
            {"id":"vlt_2","kind":"passkey","label":"새 유형","domains":[],"fields":[],"created_at":"2026-12-27T00:00:00Z"}]}""").list()
        val items = (state as VaultListState.Available).items
        assertEquals(VaultItem("vlt_1", "login", "cgv-main", listOf("cgv.co.kr", "m.cgv.co.kr"), "2026-12-27T00:00:00Z"), items[0])
        assertEquals(listOf("웹 로그인", "유형 미확인"), items.map { it.kindText })
        assertFalse(state.toString().contains("fixture-secret"))
        assertEquals("GET https://example.test/api/v1/vault/items", requests.single().let { "${it.method} ${it.url}" })
        assertEquals("Bearer fixture-only", requests.single().header("Authorization"))
    }

    @Test
    fun `인증 앱 설정 키도 저장했는지 안다`() = runBlocking {
        val state = client(200, """{"items":[
            {"id":"vlt_1","kind":"login","label":"a","domains":["a.com"],"fields":["password","totp","username"]},
            {"id":"vlt_2","kind":"login","label":"b","domains":["b.com"],"fields":["password","username"]}]}""").list()
        assertEquals(listOf(true, false), (state as VaultListState.Available).items.map { it.hasKey })
    }

    @Test
    fun `목록을 읽지 못한 이유를 나눈다`() = runBlocking {
        assertEquals(VaultListState.Available(emptyList()), client(200, """{"items":[]}""").list())
        assertEquals(VaultListState.Disabled, client(503, disabled).list())
        assertEquals(VaultListState.Disabled, client(404).list())
        assertEquals(VaultListState.SignInRequired, client(401).list())
        for (code in listOf(200, 500, 503, null)) assertEquals(VaultListState.Unavailable, client(code, "{}").list())
        requests.clear()
        assertEquals(VaultListState.InsecureConnection, client(200, url = "http://example.ts.net").list())
        assertTrue(requests.isEmpty())
    }

    @Test
    fun `쓴 기록은 이름과 사이트와 칸 이름만 읽고 값이 와도 버린다`() = runBlocking {
        val state = client(200, """{"items":[
            {"item_id":"vlt_1","label":"cgv-main","host":"m.cgv.co.kr","fields":["username","password"],
             "used_at":"2026-12-27T00:00:00Z","value":"fixture-secret"},
            {"item_id":"vlt_2","label":null,"host":"pay.shop.example","fields":["number","cvc"],"used_at":"2026-12-26T00:00:00Z"}]}""").uses()
        val items = (state as VaultUsesState.Available).items
        assertEquals(VaultUse("cgv-main", "m.cgv.co.kr", listOf("username", "password"), "2026-12-27T00:00:00Z"), items[0])
        assertEquals(listOf("로그인 ID, 비밀번호", "카드 번호, cvc"), items.map { it.fieldsText })
        assertEquals("인증 앱 코드", VaultUse(host = "m.cgv.co.kr", fields = listOf("totp")).fieldsText)
        assertEquals(null, items[1].label)
        assertFalse(state.toString().contains("fixture-secret"))
        assertEquals("GET https://example.test/api/v1/vault/uses", requests.single().let { "${it.method} ${it.url}" })
        assertEquals(VaultUsesState.Unsupported, client(404).uses())
        for (code in listOf(200, 401, 503, null)) assertEquals(VaultUsesState.Unavailable, client(code, "{}").uses())
    }

    @Test
    fun `고른 항목만 한 번 지우고 답이 없으면 모른다고 한다`() = runBlocking {
        assertEquals(VaultDelete.Deleted, client(204).delete("a/b"))
        assertEquals("DELETE /api/v1/vault/items/a%2Fb", requests.single().let { "${it.method} ${it.url.encodedPath}" })
        requests.clear()
        assertEquals(VaultDelete.Unconfirmed, client(null).delete("vlt_1"))
        assertEquals(1, requests.size)
        assertEquals(VaultDelete.NotFound, client(404, "{}").delete("vlt_1"))
        assertEquals(VaultDelete.Disabled, client(503, disabled).delete("vlt_1"))
        assertEquals(VaultDelete.SignInRequired, client(401).delete("vlt_1"))
        assertEquals(VaultDelete.Unavailable, client(500).delete("vlt_1"))
        requests.clear()
        assertEquals(VaultDelete.InsecureConnection, client(204, url = "http://example.ts.net").delete("vlt_1"))
        assertTrue(requests.isEmpty())
    }
}
