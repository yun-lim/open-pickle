package com.openpickle.app.data

import java.io.IOException
import kotlinx.coroutines.runBlocking
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Test

/** 기억 추가의 답을 받지 못했을 때. 서버는 같은 기억을 막지 않는다. */
class MemoryAddTest {
    private val requests = mutableListOf<String>()
    private val old = item("mem_1", "비 오는 날을 좋아한다")
    private val made = item("mem_2", "매운 음식을 못 먹는다")

    private fun item(id: String, content: String) = """{"id":"$id","content":"$content"}"""

    private fun list(vararg items: String) = 200 to """{"items":[${items.joinToString(",")}]}"""

    /** 요청마다 차례로 답한다. null 이면 연결이 끊긴다. */
    private fun client(vararg replies: Pair<Int, String>?, url: String = "https://example.test"): MemoryClient {
        requests.clear()
        return MemoryClient(
            ConnectionSettings(url, "fixture-only"),
            OkHttpClient.Builder().addInterceptor { chain ->
                val request = chain.request()
                val body = Buffer().also { request.body?.writeTo(it) }.readUtf8()
                requests += "${request.method} ${request.url.encodedPath} $body".trim()
                val (code, text) = replies[requests.size - 1] ?: throw IOException("fixture")
                Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(code).message("fixture")
                    .body(text.toResponseBody("application/json".toMediaType())).build()
            }.build(),
        )
    }

    private fun savedId(result: MemoryWriteResult) = (result as? MemoryWriteResult.Saved)?.item?.id ?: result

    private val post = """POST /api/v1/memories {"content":"매운 음식을 못 먹는다"}"""
    private val get = "GET /api/v1/memories"

    @Test
    fun `답을 잃어도 목록에 있으면 저장된 것으로 끝낸다`() = runBlocking {
        val lost = client(null, list(made, old)).add("매운 음식을 못 먹는다", known = setOf("mem_1"))
        assertEquals("mem_2", savedId(lost))
        assertEquals(listOf(post, get), requests)
        // 저장한 뒤에 앞단이 502 를 주거나 답이 깨져 와도 같다.
        for (reply in listOf(502 to "", 201 to "{")) {
            assertEquals("mem_2", savedId(client(reply, list(made, old)).add("매운 음식을 못 먹는다", known = setOf("mem_1"))))
        }
        // 서버는 줄바꿈과 연속 공백을 한 칸으로 줄여 저장한다.
        assertEquals("mem_2", savedId(client(null, list(made)).add("매운  음식을\n못 먹는다")))
    }

    @Test
    fun `저장됐는지 모르면 실패했다고 하지 않는다`() = runBlocking {
        assertEquals(MemoryWriteResult.Unconfirmed, client(null, null).add("매운 음식을 못 먹는다"))
        assertEquals(MemoryWriteResult.Unconfirmed, client(null, list(old)).add("매운 음식을 못 먹는다", known = setOf("mem_1")))
        assertEquals(MemoryWriteResult.Unconfirmed, client(502 to "", null).add("매운 음식을 못 먹는다"))
        assertEquals(MemoryWriteResult.Unavailable, client(500 to "", list(old)).add("매운 음식을 못 먹는다", known = setOf("mem_1")))
        assertEquals(MemoryWriteResult.Unconfirmed, client(null).update("mem_1", "가"))
        assertEquals(MemoryWriteResult.Unconfirmed, client(null).delete("mem_1"))
    }

    @Test
    fun `다시 저장하면 목록부터 보고 같은 기억을 또 만들지 않는다`() = runBlocking {
        val tried = listOf("매운 음식을 못 먹는다")
        val again = client(list(made, old)).add(tried[0], setOf("mem_1"), tried)
        assertEquals("mem_2", savedId(again))
        assertEquals(listOf(get), requests)

        // 확인할 수 없으면 보내지 않는다.
        assertEquals(MemoryWriteResult.Unconfirmed, client(null).add(tried[0], setOf("mem_1"), tried))
        assertEquals(listOf(get), requests)

        // 정말 저장되지 않았으면 다시 보낸다.
        assertEquals("mem_2", savedId(client(list(old), 201 to made).add(tried[0], setOf("mem_1"), tried)))
        assertEquals(listOf(get, post), requests)
    }

    @Test
    fun `글을 바꿔 다시 저장하면 이미 저장된 기억을 고치고 전부터 있던 기억은 건드리지 않는다`() = runBlocking {
        val tried = listOf("매운 음식을 못 먹는다")
        client(list(made, old), 200 to item("mem_2", "매운 것을 못 먹는다")).add("매운 것을 못 먹는다", setOf("mem_1"), tried)
        assertEquals(listOf(get, """PATCH /api/v1/memories/mem_2 {"content":"매운 것을 못 먹는다"}"""), requests)

        client(list(made), 201 to item("mem_3", "매운 것을 못 먹는다")).add("매운 것을 못 먹는다", setOf("mem_2"), tried)
        assertEquals(listOf(get, """POST /api/v1/memories {"content":"매운 것을 못 먹는다"}"""), requests)
    }

    @Test
    fun `목록을 읽지 못한 채 추가했으면 전부터 있던 기억을 고치지 않는다`() = runBlocking {
        assertEquals(null, (null as MemoryListState?).ids())
        assertEquals(null, MemoryListState.Unavailable.ids())
        assertEquals(setOf("mem_1"), MemoryListState.Available(listOf(MemoryItem("mem_1", "가"))).ids())

        // mem_1 이 전부터 있던 것인지 방금 저장된 것인지 알 수 없다.
        val tried = listOf("비 오는 날을 좋아한다")
        val changed = client(list(old), 201 to made).add("매운 음식을 못 먹는다", known = null, tried)
        assertEquals("mem_2", savedId(changed))
        assertEquals(listOf(get, post), requests)
        assertEquals("mem_1", savedId(client(list(old)).add(tried[0], known = null, tried)))
        assertEquals(listOf(get), requests)
    }

    @Test
    fun `다시 저장할 때 토큰이나 주소가 틀렸으면 연결 문제라고 하지 않는다`() = runBlocking {
        val tried = listOf("매운 음식을 못 먹는다")
        assertEquals(MemoryWriteResult.SignInRequired, client(401 to "").add(tried[0], setOf("mem_1"), tried))
        assertEquals(listOf(get), requests)
        assertEquals(MemoryWriteResult.InsecureConnection, client(url = "http://example.test").add(tried[0], setOf("mem_1"), tried))
        // 보낸 글의 답을 잃은 뒤에는 저장됐는지 모른다는 것이 먼저다.
        assertEquals(MemoryWriteResult.Unconfirmed, client(null, 401 to "").add(tried[0], setOf("mem_1")))
    }
}
