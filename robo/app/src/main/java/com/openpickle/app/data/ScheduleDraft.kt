package com.openpickle.app.data

import java.time.Instant
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.encodeToJsonElement
import kotlinx.serialization.json.jsonObject

/** 서버가 받는 스케줄 종류. */
internal const val SCHEDULE_ONCE = "once"
internal const val SCHEDULE_INTERVAL = "interval"
internal const val SCHEDULE_DAILY = "daily"
internal const val SCHEDULE_WEEKLY = "weekly"
internal const val SCHEDULE_MONTHLY = "monthly"

/** 서버가 받는 조건 길이. `server/app/schemas.py` 의 condition max_length 와 같다. */
internal const val SCHEDULE_CONDITION_MAX_CHARS = 500

/** 서버가 세는 요일(0=월 … 6=일) 중 평일. */
internal val WORKDAYS = setOf(0, 1, 2, 3, 4)

private const val MAX_INTERVAL_MINUTES = 366 * 24 * 60
private val RUN_AT_FORMAT = DateTimeFormatter.ofPattern("uuuu-MM-dd HH:mm")
private val DAILY_TIME = Regex("^([01]\\d|2[0-3]):[0-5]\\d$")

/** 스케줄 만들기·고치기 화면의 입력. 저장 여부와 요청 본문은 아래 순수 함수가 정한다. */
internal data class ScheduleDraft(
    val title: String = "",
    val prompt: String = "",
    val type: String = SCHEDULE_ONCE,
    val runAt: String = "",
    val intervalMinutes: String = "",
    val dailyTime: String = "",
    val condition: String = "",
    val stopWhenMet: Boolean = false,
    val silentIfUnchanged: Boolean = false,
    /** 간격의 시간 부분. [intervalMinutes] 와 더한다. */
    val intervalHours: String = "",
    val weekdays: Set<Int> = emptySet(),
    val monthDay: Int = 1,
    val enabled: Boolean = true,
)

/** 서버 `ScheduleCreate` 와 같은 모양. */
@Serializable
internal data class ScheduleWriteBody(
    val title: String,
    val prompt: String,
    @SerialName("schedule_type") val scheduleType: String,
    @SerialName("run_at") val runAt: String? = null,
    @SerialName("interval_seconds") val intervalSeconds: Int? = null,
    @SerialName("daily_time") val dailyTime: String? = null,
    val timezone: String,
    val enabled: Boolean = true,
    @SerialName("silent_if_unchanged") val silentIfUnchanged: Boolean = false,
    val condition: String? = null,
    @SerialName("stop_when_met") val stopWhenMet: Boolean = false,
    val weekdays: List<Int>? = null,
    @SerialName("month_day") val monthDay: Int? = null,
)

internal sealed interface ScheduleWrite {
    data class Ready(val body: ScheduleWriteBody) : ScheduleWrite
    data class Invalid(val message: String) : ScheduleWrite
}

/** 새로 만들 때 채워 두는 값. */
internal fun newScheduleDraft(now: LocalDateTime) = ScheduleDraft(
    runAt = runAtText(now.toLocalDate().plusDays(1).atTime(9, 0)),
    dailyTime = "09:00",
    intervalHours = "1",
    weekdays = WORKDAYS,
)

