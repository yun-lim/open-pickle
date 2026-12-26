package com.openpickle.app.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.ChatConnectionEvent
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.data.RuntimeApiClient.ApprovalEventData
import com.openpickle.app.data.RuntimeApiClient.ChatAcceptedData
import com.openpickle.app.data.RuntimeApiClient.ChatCompletedData
import com.openpickle.app.data.RuntimeApiClient.ChatDeltaData
import com.openpickle.app.data.RuntimeApiClient.ErrorEventData
import com.openpickle.app.data.RuntimeApiClient.TaskEventData
import com.openpickle.app.data.RuntimeHttpException
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.decodeFromJsonElement

/**
 * 채팅 + 승인 카드 화면 (docs/DESIGN.md v3). 표시 요소는 ChatComponents.kt 에 있다.
 *
 * - 메시지 전송: REST POST /api/v1/chat/messages (202) 후 WS 로 chat.delta 수신
 * - 고위험 작업: approval.requested 이벤트가 오면 승인 카드가 뜨고,
 *   [승인] / [거절] 터치가 POST /api/v1/approvals/{id}/decision 으로 전달된다.
 */
@Composable
fun ChatScreen(
    apiClient: RuntimeApiClient,
    onOpenSettings: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val scope = rememberCoroutineScope()
    val json = remember { Json { ignoreUnknownKeys = true } }
    val listState = rememberLazyListState()

    var bubbles by remember { mutableStateOf(listOf<ChatBubble>()) }
    var input by remember { mutableStateOf("") }
    var conversationId by remember { mutableStateOf<String?>(null) }
    var connection by remember { mutableStateOf(ConnectionStatus("실시간 연결 중…", ConnectionTone.Pending)) }
    var refreshConnection by remember { mutableStateOf(0) }
    var canRetryNow by remember { mutableStateOf(false) }
    var approvalsSynced by remember { mutableStateOf(false) }
    var pendingApprovals by remember { mutableStateOf(emptyMap<String, ApprovalDto>()) }
    var decidingIds by remember { mutableStateOf(emptySet<String>()) }
    var taskStatus by remember { mutableStateOf<String?>(null) }
    var sending by remember { mutableStateOf(false) }
    var nextLocalId by remember { mutableStateOf(0L) }
    var failedDraft by remember { mutableStateOf<FailedChatDraft?>(null) }
    var now by remember { mutableStateOf(Instant.now()) }

    // 사용자가 위로 올려 읽는 중이면 새 글이 와도 화면을 끌어내리지 않는다.
    var followLatest by remember { mutableStateOf(true) }
    suspend fun showLatest() {
        if (bubbles.isNotEmpty()) listState.scrollToItem(pendingApprovals.size + bubbles.lastIndex, SCROLL_TO_END)
    }
    LaunchedEffect(listState) {
        snapshotFlow { listState.isScrollInProgress }.collect { scrolling ->
            if (!scrolling) followLatest = !listState.canScrollForward
        }
    }
    LaunchedEffect(listState) {
        snapshotFlow { listState.layoutInfo.viewportSize.height }.collect { if (followLatest) showLatest() }
    }
    LaunchedEffect(bubbles) { if (followLatest) showLatest() }

    // 승인 카드는 피드 첫 항목이다. 새 요청이 오면 카드로, 모두 처리되면 최신 대화로 이동한다.
    var shownApprovals by remember { mutableStateOf(emptySet<String>()) }
    LaunchedEffect(pendingApprovals.keys) {
        val arrived = (pendingApprovals.keys - shownApprovals).isNotEmpty()
        val settled = shownApprovals.isNotEmpty() && pendingApprovals.isEmpty()
        shownApprovals = pendingApprovals.keys
        if (arrived) {
            followLatest = false
            listState.scrollToItem(0)
        } else if (settled) {
            followLatest = true
            showLatest()
        }
    }

    LaunchedEffect(pendingApprovals.isNotEmpty()) {
        if (pendingApprovals.isNotEmpty()) {
            while (true) {
                now = Instant.now()
                delay(1_000)
            }
        }
    }

    LaunchedEffect(apiClient, refreshConnection) {
        apiClient.chatConnection().collect { update ->
            val event = when (update) {
                ChatConnectionEvent.Connecting -> {
                    approvalsSynced = false
                    canRetryNow = false
                    connection = ConnectionStatus("실시간 연결 중…", ConnectionTone.Pending)
                    return@collect
                }
                is ChatConnectionEvent.Retrying -> {
                    approvalsSynced = false
                    canRetryNow = false
                    connection = ConnectionStatus("연결 끊김 · ${update.delayMillis / 1_000}초 후 재연결", ConnectionTone.Pending)
                    return@collect
                }
                ChatConnectionEvent.Unavailable -> {
                    approvalsSynced = false
                    canRetryNow = true
                    connection = ConnectionStatus("연결할 수 없음 · 런타임 연결 설정을 확인하세요", ConnectionTone.Failed)
                    return@collect
                }
                is ChatConnectionEvent.Message -> update.event
            }
            when (event.type) {
                "session.ready" -> {
                    approvalsSynced = false
                    connection = ConnectionStatus("실시간 연결됨 · 승인 확인 중…", ConnectionTone.Pending)
                    try {
                        pendingApprovals = apiClient.listPendingApprovals().items
                            .filter { it.status == "pending" }
                            .associateBy { it.id }
                        approvalsSynced = true
                        connection = ConnectionStatus("실시간 연결됨", ConnectionTone.Connected)
                    } catch (error: Exception) {
                        if (error !is IOException && error !is IllegalArgumentException) throw error
                        connection = ConnectionStatus("실시간 연결됨 · 승인 목록 확인 실패", ConnectionTone.Failed)
                        canRetryNow = true
                    }
                }
                "chat.accepted" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ChatAcceptedData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            conversationId = d.conversationId
                            taskStatus = "태스크 ${d.taskId} 실행 중…"
                        }
                }
                "chat.delta" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ChatDeltaData>(data) }
                        .getOrNull()
                        ?.let { d -> bubbles = applyDelta(bubbles, d.messageId, d.delta) }
                }
                "chat.completed" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ChatCompletedData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            bubbles = finalizeBubble(bubbles, d.messageId, d.text)
                            taskStatus = "답변 수신됨"
                        }
                }
                "task.updated" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<TaskEventData>(data) }
                        .getOrNull()
                        ?.let { d -> taskStatus = "태스크 ${d.task.status}" }
                }
                "approval.requested" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ApprovalEventData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            pendingApprovals = pendingApprovals + (d.approval.id to d.approval)
                        }
                }
                "approval.resolved" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ApprovalEventData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            pendingApprovals = pendingApprovals - d.approval.id
                            taskStatus = when (d.approval.status) {
                            "expired" -> "승인 시간이 만료되어 실행하지 않았습니다."
                            "rejected" -> "거절 기록됨"
                            "approved" -> "승인 기록됨 · 도구 실행 결과는 별도 확인"
                            else -> "승인 상태: ${d.approval.status}"
                        }
                        }
                }
                "error" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ErrorEventData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            bubbles = bubbles + ChatBubble(
                                id = "err-${nextLocalId++}",
                                fromUser = false,
                                text = "[오류] ${d.message}",
                                isError = true,
                            )
                        }
                }
                else -> Unit
            }
        }
    }

    fun send() {
        val text = input.trim()
        if (text.isEmpty() || sending || failedDraft != null) return
        sending = true
        input = ""
        val bubbleId = "u-${nextLocalId++}"
        bubbles = bubbles + ChatBubble(bubbleId, true, text)
        followLatest = true
        val targetConversation = conversationId
        scope.launch {
            try {
                val res = apiClient.sendMessage(text, targetConversation)
                conversationId = res.conversationId
                taskStatus = "태스크 ${res.taskId} 접수됨"
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                // A lost response is not proof the server missed the message. Never replay it here.
                val issue = if (error is RuntimeHttpException && error.chatExplicitlyRejected) {
                    ChatDeliveryIssue.Rejected
                } else {
                    ChatDeliveryIssue.Unconfirmed
                }
                bubbles = bubbles.map { if (it.id == bubbleId) it.copy(deliveryIssue = issue) else it }
                failedDraft = FailedChatDraft(text, issue)
            } finally {
                sending = false
            }
        }
    }

    fun decide(approval: ApprovalDto, decision: String) {
        val latest = pendingApprovals[approval.id] ?: return
        if (latest != approval || approvalAvailability(latest, approvalsSynced, approval.id in decidingIds, Instant.now())
            != ApprovalAvailability.Actionable
        ) return
        decidingIds = decidingIds + approval.id
        scope.launch {
            try {
                val result = apiClient.decideApproval(approval.id, decision)
                pendingApprovals = pendingApprovals - approval.id
                taskStatus = when (result.approval.status) {
                    "approved" -> "승인 기록됨 · 도구 실행 결과는 별도 확인"
                    "rejected" -> "거절 기록됨"
                    "expired" -> "승인 만료됨"
                    else -> "승인 상태: ${result.approval.status}"
                }
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                if (error is IOException && apiClient.resolveApprovalExpiry(approval.id, error)) {
                    pendingApprovals = pendingApprovals - approval.id
                    taskStatus = "승인 시간이 만료되어 실행하지 않았습니다."
                } else {
                    taskStatus = "승인 처리 결과를 확인하지 못했습니다. 대기 목록을 다시 불러오세요."
                    approvalsSynced = false
                    canRetryNow = true
                }
            } finally {
                decidingIds = decidingIds - approval.id
            }
        }
    }

    Column(modifier.fillMaxSize()) {
        ChatTopBar(connected = connection.tone == ConnectionTone.Connected, onOpenSettings = onOpenSettings)
        ConnectionStatusLine(connection, canRetryNow) {
            canRetryNow = false
            refreshConnection++
        }

        // 승인 카드와 메시지를 함께 스크롤하고 승인 ID 별로 갱신한다.
        LazyColumn(
            state = listState,
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth(),
            contentPadding = PaddingValues(start = 20.dp, end = 20.dp, top = 6.dp, bottom = 10.dp),
        ) {
            itemsIndexed(pendingApprovals.values.toList(), key = { _, it -> "approval:${it.id}" }) { index, approval ->
                Box(Modifier.padding(top = if (index == 0) 0.dp else 10.dp)) {
                    ApprovalCard(
                        approval = approval,
                        availability = approvalAvailability(approval, approvalsSynced, approval.id in decidingIds, now),
                        now = now,
                        onApprove = { decide(approval, "approve") },
                        onReject = { decide(approval, "reject") },
                    )
                }
            }
            items(bubbles, key = { "chat:${it.id}" }) { bubble ->
                BubbleRow(bubble)
            }
        }

        taskStatus?.let { status ->
            Text(
                text = status,
                modifier = Modifier.padding(start = 22.dp, end = 22.dp, top = 4.dp, bottom = 6.dp),
                style = MaterialTheme.typography.bodySmall,
                color = LocalOpenPickleColors.current.inkTertiary,
            )
        }

        failedDraft?.let { draft ->
            FailedDraftCard(
                issue = draft.issue,
                canCopy = input.isBlank(),
                onCopy = {
                    input = draft.text
                    failedDraft = null
                },
                onDismiss = { failedDraft = null },
            )
        }

        Composer(
            value = input,
            onValueChange = { input = it },
            sending = sending,
            canSend = input.isNotBlank() && !sending && failedDraft == null,
            onSend = { send() },
        )
    }
}

/** 마지막 항목보다 큰 값을 주면 LazyColumn 이 목록 끝에서 멈춘다. */
private const val SCROLL_TO_END = 1_000_000

private fun applyDelta(bubbles: List<ChatBubble>, messageId: String, delta: String): List<ChatBubble> {
    val index = bubbles.indexOfFirst { it.id == messageId }
    if (index < 0) {
        return bubbles + ChatBubble(id = messageId, fromUser = false, text = delta)
    }
    return bubbles.toMutableList().also {
        it[index] = it[index].copy(text = it[index].text + delta)
    }
}

private fun finalizeBubble(bubbles: List<ChatBubble>, messageId: String, fullText: String): List<ChatBubble> {
    val index = bubbles.indexOfFirst { it.id == messageId }
    if (index < 0) {
        return bubbles + ChatBubble(id = messageId, fromUser = false, text = fullText)
    }
    return bubbles.toMutableList().also {
        it[index] = it[index].copy(text = fullText)
    }
}
