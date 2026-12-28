package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.ChatMessageDto
import com.openpickle.app.data.RuntimeApiClient.FileDto
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * 채팅 말풍선 타임라인의 순수 함수 모음 (JVM 단위 테스트 대상).
 * 서버 기록 이어 읽기·병합, 순서, 날짜 줄이 여기 모여 있다.
 */

/** 이 채팅의 이벤트인지. 뒤에서 도는 일은 다른 id 로 오므로 화면에 섞지 않는다. */
internal fun isCurrentConversation(currentConversationId: String?, eventConversationId: String?): Boolean =
    currentConversationId != null && currentConversationId == eventConversationId

/** 서버가 준 시각. 해석할 수 없으면 null. */
internal fun serverTime(value: String): Instant? = runCatching { OffsetDateTime.parse(value).toInstant() }.getOrNull()

/** 서버의 지금 시각을 어림한다. 폰의 시계는 쓰지 않고, 마지막으로 들은 서버 시각에 그 뒤로 흐른 시간([elapsed], 밀리초)을 더한다. */
internal class ServerClock(private val elapsed: () -> Long) {
    private var start: Instant? = null

    fun hear(time: String) {
        serverTime(time)?.let { start = it.minusMillis(elapsed()) }
    }

    fun now(): Instant? = start?.plusMillis(elapsed())
}

/** 오래 끊긴 사이 어림한 서버 시각이 어긋날 수 있는 만큼. */
private val CLOCK_SLACK = Duration.ofMinutes(1)

/** 아직 쓰는 중이라 서버에 저장되지 않은 답인지. */
private val ChatBubble.writing get() = !fromUser && !isError && createdAt == null

/** 맨 끝에서 쓰는 중인 답의 id. 첫 글자를 기다리는 말풍선은 답으로 세지 않는다. */
internal fun answerInProgress(bubbles: List<ChatBubble>): String? = bubbles.lastOrNull { !it.preparing }?.takeIf { it.writing }?.id

/**
 * 맨 아래로 가면 가려질 수 있는, 방금 보낸 글. 보낸 글은 그때 나오던 답([answer])과 승인 카드([cards]) 위에 놓인다.
 * 그 답 뒤에 다른 글이 오면 null 이고, 다시 맨 아래를 따라가면 된다.
 */
internal fun sentAbove(bubbles: List<ChatBubble>, answer: String?, cards: Boolean): ChatBubble? {
    val last = bubbles.lastOrNull { !it.preparing } ?: return null
    return if (if (last.fromUser) cards else last.id == answer) bubbles.lastOrNull { it.fromUser } else null
}

/**
 * 글 하나를 서버에 저장되는 순서대로 넣는다. 쓰는 중인 답은 다 쓴 뒤에야 저장되므로 늘 맨 뒤에 남고,
 * 그래서 다시 읽어도 순서가 바뀌지 않는다.
 */
internal fun addBubble(bubbles: List<ChatBubble>, bubble: ChatBubble): List<ChatBubble> {
    val time = bubble.createdAt
    val at = bubbles.indexOfLast { !it.writing && (time == null || it.createdAt == null || it.createdAt <= time) } + 1
    return bubbles.take(at) + bubble + bubbles.drop(at)
}

internal fun applyDelta(
    bubbles: List<ChatBubble>,
    messageId: String,
    delta: String,
    taskId: String? = null,
): List<ChatBubble> {
    val held = takeOver(bubbles, messageId, taskId)
    val known = held.firstOrNull { it.id == messageId }
        ?: return bubbles + ChatBubble(id = messageId, fromUser = false, text = delta, taskId = taskId)
    val more = known.copy(text = known.text + delta, createdAt = null, live = known.live?.type())
    if (known.writing) return held.map { if (it.id == messageId) more else it }
    // 연결이 끊겨 멈춘 것으로 본 답이 이어서 오면 다시 쓰는 중인 답이다.
    val (waiting, others) = held.filter { it.id != messageId }.partition { it.preparing && it.createdAt == null }
    return others + more + waiting
}

