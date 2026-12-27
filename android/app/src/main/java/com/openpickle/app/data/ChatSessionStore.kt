package com.openpickle.app.data

import android.content.Context
import kotlinx.serialization.Serializable
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/** 이 기기에서 이어가거나 전환할 수 있는 최근 대화 한 건. */
@Serializable
data class RecentConversation(
    val id: String,
    val title: String,
    val updatedAt: Long = 0L,
)

/** 마지막으로 보고 있던 대화와 최근 대화 목록. 서버 주소가 바뀌면 그대로 쓰지 않는다. */
data class ChatSession(
    val conversationId: String? = null,
    val recent: List<RecentConversation> = emptyList(),
)

internal const val MAX_RECENT_CONVERSATIONS = 20

private val sessionJson = Json { ignoreUnknownKeys = true }
private val whitespaceRun = Regex("\\s+")

/** 대화 목록에 보여 줄 첫 메시지 요약. 줄바꿈·연속 공백을 접고 너무 길면 자른다. */
internal fun conversationTitle(text: String): String =
    text.trim().replace(whitespaceRun, " ").take(60).ifBlank { "새 대화" }

/**
 * 새 대화면 목록 맨 앞에 넣고, 이미 아는 대화면 시각만 갱신한다(제목은 첫 메시지 그대로 유지).
 * 목록은 최근 대화 순으로 [max] 건까지만 남긴다.
 */
internal fun rememberConversation(
    recent: List<RecentConversation>,
    conversationId: String,
    firstMessage: String,
    nowMillis: Long,
    max: Int = MAX_RECENT_CONVERSATIONS,
): List<RecentConversation> {
    val existing = recent.firstOrNull { it.id == conversationId }
    val entry = if (existing != null) {
        existing.copy(updatedAt = nowMillis)
    } else {
        RecentConversation(conversationId, conversationTitle(firstMessage), nowMillis)
    }
    return (listOf(entry) + recent.filter { it.id != conversationId }).take(max)
}

internal fun encodeRecentConversations(recent: List<RecentConversation>): String =
    sessionJson.encodeToString(recent)

internal fun decodeRecentConversations(raw: String?): List<RecentConversation> {
    if (raw.isNullOrBlank()) return emptyList()
    return runCatching { sessionJson.decodeFromString<List<RecentConversation>>(raw) }
        .getOrDefault(emptyList())
        .filter { it.id.isNotBlank() }
}

/**
 * 마지막 conversationId 와 최근 대화 목록을 SharedPreferences("chat_session")에 영속 저장한다.
 * ConnectionSettingsStore 와 같은 패턴이며, [serverUrl] 이 저장된 주소와 다르면 빈 세션으로 시작한다.
 */
class ChatSessionStore(context: Context, private val serverUrl: String) {
    private val prefs = context.getSharedPreferences("chat_session", Context.MODE_PRIVATE)

    fun load(): ChatSession {
        if (prefs.getString(KEY_SERVER_URL, null) != serverUrl) return ChatSession()
        return ChatSession(
            conversationId = prefs.getString(KEY_CONVERSATION_ID, null)?.takeIf { it.isNotBlank() },
            recent = decodeRecentConversations(prefs.getString(KEY_RECENT, null)),
        )
    }

    fun save(conversationId: String?, recent: List<RecentConversation>) {
        prefs.edit()
            .putString(KEY_SERVER_URL, serverUrl)
            .putString(KEY_CONVERSATION_ID, conversationId)
            .putString(KEY_RECENT, encodeRecentConversations(recent))
            .apply()
    }

    private companion object {
        const val KEY_SERVER_URL = "server_url"
        const val KEY_CONVERSATION_ID = "conversation_id"
        const val KEY_RECENT = "recent_conversations"
    }
}
