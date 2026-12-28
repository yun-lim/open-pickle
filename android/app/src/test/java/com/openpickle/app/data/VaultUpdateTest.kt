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
import org.junit.Assert.assertNull
import org.junit.Test

class VaultUpdateTest {
    private val requests = mutableListOf<Request>()
    private val change = VaultItemChange.create(VaultItemKind.Login, mapOf("username" to " ", "password" to "fixture-new"))!!

    private fun update(code: Int?, body: String = "{}", url: String = "https://example.test") = runBlocking {
        val http = OkHttpClient.Builder().addInterceptor { chain ->
            requests += chain.request()
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1)
                .code(code ?: throw IOException("fixture")).message("fixture").body(body.toResponseBody()).build()
        }.build()
        VaultInputClient(url, "fixture-only", http).update("vlt_1", change)
    }

    @Test
    fun `적은 값만 보내고 글로 남기지 않는다`() {
        assertEquals(VaultSave.Saved, update(200, """{"id":"vlt_1","kind":"login"}"""))
        val request = requests.single()
        assertEquals("PATCH /api/v1/vault/items/vlt_1", "${request.method} ${request.url.encodedPath}")
        assertEquals(
            Json.parseToJsonElement("""{"fields":{"password":"fixture-new"}}"""),
            Json.parseToJsonElement(Buffer().also { request.body!!.writeTo(it) }.readUtf8()),
        )
        assertFalse(change.toString().contains("fixture"))
        assertNull(VaultItemChange.create(VaultItemKind.Login, mapOf("password" to "")))
        assertNull(VaultItemChange.create(VaultItemKind.Login, mapOf("number" to "fixture")))
    }

    @Test
    fun `고친 항목이 돌아와야만 고쳤다고 한다`() {
        assertEquals(VaultSave.Unconfirmed, update(200, """{"id":"vlt_2","kind":"login"}"""))
        assertEquals(VaultSave.Unconfirmed, update(201, """{"id":"vlt_1","kind":"login"}"""))
        for (code in listOf(302, 500, 503, null)) assertEquals(VaultSave.Unconfirmed, update(code))
        assertEquals(VaultSave.Gone, update(404))
        assertEquals(VaultSave.Unavailable, update(405))
        assertEquals(VaultSave.Unavailable, update(503, """{"error":{"code":"vault_disabled"}}"""))
        assertEquals(VaultSave.SignInRequired, update(401))
        assertEquals(VaultSave.Invalid, update(422))
        requests.clear()
        assertEquals(VaultSave.Unavailable, update(200, url = "http://example.test"))
        assertEquals(0, requests.size)
    }
}
