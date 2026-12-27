package com.openpickle.app.data

import java.time.LocalDate
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

/** 서버가 0부터 세는 요일 순서. */
internal const val WEEKDAY_NAMES = "월화수목금토일"
private val WEEKEND = setOf(5, 6)
private val CLOCK = DateTimeFormatter.ofPattern("HH:mm")

/** 평일, 주말, 매일은 한 단어로 적는다. 아는 요일이 없으면 null. */
internal fun weekdaysText(days: Collection<Int>): String? {
    val known = days.filter { it in WEEKDAY_NAMES.indices }.toSortedSet()
    return when {
        known.isEmpty() -> null
        known.size == WEEKDAY_NAMES.length -> "매일"
        known == WORKDAYS -> "평일"
        known == WEEKEND -> "주말"
        else -> "매주 " + known.joinToString("·") { WEEKDAY_NAMES[it].toString() }
    }
}

/** 31일로 정하면 어느 달이든 마지막 날에 실행된다. */
internal fun monthDayText(day: Int): String = if (day == 31) "말일" else "${day}일"

/** 언제 실행되는지. 모르는 종류여도 글을 돌려준다. */
internal fun scheduleWhenText(schedule: ScheduleSummary, now: ZonedDateTime): String {
    if (schedule.type == SCHEDULE_ONCE) {
        return listOfNotNull(momentText(schedule.runAt, now), "한 번").joinToString(" ")
    }
    val label = with(schedule) { scheduleWhenLabel(type, dailyTime, intervalSeconds, weekdays, monthDay) }
        ?: return "유형 미확인"
    val elsewhere = schedule.type != SCHEDULE_INTERVAL && schedule.timezone != now.zone.id
    return if (elsewhere) "$label (${schedule.timezone})" else label
}

/** 다음 실행 시각. 기기와 다른 시간대의 스케줄은 시간대까지 적는다. */
internal fun nextRunText(schedule: ScheduleSummary, now: ZonedDateTime): String? =
    if (schedule.timezone == now.zone.id) momentText(schedule.nextRunAt, now) else schedule.nextRunLabel

/** 마지막 결과의 첫 줄. 서버는 실패해도 앞선 결과를 남겨 두므로 완료했을 때만 보인다. */
internal fun lastResultLine(schedule: ScheduleSummary): String? =
    schedule.lastResult?.takeIf { schedule.lastStatus == "completed" }?.lineSequence()
        ?.map { it.replace("**", "").trim().trimStart('#', '-', '*', '>', ' ') }
        ?.firstOrNull { it.isNotBlank() }

/** 기기 시간대로 적은 날짜와 시각. 읽을 수 없으면 null. */
internal fun momentText(value: String?, now: ZonedDateTime): String? = runCatching {
    val at = OffsetDateTime.parse(value).atZoneSameInstant(now.zone)
    "${dayText(at.toLocalDate(), now.toLocalDate())} ${clockText(at.toLocalTime())}"
}.getOrNull()

internal fun dayText(day: LocalDate, today: LocalDate): String = when (day.toEpochDay() - today.toEpochDay()) {
    -1L -> "어제"
    0L -> "오늘"
    1L -> "내일"
    else -> (if (day.year == today.year) "" else "${day.year}년 ") +
        "${day.monthValue}월 ${day.dayOfMonth}일 (${WEEKDAY_NAMES[day.dayOfWeek.value - 1]})"
}

internal fun clockText(time: LocalTime): String = time.format(CLOCK)