/** 답 하나를 전체 글로 바꾼다. [createdAt] 이 있으면 다 쓴 답이라 저장된 순서에 맞춰 넣는다. */
internal fun finalizeBubble(
    bubbles: List<ChatBubble>,
    messageId: String,
    fullText: String,
    attachments: List<FileDto> = emptyList(),
    createdAt: Instant? = null,
    taskId: String? = null,
): List<ChatBubble> {
    val held = takeOver(bubbles, messageId, taskId)
    val known = held.firstOrNull { it.id == messageId }
    val whole = (known ?: ChatBubble(messageId, false, "", taskId = taskId)).copy(
        text = fullText, attachments = attachments, createdAt = createdAt ?: known?.createdAt,
        live = if (createdAt == null) known?.live?.type() else null,
    )
    return when {
        createdAt != null -> addBubble(held.filter { it.id != messageId }, whole)
        known == null -> bubbles + whole
        else -> held.map { if (it.id == messageId) whole else it }
    }
}

/**
 * 끝까지 오지 않을 답을 [at] 에 쓴 것으로 굳혀, 다시 읽을 때 새 글 뒤로 밀리지 않게 한다.
 * [taskId] 가 없으면 연결이 끊긴 것이다. 첫 글자를 기다리는 말풍선은 태스크가 끝날 때까지 그대로 기다린다.
 */
internal fun stopWriting(bubbles: List<ChatBubble>, at: Instant?, taskId: String? = null): List<ChatBubble> =
    bubbles.map {
        if (it.writing && (if (taskId == null) !it.preparing else it.taskId == taskId)) it.copy(createdAt = at) else it
    }

/** 접수된 글이 말풍선으로도, 서버 기록([messageId])으로도 보이지 않으면 [sent] 를 다시 넣는다. */
internal fun keepSent(bubbles: List<ChatBubble>, sent: ChatBubble, messageId: String): List<ChatBubble> =
    if (bubbles.any { it.id == sent.id || it.id == messageId }) bubbles else addBubble(bubbles, sent)

/** 보낸 말풍선에 서버가 정한 id 를 붙이고 저장된 순서에 둔다. 그 사이 서버 기록으로 이미 들어왔으면 하나만 남긴다. */
internal fun confirmSent(
    bubbles: List<ChatBubble>,
    localId: String,
    messageId: String,
    createdAt: Instant?,
    taskId: String? = null,
): List<ChatBubble> {
    val others = bubbles.filter { it.id != localId }
    if (others.any { it.id == messageId }) return others
    val sent = bubbles.firstOrNull { it.id == localId } ?: return bubbles
    return addBubble(others, sent.copy(id = messageId, deliveryIssue = null, createdAt = createdAt, taskId = taskId))
}

/**
 * 지금 보내는 글. 폰의 시계는 서버와 어긋날 수 있어, [shown] 에 있는 마지막 서버 시각 뒤에 보낸 것으로 적는다.
 * 어림한 서버 시각([serverNow])을 알면 그 1분 전부터로 좁혀, 끊긴 사이 다른 기기에서 보낸 같은 글과 섞지 않는다.
 */
internal fun newBubble(
    id: String,
    text: String,
    attachments: List<FileDto>,
    shown: List<ChatBubble>,
    serverNow: Instant? = null,
    replyTo: String? = null,
): ChatBubble {
    val last = shown.mapNotNull { it.createdAt }.maxOrNull()
    val sentAfter = last?.let { maxOf(it, serverNow?.minus(CLOCK_SLACK) ?: it) }
    return ChatBubble(id, true, text, attachments = attachments, sentAfter = sentAfter, replyTo = replyTo)
}

/** 서버의 id 를 모르는 이 말풍선이 [saved] 로 저장된 것인지. 보내기 전부터 있던 같은 글은 아니다. */
private fun ChatBubble.landedAs(saved: ChatBubble): Boolean =
    text == saved.text && attachments.map { it.id }.toSet() == saved.attachments.map { it.id }.toSet() &&
        (sentAfter == null || saved.createdAt == null || saved.createdAt > sentAfter)

/** 툴·시스템 메시지와, 글도 파일도 없는 메시지는 채팅에 그리지 않는다. */
internal fun List<ChatMessageDto>.toBubbles(): List<ChatBubble> = this
    .filter { it.role == "user" || it.role == "assistant" }
    .filter { it.text.isNotBlank() || it.attachments.isNotEmpty() }
    .map {
        ChatBubble(
            id = it.id, fromUser = it.role == "user", text = it.text, attachments = it.attachments,
            createdAt = serverTime(it.createdAt), taskId = it.taskId, replyTo = it.replyTo, answeredBy = it.answeredBy,
        )
    }

internal data class HistoryMerge(
    val bubbles: List<ChatBubble>,
    /** 로컬에만 있던 말풍선 중 서버 기록과 같은 메시지로 확인된 것들의 로컬 id. */
    val confirmedLocalIds: Set<String> = emptySet(),
)

