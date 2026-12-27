package com.openpickle.app.data

import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** 서버가 받는 스케줄 종류. */
internal const val SCHEDULE_ONCE = "once"
internal const val SCHEDULE_INTERVAL = "interval"
internal const val SCHEDULE_DAILY = "daily"

/** 서버가 받는 조건 길이. `server/app/schemas.py` 의 condition max_length 와 같다. */
internal const val SCHEDULE_CONDITION_MAX_CHARS = 500

private val RUN_AT_FORMAT = DateTimeFormatter.ofPattern("uuuu-MM-dd HH:mm")
private val DAILY_TIME = Regex("^([01]\\d|2[0-3]):[0-5]\\d$")

/** 스케줄 만들기 화면의 입력. 저장 여부와 요청 본문은 아래 순수 함수가 정한다. */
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
)

internal sealed interface ScheduleWrite {
    data class Ready(val body: ScheduleWriteBody) : ScheduleWrite
    data class Invalid(val message: String) : ScheduleWrite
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
    val body = when (draft.type) {
        SCHEDULE_ONCE -> {
            val at = parseRunAt(draft.runAt)
                ?: return ScheduleWrite.Invalid("시각은 2026-12-31 09:00 처럼 적어 주세요.")
            ScheduleWriteBody(
                title = title, prompt = prompt, scheduleType = SCHEDULE_ONCE,
                runAt = at.format(DateTimeFormatter.ISO_LOCAL_DATE_TIME), timezone = timezone,
                silentIfUnchanged = draft.silentIfUnchanged, condition = condition,
                stopWhenMet = draft.stopWhenMet,
            )
        }
        SCHEDULE_INTERVAL -> {
            val minutes = draft.intervalMinutes.trim().toIntOrNull()
            if (minutes == null || minutes < 1) return ScheduleWrite.Invalid("간격은 분 단위 숫자로 적어 주세요.")
            if (minutes > 366 * 24 * 60) return ScheduleWrite.Invalid("간격은 1년을 넘을 수 없습니다.")
            ScheduleWriteBody(
                title = title, prompt = prompt, scheduleType = SCHEDULE_INTERVAL,
                intervalSeconds = minutes * 60, timezone = timezone,
                silentIfUnchanged = draft.silentIfUnchanged, condition = condition,
                stopWhenMet = draft.stopWhenMet,
            )
        }
        SCHEDULE_DAILY -> {
            val time = draft.dailyTime.trim()
            if (!DAILY_TIME.matches(time)) return ScheduleWrite.Invalid("시각은 09:00 처럼 적어 주세요.")
            ScheduleWriteBody(
                title = title, prompt = prompt, scheduleType = SCHEDULE_DAILY,
                dailyTime = time, timezone = timezone,
                silentIfUnchanged = draft.silentIfUnchanged, condition = condition,
                stopWhenMet = draft.stopWhenMet,
            )
        }
        else -> return ScheduleWrite.Invalid("스케줄 종류를 골라 주세요.")
    }
    return ScheduleWrite.Ready(body)
}

/** `2026-12-31 09:00` 을 그대로 읽는다. 시간대는 서버가 `timezone` 으로 해석한다. */
private fun parseRunAt(text: String): LocalDateTime? = try {
    LocalDateTime.parse(text.trim(), RUN_AT_FORMAT)
} catch (error: DateTimeParseException) {
    null
}

/** 목록에 보일 때. 종류에 따라 한 줄로. */
internal fun scheduleWhenLabel(type: String, dailyTime: String?, intervalSeconds: Int?): String? = when (type) {
    SCHEDULE_DAILY -> dailyTime?.let { "매일 $it" }
    SCHEDULE_INTERVAL -> intervalSeconds?.takeIf { it > 0 }?.let { seconds ->
        when {
            seconds % 3600 == 0 -> "${seconds / 3600}시간마다"
            seconds % 60 == 0 -> "${seconds / 60}분마다"
            else -> "${seconds}초마다"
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
