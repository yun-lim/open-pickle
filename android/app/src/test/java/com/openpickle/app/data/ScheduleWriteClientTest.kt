package com.openpickle.app.data

import java.io.IOException
import java.time.LocalDateTime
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

class ScheduleWriteClientTest {
    private val requests = mutableListOf<Request>()
    private val saved = """{"id":"sch_2","title":"날씨","prompt":"알려 줘","schedule_type":"daily","enabled":true,"timezone":"Asia/Seoul"}"""
    private val body = (scheduleWrite(
        newScheduleDraft(LocalDateTime.of(2026, 12, 27, 21, 0)).copy(title = "날씨", prompt = "알려 줘", type = SCHEDULE_DAILY),
        "Asia/Seoul",
    ) as ScheduleWrite.Ready).body

    /** 요청마다 차례로 답한다. null 이면 연결이 끊긴다. */
    private fun client(vararg replies: Pair<Int, String>?, url: String = "https://example.test") = ScheduleListClient(
        ConnectionSettings(url, "fixture-only"),
        OkHttpClient.Builder().addInterceptor { chain ->
            requests += chain.request()
            val (code, text) = replies[requests.size - 1] ?: throw IOException("fixture")
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(code).message("fixture")
                .body(text.toResponseBody("application/json".toMediaType())).build()
        }.build(),
    )

    private fun sent(request: Request) = Buffer().also { request.body!!.writeTo(it) }.readUtf8()

    @Test
    fun `만들 때 쓰지 않는 값은 보내지 않는다`() = runBlocking {
        val outcome = client(201 to saved).create(body, emptySet(), tried = emptyList())
        assertEquals("sch_2", (outcome as ScheduleWriteOutcome.Saved).schedule.id)
        assertEquals("POST https://example.test/api/v1/schedules", requests.single().let { "${it.method} ${it.url}" })
        assertEquals("Bearer fixture-only", requests.single().header("Authorization"))
        assertEquals(
            """{"title":"날씨","prompt":"알려 줘","schedule_type":"daily","daily_time":"09:00","timezone":"Asia/Seoul"}""",
            sent(requests.single()),
        )
    }

    @Test
    fun `고치기 지우기 실행은 그 스케줄로만 보낸다`() = runBlocking {
        val client = client(200 to saved, 204 to "", 202 to "{}")
        assertTrue(client.setEnabled("a/b", false) is ScheduleWriteOutcome.Saved)
        assertEquals(ScheduleWriteOutcome.Done, client.delete("sch_2"))
        assertEquals(ScheduleWriteOutcome.Done, client.run("sch_2"))
        assertEquals("""{"enabled":false}""", sent(requests[0]))
        assertEquals(
            listOf("PATCH /api/v1/schedules/a%2Fb", "DELETE /api/v1/schedules/sch_2", "POST /api/v1/schedules/sch_2/run"),
            requests.map { "${it.method} ${it.url.encodedPath}" },
        )
    }

    @Test
    fun `서버가 적어 준 이유를 보이고 답이 없으면 모른다고 한다`() = runBlocking {
        val client = client(
            422 to """{"error":{"code":"validation_error","message":"요일이 필요합니다"}}""",
            409 to """{"detail":"이전 실행이 아직 진행 중입니다"}""",
            422 to """{"detail":[{"msg":"x"}]}""",
            404 to "{}", 401 to "{}", 500 to "{}", null, 200 to "{}",
        )
        assertEquals(ScheduleWriteOutcome.Rejected("요일이 필요합니다"), client.run("a"))
        assertEquals(ScheduleWriteOutcome.Rejected("이전 실행이 아직 진행 중입니다"), client.run("a"))
        assertEquals(ScheduleWriteOutcome.Unavailable, client.run("a"))
        assertEquals(ScheduleWriteOutcome.NotFound, client.run("a"))
        assertEquals(ScheduleWriteOutcome.SignInRequired, client.run("a"))
        assertEquals(ScheduleWriteOutcome.Unavailable, client.run("a"))
        assertEquals(ScheduleWriteOutcome.Unconfirmed, client.run("a"))
        assertEquals(ScheduleWriteOutcome.Unconfirmed, client.setEnabled("a", true))
    }

    @Test
    fun `만들다 끊기면 다시 보내지 않고 목록에서 확인한다`() = runBlocking {
        val made = client(null, 200 to """{"items":[$saved]}""").create(body, setOf("sch_1"), tried = emptyList())
        assertEquals("sch_2", (made as ScheduleWriteOutcome.Saved).schedule.id)
        assertEquals(listOf("POST", "GET"), requests.map { it.method })

        requests.clear()
        val other = client(null, 200 to """{"items":[$saved]}""").create(body, setOf("sch_2"), tried = emptyList())
        assertEquals(ScheduleWriteOutcome.Unavailable, other)

        requests.clear()
        assertEquals(ScheduleWriteOutcome.Unconfirmed, client(null, null).create(body, emptySet(), tried = emptyList()))
    }

    @Test
    fun `만들다 오류 답을 받아도 목록에서 확인한다`() = runBlocking {
        val made = client(502 to "", 200 to """{"items":[$saved]}""").create(body, emptySet(), tried = emptyList())
        assertEquals("sch_2", (made as ScheduleWriteOutcome.Saved).schedule.id)
        assertEquals(listOf("POST", "GET"), requests.map { it.method })
    }

    @Test
    fun `결과를 모르는 채 다시 저장하면 먼저 목록을 본다`() = runBlocking {
        assertTrue(client(200 to """{"items":[$saved]}""").create(body, emptySet(), tried = listOf(body)) is ScheduleWriteOutcome.Saved)
        assertFalse(requests.any { it.method == "POST" })

        requests.clear()
        client(200 to """{"items":[]}""", 201 to saved).create(body, emptySet(), tried = listOf(body))
        assertEquals(listOf("GET", "POST"), requests.map { it.method })
    }

    @Test
    fun `이미 만들어진 뒤에 입력을 바꿔 저장하면 또 만들지 않고 그 스케줄을 고친다`() = runBlocking {
        val later = body.copy(title = "저녁 날씨", dailyTime = "18:00")
        client(200 to """{"items":[$saved]}""", 200 to saved).create(later, emptySet(), tried = listOf(body))
        assertEquals(listOf("GET", "PATCH"), requests.map { it.method })
        assertEquals("""{"title":"저녁 날씨","daily_time":"18:00"}""", sent(requests[1]))
    }

    @Test
    fun `암호화하지 않은 서버에는 보내지 않는다`() = runBlocking {
        assertEquals(ScheduleWriteOutcome.InsecureConnection, client(url = "http://example.ts.net").delete("a"))
        assertTrue(requests.isEmpty())
    }
}