/**
 * 최근 서버 기록과 이미 보이는 글 사이에 읽지 못한 글이 있을 수 있는지.
 * [readUntil] 은 그때까지 빠짐없이 읽은 시각이고, 아직 읽은 적이 없으면 null 이다.
 */
internal fun hasGap(readUntil: Instant?, latest: List<ChatMessageDto>): Boolean {
    val first = latest.firstOrNull()?.let { serverTime(it.createdAt) } ?: return readUntil == null
    return readUntil == null || readUntil < first
}

/**
 * 서버에 글이 하나도 없다. 전에 읽은 글이 있으면 그사이 대화를 모두 지운 것이라, 읽기 시작한 때([readUntil])까지의 글을 버린다.
 * 아직 저장되지 않은 글과 읽는 사이 온 글은 남긴다. 맡긴 일의 줄은 글이 아니라 하고 있는 일이라 남긴다.
 */
internal fun dropDeleted(bubbles: List<ChatBubble>, readUntil: Instant?): List<ChatBubble> =
    bubbles.filter { readUntil == null || it.live?.job != null || it.createdAt == null || it.createdAt > readUntil }

/**
 * 최근 서버 기록(오래된 순)을 말풍선에 합친다. 이미 읽은 앞의 글은 남기고, 아직 서버에 없는 말풍선(쓰는 중인 답,
 * 보내지 못한 글)은 뒤에 남긴다. [gap] 이면 앞의 글을 버리고 이 기록부터 다시 이어 읽는다.
 * 맡긴 일의 줄은 맡긴 때의 자리에 있으므로 앞에 있어도 남긴다.
 * - 같은 id 는 서버 문장을 정본으로 삼는다(`chat.completed` 이후의 전체 문장 등).
 * - 서버가 발급한 id 를 아직 모르는 낙관적 사용자 말풍선(`u-N`)은 같은 역할·같은 문장의 서버 메시지 한 건과 한 번만 짝지어
 *   중복으로 그리지 않는다(전송 미확인 뒤 서버에 접수된 것이 확인된 경우 등). 붙인 파일도 같아야 하고, 보내기 전에
 *   저장된 글과는 짝짓지 않는다.
 */
internal fun mergeServerHistory(
    local: List<ChatBubble>,
    server: List<ChatMessageDto>,
    gap: Boolean = false,
): HistoryMerge {
    val read = server.toBubbles()
    // 하던 답에 합쳐진 말의 답은 오지 않는다. 받던 글이 있어도 버린다.
    val merged = read.filter { it.answeredBy != null }.mapNotNullTo(HashSet()) { it.taskId }
    val expected = local.filterNot { !it.fromUser && it.taskId in merged }
    // 끊긴 사이 답이 저장됐으면 기다리던 말풍선이 그 답이 된다.
    val held = read.filter { !it.fromUser }.fold(expected) { bubbles, answer -> takeOver(bubbles, answer.id, answer.taskId) }
    val slots = held.associate { it.id to it.slot }
    val fromServer = read.map { it.copy(slot = slots[it.id]) }
    val serverIds = fromServer.mapTo(HashSet()) { it.id }
    val localIds = held.mapTo(HashSet()) { it.id }
    // Exclude rows we already know by ID. One old identical message is not proof a new draft landed.
    val unmatched = fromServer.filterTo(mutableListOf()) { it.fromUser && it.id !in localIds }
    val confirmed = mutableSetOf<String>()
    val remainingLocal = mutableListOf<ChatBubble>()
    for (bubble in held) {
        if (bubble.id in serverIds) {
            confirmed += bubble.id
            continue
        }
        val maybeLanded = bubble.fromUser && bubble.id.startsWith("u-") &&
            (bubble.deliveryIssue == null || bubble.deliveryIssue == ChatDeliveryIssue.Unconfirmed)
        val landed = if (maybeLanded) unmatched.firstOrNull { bubble.landedAs(it) } else null
        if (landed != null) {
            unmatched.remove(landed)
            confirmed += bubble.id
        } else {
            remainingLocal += bubble
        }
    }
    val from = if (gap) server.firstOrNull()?.let { serverTime(it.createdAt) } else null
    val (saved, unsaved) = remainingLocal.partition { it.createdAt != null }
    val kept = saved.filter { from == null || it.live?.job != null || it.createdAt!! >= from }
    return HistoryMerge(
        bubbles = (fromServer + kept).sortedBy { it.createdAt } + unsaved,
        confirmedLocalIds = confirmed,
    )
}

