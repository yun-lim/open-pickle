package com.openpickle.app.ui

import com.openpickle.app.data.ConnectorInfo
import com.openpickle.app.data.ConnectorState
import com.openpickle.app.data.JobListState
import com.openpickle.app.data.MemoryItem
import com.openpickle.app.data.MemoryListState
import com.openpickle.app.data.RuleItem
import com.openpickle.app.data.RuleListState
import com.openpickle.app.data.ScheduleListState
import com.openpickle.app.data.RuntimeApiClient.JobDto
import com.openpickle.app.data.VaultListState
import org.junit.Assert.assertEquals
import org.junit.Test

/** 설정의 줄마다 보이는 지금 상태. */
class SettingsStatusTest {
    private companion object {
        const val DRIVE = "https://www.googleapis.com/auth/drive.readonly"
    }

    private fun google(configured: Boolean = true, connected: Boolean = true, missing: List<String> = emptyList()) =
        ConnectorState.Available(ConnectorInfo("google", configured, connected, missingScopes = missing)).statusText()

    @Test
    fun `목록은 몇 개인지, 없으면 없다고 적는다`() {
        assertEquals("2개", MemoryListState.Available(listOf(MemoryItem("m1", "하나"), MemoryItem("m2", "둘"))).statusText())
        assertEquals("없음", MemoryListState.Available(emptyList()).statusText())
        assertEquals("없음", ScheduleListState.Available(emptyList()).statusText())
        assertEquals("없음", VaultListState.Available(emptyList()).statusText())
        assertEquals("쓸 수 없음", VaultListState.Disabled.statusText())
    }

    @Test
    fun `맡긴 일은 남은 것이 있는지, 모두 끝났는지 적는다`() {
        fun jobs(vararg states: String) = JobListState.Available(
            states.mapIndexed { index, status -> JobDto("j$index", "일", status) },
        ).statusText()
        assertEquals("없음", jobs())
        assertEquals("모두 끝남", jobs("completed", "failed", "canceled"))
        assertEquals("3개 남음", jobs("queued", "running", "waiting_approval", "completed"))
        assertEquals(null, JobListState.Unavailable.statusText())
    }

    @Test
    fun `규칙은 켜 둔 것만 센다`() {
        fun rules(vararg on: Boolean) = RuleListState.Available(on.mapIndexed { index, it -> RuleItem("r$index", "규칙", enabled = it) }).statusText()
        assertEquals("1개", rules(true, false))
        assertEquals("모두 꺼짐", rules(false))
        assertEquals("없음", rules())
        assertEquals(null, RuleListState.Unsupported.statusText())
    }

    @Test
    fun `읽지 못한 것은 없다고 적지 않는다`() {
        assertEquals(null, MemoryListState.Unavailable.statusText())
        assertEquals(null, ScheduleListState.SignInRequired.statusText())
        assertEquals(null, VaultListState.Unavailable.statusText())
        assertEquals(null, ConnectorState.Unavailable.statusText())
    }

    @Test
    fun `Google 은 연결됐어도 빠진 권한이 있으면 알린다`() {
        assertEquals("연결됨", google())
        assertEquals("권한 부족", google(missing = listOf("calendar")))
        assertEquals("드라이브 빠짐", google(missing = listOf(DRIVE)))
        assertEquals("권한 부족", google(missing = listOf("calendar", DRIVE)))
        assertEquals("연결 안 됨", google(connected = false))
        assertEquals("쓸 수 없음", google(configured = false, connected = false))
    }

    @Test
    fun `서버 줄은 닿지 않는 것과 토큰이 틀린 것을 나눈다`() {
        assertEquals("연결됨", ScheduleListState.Available(emptyList()).serverText())
        assertEquals("토큰 확인 필요", ScheduleListState.SignInRequired.serverText())
        assertEquals("연결 안 됨", ScheduleListState.Unavailable.serverText())
    }
}