/** 고칠 때 채워 두는 값. 이 종류가 쓰지 않는 값은 새로 만들 때와 같다. */
internal fun scheduleDraft(schedule: ScheduleSummary, now: LocalDateTime): ScheduleDraft {
    val fresh = newScheduleDraft(now)
    val runAt = runCatching {
        OffsetDateTime.parse(schedule.runAt).atZoneSameInstant(ZoneId.of(schedule.timezone)).toLocalDateTime()
    }.getOrNull()
    val minutes = schedule.intervalSeconds?.div(60)
    return fresh.copy(
        title = schedule.title,
        prompt = schedule.prompt,
        type = schedule.type,
        runAt = if (schedule.type == SCHEDULE_ONCE) runAt?.let(::runAtText).orEmpty() else fresh.runAt,
        intervalHours = minutes?.div(60)?.toString() ?: fresh.intervalHours,
        intervalMinutes = minutes?.rem(60)?.toString() ?: fresh.intervalMinutes,
        dailyTime = schedule.dailyTime ?: fresh.dailyTime,
        weekdays = schedule.weekdays?.toSet() ?: fresh.weekdays,
        monthDay = schedule.monthDay ?: fresh.monthDay,
        condition = schedule.condition.orEmpty(),
        stopWhenMet = schedule.stopWhenMet,
        silentIfUnchanged = schedule.silentIfUnchanged,
        enabled = schedule.enabled,
    )
}

/**
 * 화면 입력을 서버가 받는 모양으로 바꾼다. 잘못된 값은 무엇을 고쳐야 하는지 글로 돌려준다.
 * 시각은 tz 없이 보내고 `timezone` 으로 해석하게 한다(기기와 서버의 시간대 차이로 어긋나지 않게).
 */
internal fun scheduleWrite(draft: ScheduleDraft, timezone: String): ScheduleWrite {
    val title = draft.title.trim()
    if (title.isEmpty()) return ScheduleWrite.Invalid("스케줄 이름을 적어 주세요.")
    val prompt = draft.prompt.trim()
    if (prompt.isEmpty()) return ScheduleWrite.Invalid("무엇을 할지 적어 주세요.")
    val condition = draft.condition.trim().ifEmpty { null }
    if (condition != null && condition.length > SCHEDULE_CONDITION_MAX_CHARS) {
        return ScheduleWrite.Invalid("조건은 ${SCHEDULE_CONDITION_MAX_CHARS}자까지 적을 수 있습니다.")
    }
    val body = ScheduleWriteBody(
        title = title, prompt = prompt, scheduleType = draft.type, timezone = timezone,
        enabled = draft.enabled, silentIfUnchanged = draft.silentIfUnchanged,
        condition = condition, stopWhenMet = draft.stopWhenMet && condition != null,
    )
    val time = draft.dailyTime.trim()
    return when (draft.type) {
        SCHEDULE_ONCE -> {
            val at = parseRunAt(draft.runAt)
                ?: return ScheduleWrite.Invalid("시각은 2026-12-31 09:00 처럼 적어 주세요.")
            ScheduleWrite.Ready(body.copy(runAt = at.format(DateTimeFormatter.ISO_LOCAL_DATE_TIME)))
        }
        SCHEDULE_INTERVAL -> {
            val hours = draft.intervalHours.trim().ifEmpty { "0" }.toLongOrNull()
            val minutes = draft.intervalMinutes.trim().ifEmpty { "0" }.toLongOrNull()
            if (hours == null || minutes == null || hours < 0 || minutes < 0 || hours + minutes < 1) {
                return ScheduleWrite.Invalid("간격은 1분 이상 숫자로 적어 주세요.")
            }
            if (hours > MAX_INTERVAL_MINUTES / 60 || hours * 60 + minutes > MAX_INTERVAL_MINUTES) {
                return ScheduleWrite.Invalid("간격은 1년을 넘을 수 없습니다.")
            }
            ScheduleWrite.Ready(body.copy(intervalSeconds = (hours * 60 + minutes).toInt() * 60))
        }
        SCHEDULE_DAILY, SCHEDULE_WEEKLY, SCHEDULE_MONTHLY -> when {
            !DAILY_TIME.matches(time) -> ScheduleWrite.Invalid("시각은 09:00 처럼 적어 주세요.")
            draft.type == SCHEDULE_DAILY -> ScheduleWrite.Ready(body.copy(dailyTime = time))
            draft.type == SCHEDULE_MONTHLY ->
                ScheduleWrite.Ready(body.copy(dailyTime = time, monthDay = draft.monthDay))
            draft.weekdays.isEmpty() -> ScheduleWrite.Invalid("요일을 하나 이상 골라 주세요.")
            else -> ScheduleWrite.Ready(body.copy(dailyTime = time, weekdays = draft.weekdays.sorted()))
        }
        else -> ScheduleWrite.Invalid("스케줄 종류를 골라 주세요.")
    }
}

