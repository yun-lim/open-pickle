package com.openpickle.app.data

import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.Call
import okhttp3.Callback
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.ResponseBody
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.BufferedSink
import java.io.File
import java.io.IOException
import java.time.Instant
import java.util.UUID
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resumeWithException

private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()

internal class RuntimeHttpException(val status: Int, body: String) : IOException("HTTP $status") {
    private val root = runCatching { Json.parseToJsonElement(body) as? JsonObject }.getOrNull()
    private val error = root?.get("error") as? JsonObject
    private val errorCode = (error?.get("code") as? JsonPrimitive)?.content
    val errorMessage = (error?.get("message") as? JsonPrimitive)?.content

    val approvalExpired: Boolean = status == 409 && if (error != null) {
        errorCode == "approval_expired" || (errorCode == "conflict" && errorMessage == APPROVAL_EXPIRED)
    } else {
        // Older runtime deployments still use the FastAPI detail envelope.
        val detail = root?.get("detail")
        val code = (detail as? JsonObject)?.get("code") ?: root?.get("code") ?: detail
        (code as? JsonPrimitive)?.content in setOf("approval_expired", APPROVAL_EXPIRED)
    }

    val chatExplicitlyRejected: Boolean = when (status) {
        401 -> errorCode == "unauthorized"
        422 -> errorCode in setOf("validation_error", "file_not_attachable")
        else -> false
    }

    private companion object {
        const val APPROVAL_EXPIRED = "승인 시간이 만료되어 실행하지 않았습니다"
    }
}

/** 매 전송마다 새로 만드는 멱등키. 같은 초안의 재시도는 이 값을 그대로 쓴다. */
internal fun newClientMessageId(): String = UUID.randomUUID().toString()

/** 연결을 기다리는 사이에 [allowed] 가 아니게 됐으면 내보내지 않고 실패한다. */
internal fun postIfStill(payload: String, allowed: () -> Boolean): RequestBody {
    val delegate = payload.toRequestBody(JSON_MEDIA_TYPE)
    return object : RequestBody() {
        override fun contentType() = delegate.contentType()
        override fun contentLength() = delegate.contentLength()
        override fun writeTo(sink: BufferedSink) {
            if (!allowed()) throw IOException("보내기 전에 껐습니다")
            delegate.writeTo(sink)
        }
    }
}

/** An ambiguous response must not replay user chat or an approval decision. */
internal fun oneShotRuntimePost(payload: String): RequestBody {
    val delegate = payload.toRequestBody(JSON_MEDIA_TYPE)
    return object : RequestBody() {
        override fun contentType() = delegate.contentType()
        override fun contentLength() = delegate.contentLength()
        override fun isOneShot() = true
        override fun writeTo(sink: BufferedSink) = delegate.writeTo(sink)
    }
}

/**
 * Open Pickle 개인 런타임 REST + WebSocket 클라이언트 (docs/openapi.yaml 대응).
 *
 * - 인증: 모든 요청에 `Authorization: Bearer <OPEN_PICKLE_API_TOKEN>`
 * - 스트리밍: `WS /ws/chat` 에서 chat.delta / approval.requested 등을 수신
 * - 모델 API 키는 앱에 존재하지 않는다 (BYOK 키는 런타임에만 보관)
 * - [phone] 이 있으면 서버가 폰의 연락처나 일정을 물을 때 화면에 알리지 않고 여기서 답한다.
 */
