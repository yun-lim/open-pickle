package com.openpickle.app.ui

import java.time.Instant

/** 답을 준비하는 태스크의 상태. */
internal enum class LivePhase { Working, Approval, Stopped }

/** 답을 준비하는 동안 비서의 말풍선에 보일 것. 답을 다 쓰면 없어진다. */
internal data class LiveAnswer(
    /** 물은 때. 이 기기가 켜진 뒤 흐른 시간(밀리초)으로 적는다. */
    val since: Long,
    val phase: LivePhase = LivePhase.Working,
    /** 지금 하는 일. 모델이 생각하는 중이면 null 이다. */
    val doing: String? = null,
    /** 지금까지 한 일. 오래된 순이다. */
    val done: List<String> = emptyList(),
    /** 글이 나오는 중이다. 글이 곧 진행이므로 따로 알리지 않는다. */
    val typing: Boolean = false,
    /** 사용자가 지금까지 한 일을 펼쳤다. */
    val open: Boolean = false,
) {
    fun start(step: String) = settle().copy(phase = LivePhase.Working, doing = step)

    fun type() = settle().copy(phase = LivePhase.Working, typing = true, open = false)

    fun enter(next: LivePhase) = if (next == phase) this else settle().copy(phase = next)

    /** 하던 일을 한 일로 옮긴다. 무엇을 하는지 다시 들을 때까지는 준비하는 중으로만 보인다. */
    fun settle() = copy(doing = null, done = done + listOfNotNull(doing), typing = false)
}

/** 첫 글자를 기다리는 말풍선인지. */
internal val ChatBubble.preparing: Boolean get() = waiting && createdAt == null

/** 아직 글이 없는, 상태만 보이는 말풍선인지. 멈춘 것도 든다. */
private val ChatBubble.waiting: Boolean get() = live != null && text.isBlank() && attachments.isEmpty()

private fun ChatBubble.answers(task: String?) = !fromUser && task != null && taskId == task

/** 답을 기다리는 말풍선. 태스크 id 는 서버가 접수한 뒤에 알게 되므로 그때까지는 보낸 차례([sent])로 찾는다. */
internal fun startLive(bubbles: List<ChatBubble>, sent: String, since: Long, taskId: String? = null): List<ChatBubble> =
    bubbles + ChatBubble(id = "live-$sent", fromUser = false, text = "", taskId = taskId, live = LiveAnswer(since))

/** 접수되지 않은 글의 말풍선을 없앤다. 그 사이 이벤트가 와서 태스크와 이어졌으면 접수된 것이다. */
internal fun cancelLive(bubbles: List<ChatBubble>, sent: String): List<ChatBubble> =
    bubbles.filterNot { it.id == "live-$sent" && it.taskId == null }

/** 접수된 글의 말풍선을 [taskId] 와 잇는다. 이미 이어졌거나 끝났거나([ended]) 하던 답에 합쳐졌으면 기다리던 것을 없앤다. */
internal fun bindLive(bubbles: List<ChatBubble>, sent: String, taskId: String, since: Long, ended: Boolean): List<ChatBubble> {
    if (ended || bubbles.any { it.taskId == taskId && (!it.fromUser || it.answeredBy != null) }) return cancelLive(bubbles, sent)
    val held = bubbles.firstOrNull { it.id == "live-$sent" && it.taskId == null }
        ?: return startLive(bubbles, taskId, since, taskId)
    return bubbles.map { if (it === held) it.copy(taskId = taskId) else it }
}

/**
 * 태스크의 말풍선을 [change] 대로 바꾼다. 태스크마다 하나만 두고, 답이 이미 있으면 새로 만들지 않는다.
 * [sending] 이면 접수를 기다리는 말풍선이 이 태스크의 것이다. 이벤트가 응답보다 먼저 올 수 있다.
 */
