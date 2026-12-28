package com.openpickle.app.data

import android.content.Context
import java.time.Instant
import java.time.OffsetDateTime
import java.time.format.DateTimeParseException
import java.util.UUID
import kotlinx.serialization.json.JsonPrimitive

internal enum class NoticeKind { Approval, Handover, Login, Reminder, Answer }

/** 폰 알림으로 띄울 내용. */
internal data class Notice(
    val id: String,
    val kind: NoticeKind,
    val title: String,
    val text: String,
    val conversationId: String? = null,
    val approvalId: String? = null,
    val expiresAt: Instant? = null,
    val handoverId: String? = null,
    val loginId: String? = null,
    /** 이 알림을 만든 일. 알림을 누르면 채팅에서 같은 일의 답을 찾아 보여 준다. */
    val taskId: String? = null,
)

/** 어디까지 받았는지. 서버가 바뀌면 처음부터 다시 센다. */
internal interface InboxState {
    var cursor: String?
    var started: Boolean
}

/**
 * 서버에 쌓인 알림 목록(outbox)에서 아직 받지 않은 것을 꺼낸다.
 * WebSocket 이벤트는 새 알림이 있다는 신호로만 쓰므로, 연결이 끊긴 동안 생긴 알림도 빠지지 않는다.
 */
internal class NotificationInbox(
    private val state: InboxState,
    private val fetch: suspend (sinceId: String?, limit: Int) -> RuntimeApiClient.OutboxNotificationList,
    private val pendingApprovals: suspend () -> List<RuntimeApiClient.ApprovalDto>,
    private val waitingHandovers: suspend () -> List<Handover> = { emptyList() },
    private val waitingLogins: suspend () -> List<LoginRequest> = { emptyList() },
) {
    suspend fun sync(show: (Notice) -> Unit) {
        // 알림을 처음 켰을 때 지난 알림을 한꺼번에 띄우지 않는다.
        val catchingUp = !state.started
        do {
            val items = fetch(state.cursor, PAGE_SIZE).items
            if (!catchingUp && items.isNotEmpty()) {
                val pending = if (items.any { it.approvalId != null }) {
                    pendingApprovals().filter { it.status == "pending" }.associateBy { it.id }
                } else {
                    emptyMap()
                }
                val waiting = if (items.any { it.kind == HANDOVER }) waitingHandovers() else emptyList()
                val logins = if (items.any { it.kind == LOGIN }) waitingLogins() else emptyList()
                items.mapNotNull { notice(it, pending, waiting, logins) }.forEach(show)
            }
            items.lastOrNull()?.let { state.cursor = it.id }
        } while (items.size == PAGE_SIZE)
        state.started = true
    }

    /** 알림이 떠 있는 카드 [cards] 가운데 이미 끝난 것. 연결이 끊긴 사이 다른 기기에서 끝내면 이벤트를 받지 못한다. */
    suspend fun ended(cards: Set<String>): Set<String> {
        if (cards.isEmpty()) return cards
        val approvals = pendingApprovals().filter { it.status == "pending" }.map { it.id }
        return cards - (approvals + waitingHandovers().map { it.id } + waitingLogins().map { it.id }).toSet()
    }

    private fun notice(
        item: RuntimeApiClient.OutboxNotificationDto,
        pending: Map<String, RuntimeApiClient.ApprovalDto>,
        waiting: List<Handover>,
        logins: List<LoginRequest>,
    ): Notice? {
        if (item.kind == HANDOVER) {
            // 이미 끝났거나 시간이 지난 것은 띄우지 않는다.
            val id = (item.payload["handover_id"] as? JsonPrimitive)?.content
            val handover = waiting.firstOrNull { it.id == id } ?: return null
            return Notice(
                item.id, NoticeKind.Handover, item.title, item.body,
                expiresAt = instant(handover.expiresAt), handoverId = handover.id,
            )
        }
        if (item.kind == LOGIN) {
            val id = (item.payload["login_id"] as? JsonPrimitive)?.content
            val login = logins.firstOrNull { it.id == id } ?: return null
            return Notice(
                item.id, NoticeKind.Login, item.title, item.body,
                expiresAt = instant(login.expiresAt), loginId = login.id,
            )
        }
        val conversationId = (item.payload["conversation_id"] as? JsonPrimitive)?.content
        if (item.approvalId != null) {
            // 이미 처리했거나 만료된 승인은 띄우지 않는다.
            val approval = pending[item.approvalId] ?: return null
            return Notice(
                item.id, NoticeKind.Approval, item.title, item.body,
                approvalId = approval.id, expiresAt = instant(approval.expiresAt),
            )
        }
        val kind = if ("schedule_id" in item.payload) NoticeKind.Reminder else NoticeKind.Answer
        val taskId = (item.payload["task_id"] as? JsonPrimitive)?.content
        return Notice(item.id, kind, item.title.removePrefix("스케줄 · "), item.body, conversationId, taskId = taskId)
    }

    private fun instant(text: String): Instant? = try {
        OffsetDateTime.parse(text).toInstant()
    } catch (_: DateTimeParseException) {
        null
    }

    companion object {
        const val PAGE_SIZE = 50
        private const val HANDOVER = "browser_handover"
        private const val LOGIN = "vault_login"
    }
}

/** 알림 설정과 받은 위치를 이 기기에 저장한다. */
internal class NotificationSettingsStore(context: Context) {
    private val prefs = context.getSharedPreferences("notifications", Context.MODE_PRIVATE)

    /** 다시 켜면 꺼 둔 동안 쌓인 알림은 건너뛰고 그 뒤에 온 것부터 받는다. */
    var enabled: Boolean
        get() = prefs.getBoolean("enabled", false)
        set(value) = prefs.edit().putBoolean("enabled", value).remove("server_url").apply()

    /** 알림을 받을지 한 번 물었는지. */
    var asked: Boolean
        get() = prefs.getBoolean("asked", false)
        set(value) = prefs.edit().putBoolean("asked", value).apply()

    val deviceId: String
        get() = prefs.getString("device_id", null)
            ?: "android-${UUID.randomUUID()}".also { prefs.edit().putString("device_id", it).apply() }

    fun inbox(serverUrl: String): ServerInbox {
        if (prefs.getString("server_url", null) != serverUrl) {
            prefs.edit().putString("server_url", serverUrl)
                .remove("cursor").remove("started").remove("registered").apply()
        }
        return ServerInbox()
    }

    inner class ServerInbox : InboxState {
        override var cursor: String?
            get() = prefs.getString("cursor", null)
            set(value) = prefs.edit().putString("cursor", value).apply()
        override var started: Boolean
            get() = prefs.getBoolean("started", false)
            set(value) = prefs.edit().putBoolean("started", value).apply()
        var registered: Boolean
            get() = prefs.getBoolean("registered", false)
            set(value) = prefs.edit().putBoolean("registered", value).apply()
    }
}
