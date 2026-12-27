package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.ChatMessageDto
import com.openpickle.app.data.RuntimeApiClient.FileDto
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * 대화 말풍선 타임라인의 순수 함수 모음 (JVM 단위 테스트 대상).
 * 서버 히스토리 복원·병합과 대화 ID 필터가 여기 모여 있다.
 */

/** 현재 보고 있는 대화의 스트리밍 이벤트인지. 새 대화를 만드는 중(conversationId == null)이면 받지 않는다. */
internal fun isCurrentConversation(currentConversationId: String?, eventConversationId: String): Boolean =
    currentConversationId != null && currentConversationId == eventConversationId

internal fun applyDelta(bubbles: List<ChatBubble>, messageId: String, delta: String): List<ChatBubble> {
    val index = bubbles.indexOfFirst { it.id == messageId }
    if (index < 0) {
        return bubbles + ChatBubble(id = messageId, fromUser = false, text = delta)
    }
    return bubbles.toMutableList().also {
        it[index] = it[index].copy(text = it[index].text + delta)
    }
}

internal fun finalizeBubble(
    bubbles: List<ChatBubble>,
    messageId: String,
    fullText: String,
    attachments: List<FileDto> = emptyList(),
): List<ChatBubble> {
    val index = bubbles.indexOfFirst { it.id == messageId }
    if (index < 0) {
        return bubbles + ChatBubble(id = messageId, fromUser = false, text = fullText, attachments = attachments)
    }
    return bubbles.toMutableList().also {
        it[index] = it[index].copy(text = fullText, attachments = attachments)
    }
}

/** 서버의 id 를 모르는 말풍선이 같은 메시지인지 가르는 값. */
private fun ChatBubble.content() = text to attachments.map { it.id }.toSet()

internal data class HistoryMerge(
    val bubbles: List<ChatBubble>,
    /** 로컬에만 있던 말풍선 중 서버 기록과 같은 메시지로 확인된 것들의 로컬 id. */
    val confirmedLocalIds: Set<String> = emptySet(),
)

/**
 * 서버 히스토리(오래된 순)를 기준으로 말풍선을 다시 세우고, 아직 서버에 없는 로컬 말풍선(스트리밍 중인 답변,
 * 거절된 전송 등)은 뒤에 남긴다.
 * - 같은 id 는 서버 문장을 정본으로 삼는다(`chat.completed` 이후의 전체 문장 등).
 * - 서버가 발급한 id 를 아직 모르는 낙관적 사용자 말풍선(`u-N`)은 같은 역할·같은 문장의 서버 메시지 한 건과 한 번만 짝지어
 *   중복으로 그리지 않는다(전송 미확인 뒤 서버에 접수된 것이 확인된 경우 등). 붙인 파일도 같아야 한다.
 * - 툴·시스템 메시지와, 글도 파일도 없는 메시지는 채팅 피드에 그리지 않는다.
 */
internal fun mergeServerHistory(local: List<ChatBubble>, server: List<ChatMessageDto>): HistoryMerge {
    val fromServer = server
        .filter { it.role == "user" || it.role == "assistant" }
        .filter { it.text.isNotBlank() || it.attachments.isNotEmpty() }
        .map { ChatBubble(id = it.id, fromUser = it.role == "user", text = it.text, attachments = it.attachments) }
    val serverIds = fromServer.mapTo(HashSet()) { it.id }
    val localIds = local.mapTo(HashSet()) { it.id }
    // Exclude rows we already know by ID. One old identical message is not proof a new draft landed.
    val unmatched = fromServer.asSequence()
        .filter { it.fromUser && it.id !in localIds }
        .groupingBy { it.content() }
        .eachCount()
        .toMutableMap()
    val confirmed = mutableSetOf<String>()
    val remainingLocal = mutableListOf<ChatBubble>()
    for (bubble in local) {
        if (bubble.id in serverIds) {
            confirmed += bubble.id
            continue
        }
        val matches = unmatched[bubble.content()] ?: 0
        if (bubble.fromUser && bubble.id.startsWith("u-") &&
            bubble.deliveryIssue != ChatDeliveryIssue.Rejected && matches > 0
        ) {
            unmatched[bubble.content()] = matches - 1
            confirmed += bubble.id
        } else {
            remainingLocal += bubble
        }
    }
    return HistoryMerge(bubbles = fromServer + remainingLocal, confirmedLocalIds = confirmed)
}

private val conversationTimeFormat = DateTimeFormatter.ofPattern("M월 d일 HH:mm")

/** 대화 목록의 시각 표시. 저장 값이 없으면 빈 문자열. */
internal fun conversationTimeLabel(
    updatedAtMillis: Long,
    zone: ZoneId = ZoneId.systemDefault(),
): String = if (updatedAtMillis <= 0L) {
    ""
} else {
    conversationTimeFormat.format(Instant.ofEpochMilli(updatedAtMillis).atZone(zone))
}
