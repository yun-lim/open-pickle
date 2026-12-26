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
import okhttp3.Request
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

    private companion object {
        const val MAX_BYTES = 1024L * 1024
    }
}
