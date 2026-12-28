package com.openpickle.app.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import okhttp3.OkHttpClient

/** 뒤에서 하라고 맡긴 일 하나. 결과 전체는 채팅의 [messageId] 글에 있다. */
@Serializable
internal data class JobSummary(
    val id: String,
    val title: String,
    val status: String,
    /** 물어볼 것이 있어 멈춘 채 끝났다. 이때도 [status] 는 completed 다. */
    val asks: Boolean = false,
    /** 결과의 첫 문장. 끝내지 못했으면 그 까닭이다. */
    val line: String? = null,
    /** 지금까지 한 일과 지금 하는 일(마지막). 하고 있을 때만 온다. */
    val steps: List<String> = emptyList(),
    @SerialName("message_id") val messageId: String? = null,
    @SerialName("created_at") val createdAt: String,
    /** 끝났으면 끝난 때다. */
    @SerialName("updated_at") val updatedAt: String,
) {
    val ended: Boolean get() = status in setOf("completed", "failed", "canceled")
}

@Serializable
private data class JobListPayload(val items: List<JobSummary>)

internal sealed interface JobListState {
    data class Available(val items: List<JobSummary>) : JobListState
    data object Unsupported : JobListState
    data object SignInRequired : JobListState
    data object InsecureConnection : JobListState
    data object Unavailable : JobListState
}

internal class JobClient(settings: ConnectionSettings, client: OkHttpClient = OkHttpClient()) {
    private val http = RuntimeHttp(settings, client)

    suspend fun list(): JobListState = when (val reply = http.send("GET", "/api/v1/jobs")) {
        RuntimeReply.SignInRequired -> JobListState.SignInRequired
        RuntimeReply.InsecureConnection -> JobListState.InsecureConnection
        RuntimeReply.NoAnswer -> JobListState.Unavailable
        is RuntimeReply.Answered -> when (reply.code) {
            404 -> JobListState.Unsupported
            200 -> runCatching {
                JobListState.Available(RuntimeJson.decodeFromString<JobListPayload>(reply.body).items)
            }.getOrDefault(JobListState.Unavailable)
            else -> JobListState.Unavailable
        }
    }

    /**
     * 멈춰 달라고 한다. 받아들였으면 null, 아니면 까닭이다. 승인받은 일을 하는 중이면 그 일이 끝난 뒤에 멈춘다.
     * 이미 끝났으면 끝난 그대로 두므로 다시 불러도 된다.
     */
    suspend fun stop(id: String): String? {
        val reply = http.send("POST", "/api/v1/tasks/${pathSegment(id)}/cancel")
        if (reply is RuntimeReply.Answered && reply.code == 200) return null
        return (reply as? RuntimeReply.Answered)?.takeIf { it.code == 409 }?.let { serverMessage(it.body) }
            ?: "멈추지 못했습니다. 다시 눌러 주세요."
    }
}
