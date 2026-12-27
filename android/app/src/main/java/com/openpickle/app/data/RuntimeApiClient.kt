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
/** 대화 지우기 결과. */
internal sealed interface ConversationDeleteResult {
    data object Deleted : ConversationDeleteResult
    data object NotFound : ConversationDeleteResult

    /** 서버가 이유를 말해 준 경우(진행 중인 태스크·대기 중인 승인). 그대로 보여 준다. */
    data class Busy(val message: String) : ConversationDeleteResult
    data object Failed : ConversationDeleteResult
}

/** 대화 내보내기 결과. */
internal sealed interface ConversationExportResult {
    data class Exported(val name: String, val json: String) : ConversationExportResult
    data object NotFound : ConversationExportResult
    data object Failed : ConversationExportResult
}

/** 서버가 첨부에 붙이는 내려받기 파일 이름과 같은 규칙(`server/app/main.py` 의 export). */
internal fun conversationExportName(conversationId: String): String {
    val safe = conversationId.replace(Regex("[^A-Za-z0-9_-]"), "_").take(80).ifEmpty { "conversation" }
    return "conversation-$safe.json"
}

internal fun newClientMessageId(): String = UUID.randomUUID().toString()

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
 */
class RuntimeApiClient(
    private val baseUrl: String,
    private val apiToken: String,
) {
    private val json = Json { ignoreUnknownKeys = true }

    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .pingInterval(20, TimeUnit.SECONDS)
        .followRedirects(false)
        .build()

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
    )

    @Serializable
    data class ChatMessageResponse(
        @SerialName("message_id") val messageId: String,
        @SerialName("conversation_id") val conversationId: String,
        @SerialName("run_id") val runId: String,
        @SerialName("task_id") val taskId: String,
        val status: String,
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
    )

    /** GET /api/v1/chat/messages 응답. items 는 오래된 순이다. */
    @Serializable
    data class ChatMessageList(
        val items: List<ChatMessageDto> = emptyList(),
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
    )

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
    )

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

    @Serializable
    data class ToolStartedData(
        @SerialName("conversation_id") val conversationId: String,
        @SerialName("task_id") val taskId: String? = null,
        @SerialName("tool_name") val toolName: String,
        val text: String = "",
    )

    @Serializable
    data class ApprovalEventData(val approval: ApprovalDto)

    @Serializable
    data class TaskEventData(val task: TaskDto)

    @Serializable
    data class ErrorEventData(val code: String = "error", val message: String = "")

    // ------------------------------------------------------------------ REST

    suspend fun health(): HealthResponse =
        json.decodeFromString(execute(Request.Builder().url(httpUrl("/health")).get().build()))

    /**
     * 채팅 메시지 전송. 스트리밍 응답은 [chatEvents] 로 수신한다.
     * [clientMessageId] 는 같은 초안을 다시 보낼 때도 같은 값을 써서 서버가 중복 접수를 가릴 수 있게 한다.
     */
    suspend fun sendMessage(
        text: String,
        conversationId: String? = null,
        clientMessageId: String = newClientMessageId(),
        fileIds: List<String> = emptyList(),
    ): ChatMessageResponse {
        val payload = json.encodeToString(
            ChatMessageRequest(
                conversationId = conversationId,
                clientMessageId = clientMessageId,
                text = text,
                fileIds = fileIds,
            ),
        )
        val request = authed("/api/v1/chat/messages")
            .post(oneShotRuntimePost(payload))
            .build()
        return json.decodeFromString(execute(request))
    }

    /** 파일을 올린다. 돌려받은 id 를 [sendMessage] 에 붙여야 대화에 들어간다. */
    suspend fun uploadFile(name: String, mime: String, bytes: ByteArray): FileDto {
        val form = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("file", name, bytes.toRequestBody(mime.toMediaTypeOrNull()))
            .build()
        return json.decodeFromString(execute(authed("/api/v1/files").post(form).build(), fileClient))
    }

    /** 파일을 [target] 에 받는다. 끝까지 받은 것만 남긴다. */
    suspend fun downloadFile(id: String, target: File) {
        val partial = File(target.path + ".part")
        val url = httpUrl("/api/v1/files").toHttpUrl().newBuilder().addPathSegment(id).build()
        val request = Request.Builder().url(url).header("Authorization", "Bearer $apiToken").get().build()
        execute(request, fileClient) { body -> partial.outputStream().use { body.byteStream().copyTo(it) } }
        if (!partial.renameTo(target)) throw IOException("받은 파일을 저장하지 못했습니다")
    }

    /**
     * 대화에 저장된 메시지(오래된 순, 최근 [limit] 건)를 불러온다.
     * 런타임은 대화별 경로가 아니라 `GET /api/v1/chat/messages?conversation_id=` 를 제공한다.
     */
    suspend fun listMessages(conversationId: String, limit: Int = 100): ChatMessageList {
        val url = httpUrl("/api/v1/chat/messages").toHttpUrl().newBuilder()
            .addQueryParameter("conversation_id", conversationId)
            .addQueryParameter("limit", limit.coerceIn(1, 500).toString())
            .build()
        val request = Request.Builder().url(url)
            .header("Authorization", "Bearer $apiToken").get().build()
        return json.decodeFromString(execute(request))
    }

    /**
     * 대화 하나를 지운다. 204 면 지워졌다. 진행 중인 태스크나 대기 중인 승인이 걸려 있으면
     * 409 로 이유가 오므로 그 문장을 그대로 사용자에게 보여 준다.
     */
    internal suspend fun deleteConversation(conversationId: String): ConversationDeleteResult {
        val url = httpUrl("/api/v1/conversations").toHttpUrl().newBuilder()
            .addPathSegment(conversationId).build()
        val request = Request.Builder().url(url)
            .header("Authorization", "Bearer $apiToken").delete().build()
        return try {
            execute(request)
            ConversationDeleteResult.Deleted
        } catch (error: RuntimeHttpException) {
            when (error.status) {
                404 -> ConversationDeleteResult.NotFound
                409 -> ConversationDeleteResult.Busy(
                    error.errorMessage ?: "답을 마친 뒤 지울 수 있습니다.",
                )
                else -> ConversationDeleteResult.Failed
            }
        } catch (_: IOException) {
            ConversationDeleteResult.Failed
        }
    }

    /** 대화 전체 기록(JSON)을 받는다. 첨부 본문은 들어 있지 않다. */
    internal suspend fun exportConversation(conversationId: String): ConversationExportResult {
        val url = httpUrl("/api/v1/conversations").toHttpUrl().newBuilder()
            .addPathSegment(conversationId).addPathSegment("export").build()
        val request = Request.Builder().url(url)
            .header("Authorization", "Bearer $apiToken").get().build()
        return try {
            ConversationExportResult.Exported(
                name = conversationExportName(conversationId),
                json = execute(request),
            )
        } catch (error: RuntimeHttpException) {
            if (error.status == 404) ConversationExportResult.NotFound else ConversationExportResult.Failed
        } catch (_: IOException) {
            ConversationExportResult.Failed
        }
    }

    suspend fun getTask(taskId: String): TaskDto =
        json.decodeFromString(execute(authed("/api/v1/tasks/$taskId").get().build()))

    suspend fun listPendingApprovals(): ApprovalList =
        json.decodeFromString(execute(authed("/api/v1/approvals?status=pending").get().build()))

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
        return json.decodeFromString(execute(request))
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

    // ------------------------------------------------------------------ WebSocket

    /** One socket session; callers that need recovery collect [chatConnection] instead. */
    private fun chatEvents(): Flow<WsEvent> = callbackFlow {
        val request = try {
            Request.Builder().url(wsUrl("/ws/chat"))
                .header("Authorization", "Bearer $apiToken")
                .build()
        } catch (_: IllegalArgumentException) {
            close(ChatReconnectStopped())
            return@callbackFlow
        }
        val listener = object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                val event = runCatching { json.decodeFromString<WsEvent>(text) }.getOrNull()
                    ?: return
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
