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
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response

/** 서버가 돌려주는 장기 기억 한 건. */
@Serializable
internal data class MemoryItem(
    val id: String,
    val content: String,
    @SerialName("created_at") val createdAt: String = "",
    @SerialName("updated_at") val updatedAt: String = "",
)

@Serializable
internal data class MemoryListPayload(val items: List<MemoryItem>)

@Serializable
private data class MemoryWriteBody(val content: String)

@Serializable
private data class ApiError(val error: ApiErrorBody? = null, val detail: String? = null)

@Serializable
private data class ApiErrorBody(val message: String? = null)

internal sealed interface MemoryListState {
    data class Available(val items: List<MemoryItem>) : MemoryListState
    data object SignInRequired : MemoryListState
    data object InsecureConnection : MemoryListState
    data object Unavailable : MemoryListState
}

internal sealed interface MemoryWriteResult {
    data class Saved(val item: MemoryItem) : MemoryWriteResult
    data object Deleted : MemoryWriteResult
    data object NotFound : MemoryWriteResult

    /** 서버가 이유를 말해 준 경우. 그대로 보여 준다. */
    data class Rejected(val message: String) : MemoryWriteResult
    data object SignInRequired : MemoryWriteResult
    data object InsecureConnection : MemoryWriteResult
    data object Unavailable : MemoryWriteResult
}

/**
 * 장기 기억 목록·추가·수정·삭제. 서버 API 는 `GET/POST /api/v1/memories`,
 * `PATCH/DELETE /api/v1/memories/{id}` 이고 목록에는 검색 인자가 없다.
 * 그래서 찾기는 [filterMemories] 로 이 기기에서 한다.
 */
internal class MemoryClient(
    private val settings: ConnectionSettings,
    client: OkHttpClient = OkHttpClient(),
) {
    private val http = client.newBuilder().callTimeout(20, TimeUnit.SECONDS)
        .followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false)
        .freshConnections().build()
    private val json = Json { ignoreUnknownKeys = true }

    suspend fun list(): MemoryListState {
        val base = base() ?: return MemoryListState.InsecureConnection
        if (!isValidToken(settings.apiToken)) return MemoryListState.SignInRequired
        val (code, body) = call(get("$base/api/v1/memories")) ?: return MemoryListState.Unavailable
        return when (code) {
            401, 403 -> MemoryListState.SignInRequired
            200 -> runCatching {
                MemoryListState.Available(
                    json.decodeFromString<MemoryListPayload>(body).items,
                )
            }.getOrDefault(MemoryListState.Unavailable)
            else -> MemoryListState.Unavailable
        }
    }

    suspend fun add(content: String): MemoryWriteResult {
        val base = base() ?: return MemoryWriteResult.InsecureConnection
        if (!isValidToken(settings.apiToken)) return MemoryWriteResult.SignInRequired
        val request = post("$base/api/v1/memories", content)
        val (code, body) = call(request) ?: return MemoryWriteResult.Unavailable
        return when (code) {
            401, 403 -> MemoryWriteResult.SignInRequired
            201, 200 -> decodeSaved(body)
            422 -> MemoryWriteResult.Rejected(message(body) ?: "기억을 저장하지 못했습니다.")
            else -> MemoryWriteResult.Unavailable
        }
    }

    suspend fun update(id: String, content: String): MemoryWriteResult {
        val base = base() ?: return MemoryWriteResult.InsecureConnection
        if (!isValidToken(settings.apiToken)) return MemoryWriteResult.SignInRequired
        val request = patch("$base/api/v1/memories/${escape(id)}", content)
        val (code, body) = call(request) ?: return MemoryWriteResult.Unavailable
        return when (code) {
            401, 403 -> MemoryWriteResult.SignInRequired
            404 -> MemoryWriteResult.NotFound
            200 -> decodeSaved(body)
            422 -> MemoryWriteResult.Rejected(message(body) ?: "기억을 고치지 못했습니다.")
            else -> MemoryWriteResult.Unavailable
        }
    }

    suspend fun delete(id: String): MemoryWriteResult {
        val base = base() ?: return MemoryWriteResult.InsecureConnection
        if (!isValidToken(settings.apiToken)) return MemoryWriteResult.SignInRequired
        val (code, _) = call(
            Request.Builder().url("$base/api/v1/memories/${escape(id)}").delete()
                .header("Authorization", "Bearer ${settings.apiToken}").build(),
        ) ?: return MemoryWriteResult.Unavailable
        return when (code) {
            401, 403 -> MemoryWriteResult.SignInRequired
            204, 200 -> MemoryWriteResult.Deleted
            404 -> MemoryWriteResult.NotFound
            else -> MemoryWriteResult.Unavailable
        }
    }

    private fun decodeSaved(body: String): MemoryWriteResult = runCatching {
        MemoryWriteResult.Saved(json.decodeFromString<MemoryItem>(body))
    }.getOrDefault(MemoryWriteResult.Unavailable)

    private fun message(body: String): String? = runCatching {
        val error = json.decodeFromString<ApiError>(body)
        error.error?.message ?: error.detail
    }.getOrNull()?.takeIf { it.isNotBlank() }

    private fun base(): String? =
        normalizeRuntimeUrl(settings.runtimeUrl)?.takeIf { it.startsWith("https://") }

    private fun get(url: String): Request = Request.Builder().url(url)
        .header("Authorization", "Bearer ${settings.apiToken}").get().build()

    private fun post(url: String, content: String): Request =
        Request.Builder().url(url).header("Authorization", "Bearer ${settings.apiToken}")
            .post(body(content)).build()

    private fun patch(url: String, content: String): Request =
        Request.Builder().url(url).header("Authorization", "Bearer ${settings.apiToken}")
            .patch(body(content)).build()

    private fun body(content: String): RequestBody =
        json.encodeToString(MemoryWriteBody.serializer(), MemoryWriteBody(content)).toRequestBody(JSON)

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

    private companion object {
        const val MAX_BYTES = 1024L * 1024
        val JSON = "application/json; charset=utf-8".toMediaType()
    }
}

