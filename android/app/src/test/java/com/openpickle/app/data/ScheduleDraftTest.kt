package com.openpickle.app.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ScheduleDraftTest {
    private val base = ScheduleDraft(title = "아침 날씨", prompt = "오늘 날씨 알려 줘")

    private fun body(draft: ScheduleDraft): ScheduleWriteBody =
        (scheduleWrite(draft, "Asia/Seoul") as ScheduleWrite.Ready).body

    private fun problem(draft: ScheduleDraft): String =
        (scheduleWrite(draft, "Asia/Seoul") as ScheduleWrite.Invalid).message

    @Test
    fun `이름과 할 일이 비면 저장하지 않는다`() {
        assertTrue(problem(base.copy(title = "  ")).contains("이름"))
        assertTrue(problem(base.copy(prompt = "")).contains("무엇을 할지"))
    }

    @Test
    fun `한 번은 시각을 그대로 보낸다`() {
        val sent = body(base.copy(type = SCHEDULE_ONCE, runAt = " 2026-12-31 09:00 "))
        assertEquals("once", sent.scheduleType)
        assertEquals("2026-12-31T09:00:00", sent.runAt)
        assertNull(sent.intervalSeconds)
        assertEquals("Asia/Seoul", sent.timezone)
    }

    @Test
    fun `한 번의 시각이 틀리면 무엇을 고칠지 알려 준다`() {
        assertTrue(problem(base.copy(type = SCHEDULE_ONCE, runAt = "12월 31일")).contains("2026-12-31 09:00"))
        assertTrue(problem(base.copy(type = SCHEDULE_ONCE, runAt = "")).contains("2026-12-31 09:00"))
    }

    @Test
    fun `반복은 분을 초로 바꾼다`() {
        val sent = body(base.copy(type = SCHEDULE_INTERVAL, intervalMinutes = "30"))
        assertEquals(1800, sent.intervalSeconds)
        assertNull(sent.runAt)
    }

    @Test
    fun `반복 간격이 이상하면 저장하지 않는다`() {
        assertTrue(problem(base.copy(type = SCHEDULE_INTERVAL, intervalMinutes = "0")).contains("간격"))
        assertTrue(problem(base.copy(type = SCHEDULE_INTERVAL, intervalMinutes = "삼십")).contains("간격"))
        assertTrue(problem(base.copy(type = SCHEDULE_INTERVAL, intervalMinutes = "527041")).contains("1년"))
    }

    @Test
    fun `매일은 HH MM 만 받는다`() {
        assertEquals("09:00", body(base.copy(type = SCHEDULE_DAILY, dailyTime = "09:00")).dailyTime)
        assertTrue(problem(base.copy(type = SCHEDULE_DAILY, dailyTime = "9:00")).contains("09:00"))
        assertTrue(problem(base.copy(type = SCHEDULE_DAILY, dailyTime = "24:00")).contains("09:00"))
    }

    @Test
    fun `조건은 비우면 보내지 않고 길면 막는다`() {
        val daily = base.copy(type = SCHEDULE_DAILY, dailyTime = "09:00")
        assertNull(body(daily.copy(condition = "   ")).condition)
        assertEquals("비가 올 때", body(daily.copy(condition = " 비가 올 때 ")).condition)
        assertTrue(problem(daily.copy(condition = "가".repeat(501))).contains("500자"))
        val sent = body(daily.copy(condition = "비가 올 때", stopWhenMet = true, silentIfUnchanged = true))
        assertTrue(sent.stopWhenMet)
        assertTrue(sent.silentIfUnchanged)
    }

    @Test
    fun `목록에는 종류에 따라 실행 시각을 한 줄로 보여 준다`() {
        assertEquals("매일 09:00", scheduleWhenLabel(SCHEDULE_DAILY, "09:00", null))
        assertEquals("1시간마다", scheduleWhenLabel(SCHEDULE_INTERVAL, null, 3600))
        assertEquals("30분마다", scheduleWhenLabel(SCHEDULE_INTERVAL, null, 1800))
        assertEquals("90초마다", scheduleWhenLabel(SCHEDULE_INTERVAL, null, 90))
        assertNull(scheduleWhenLabel(SCHEDULE_ONCE, null, null))
    }

    @Test
    fun `조건은 확인 상태와 멈춤 여부까지 한 줄로 보여 준다`() {
        assertNull(conditionLabel(null, false, null))
        assertNull(conditionLabel("  ", true, null))
        assertEquals("조건: 비가 올 때 (지금 맞음)", conditionLabel("비가 올 때", false, true))
        assertEquals("조건: 비가 올 때 (지금 아님)", conditionLabel("비가 올 때", false, false))
        assertEquals("조건: 비가 올 때 (확인 전 · 맞으면 멈춤)", conditionLabel("비가 올 때", true, null))
    }
}
