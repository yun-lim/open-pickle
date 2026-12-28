package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.TaskDto
import java.time.Instant

/** 답을 준비하는 태스크의 상태. Queued 는 맡긴 일이 앞선 일이 끝나기를 기다리는 것이다. */
internal enum class LivePhase { Queued, Working, Approval, Stopped }

/** 답을 준비하는 동안 비서의 말풍선에 보일 것. 답을 다 쓰면 없어진다. */
internal data class LiveAnswer(
    /** 물은 때. 이 기기가 켜진 뒤 흐른 시간(밀리초)으로 적는다. */
    val since: Long,
    val phase: LivePhase = LivePhase.Working,
    /** 지금 하는 일. 모델이 생각하는 중이면 null 이다. */
    val doing: String? = null,
    /** 마지막으로 시작했다고 들은 일의 차례 번호. 맡긴 일과 옛 서버의 이벤트에는 없다. */
    val seq: Int? = null,
    /** 지금까지 한 일. 오래된 순이다. */
    val done: List<String> = emptyList(),
    /** 글이 나오는 중이다. 글이 곧 진행이므로 따로 알리지 않는다. */
    val typing: Boolean = false,
    /** 사용자가 지금까지 한 일을 펼쳤다. */
    val open: Boolean = false,
    /** 맡긴 일이면 그 제목. */
    val job: String? = null,
    /** 사용자가 멈추기를 눌렀다. 승인받은 일을 하는 중이면 그 일이 끝나야 멈춘다. */
    val stopping: Boolean = false,
) {
    /**
     * 일을 시작했다. 다시 연결하면 서버가 아직 하는 일을 같은 번호([seq])로 다시 알리므로, 한 일로 옮겨 둔 것을 되돌린다.
     * 끊긴 답을 서버가 이어서 하면 번호를 1부터 다시 세어 다른 일의 번호가 같을 수 있다.
     */
    fun start(step: String, seq: Int? = null): LiveAnswer {
        val told = settle()
        val again = seq != null && seq == this.seq && step == told.done.lastOrNull()
        return told.copy(phase = LivePhase.Working, doing = step, seq = seq, done = if (again) told.done.dropLast(1) else told.done)
    }

    fun type() = settle().copy(phase = LivePhase.Working, typing = true, open = false)

    fun enter(next: LivePhase) = if (next == phase) this else settle().copy(phase = next)

    /** 하던 일을 한 일로 옮긴다. 무엇을 하는지 다시 들을 때까지는 준비하는 중으로만 보인다. */
    fun settle() = copy(doing = null, done = done + listOfNotNull(doing), typing = false)

    /** 서버에 물은 [steps] 로 맞춘다. 그사이 이벤트로 더 들은 것이 있거나 글이 나오는 중이면 그대로 둔다. */
    fun catchUp(steps: List<String>) = if (typing || steps.isEmpty() || steps.size < done.size + listOfNotNull(doing).size) this
    else copy(doing = steps.last(), done = steps.dropLast(1))
}

/** 첫 글자를 기다리는 말풍선이나 맡긴 일의 진행인지. 답으로 세지 않는다. */
internal val ChatBubble.preparing: Boolean get() = waiting && (createdAt == null || live?.job != null)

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
        // 맡긴 일은 부탁한 때의 자리에 그대로 둔다.
        val time = if (it.waiting && it.live?.job == null) null else it.createdAt
        if (it.answers(taskId) && it.live != null) it.copy(live = change(it.live), createdAt = time) else it
    }
}

/** 하고 있는 맡긴 일의 말풍선인지. */
internal fun List<ChatBubble>.hasJob(taskId: String): Boolean = any { it.answers(taskId) && it.live?.job != null }

/** 맡긴 일의 말풍선을 맡긴 때([at])의 자리에 두고 상태를 맞춘다. 끝나면 없앤다. 결과는 새 글로 온다. */
internal fun showJob(bubbles: List<ChatBubble>, task: TaskDto, since: Long, at: Instant): List<ChatBubble> {
    val phase = when (task.status) {
        "queued" -> LivePhase.Queued
        "running" -> LivePhase.Working
        "waiting_approval" -> LivePhase.Approval
        else -> return dropLive(bubbles, task.id)
    }
    val held = if (bubbles.any { it.answers(task.id) }) bubbles else {
        val live = LiveAnswer(since, phase, job = task.title.orEmpty())
        addBubble(bubbles, ChatBubble("live-${task.id}", fromUser = false, text = "", createdAt = at, taskId = task.id, live = live))
    }
    return updateLive(held, task.id, since) { it.enter(phase).catchUp(task.steps) }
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
    // 됐는지 모르게 끝난 일은 답에 이미 그렇게 적혀 있다.
    if (bubbles.any { it.answers(error.taskId) && UNSURE_SAID in it.text }) return dropLive(bubbles, error.taskId!!)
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
    // 맡긴 일의 결과는 맨 뒤에 온다. 자리를 이어받으면 그 줄을 보던 목록이 함께 맨 뒤로 간다.
    if (held.live?.job != null) return bubbles - held
    return bubbles.map { if (it === held) it.copy(id = messageId, slot = it.slot ?: it.id) else it }
}

/** 답이 없는 질문이 많아도 이만큼만 묻는다. 전에 실패하거나 멈춘 질문도 답이 없는 채로 남아 있다. */
private const val UNANSWERED_LIMIT = 5

/** 서버에 상태를 물어볼 태스크. 준비 중인 것과, 아직 답이 없는 최근 질문에 답하는 태스크다. */
internal fun unansweredTasks(bubbles: List<ChatBubble>): Set<String> {
    val waiting = bubbles.filter { it.live != null && it.live.job == null && it.live.phase != LivePhase.Stopped }.mapNotNull { it.taskId }
    val answered = bubbles.filter { !it.fromUser }.mapNotNullTo(HashSet()) { it.taskId }
    val asked = bubbles.filter { it.fromUser }.mapNotNull { it.answeredBy ?: it.taskId }.distinct()
    return (waiting + asked.filter { it !in answered }.takeLast(UNANSWERED_LIMIT)).toSet()
}