/** 서버가 받는 기억 길이. `server/app/schemas.py` 의 MEMORY_MAX_CHARS 와 같다. */
internal const val MEMORY_MAX_CHARS = 500

/**
 * 서버에 보내기 전에 글자 수를 세어, 넘으면 무엇을 고쳐야 하는지 알려 준다.
 * 서버의 422 는 이유를 글로 주지 않아서, 앱이 먼저 세어 사용자에게 말해 준다.
 * 글자 수는 서버(Pydantic `max_length`)와 같게 코드 포인트로 센다.
 */
internal fun memoryLengthNotice(text: String): String? {
    val length = text.codePointCount(0, text.length)
    return if (length > MEMORY_MAX_CHARS) "${MEMORY_MAX_CHARS}자까지 적을 수 있습니다 (지금 ${length}자)" else null
}

/** 찾기는 기기에서 한다. 앞뒤 공백을 지우고 대소문자를 무시한 부분 일치. */
internal fun filterMemories(items: List<MemoryItem>, query: String): List<MemoryItem> {
    val needle = query.trim()
    if (needle.isEmpty()) return items
    return items.filter { it.content.contains(needle, ignoreCase = true) }
}

/** 목록에 보일 마지막 수정 시각. 해석할 수 없으면 null. */
internal fun memoryStamp(item: MemoryItem, zone: ZoneId = ZoneId.systemDefault()): String? {
    val value = item.updatedAt.ifBlank { item.createdAt }
    if (value.isBlank()) return null
    return runCatching {
        OffsetDateTime.parse(value).atZoneSameInstant(zone)
            .format(DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm"))
    }.getOrNull()
}

private fun escape(id: String): String =
    java.net.URLEncoder.encode(id, "UTF-8").replace("+", "%20")
