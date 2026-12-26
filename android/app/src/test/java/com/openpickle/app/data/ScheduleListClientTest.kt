package com.openpickle.app.data

import kotlinx.coroutines.runBlocking
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ScheduleListClientTest {
    private fun fixture(
        status: Int, body: String,
        requests: MutableList<Request> = mutableListOf(),
        settings: ConnectionSettings = ConnectionSettings("https://example.test/runtime", "fixture-only"),
        location: String? = null,
    ) = ScheduleListClient(settings, OkHttpClient.Builder().addInterceptor { chain ->
        requests += chain.request()
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1)
            .code(status).message("Synthetic fixture").apply {
                location?.let { header("Location", it) }
            }.body(body.toResponseBody("application/json".toMediaType())).build()
    }.build())

    @Test fun `uses authenticated GET and displays next run in schedule timezone`() = runBlocking {
        val requests = mutableListOf<Request>()
        val result = fixture(200, """{"items":[{"id":"sch_1","title":"Fixture", "schedule_type":"daily","enabled":true,"timezone":"Asia/Seoul","next_run_at":"2026-12-26T13:00:00Z","last_status":"completed","prompt":"not displayed","last_result":"not displayed"}]}""", requests).list()
        assertEquals("GET", requests.single().method)
        assertEquals("https://example.test/runtime/api/v1/schedules", requests.single().url.toString())
        assertEquals("Bearer fixture-only", requests.single().header("Authorization"))
        val row = (result as ScheduleListState.Available).items.single()
        assertEquals("2026-12-26 22:00 +09:00 (Asia/Seoul)", row.nextRunLabel)
        assertEquals("completed", row.lastStatus)
    }

    @Test fun `empty success differs from auth older server and failed response`() = runBlocking {
        assertEquals(ScheduleListState.Available(emptyList()), fixture(200, """{"items":[]}""").list())
        assertEquals(ScheduleListState.SignInRequired, fixture(401, "{}").list())
        assertEquals(ScheduleListState.Unsupported, fixture(404, "{}").list())
        assertEquals(ScheduleListState.Unavailable, fixture(200, "{}").list())
        assertEquals(ScheduleListState.Unavailable, fixture(503, "{}").list())
        assertEquals(ScheduleListState.Unavailable, fixture(200, " ".repeat(1024 * 1024 + 1)).list())
    }

    @Test fun `rejects cleartext and does not use alternate destination`() = runBlocking {
        val requests = mutableListOf<Request>()
        assertEquals(ScheduleListState.InsecureConnection, fixture(200, "{}", requests,
            ConnectionSettings("http://example.ts.net", "fixture-only")).list())
        assertTrue(requests.isEmpty())
        assertEquals(ScheduleListState.Unavailable, fixture(302, "{}", requests,
            location = "https://other.test/schedules").list())
        assertEquals("example.test", requests.single().url.host)
    }

    @Test fun `unparseable date or server timezone does not show a guessed next run`() {
        assertNull(ScheduleSummary("sch_1", "Fixture", "once", true,
            "Not/A_Timezone", "2026-12-26T13:00:00Z").nextRunLabel)
    }
}
