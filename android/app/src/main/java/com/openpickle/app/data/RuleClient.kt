package com.openpickle.app.data

import java.util.concurrent.TimeUnit
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient

/** "앞으로 이렇게 해 줘"라고 해서 비서가 지키는 규칙. [said] 는 그때 한 말이고, 그 대화를 지웠으면 비어 있다. */
@Serializable
internal data class RuleItem(
    val id: String,
    val instruction: String,
    val said: String = "",
    val enabled: Boolean = true,
    @SerialName("created_at") val createdAt: String = "",
)

@Serializable
internal data class RuleListPayload(val items: List<RuleItem>)

internal sealed interface RuleListState {
    data class Available(val items: List<RuleItem>) : RuleListState

    /** 규칙이 없던 때의 서버. */
    data object Unsupported : RuleListState
    data object SignInRequired : RuleListState
    data object InsecureConnection : RuleListState
    data object Unavailable : RuleListState
}

internal sealed interface RuleWriteResult {
    data class Saved(val rule: RuleItem) : RuleWriteResult
    data object Deleted : RuleWriteResult
    data object NotFound : RuleWriteResult

    /** 서버가 이유를 말해 준 경우. 그대로 보여 준다. */
    data class Rejected(val message: String) : RuleWriteResult
    data object SignInRequired : RuleWriteResult
    data object InsecureConnection : RuleWriteResult

    /** 답을 받지 못해 서버가 처리했는지 모른다. 같은 것을 다시 보내도 된다. */
    data object Unconfirmed : RuleWriteResult
    data object Unavailable : RuleWriteResult
}

/** 규칙 목록·고치기·켜고 끄기·지우기(`/api/v1/rules`). 새 규칙은 채팅에서 한 말로만 생긴다. */
internal class RuleClient(settings: ConnectionSettings, client: OkHttpClient = OkHttpClient()) {
    private val http = RuntimeHttp(settings, client)

    // 글을 고치면 서버가 모델에 물어 확인하느라 20초쯤 걸릴 수 있다.
    private val slow = RuntimeHttp(settings, client.newBuilder().readTimeout(WAIT_SECONDS, TimeUnit.SECONDS).build(), WAIT_SECONDS)

    suspend fun list(): RuleListState = when (val reply = http.send("GET", PATH)) {
        RuntimeReply.SignInRequired -> RuleListState.SignInRequired
        RuntimeReply.InsecureConnection -> RuleListState.InsecureConnection
        RuntimeReply.NoAnswer -> RuleListState.Unavailable
        is RuntimeReply.Answered -> when (reply.code) {
            200 -> runCatching {
                RuleListState.Available(RuntimeJson.decodeFromString<RuleListPayload>(reply.body).items)
            }.getOrDefault(RuleListState.Unavailable)
            404 -> RuleListState.Unsupported
            else -> RuleListState.Unavailable
        }
    }

    suspend fun update(id: String, instruction: String) = patch(id, buildJsonObject { put("instruction", instruction) }, slow)

    suspend fun setEnabled(id: String, enabled: Boolean) = patch(id, buildJsonObject { put("enabled", enabled) })

    suspend fun delete(id: String): RuleWriteResult = write("DELETE", id, null) {
        if (it.code == 204 || it.code == 200) RuleWriteResult.Deleted else RuleWriteResult.Unavailable
    }

    private suspend fun patch(id: String, body: JsonObject, http: RuntimeHttp = this.http) = write("PATCH", id, body, http) {
        when (it.code) {
            200 -> runCatching { RuleWriteResult.Saved(RuntimeJson.decodeFromString<RuleItem>(it.body)) }
                .getOrDefault(RuleWriteResult.Unconfirmed)
            409, 422 -> RuleWriteResult.Rejected(serverMessage(it.body) ?: "이대로는 저장할 수 없습니다.")
            else -> RuleWriteResult.Unavailable
        }
    }

    private suspend fun write(
        method: String,
        id: String,
        body: JsonObject?,
        http: RuntimeHttp = this.http,
        read: (RuntimeReply.Answered) -> RuleWriteResult,
    ): RuleWriteResult = when (val reply = http.send(method, "$PATH/${pathSegment(id)}", body)) {
        RuntimeReply.SignInRequired -> RuleWriteResult.SignInRequired
        RuntimeReply.InsecureConnection -> RuleWriteResult.InsecureConnection
        RuntimeReply.NoAnswer -> RuleWriteResult.Unconfirmed
        is RuntimeReply.Answered -> if (reply.code == 404) RuleWriteResult.NotFound else read(reply)
    }

    private companion object {
        const val PATH = "/api/v1/rules"
        const val WAIT_SECONDS = 60L
    }
}

/** 서버가 받는 규칙의 길이. */
internal const val RULE_MAX_CHARS = 300
