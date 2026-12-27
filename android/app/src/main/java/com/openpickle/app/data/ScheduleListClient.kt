package com.openpickle.app.data

import java.io.IOException
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import okhttp3.Call
import okhttp3.Callback
import okhttp3.OkHttpClient
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response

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

/** 스케줄 만들기·켜기/끄기의 결과. */
internal sealed interface ScheduleWriteOutcome {
    data class Saved(val schedule: ScheduleSummary) : ScheduleWriteOutcome

    /** 서버가 이유를 말해 준 경우. 그대로 보여 준다. */
    data class Rejected(val message: String) : ScheduleWriteOutcome
    data object SignInRequired : ScheduleWriteOutcome
    data object InsecureConnection : ScheduleWriteOutcome
    data object Unsupported : ScheduleWriteOutcome
    data object Unavailable : ScheduleWriteOutcome
}

@Serializable
private data class ScheduleApiError(val error: ScheduleApiErrorBody? = null, val detail: String? = null)

@Serializable
private data class ScheduleApiErrorBody(val message: String? = null)

@Serializable
private data class EnabledBody(val enabled: Boolean)

internal sealed interface ScheduleListState {
    data class Available(val items: List<ScheduleSummary>) : ScheduleListState
    data object Unsupported : ScheduleListState
    data object SignInRequired : ScheduleListState
    data object InsecureConnection : ScheduleListState
    data object Unavailable : ScheduleListState
}

internal class ScheduleListClient(
    private val settings: ConnectionSettings,
    client: OkHttpClient = OkHttpClient(),
) {
    private val http = client.newBuilder().callTimeout(20, TimeUnit.SECONDS)
        .followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false).build()
    private val json = Json { ignoreUnknownKeys = true }

    suspend fun list(): ScheduleListState {
        val base = normalizeRuntimeUrl(settings.runtimeUrl)
        if (base == null || !base.startsWith("https://")) return ScheduleListState.InsecureConnection
        if (!isValidToken(settings.apiToken)) return ScheduleListState.SignInRequired
        val request = Request.Builder().url("$base/api/v1/schedules").get()
            .header("Authorization", "Bearer ${settings.apiToken}").build()
        return suspendCancellableCoroutine { continuation ->
            val call = http.newCall(request)
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, error: IOException) {
                    if (continuation.isActive) continuation.resume(ScheduleListState.Unavailable)
                }

                override fun onResponse(call: Call, response: Response) {
                    val result = response.use {
                        when (it.code) {
                            401, 403 -> ScheduleListState.SignInRequired
                            404 -> ScheduleListState.Unsupported
                            200 -> runCatching {
                                // Cap response size, do not keep prompts or raw results in UI state.
                                val source = requireNotNull(it.body).source()
                                require(!source.request(MAX_BYTES + 1))
                                ScheduleListState.Available(
                                    json.decodeFromString<ScheduleListPayload>(source.readUtf8()).items,
                                )
                            }.getOrDefault(ScheduleListState.Unavailable)
                            else -> ScheduleListState.Unavailable
                        }
                    }
                    if (continuation.isActive) continuation.resume(result)
                }
            })
        }
    }

    /** 스케줄을 만든다. 성공하면 서버가 돌려준 스케줄을 준다. */
    suspend fun create(body: ScheduleWriteBody): ScheduleWriteOutcome {
        val base = base() ?: return ScheduleWriteOutcome.InsecureConnection
        if (!isValidToken(settings.apiToken)) return ScheduleWriteOutcome.SignInRequired
        val request = Request.Builder().url("$base/api/v1/schedules")
            .header("Authorization", "Bearer ${settings.apiToken}")
            .post(json.encodeToString(ScheduleWriteBody.serializer(), body).toRequestBody(JSON))
            .build()
        val (code, text) = call(request) ?: return ScheduleWriteOutcome.Unavailable
        return when (code) {
            401, 403 -> ScheduleWriteOutcome.SignInRequired
            404 -> ScheduleWriteOutcome.Unsupported
            201, 200 -> decodeSaved(text)
            422 -> ScheduleWriteOutcome.Rejected(message(text) ?: "스케줄을 만들지 못했습니다.")
            else -> ScheduleWriteOutcome.Unavailable
        }
    }

    /** 스케줄을 켜거나 끈다. 다른 값은 건드리지 않는다. */
    suspend fun setEnabled(id: String, enabled: Boolean): ScheduleWriteOutcome {
        val base = base() ?: return ScheduleWriteOutcome.InsecureConnection
        if (!isValidToken(settings.apiToken)) return ScheduleWriteOutcome.SignInRequired
        val request = Request.Builder().url("$base/api/v1/schedules/${escape(id)}")
            .header("Authorization", "Bearer ${settings.apiToken}")
            .patch(json.encodeToString(EnabledBody.serializer(), EnabledBody(enabled)).toRequestBody(JSON))
            .build()
        val (code, text) = call(request) ?: return ScheduleWriteOutcome.Unavailable
        return when (code) {
            401, 403 -> ScheduleWriteOutcome.SignInRequired
            404 -> ScheduleWriteOutcome.Unsupported
            200 -> decodeSaved(text)
            422 -> ScheduleWriteOutcome.Rejected(message(text) ?: "스케줄을 바꾸지 못했습니다.")
            else -> ScheduleWriteOutcome.Unavailable
        }
    }

    private fun decodeSaved(body: String): ScheduleWriteOutcome = runCatching {
        ScheduleWriteOutcome.Saved(json.decodeFromString<ScheduleSummary>(body))
    }.getOrDefault(ScheduleWriteOutcome.Unavailable)

    private fun message(body: String): String? = runCatching {
        val error = json.decodeFromString<ScheduleApiError>(body)
        error.error?.message ?: error.detail
    }.getOrNull()?.takeIf { it.isNotBlank() }

    private fun base(): String? =
        normalizeRuntimeUrl(settings.runtimeUrl)?.takeIf { it.startsWith("https://") }

    private suspend fun call(request: Request): Pair<Int, String>? =
        suspendCancellableCoroutine { continuation ->
            val call = http.newCall(request)
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, error: IOException) {
                    if (continuation.isActive) continuation.resume(null)
                }

                override fun onResponse(call: Call, response: Response) {
                    val result = response.use {
                        val source = it.body?.source()
                        when {
                            source == null -> it.code to ""
                            source.request(MAX_BYTES + 1) -> null
                            else -> it.code to source.readUtf8()
                        }
                    }
                    if (continuation.isActive) continuation.resume(result)
                }
            })
        }

    private fun escape(id: String): String =
        java.net.URLEncoder.encode(id, "UTF-8").replace("+", "%20")

    private companion object {
        const val MAX_BYTES = 1024L * 1024
        val JSON = "application/json; charset=utf-8".toMediaType()
    }
}