class RuntimeApiClient internal constructor(
    private val baseUrl: String,
    private val apiToken: String,
    private val phone: PhoneLookups? = null,
) {
    private val json = Json { ignoreUnknownKeys = true }

    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .pingInterval(20, TimeUnit.SECONDS)
        .followRedirects(false)
        .build()

    /** 스스로 다시 보내지 않는 요청(채팅 보내기, 승인)에 쓴다. */
    private val oneShotClient = client.newBuilder().freshConnections().build()

    /** 큰 파일을 올리고 서버가 읽는 동안 기다린다. */
    private val fileClient = client.newBuilder()
        .readTimeout(2, TimeUnit.MINUTES)
        .writeTimeout(1, TimeUnit.MINUTES)
        .build()

    private fun httpUrl(path: String): String = baseUrl.trimEnd('/') + path

    private fun wsUrl(path: String): String =
        baseUrl.trimEnd('/')
            .replaceFirst("https://", "wss://")
            .replaceFirst("http://", "ws://") + path

    private fun authed(path: String): Request.Builder =
        Request.Builder().url(httpUrl(path)).header("Authorization", "Bearer $apiToken")

    // ------------------------------------------------------------------ DTO

    @Serializable
    data class HealthResponse(
        val status: String,
        val service: String = "",
        val version: String = "",
    )

    @Serializable
    data class ChatMessageRequest(
        @SerialName("conversation_id") val conversationId: String? = null,
        @SerialName("client_message_id") val clientMessageId: String? = null,
        val text: String,
        @SerialName("file_ids") val fileIds: List<String> = emptyList(),
        @SerialName("reply_to_message_id") val replyTo: String? = null,
        val stream: Boolean = true,
    )

    /** 메시지에 붙은 파일. 내용은 [downloadFile] 로 받는다. */
    @Serializable
    data class FileDto(
        val id: String,
        val name: String,
        val mime: String,
        val size: Long = 0,
        val kind: String = "",
        /** 그림의 보이는 크기(픽셀). 옛 서버와 옛 파일에는 없다. */
        val width: Int? = null,
        val height: Int? = null,
        /** 붙인 영상의 길이와 서버에 있는 장면들의 시각. 만든 영상에는 없다. */
        @SerialName("duration_ms") val durationMs: Int? = null,
        @SerialName("scenes_ms") val scenesMs: List<Int> = emptyList(),
    )

    @Serializable
    data class ChatMessageResponse(
        @SerialName("message_id") val messageId: String,
        @SerialName("conversation_id") val conversationId: String,
        @SerialName("run_id") val runId: String,
        @SerialName("task_id") val taskId: String,
        val status: String,
        @SerialName("created_at") val createdAt: String = "",
    )

    @Serializable
    data class ConversationDto(
        val id: String,
        @SerialName("updated_at") val updatedAt: String = "",
    )

    @Serializable
    data class ChatMessageDto(
        val id: String,
        @SerialName("conversation_id") val conversationId: String,
        val role: String,
        val text: String,
        @SerialName("task_id") val taskId: String? = null,
        @SerialName("created_at") val createdAt: String = "",
        val attachments: List<FileDto> = emptyList(),
        @SerialName("reply_to_message_id") val replyTo: String? = null,
        /** 하던 답에 합쳐진 말이면 그 답의 태스크 id. */
        @SerialName("answered_by_task_id") val answeredBy: String? = null,
    )

    /**
     * items 는 오래된 순이다. [nextCursor] 로 그보다 앞의 메시지를 이어 받고, null 이면 더 없다.
     * [newerCursor] 는 [messagesFrom] 과 [messagesSince] 에서 그 뒤의 메시지를 이어 받을 자리다.
     */
    @Serializable
    data class ChatMessageList(
        val items: List<ChatMessageDto> = emptyList(),
        @SerialName("next_cursor") val nextCursor: String? = null,
        @SerialName("newer_cursor") val newerCursor: String? = null,
    )

    @Serializable
    private data class MessageSearchRequest(val text: String, val cursor: String? = null)

    /** 찾은 글. [found] 는 찾는 말과 맞은 부분이고 [text] 에 있는 그대로다. */
    @Serializable
    data class FoundMessageDto(
        val id: String,
        val role: String,
        val text: String,
        @SerialName("created_at") val createdAt: String,
        val found: List<String> = emptyList(),
    )

    /** 새것부터다. */
    @Serializable
    data class FoundMessageList(
        val items: List<FoundMessageDto> = emptyList(),
        @SerialName("next_cursor") val nextCursor: String? = null,
    )

    /** 대화에서 주고받은 파일과, 그 파일이 붙은 메시지. */
    @Serializable
    data class SharedFileDto(
        @SerialName("message_id") val messageId: String,
        @SerialName("sent_at") val sentAt: String,
        val file: FileDto,
    )

    /** 새것부터다. */
    @Serializable
    data class SharedFileList(
        val items: List<SharedFileDto> = emptyList(),
        @SerialName("next_cursor") val nextCursor: String? = null,
    )

    @Serializable
    data class TaskDto(
        val id: String,
        val kind: String = "",
        val status: String,
        @SerialName("conversation_id") val conversationId: String? = null,
        val title: String? = null,
        val result: String? = null,
        val error: String? = null,
        @SerialName("approval_id") val approvalId: String? = null,
        /** 지금까지 한 일과 지금 하는 일(마지막). 하고 있는 태스크를 조회할 때만 온다. */
        val steps: List<String> = emptyList(),
        @SerialName("created_at") val createdAt: String = "",
    )

    @Serializable
    data class TaskList(val items: List<TaskDto> = emptyList())

    /** 뒤에서 하라고 맡긴 일 하나. 결과 전체는 채팅의 [messageId] 글에 있다. */
    @Serializable
    data class JobDto(
        val id: String,
        val title: String,
        val status: String,
        /** 물어볼 것이 있어 멈춘 채 끝났다. 이때도 [status] 는 completed 다. */
        val asks: Boolean = false,
        /** 하지 못했거나 됐는지 모르는 일이 남았다. 이때도 [status] 는 completed 다. */
        val undone: Boolean = false,
        /** 결과의 첫 문장. 끝내지 못했거나 [undone] 이면 그 까닭이다. */
        val line: String? = null,
        /** 지금까지 한 일과 지금 하는 일(마지막). 하고 있을 때만 온다. */
        val steps: List<String> = emptyList(),
        @SerialName("message_id") val messageId: String? = null,
        @SerialName("created_at") val createdAt: String = "",
        /** 끝났으면 끝난 때다. */
        @SerialName("updated_at") val updatedAt: String = "",
    ) {
        val ended: Boolean get() = status in setOf("completed", "failed", "canceled")
    }

    @Serializable
    data class JobList(val items: List<JobDto> = emptyList())

    @Serializable
    data class ApprovalDto(
        val id: String,
        @SerialName("task_id") val taskId: String,
        @SerialName("tool_name") val toolName: String,
        val summary: String,
        val risk: String,
        val arguments: Map<String, JsonElement> = emptyMap(),
        val status: String,
        @SerialName("expires_at") val expiresAt: String,
        /** 승인받은 일의 결과. 됐는지 서버가 모르면 "unknown" 이다. */
        val execution: String? = null,
        /** 그런 일이 됐는지 사용자가 알려 준 것. "done" 이나 "not_done" 이고, 아직이면 null 이다. */
        val settled: String? = null,
        val card: ApprovalCardDto? = null,
    )

    /** 사람이 읽게 적은 카드. 옛 서버의 카드이거나 서버가 만들지 못했으면 없다. */
    @Serializable
    data class ApprovalCardDto(
        val title: String,
        val effects: List<String> = emptyList(),
        val lines: List<ApprovalLineDto> = emptyList(),
        val details: List<ApprovalLineDto> = emptyList(),
        /** 승인하면 밖으로 나갈 파일. 이름과 크기는 [lines]에도 있다. */
        val files: List<FileDto> = emptyList(),
    )

    /** [label]이 비었으면 [text]만으로 읽히는 문장이다. [long]이면 접어도 되는 긴 글이다. */
    @Serializable
    data class ApprovalLineDto(val label: String, val text: String, val long: Boolean = false)

    @Serializable
    data class ApprovalList(
        val items: List<ApprovalDto> = emptyList(),
    )

    @Serializable
    data class ApprovalDecisionRequest(
        val decision: String,
        val note: String? = null,
    )

    @Serializable
    data class ApprovalSettleRequest(val done: Boolean)

    @Serializable
    data class ApprovalDecisionResponse(
        val approval: ApprovalDto,
        val task: TaskDto,
    )

    @Serializable
    data class DeviceNotificationItem(
        @SerialName("notification_id") val notificationId: String,
        @SerialName("package_name") val packageName: String,
        val text: String,
        @SerialName("posted_at") val postedAt: String,
        @SerialName("app_name") val appName: String? = null,
        val title: String? = null,
        @SerialName("is_ongoing") val isOngoing: Boolean = false,
    )

    @Serializable
    data class NotificationSyncRequest(
        val items: List<DeviceNotificationItem>,
        val cursor: String? = null,
    )

    @Serializable
    data class NotificationSyncResponse(
        val accepted: Int,
        val dropped: Int,
        @SerialName("server_cursor") val serverCursor: String,
    )

    @Serializable
    data class OutboxNotificationDto(
        val id: String,
        @SerialName("device_id") val deviceId: String = "",
        val kind: String = "",
        val title: String = "",
        val body: String = "",
        @SerialName("approval_id") val approvalId: String? = null,
        val payload: JsonObject = JsonObject(emptyMap()),
        @SerialName("created_at") val createdAt: String = "",
    )

    @Serializable
    data class DeviceRegisterRequest(
        @SerialName("device_id") val deviceId: String,
        val name: String,
    )

    @Serializable
    data class OutboxNotificationList(
        val items: List<OutboxNotificationDto> = emptyList(),
        @SerialName("next_cursor") val nextCursor: String? = null,
    )

    @Serializable
    data class WsEvent(
        val type: String,
        val ts: String = "",
        val data: JsonObject? = null,
    )

    // WS 이벤트 data 페이로드

    @Serializable
    data class ChatAcceptedData(
        @SerialName("conversation_id") val conversationId: String,
        @SerialName("task_id") val taskId: String,
        @SerialName("message_id") val messageId: String,
    )

    @Serializable
    data class ChatDeltaData(
        @SerialName("conversation_id") val conversationId: String,
        @SerialName("task_id") val taskId: String,
        @SerialName("message_id") val messageId: String,
        val delta: String,
        /** 서버가 답을 고쳐 썼다. 이어 붙이지 않고 지금까지의 글을 바꾼다. */
        val replace: Boolean = false,
    )

    @Serializable
    data class ChatCompletedData(
        @SerialName("conversation_id") val conversationId: String,
        @SerialName("task_id") val taskId: String,
        @SerialName("message_id") val messageId: String,
        val text: String,
        val attachments: List<FileDto> = emptyList(),
    )

    /** 하던 답([answeredBy])이 이 말까지 함께 답한다. 이 말의 답은 따로 오지 않는다. */
    @Serializable
    data class ChatMergedData(
        @SerialName("conversation_id") val conversationId: String,
        @SerialName("task_id") val taskId: String,
        @SerialName("message_id") val messageId: String,
        @SerialName("answered_by_task_id") val answeredBy: String,
    )

    @Serializable
    data class ToolStartedData(
        @SerialName("conversation_id") val conversationId: String,
        @SerialName("task_id") val taskId: String? = null,
        @SerialName("tool_name") val toolName: String,
        val text: String = "",
        val seq: Int? = null,
    )

    @Serializable
    data class ConversationDeletedData(@SerialName("conversation_id") val conversationId: String)

    @Serializable
    data class ApprovalEventData(val approval: ApprovalDto)

    @Serializable
    data class TaskEventData(val task: TaskDto)

    @Serializable
    data class ErrorEventData(
        val code: String = "error",
        val message: String = "",
        @SerialName("task_id") val taskId: String? = null,
    )

    // ------------------------------------------------------------------ REST

    suspend fun health(): HealthResponse =
        json.decodeFromString(execute(Request.Builder().url(httpUrl("/health")).get().build()))

    /**
     * 채팅 메시지 전송. 스트리밍 응답은 [chatEvents] 로 수신한다.
     * [clientMessageId] 는 같은 초안을 다시 보낼 때도 같은 값을 써서 서버가 중복 접수를 가릴 수 있게 한다.
     * [replyTo] 는 답장한 글의 id 다. 이 필드를 모르는 옛 서버는 무시한다.
     */
    suspend fun sendMessage(
        text: String,
        conversationId: String? = null,
        clientMessageId: String = newClientMessageId(),
        fileIds: List<String> = emptyList(),
        replyTo: String? = null,
    ): ChatMessageResponse {
        val payload = json.encodeToString(
            ChatMessageRequest(
                conversationId = conversationId,
                clientMessageId = clientMessageId,
                text = text,
                fileIds = fileIds,
                replyTo = replyTo,
            ),
        )
        val request = authed("/api/v1/chat/messages")
            .post(oneShotRuntimePost(payload))
            .build()
        return json.decodeFromString(execute(request, oneShotClient))
    }

    /** 파일을 올린다. 돌려받은 id 를 [sendMessage] 에 붙여야 대화에 들어간다. */
    suspend fun uploadFile(name: String, mime: String, bytes: ByteArray): FileDto {
        val form = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("file", name, bytes.toRequestBody(mime.toMediaTypeOrNull()))
            .build()
        return json.decodeFromString(execute(authed("/api/v1/files").post(form).build(), fileClient))
    }

    /** 영상 대신 거기서 뽑은 장면(시각과 JPEG)들을 올린다. */
    suspend fun uploadScenes(name: String, durationMs: Int, scenes: List<Pair<Int, ByteArray>>): FileDto {
        val form = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("name", name)
            .addFormDataPart("duration_ms", "$durationMs")
        scenes.forEachIndexed { number, (at, jpeg) ->
            form.addFormDataPart("scenes_ms", "$at")
            form.addFormDataPart("scenes", "$number.jpg", jpeg.toRequestBody("image/jpeg".toMediaTypeOrNull()))
        }
        return json.decodeFromString(execute(authed("/api/v1/files/video").post(form.build()).build(), fileClient))
    }

    /** 파일이나 붙인 영상의 장면 하나를 [target] 에 받는다. 끝까지 받은 것만 남긴다. */
    suspend fun downloadFile(id: String, target: File, scene: Int? = null) {
        val url = httpUrl("/api/v1/files").toHttpUrl().newBuilder().addPathSegment(id)
        if (scene != null) url.addPathSegment("scenes").addPathSegment("$scene")
        receive(url.build(), target)
    }

    private suspend fun receive(url: HttpUrl, target: File) {
        val partial = File(target.path + ".part")
        val request = Request.Builder().url(url).header("Authorization", "Bearer $apiToken").get().build()
        execute(request, fileClient) { body -> partial.outputStream().use { body.byteStream().copyTo(it) } }
        if (!partial.renameTo(target)) throw IOException("받은 파일을 저장하지 못했습니다")
    }

    /** 이 서버에 하나뿐인 채팅. 없으면 서버가 만든다. */
    suspend fun mainConversation(): ConversationDto =
        json.decodeFromString(execute(authed("/api/v1/conversations/main").get().build()))

    /** 대화의 글을 모두 담은 JSON 을 [target] 에 받는다. 사진과 파일은 이름 같은 정보만 들어 있다. */
    suspend fun exportConversation(id: String, target: File) =
        receive(conversationUrl(id, "export").build(), target)

    /** 대화의 글과 파일을 모두 지운다. 하고 있는 일이나 기다리는 승인이 있으면 서버가 409 로 거절한다. */
    suspend fun deleteConversation(id: String) {
        val request = authed(conversationUrl(id).build()).delete(oneShotRuntimePost("")).build()
        execute(request, oneShotClient) { }
    }

    /** 최근 메시지 [limit] 건(오래된 순). [cursor] 를 주면 그보다 앞의 [limit] 건이다. */
    suspend fun listMessages(conversationId: String, limit: Int = 100, cursor: String? = null): ChatMessageList =
        readMessages(conversationId, limit, "cursor" to cursor)

    /** [messageId] 부터 뒤로 [limit] 건. [ChatMessageList.newerCursor] 를 넣으면 이어 읽는다. */
    suspend fun messagesFrom(conversationId: String, messageId: String, limit: Int): ChatMessageList =
        readMessages(conversationId, limit, "from_message_id" to messageId)

    /** [since] 부터 뒤로 [limit] 건. */
    suspend fun messagesSince(conversationId: String, since: Instant, limit: Int): ChatMessageList =
        readMessages(conversationId, limit, "since" to since.toString())

    private suspend fun readMessages(conversationId: String, limit: Int, from: Pair<String, String?>): ChatMessageList {
        val url = conversationUrl(conversationId, "messages")
            .addQueryParameter("limit", limit.coerceIn(1, 500).toString())
            .apply { from.second?.let { addQueryParameter(from.first, it) } }
            .build()
        return json.decodeFromString(execute(authed(url).get().build()))
    }

    /** 낱말이 모두 든 글을 새것부터. 찾는 말이 서버의 접근 기록에 남지 않게 본문으로 보낸다. */
    suspend fun searchMessages(conversationId: String, text: String, cursor: String? = null): FoundMessageList {
        val payload = json.encodeToString(MessageSearchRequest(text, cursor))
        val url = conversationUrl(conversationId, "messages", "search").build()
        return json.decodeFromString(execute(authed(url).post(payload.toRequestBody(JSON_MEDIA_TYPE)).build()))
    }

    /** 대화에서 주고받은 [kinds] 의 파일을 새것부터. */
    suspend fun sharedFiles(conversationId: String, kinds: List<String>, cursor: String? = null): SharedFileList {
        val url = conversationUrl(conversationId, "files").apply {
            kinds.forEach { addQueryParameter("kind", it) }
            cursor?.let { addQueryParameter("cursor", it) }
        }.build()
        return json.decodeFromString(execute(authed(url).get().build()))
    }

    private fun conversationUrl(conversationId: String, vararg path: String): HttpUrl.Builder =
        httpUrl("/api/v1/conversations").toHttpUrl().newBuilder().addPathSegment(conversationId)
            .apply { path.forEach(::addPathSegment) }

    private fun authed(url: HttpUrl): Request.Builder =
        Request.Builder().url(url).header("Authorization", "Bearer $apiToken")

    suspend fun getTask(taskId: String): TaskDto =
        json.decodeFromString(execute(authed("/api/v1/tasks/$taskId").get().build()))

    /** 아직 끝나지 않은 태스크 모두. */
    suspend fun listUnfinishedTasks(): TaskList =
        json.decodeFromString(execute(authed("/api/v1/tasks?unfinished=true").get().build()))

    /** 맡긴 일의 목록. 끝나지 않은 일 다음에 끝난 일이 최근에 끝난 것부터 온다. */
    suspend fun listJobs(): JobList =
        json.decodeFromString(execute(authed("/api/v1/jobs").get().build()))

    /** 답이나 맡긴 일을 멈춘다. 이미 끝났으면 끝난 그대로 오므로 다시 불러도 된다. */
    suspend fun cancelTask(taskId: String): TaskDto =
        json.decodeFromString(execute(authed("/api/v1/tasks/$taskId/cancel").post(ByteArray(0).toRequestBody()).build()))

    suspend fun listPendingApprovals(): ApprovalList =
        json.decodeFromString(execute(authed("/api/v1/approvals?status=pending").get().build()))

    /** 됐는지 모르게 끝난 일. 됐는지 이미 알려 준 것도 있다. */
    suspend fun listUnsureApprovals(): ApprovalList =
        json.decodeFromString(execute(authed("/api/v1/approvals?execution=unknown").get().build()))

    /** 그 일이 됐는지 알려 준다. 같은 답은 다시 보내도 되고, 이미 다르게 알려 줬으면 409 다. */
    suspend fun settleApproval(approvalId: String, done: Boolean): ApprovalDto {
        val body = json.encodeToString(ApprovalSettleRequest(done)).toRequestBody(JSON_MEDIA_TYPE)
        return json.decodeFromString(execute(authed("/api/v1/approvals/$approvalId/settle").post(body).build()))
    }

    /** A missed or generic-conflict response is never a reason to replay a decision. */
    internal suspend fun resolveApprovalExpiry(approvalId: String, failure: IOException): Boolean {
        if (failure is RuntimeHttpException) {
            if (failure.approvalExpired) return true
            if (failure.status != 409) return false
        }
        return try {
            val url = httpUrl("/api/v1/approvals").toHttpUrl().newBuilder()
                .addPathSegment(approvalId).build()
            val request = Request.Builder().url(url)
                .header("Authorization", "Bearer $apiToken").get().build()
            val confirmed = json.decodeFromString<ApprovalDto>(execute(request))
            confirmed.id == approvalId && confirmed.status == "expired"
        } catch (_: IOException) {
            false
        } catch (_: IllegalArgumentException) {
            false
        }
    }

    suspend fun decideApproval(
        approvalId: String,
        decision: String,
        note: String? = null,
    ): ApprovalDecisionResponse {
        val payload = json.encodeToString(ApprovalDecisionRequest(decision = decision, note = note))
        val request = authed("/api/v1/approvals/$approvalId/decision")
            .post(oneShotRuntimePost(payload))
            .build()
        return json.decodeFromString(execute(request, oneShotClient))
    }

    suspend fun syncDeviceNotifications(
        deviceId: String,
        items: List<DeviceNotificationItem>,
        cursor: String? = null,
    ): NotificationSyncResponse {
        val payload = json.encodeToString(NotificationSyncRequest(items = items, cursor = cursor))
        val request = authed("/api/v1/devices/$deviceId/notifications/sync")
            .post(payload.toRequestBody(JSON_MEDIA_TYPE))
            .build()
        return json.decodeFromString(execute(request))
    }

    /** 등록한 기기마다 알림이 따로 쌓인다. 같은 기기를 다시 등록해도 된다. */
    suspend fun registerDevice(deviceId: String, name: String) {
        val payload = json.encodeToString(DeviceRegisterRequest(deviceId, name.take(100)))
        execute(authed("/api/v1/devices/register").post(payload.toRequestBody(JSON_MEDIA_TYPE)).build())
    }

    suspend fun fetchOutbox(deviceId: String, sinceId: String? = null, limit: Int = 50): OutboxNotificationList {
        val query = buildString {
            append("/api/v1/devices/$deviceId/notifications/outbox?limit=$limit")
            if (!sinceId.isNullOrBlank()) append("&since_id=$sinceId")
        }
        return json.decodeFromString(execute(authed(query).get().build()))
    }

    /** 서버가 아직 기다리고 있었는지 돌려준다. */
    private suspend fun answerLookup(id: String, answer: PhoneAnswer, allowed: () -> Boolean): Boolean {
        val body = postIfStill(json.encodeToString(answer), allowed)
        return try {
            execute(authed("/api/v1/phone/lookups/$id/answer").post(body).build())
            true
        } catch (error: RuntimeHttpException) {
            if (error.status != 404) throw error
            false
        }
    }

    // ------------------------------------------------------------------ WebSocket

    /** One socket session; callers that need recovery collect [chatConnection] instead. */
    private fun chatEvents(): Flow<WsEvent> = callbackFlow {
        val request = try {
            Request.Builder().url(wsUrl("/ws/chat"))
                .header("Authorization", "Bearer $apiToken")
                // 이 앱이 그릴 수 있는 카드. 서버는 알리지 않은 앱에 그 카드를 띄우지 않는다.
                .header("X-App-Cards", "login,card")
                .apply { phone?.let { header("X-App-Phone", it.header()) } }
                .build()
        } catch (_: IllegalArgumentException) {
            close(ChatReconnectStopped())
            return@callbackFlow
        }
        val listener = object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                val event = runCatching { json.decodeFromString<WsEvent>(text) }.getOrNull()
                    ?: return
                if (event.type == "phone.lookup.requested") {
                    phone?.onAsked(event.data, ::answerLookup)
                    return
                }
                if (trySend(event).isFailure) {
                    close(IOException("WebSocket 이벤트 버퍼 초과"))
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                val code = response?.code
                response?.body?.close()
                val failure = if (code != null && code in 400..499 && code != 408) {
                    ChatReconnectStopped()
                } else {
                    IOException("WebSocket 연결 실패", t)
                }
                close(failure)
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
                finish(code)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                finish(code)
            }

            private fun finish(code: Int) {
                if (code in setOf(1008, 4401, 4403)) close(ChatReconnectStopped()) else close()
            }
        }
        val webSocket = client.newWebSocket(request, listener)
        awaitClose { webSocket.cancel() }
    }

    internal fun chatConnection(): Flow<ChatConnectionEvent> = reconnectChat(::chatEvents)

    // ------------------------------------------------------------------ 내부

    private suspend fun execute(request: Request, client: OkHttpClient = this.client): String =
        execute(request, client) { it.string() }

    private suspend fun <T> execute(
        request: Request,
        client: OkHttpClient,
        read: (ResponseBody) -> T,
    ): T = suspendCancellableCoroutine { cont ->
        val call = client.newCall(request)
        cont.invokeOnCancellation { call.cancel() }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                if (cont.isActive) cont.resumeWithException(e)
            }

            override fun onResponse(call: Call, response: Response) {
                response.use { res ->
                    val result = runCatching {
                        val body = res.body ?: throw IOException("빈 응답")
                        if (!res.isSuccessful) throw RuntimeHttpException(res.code, body.string())
                        read(body)
                    }
                    if (cont.isActive) cont.resumeWith(result)
                }
            }
        })
    }
}
