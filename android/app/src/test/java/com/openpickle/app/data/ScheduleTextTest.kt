package com.openpickle.app.data

import java.time.LocalDate
import java.time.ZonedDateTime
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ScheduleTextTest {
    private val now = ZonedDateTime.parse("2026-12-27T21:00:00+09:00[Asia/Seoul]")

    private fun schedule(type: String, timezone: String = "Asia/Seoul") =
        ScheduleSummary("sch_1", "이름", type, enabled = true, timezone = timezone)

    @Test
    fun `평일과 주말과 매일은 한 단어로 적는다`() {
        assertEquals("평일", weekdaysText(listOf(4, 3, 2, 1, 0)))
        assertEquals("주말", weekdaysText(listOf(5, 6)))
        assertEquals("매일", weekdaysText((0..6).toList()))
        assertEquals("매주 월·수·일", weekdaysText(listOf(6, 0, 2, 2)))
        assertEquals("매주 화", weekdaysText(listOf(1, 9)))
        assertNull(weekdaysText(listOf(7)))
    }

    @Test
    fun `목록에는 언제 실행되는지 사람 말로 적는다`() {
        val timed = schedule("weekly").copy(dailyTime = "09:00", weekdays = listOf(0, 1, 2, 3, 4), monthDay = 31)
        assertEquals("평일 09:00", scheduleWhenText(timed, now))
        assertEquals("매월 말일 09:00", scheduleWhenText(timed.copy(type = "monthly"), now))
        assertEquals("매월 5일 09:00", scheduleWhenText(timed.copy(type = "monthly", monthDay = 5), now))
        assertEquals("1시간 30분마다", scheduleWhenText(schedule("interval").copy(intervalSeconds = 5400), now))
        assertEquals("내일 09:00 한 번", scheduleWhenText(schedule("once").copy(runAt = "2026-12-28T00:00:00Z"), now))
        assertEquals("매일 09:00 (Asia/Tokyo)", scheduleWhenText(timed.copy(type = "daily", timezone = "Asia/Tokyo"), now))
    }

    @Test
    fun `모르거나 값이 빠진 종류도 목록에 남는다`() {
        val client = """{"id":"a","title":"t","schedule_type":"yearly","enabled":true,"timezone":"Asia/Seoul","new_field":[1]}"""
        assertEquals("유형 미확인", scheduleWhenText(RuntimeJson.decodeFromString<ScheduleSummary>(client), now))
        assertEquals("유형 미확인", scheduleWhenText(schedule("weekly"), now))
    }

    @Test
    fun `다음 실행은 기기 시간대의 오늘 내일로 적고 다른 시간대면 시간대까지 적는다`() {
        val daily = schedule("daily").copy(nextRunAt = "2026-12-28T00:00:00Z")
        assertEquals("내일 09:00", nextRunText(daily, now))
        assertEquals("오늘 22:00", nextRunText(daily.copy(nextRunAt = "2026-12-27T13:00:00Z"), now))
        assertEquals("2026-12-27 19:00 -05:00 (America/New_York)", nextRunText(daily.copy(timezone = "America/New_York"), now))
        assertNull(nextRunText(schedule("daily"), now))
        assertNull(nextRunText(daily.copy(nextRunAt = "곧"), now))
    }

    @Test
    fun `먼 날은 요일을 붙이고 해가 다르면 해를 적는다`() {
        val today = LocalDate.of(2026, 12, 27)
        assertEquals("12월 31일 (목)", dayText(LocalDate.of(2026, 12, 31), today))
        assertEquals("2027년 1월 1일 (금)", dayText(LocalDate.of(2027, 1, 1), today))
        assertEquals("어제", dayText(LocalDate.of(2026, 12, 26), today))
    }

    @Test
    fun `마지막 결과는 완료했을 때 첫 줄만 보인다`() {
        val done = schedule("daily").copy(lastStatus = "completed", lastResult = "\n## **오늘 날씨**\n- 맑음")
        assertEquals("오늘 날씨", lastResultLine(done))
        assertNull(lastResultLine(done.copy(lastStatus = "failed")))
        assertNull(lastResultLine(done.copy(lastResult = " \n ")))
        assertNull(lastResultLine(done.copy(lastResult = null)))
    }
}
