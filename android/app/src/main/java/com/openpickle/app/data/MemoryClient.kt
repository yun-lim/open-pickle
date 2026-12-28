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

/** 목록에 있는 기억의 id. 목록을 읽지 못했으면 null 이다. */
internal fun MemoryListState?.ids(): Set<String>? = (this as? MemoryListState.Available)?.items?.map { it.id }?.toSet()

internal sealed interface MemoryWriteResult {
    data class Saved(val item: MemoryItem) : MemoryWriteResult
    data object Deleted : MemoryWriteResult
    data object NotFound : MemoryWriteResult

    /** 서버가 이유를 말해 준 경우. 그대로 보여 준다. */
    data class Rejected(val message: String) : MemoryWriteResult
    data object SignInRequired : MemoryWriteResult
    data object InsecureConnection : MemoryWriteResult

    /** 답을 받지 못해 서버가 처리했는지 모른다. */
    data object Unconfirmed : MemoryWriteResult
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

    /**
     * 기억을 추가한다. 서버는 같은 기억을 막지 않으므로 저장됐는지 확실하지 않으면 목록을 다시 읽어
     * [known] 에 없던 기억이 생겼는지 본다. 앞서 보냈지만 결과를 모르는 글([tried])이 있으면 그것부터 찾고,
     * 이미 저장됐으면 또 추가하지 않고 지금 글로 고친다. 보내기 전에 목록을 읽지 못했으면 [known] 은 null 이다.
     * 그때는 찾은 기억이 전부터 있던 것일 수 있어 고치지 않는다.
     */
    suspend fun add(
        content: String,
        known: Set<String>? = null,
        tried: List<String> = emptyList(),
    ): MemoryWriteResult {
        if (tried.isNotEmpty()) {
            val listed = when (val state = list()) {
                is MemoryListState.Available -> state
                MemoryListState.SignInRequired -> return MemoryWriteResult.SignInRequired
                MemoryListState.InsecureConnection -> return MemoryWriteResult.InsecureConnection
                MemoryListState.Unavailable -> return MemoryWriteResult.Unconfirmed
            }
            listed.added(if (known == null) listOf(content) else tried, known)?.let {
                return if (stored(it.content) == stored(content)) MemoryWriteResult.Saved(it) else update(it.id, content)
            }
        }
        val result = write("POST", PATH, content) {
            when (it.code) {
                201, 200 -> saved(it.body)
                422 -> MemoryWriteResult.Rejected(serverMessage(it.body) ?: "기억을 저장하지 못했습니다.")
                else -> MemoryWriteResult.Unavailable
            }
        }
        if (result != MemoryWriteResult.Unconfirmed && result != MemoryWriteResult.Unavailable) return result
        val listed = list() as? MemoryListState.Available ?: return MemoryWriteResult.Unconfirmed
        return listed.added(listOf(content), known)?.let(MemoryWriteResult::Saved) ?: result
    }

    private fun MemoryListState.Available.added(sent: List<String>, known: Set<String>?): MemoryItem? =
        items.find { item -> item.id !in known.orEmpty() && sent.any { stored(it) == stored(item.content) } }

    /** 서버가 저장하는 모양. 줄바꿈과 연속 공백은 한 칸으로 줄인다. */
    private fun stored(content: String) = content.trim().replace(Regex("\\s+"), " ")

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
            RuntimeReply.NoAnswer -> MemoryWriteResult.Unconfirmed
            is RuntimeReply.Answered -> read(reply)
        }

    private fun saved(body: String): MemoryWriteResult = runCatching {
        MemoryWriteResult.Saved(RuntimeJson.decodeFromString<MemoryItem>(body))
    }.getOrDefault(MemoryWriteResult.Unconfirmed)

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
internal fun lengthNotice(text: String, max: Int): String? {
    val length = text.codePointCount(0, text.length)
    return if (length > max) "${max}자까지 적을 수 있습니다 (지금 ${length}자)" else null
}

internal fun memoryLengthNotice(text: String): String? = lengthNotice(text, MEMORY_MAX_CHARS)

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