internal fun updateLive(
    bubbles: List<ChatBubble>,
    taskId: String,
    since: Long,
    sending: Boolean = false,
    change: (LiveAnswer) -> LiveAnswer,
): List<ChatBubble> {
    val unbound = if (sending) bubbles.firstOrNull { it.preparing && it.taskId == null } else null
    val held = when {
        bubbles.any { it.answers(taskId) } -> bubbles
        unbound != null -> bubbles.map { if (it === unbound) it.copy(taskId = taskId) else it }
        else -> startLive(bubbles, taskId, since, taskId)
    }
    return held.map {
        if (it.answers(taskId) && it.live != null) it.copy(live = change(it.live), createdAt = if (it.waiting) null else it.createdAt) else it
    }
}

/** 답 없이 끝난 태스크의 말풍선을 없앤다. 쓰던 글이 있으면 글은 남긴다. */
internal fun dropLive(bubbles: List<ChatBubble>, taskId: String): List<ChatBubble> =
    bubbles.filterNot { it.answers(taskId) && it.waiting }.map { if (it.answers(taskId)) it.copy(live = null) else it }

/** 하던 답([answer])이 [taskId] 의 말까지 함께 답한다. 그 말의 말풍선은 쓰던 글까지 없애고, 말에 어느 답인지 남긴다. */
internal fun mergeLive(bubbles: List<ChatBubble>, taskId: String, messageId: String, answer: String): List<ChatBubble> =
    bubbles.filterNot { it.answers(taskId) }.map { if (it.id == messageId) it.copy(taskId = taskId, answeredBy = answer) else it }

/** 하지 않고 멈춘 태스크. 말풍선을 [at] 의 자리에 남기고 까닭을 보인다. */
internal fun stopLive(bubbles: List<ChatBubble>, taskId: String, at: Instant): List<ChatBubble> =
    stopWriting(bubbles, at, taskId).map {
        if (it.answers(taskId) && it.live != null) it.copy(live = it.live.enter(LivePhase.Stopped)) else it
    }

/** 실패한 태스크. 기다리던 말풍선이 [error] 로 바뀌고, 쓰던 글이 있으면 그 뒤에 둔다. 같은 태스크의 오류는 하나만 보인다. */
internal fun failLive(bubbles: List<ChatBubble>, error: ChatBubble): List<ChatBubble> {
    val told = bubbles.firstOrNull { it.isError && it.answers(error.taskId) }
    if (told != null) return bubbles.map { if (it === told) it.copy(text = error.text) else it }
    val held = bubbles.firstOrNull { it.answers(error.taskId) && it.waiting }
    val rest = bubbles.filter { it !== held }.map {
        if (it.answers(error.taskId)) it.copy(live = null, createdAt = it.createdAt ?: error.createdAt) else it
    }
    return addBubble(rest, error.copy(slot = held?.let { it.slot ?: it.id }))
}

/** [messageId] 의 답이 왔다. 그 태스크를 기다리던 말풍선이 있으면 자리를 그대로 이어받는다. */
internal fun takeOver(bubbles: List<ChatBubble>, messageId: String, taskId: String?): List<ChatBubble> {
    if (bubbles.any { it.id == messageId }) return bubbles
    val held = bubbles.firstOrNull { it.answers(taskId) && it.waiting } ?: return bubbles
    return bubbles.map { if (it === held) it.copy(id = messageId, slot = it.slot ?: it.id) else it }
}

/** 답이 없는 질문이 많아도 이만큼만 묻는다. 전에 실패하거나 멈춘 질문도 답이 없는 채로 남아 있다. */
private const val UNANSWERED_LIMIT = 5

/** 서버에 상태를 물어볼 태스크. 준비 중인 것과, 아직 답이 없는 최근 질문에 답하는 태스크다. */
internal fun unansweredTasks(bubbles: List<ChatBubble>): Set<String> {
    val waiting = bubbles.filter { it.live != null && it.live.phase != LivePhase.Stopped }.mapNotNull { it.taskId }
    val answered = bubbles.filter { !it.fromUser }.mapNotNullTo(HashSet()) { it.taskId }
    val asked = bubbles.filter { it.fromUser }.mapNotNull { it.answeredBy ?: it.taskId }.distinct()
    return (waiting + asked.filter { it !in answered }.takeLast(UNANSWERED_LIMIT)).toSet()
}
