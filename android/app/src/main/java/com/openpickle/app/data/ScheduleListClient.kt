package com.openpickle.app.data

import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.encodeToJsonElement
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient

@Serializable
internal data class ScheduleSummary(
    val id: String,
    val title: String,
    @SerialName("schedule_type") val type: String,
    val enabled: Boolean,
    val timezone: String,
    @SerialName("next_run_at") val nextRunAt: String? = null,
    @SerialName("last_status") val lastStatus: String? = null,
    @SerialName("run_at") val runAt: String? = null,
    @SerialName("interval_seconds") val intervalSeconds: Int? = null,
    @SerialName("daily_time") val dailyTime: String? = null,
    @SerialName("silent_if_unchanged") val silentIfUnchanged: Boolean = false,
    val condition: String? = null,
    @SerialName("stop_when_met") val stopWhenMet: Boolean = false,
    @SerialName("condition_met") val conditionMet: Boolean? = null,
    val prompt: String = "",
    val weekdays: List<Int>? = null,
    @SerialName("month_day") val monthDay: Int? = null,
    @SerialName("last_run_at") val lastRunAt: String? = null,
    @SerialName("last_result") val lastResult: String? = null,
) {
    val nextRunLabel: String?
        get() = nextRunAt?.let { value ->
            runCatching {
                OffsetDateTime.parse(value).atZoneSameInstant(ZoneId.of(timezone))
                    .format(DateTimeFormatter.ofPattern("uuuu-MM-dd HH:mm XXX")) + " ($timezone)"
            }.getOrNull()
        }
}

@Serializable
private data class ScheduleListPayload(val items: List<ScheduleSummary>)

/** 스케줄을 만들고, 바꾸고, 지우고, 실행한 결과. */
internal sealed interface ScheduleWriteOutcome {
    data class Saved(val schedule: ScheduleSummary) : ScheduleWriteOutcome
    data object Done : ScheduleWriteOutcome
    data object NotFound : ScheduleWriteOutcome

    /** 서버가 이유를 말해 준 경우. 그대로 보여 준다. */
    data class Rejected(val message: String) : ScheduleWriteOutcome
    data object SignInRequired : ScheduleWriteOutcome
    data object InsecureConnection : ScheduleWriteOutcome

    /** 답을 받지 못해 서버가 처리했는지 모른다. */
    data object Unconfirmed : ScheduleWriteOutcome
    data object Unavailable : ScheduleWriteOutcome
}

internal sealed interface ScheduleListState {
    data class Available(val items: List<ScheduleSummary>) : ScheduleListState
    data object Unsupported : ScheduleListState
    data object SignInRequired : ScheduleListState
    data object InsecureConnection : ScheduleListState
    data object Unavailable : ScheduleListState
}

internal class ScheduleListClient(settings: ConnectionSettings, client: OkHttpClient = OkHttpClient()) {
    private val http = RuntimeHttp(settings, client)

    suspend fun list(): ScheduleListState = when (val reply = http.send("GET", PATH)) {
        RuntimeReply.SignInRequired -> ScheduleListState.SignInRequired
        RuntimeReply.InsecureConnection -> ScheduleListState.InsecureConnection
        RuntimeReply.NoAnswer -> ScheduleListState.Unavailable
        is RuntimeReply.Answered -> when (reply.code) {
            404 -> ScheduleListState.Unsupported
            200 -> runCatching {
                ScheduleListState.Available(RuntimeJson.decodeFromString<ScheduleListPayload>(reply.body).items)
            }.getOrDefault(ScheduleListState.Unavailable)
            else -> ScheduleListState.Unavailable
        }
    }

    /**
     * 스케줄을 만든다. 서버에 중복 방지 키가 없으므로 만들어졌는지 확실하지 않으면 목록을 다시 읽어
     * [known] 에 없던 스케줄이 생겼는지 본다. 앞서 보낸 것([tried])이 있으면 그것부터 찾고,
     * 이미 만들어졌으면 또 만들지 않고 지금 입력대로 고친다.
     */
    suspend fun create(
        body: ScheduleWriteBody,
        known: Set<String>,
        tried: List<ScheduleWriteBody>,
    ): ScheduleWriteOutcome {
        if (tried.isNotEmpty()) {
            when (val earlier = findCreated(tried, known)) {
                is ScheduleWriteOutcome.Saved -> return match(earlier, body)
                ScheduleWriteOutcome.Unavailable -> Unit
                else -> return earlier
            }
        }
        val outcome = write("POST", PATH, RuntimeJson.encodeToJsonElement(body).jsonObject)
        val unclear = outcome == ScheduleWriteOutcome.Unconfirmed || outcome == ScheduleWriteOutcome.Unavailable
        return if (unclear) findCreated(listOf(body), known) else outcome
    }

    /** 만들어졌으면 Saved, 목록에 없으면 Unavailable, 알 수 없으면 Unconfirmed. */
    private suspend fun findCreated(sent: List<ScheduleWriteBody>, known: Set<String>): ScheduleWriteOutcome {
        val listed = list() as? ScheduleListState.Available ?: return ScheduleWriteOutcome.Unconfirmed
        return listed.items.find { item ->
            item.id !in known && sent.any { it.title == item.title && it.prompt == item.prompt }
        }?.let(ScheduleWriteOutcome::Saved) ?: ScheduleWriteOutcome.Unavailable
    }

    private suspend fun match(created: ScheduleWriteOutcome.Saved, body: ScheduleWriteBody): ScheduleWriteOutcome {
        val schedule = created.schedule
        val made = scheduleWrite(scheduleDraft(schedule, LocalDateTime.now()), schedule.timezone)
        val patch = schedulePatch((made as? ScheduleWrite.Ready)?.body, body)
        return if (patch.isEmpty()) created else update(schedule.id, patch)
    }

    /** 보낸 값만 바뀐다. */
    suspend fun update(id: String, patch: JsonObject) = write("PATCH", "$PATH/${pathSegment(id)}", patch)

    suspend fun setEnabled(id: String, enabled: Boolean) = update(id, buildJsonObject { put("enabled", enabled) })

    suspend fun delete(id: String) = write("DELETE", "$PATH/${pathSegment(id)}")

    /** 예약 시각은 그대로 두고 지금 한 번 실행한다. */
    suspend fun run(id: String) = write("POST", "$PATH/${pathSegment(id)}/run")

    private suspend fun write(method: String, path: String, body: JsonObject? = null): ScheduleWriteOutcome =
        when (val reply = http.send(method, path, body)) {
            RuntimeReply.SignInRequired -> ScheduleWriteOutcome.SignInRequired
            RuntimeReply.InsecureConnection -> ScheduleWriteOutcome.InsecureConnection
            RuntimeReply.NoAnswer -> ScheduleWriteOutcome.Unconfirmed
            is RuntimeReply.Answered -> when (reply.code) {
                202, 204 -> ScheduleWriteOutcome.Done
                200, 201 -> runCatching {
                    ScheduleWriteOutcome.Saved(RuntimeJson.decodeFromString<ScheduleSummary>(reply.body))
                }.getOrDefault(ScheduleWriteOutcome.Unconfirmed)
                404 -> ScheduleWriteOutcome.NotFound
                409, 422 -> serverMessage(reply.body)?.let(ScheduleWriteOutcome::Rejected)
                    ?: ScheduleWriteOutcome.Unavailable
                else -> ScheduleWriteOutcome.Unavailable
            }
        }

    private companion object {
        const val PATH = "/api/v1/schedules"
    }
}
