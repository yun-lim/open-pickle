package com.openpickle.app.data

import java.time.Instant
import java.time.LocalDateTime
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ScheduleEditTest {
    private val zone = "Asia/Seoul"
    private val now = LocalDateTime.of(2026, 12, 27, 21, 0)
    private val base = newScheduleDraft(now).copy(title = "아침 날씨", prompt = "오늘 날씨 알려 줘")

    private fun body(draft: ScheduleDraft) = (scheduleWrite(draft, zone) as ScheduleWrite.Ready).body
    private fun problem(draft: ScheduleDraft) = (scheduleWrite(draft, zone) as ScheduleWrite.Invalid).message
    private fun json(text: String) = RuntimeJson.decodeFromString<JsonObject>(text)

    private fun schedule(fields: String) = RuntimeJson.decodeFromString<ScheduleSummary>(
        """{"id":"sch_1","title":"아침 날씨","prompt":"오늘 날씨 알려 줘","timezone":"Asia/Seoul","enabled":true,$fields}""",
    )

    /** 받은 스케줄을 열어 [change] 만 고쳤을 때 서버로 보내는 본문. */
    private fun patch(schedule: ScheduleSummary, change: ScheduleDraft.() -> ScheduleDraft): JsonObject {
        val before = scheduleDraft(schedule, now)
        return schedulePatch((scheduleWrite(before, zone) as? ScheduleWrite.Ready)?.body, body(before.change()))
    }

    @Test
    fun `매주는 고른 요일을 월요일부터 보낸다`() {
        val sent = body(base.copy(type = SCHEDULE_WEEKLY, weekdays = setOf(6, 0, 2), dailyTime = "07:30"))
        assertEquals(listOf(0, 2, 6), sent.weekdays)
        assertEquals("07:30", sent.dailyTime)
        assertEquals(listOf(0, 1, 2, 3, 4), body(base.copy(type = SCHEDULE_WEEKLY)).weekdays)
        assertTrue(problem(base.copy(type = SCHEDULE_WEEKLY, weekdays = emptySet())).contains("요일"))
    }

    @Test
    fun `매월은 날과 시각만 보낸다`() {
        val sent = body(base.copy(type = SCHEDULE_MONTHLY, monthDay = 31))
        assertEquals(31, sent.monthDay)
        assertEquals("09:00", sent.dailyTime)
        assertEquals(null, sent.weekdays)
        assertEquals(null, sent.intervalSeconds)
    }

    @Test
    fun `간격은 시간과 분을 더한다`() {
        assertEquals(3600, body(base.copy(type = SCHEDULE_INTERVAL)).intervalSeconds)
        assertEquals(5400, body(base.copy(type = SCHEDULE_INTERVAL, intervalMinutes = "30")).intervalSeconds)
        assertTrue(problem(base.copy(type = SCHEDULE_INTERVAL, intervalHours = "", intervalMinutes = "")).contains("간격"))
        assertTrue(problem(base.copy(type = SCHEDULE_INTERVAL, intervalHours = "99999")).contains("1년"))
    }

    @Test
    fun `새 스케줄은 내일 아침으로 시작하고 조건이 없으면 끄기도 보내지 않는다`() {
        assertEquals("2026-12-28T09:00:00", body(base).runAt)
        assertFalse(body(base.copy(stopWhenMet = true)).stopWhenMet)
    }

    @Test
    fun `고칠 때는 바꾼 값만 보낸다`() {
        val daily = schedule(""""schedule_type":"daily","daily_time":"09:00","condition":"비가 온다","stop_when_met":true""")
        assertEquals(json("{}"), patch(daily) { this })
        assertEquals(json("""{"title":"날씨"}"""), patch(daily) { copy(title = " 날씨 ") })
        assertEquals(json("""{"condition":null,"stop_when_met":false}"""), patch(daily) { copy(condition = " ") })
        assertEquals(json("""{"daily_time":"07:00","enabled":false}"""), patch(daily) { copy(dailyTime = "07:00", enabled = false) })
    }

    @Test
    fun `종류를 바꾸면 쓰지 않는 값을 지운다`() {
        val weekly = schedule(""""schedule_type":"weekly","daily_time":"09:00","weekdays":[0,2]""")
        assertEquals(
            json("""{"schedule_type":"interval","interval_seconds":3600,"daily_time":null,"weekdays":null}"""),
            patch(weekly) { copy(type = SCHEDULE_INTERVAL) },
        )
        assertEquals(json("""{"schedule_type":"daily","weekdays":null}"""), patch(weekly) { copy(type = SCHEDULE_DAILY) })
    }

    @Test
    fun `건드리지 않은 시각은 화면에 다 보이지 않아도 그대로 둔다`() {
        val odd = schedule(""""schedule_type":"interval","interval_seconds":90""")
        assertEquals(json("""{"title":"날씨"}"""), patch(odd) { copy(title = "날씨") })
        val once = schedule(""""schedule_type":"once","run_at":"2026-12-31T00:00:30Z"""")
        assertEquals("2026-12-31 09:00", scheduleDraft(once, now).runAt)
        assertEquals(json("""{"title":"날씨"}"""), patch(once) { copy(title = "날씨") })
    }

    @Test
    fun `모르는 종류는 새로 골라야 저장한다`() {
        val unknown = schedule(""""schedule_type":"yearly","daily_time":"09:00"""")
        assertTrue(problem(scheduleDraft(unknown, now)).contains("종류"))
        assertEquals("daily", patch(unknown) { copy(type = SCHEDULE_DAILY) }["schedule_type"].toString().trim('"'))
    }

    @Test
    fun `지난 시각의 한 번은 켜지 못한다`() {
        val at = Instant.parse("2026-12-28T00:00:00Z") // 서울 28일 09:00
        assertFalse(runsInPast(base, zone, at.minusSeconds(1)))
        assertTrue(runsInPast(base, zone, at))
        assertFalse(runsInPast(base.copy(enabled = false), zone, at))
        assertFalse(runsInPast(base.copy(type = SCHEDULE_DAILY), zone, at))
        assertFalse(runsInPast(base, "America/New_York", at))
    }
}
