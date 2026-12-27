package com.openpickle.app.data

import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient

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
internal class MemoryClient(settings: ConnectionSettings, client: OkHttpClient = OkHttpClient()) {
    private val http = RuntimeHttp(settings, client)

    suspend fun list(): MemoryListState = when (val reply = http.send("GET", PATH)) {
        RuntimeReply.SignInRequired -> MemoryListState.SignInRequired
        RuntimeReply.InsecureConnection -> MemoryListState.InsecureConnection
        RuntimeReply.NoAnswer -> MemoryListState.Unavailable
        is RuntimeReply.Answered -> when (reply.code) {
            200 -> runCatching {
                MemoryListState.Available(RuntimeJson.decodeFromString<MemoryListPayload>(reply.body).items)
            }.getOrDefault(MemoryListState.Unavailable)
            else -> MemoryListState.Unavailable
        }
    }

    suspend fun add(content: String): MemoryWriteResult = write("POST", PATH, content) {
        when (it.code) {
            201, 200 -> saved(it.body)
            422 -> MemoryWriteResult.Rejected(serverMessage(it.body) ?: "기억을 저장하지 못했습니다.")
            else -> MemoryWriteResult.Unavailable
        }
    }

    suspend fun update(id: String, content: String): MemoryWriteResult = write("PATCH", "$PATH/${pathSegment(id)}", content) {
        when (it.code) {
            404 -> MemoryWriteResult.NotFound
            200 -> saved(it.body)
            422 -> MemoryWriteResult.Rejected(serverMessage(it.body) ?: "기억을 고치지 못했습니다.")
            else -> MemoryWriteResult.Unavailable
        }
    }

    suspend fun delete(id: String): MemoryWriteResult = write("DELETE", "$PATH/${pathSegment(id)}") {
        when (it.code) {
            204, 200 -> MemoryWriteResult.Deleted
            404 -> MemoryWriteResult.NotFound
            else -> MemoryWriteResult.Unavailable
        }
    }

    private suspend fun write(
        method: String,
        path: String,
        content: String? = null,
        read: (RuntimeReply.Answered) -> MemoryWriteResult,
    ): MemoryWriteResult =
        when (val reply = http.send(method, path, content?.let { buildJsonObject { put("content", it) } })) {
            RuntimeReply.SignInRequired -> MemoryWriteResult.SignInRequired
            RuntimeReply.InsecureConnection -> MemoryWriteResult.InsecureConnection
            RuntimeReply.NoAnswer -> MemoryWriteResult.Unavailable
            is RuntimeReply.Answered -> read(reply)
        }

    private fun saved(body: String): MemoryWriteResult = runCatching {
        MemoryWriteResult.Saved(RuntimeJson.decodeFromString<MemoryItem>(body))
    }.getOrDefault(MemoryWriteResult.Unavailable)

    private companion object {
        const val PATH = "/api/v1/memories"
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