/** 앞의 서버 기록을 지금 보이는 글 앞에 붙인다. 맨 위에 있던 맡긴 일은 그보다 앞에서 맡긴 것일 수 있어 제자리에 다시 둔다. */
internal fun prependHistory(bubbles: List<ChatBubble>, older: List<ChatMessageDto>): List<ChatBubble> {
    val known = bubbles.mapTo(HashSet()) { it.id }
    val jobs = bubbles.takeWhile { it.live?.job != null }
    return jobs.fold(older.toBubbles().filter { it.id !in known }, ::addBubble) + bubbles.drop(jobs.size)
}

/** 채팅 목록의 한 줄. */
internal sealed interface ChatRow {
    val key: String

    data class Day(override val key: String, val label: String) : ChatRow
    data class Message(val bubble: ChatBubble) : ChatRow {
        override val key get() = bubble.rowKey
    }

    /** 찾은 옛 글과 최근 글 사이의 아직 읽지 않은 곳. */
    data object Skipped : ChatRow {
        override val key = "skipped"
    }
}

internal const val CHAT_KEY = "chat:"
internal const val DAY_KEY = "day:"

/** 목록에서 이 글의 줄. 기다리던 말풍선이 답이 되어도 같은 줄이다. */
internal val ChatBubble.rowKey: String get() = "$CHAT_KEY${slot ?: id}"

/**
 * 날짜가 바뀌는 곳마다 날짜 줄을 넣는다. 아직 저장되지 않은 글에는 날짜가 없다. [skippedAfter] 는 [SkippedHistory.after],
 * [hasOlder] 는 앞의 글이 더 있는지다. 바로 앞의 글을 아직 읽지 않은 맡긴 일은 제자리를 몰라, 읽을 때까지 보이지 않는다.
 */
internal fun chatRows(
    bubbles: List<ChatBubble>,
    zone: ZoneId = ZoneId.systemDefault(),
    today: LocalDate = LocalDate.now(zone),
    skippedAfter: String? = null,
    hasOlder: Boolean = false,
): List<ChatRow> = buildList {
    var day: LocalDate? = null
    var unread = hasOlder
    for (bubble in bubbles) {
        if (bubble.live?.job == null) unread = false else if (unread) continue
        val next = bubble.createdAt?.atZone(zone)?.toLocalDate()
        if (next != null && next != day) {
            add(ChatRow.Day("$DAY_KEY${bubble.id}", dayLabel(next, today)))
            day = next
        }
        add(ChatRow.Message(bubble))
        if (bubble.id == skippedAfter) {
            add(ChatRow.Skipped)
            day = null
            unread = true
        }
    }
}

private val dayFormat = DateTimeFormatter.ofPattern("M월 d일 EEEE", Locale.KOREAN)
private val dayWithYearFormat = DateTimeFormatter.ofPattern("yyyy년 M월 d일 EEEE", Locale.KOREAN)

internal fun dayLabel(day: LocalDate, today: LocalDate): String =
    (if (day.year == today.year) dayFormat else dayWithYearFormat).format(day)

/** 화면에 보이는 줄 하나. [offset] 은 목록 위 끝에서 떨어진 거리다. */
internal data class VisibleRow(val key: String, val offset: Int)

/**
 * 목록이 바뀔 때 제자리에 붙들 줄. 목록은 맨 위에 보이는 줄만 스스로 지키므로 그것으로 충분하면 null 이다.
 * - 승인 카드가 보이면 카드를 붙든다. 위에 새 글이 와도 누르려던 버튼이 움직이지 않는다.
 * - 맨 위가 날짜 줄이나 불러오기 줄이면 그 아래 첫 글을 붙든다. 앞의 글이 위에 붙어도 읽던 글이 밀리지 않는다.
 */
internal fun rowToHold(visible: List<VisibleRow>, scrolling: Boolean): VisibleRow? {
    val top = visible.firstOrNull() ?: return null
    val card = visible.firstOrNull { it.key.startsWith(APPROVAL_KEY) }
    if (card != null && !scrolling) return card.takeIf { it != top }
    return if (top.key.startsWith(CHAT_KEY)) null else visible.firstOrNull { it.key.startsWith(CHAT_KEY) }
}

internal const val APPROVAL_KEY = "approval:"