/** 고칠 때는 [before] 와 달라진 값만 보낸다. 종류를 바꿔 쓰지 않게 된 값은 null 로 지운다. */
internal fun schedulePatch(before: ScheduleWriteBody?, after: ScheduleWriteBody): JsonObject {
    val old = before?.let { PatchJson.encodeToJsonElement(it).jsonObject }.orEmpty()
    return JsonObject(PatchJson.encodeToJsonElement(after).jsonObject.filter { (name, value) -> old[name] != value })
}

private val PatchJson = Json { encodeDefaults = true }

/** 켜 두고 저장하면 곧바로 실행될 지난 시각인지. 서버는 지난 시각도 받아서 바로 실행한다. */
internal fun runsInPast(draft: ScheduleDraft, timezone: String, now: Instant): Boolean {
    if (draft.type != SCHEDULE_ONCE || !draft.enabled) return false
    val zone = runCatching { ZoneId.of(timezone) }.getOrNull() ?: return false
    return parseRunAt(draft.runAt)?.atZone(zone)?.toInstant()?.isAfter(now) == false
}

/** `2026-12-31 09:00` 을 그대로 읽는다. 시간대는 서버가 `timezone` 으로 해석한다. */
internal fun parseRunAt(text: String): LocalDateTime? = try {
    LocalDateTime.parse(text.trim(), RUN_AT_FORMAT)
} catch (error: DateTimeParseException) {
    null
}

internal fun runAtText(at: LocalDateTime): String = at.format(RUN_AT_FORMAT)

internal fun parseDailyTime(text: String): LocalTime? = runCatching { LocalTime.parse(text) }.getOrNull()

/** 목록에 보일 때. 종류에 따라 한 줄로. */
internal fun scheduleWhenLabel(
    type: String,
    dailyTime: String?,
    intervalSeconds: Int?,
    weekdays: List<Int>? = null,
    monthDay: Int? = null,
): String? = when (type) {
    SCHEDULE_DAILY -> dailyTime?.let { "매일 $it" }
    SCHEDULE_WEEKLY -> weekdaysText(weekdays.orEmpty())?.let { days -> dailyTime?.let { "$days $it" } }
    SCHEDULE_MONTHLY -> monthDay?.let { day -> dailyTime?.let { "매월 ${monthDayText(day)} $it" } }
    SCHEDULE_INTERVAL -> intervalSeconds?.takeIf { it > 0 }?.let { seconds ->
        val hours = seconds / 3600
        val minutes = seconds % 3600 / 60
        when {
            seconds % 60 != 0 -> "${seconds}초마다"
            minutes == 0 -> "${hours}시간마다"
            hours == 0 -> "${minutes}분마다"
            else -> "${hours}시간 ${minutes}분마다"
        }
    }
    else -> null
}

/**
 * 목록에 보일 조건 한 줄. 조건이 없으면 null.
 * `met` 은 마지막으로 확인했을 때 조건이 맞았는지(확인한 적이 없으면 null).
 */
internal fun conditionLabel(condition: String?, stopWhenMet: Boolean, met: Boolean?): String? {
    val text = condition?.trim()?.takeIf { it.isNotEmpty() } ?: return null
    val state = when (met) {
        true -> "지금 맞음"
        false -> "지금 아님"
        null -> "확인 전"
    }
    val stop = if (stopWhenMet) " · 맞으면 멈춤" else ""
    return "조건: $text ($state$stop)"
}

/** 기기 시간대. 서버에 함께 보낸다. */
internal fun deviceTimeZone(zone: ZoneId = ZoneId.systemDefault()): String = zone.id
