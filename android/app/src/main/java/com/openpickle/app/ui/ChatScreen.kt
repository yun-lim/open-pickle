package com.openpickle.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.ChatConnectionEvent
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeHttpException
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.data.RuntimeApiClient.ApprovalEventData
import com.openpickle.app.data.RuntimeApiClient.ChatAcceptedData
import com.openpickle.app.data.RuntimeApiClient.ChatCompletedData
import com.openpickle.app.data.RuntimeApiClient.ChatDeltaData
import com.openpickle.app.data.RuntimeApiClient.ErrorEventData
import com.openpickle.app.data.RuntimeApiClient.TaskEventData
import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.decodeFromJsonElement

/**
 * 채팅 + 승인 카드 UI (Week 1 스텁).
 *
 * - 메시지 전송: REST POST /api/v1/chat/messages (202) 후 WS 로 chat.delta 수신
 * - 고위험 작업: approval.requested 이벤트가 오면 승인 카드가 뜨고,
 *   [승인] / [거절] 터치가 POST /api/v1/approvals/{id}/decision 으로 전달된다.
 */
private data class ChatBubble(
    val id: String,
    val fromUser: Boolean,
    val text: String,
    val deliveryIssue: ChatDeliveryIssue? = null,
)

private enum class ChatDeliveryIssue { Rejected, Unconfirmed }

private data class FailedChatDraft(val text: String, val issue: ChatDeliveryIssue)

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
    var connectionLabel by remember { mutableStateOf("실시간 연결 중…") }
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

    LaunchedEffect(pendingApprovals.isNotEmpty()) {
        if (pendingApprovals.isNotEmpty()) {
            while (true) {
                now = Instant.now()
                delay(1_000)
            }
        }
    }

    LaunchedEffect(apiClient, refreshConnection) {
        apiClient.chatConnection().collect { connection ->
            val event = when (connection) {
                ChatConnectionEvent.Connecting -> {
                    approvalsSynced = false
                    canRetryNow = false
                    connectionLabel = "실시간 연결 중…"
                    return@collect
                }
                is ChatConnectionEvent.Retrying -> {
                    approvalsSynced = false
                    canRetryNow = false
                    connectionLabel = "연결 끊김 · ${connection.delayMillis / 1_000}초 후 재연결"
                    return@collect
                }
                ChatConnectionEvent.Unavailable -> {
                    approvalsSynced = false
                    canRetryNow = true
                    connectionLabel = "연결할 수 없음 · 런타임 연결 설정을 확인하세요"
                    return@collect
                }
                is ChatConnectionEvent.Message -> connection.event
            }
            when (event.type) {
                "session.ready" -> {
                    approvalsSynced = false
                    connectionLabel = "실시간 연결됨 · 승인 확인 중…"
                    try {
                        pendingApprovals = apiClient.listPendingApprovals().items
                            .filter { it.status == "pending" }
                            .associateBy { it.id }
                        approvalsSynced = true
                        connectionLabel = "실시간 연결됨"
                    } catch (error: Exception) {
                        if (error !is IOException && error !is IllegalArgumentException) throw error
                        connectionLabel = "실시간 연결됨 · 승인 목록 확인 실패"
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

    Column(
        modifier = modifier
            .fillMaxSize()
            .padding(16.dp),
    ) {
        // 헤더: 이름 + 연결 상태 + 서버 연결 설정
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text("안 기어오르는 오픈 피클", style = MaterialTheme.typography.titleMedium)
                Text(connectionLabel, style = MaterialTheme.typography.bodySmall)
                if (canRetryNow) {
                    OutlinedButton(onClick = {
                        canRetryNow = false
                        refreshConnection++
                    }) {
                        Text("다시 연결")
                    }
                }
            }
            OutlinedButton(onClick = onOpenSettings) {
                Text("설정")
            }
        }

        if (pendingApprovals.isNotEmpty()) {
            OutlinedButton(onClick = { scope.launch { listState.scrollToItem(0) } }) {
                Text("대기 승인 ${pendingApprovals.size}건 보기")
            }
        }
        Spacer(Modifier.height(8.dp))

        // 승인 카드와 메시지를 함께 스크롤하고 승인 ID 별로 갱신한다.
        LazyColumn(
            state = listState,
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(pendingApprovals.values.toList(), key = { "approval:${it.id}" }) { approval ->
                ApprovalCard(
                    approval = approval,
                    availability = approvalAvailability(approval, approvalsSynced, approval.id in decidingIds, now),
                    onApprove = { decide(approval, "approve") },
                    onReject = { decide(approval, "reject") },
                )
            }
            items(bubbles, key = { "chat:${it.id}" }) { bubble ->
                BubbleRow(bubble)
            }
        }

        taskStatus?.let { status ->
            Text(
                text = status,
                style = MaterialTheme.typography.labelSmall,
                modifier = Modifier.padding(vertical = 4.dp),
            )
        }

        failedDraft?.let { draft ->
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(if (draft.issue == ChatDeliveryIssue.Rejected) {
                    "서버가 요청을 거절했습니다. 연결 또는 내용을 확인한 뒤 다시 보낼 수 있습니다."
                } else {
                    "전송 결과를 확인하지 못했습니다. 이미 접수됐을 수 있어 자동으로 다시 보내지 않습니다."
                })
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(enabled = input.isBlank(), onClick = {
                        input = draft.text
                        failedDraft = null
                    }) { Text("입력칸에 복사") }
                    OutlinedButton(onClick = { failedDraft = null }) { Text("닫기") }
                }
            }
        }

        // 입력 줄
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            OutlinedTextField(
                value = input,
                onValueChange = { input = it },
                modifier = Modifier.weight(1f),
                placeholder = { Text("오픈 피클에게 메시지") },
                maxLines = 4,
            )
            Spacer(Modifier.width(8.dp))
            Button(onClick = { send() }, enabled = input.isNotBlank() && !sending && failedDraft == null) {
                Text(if (sending) "전송 중" else "전송")
            }
        }
    }
}

@Composable
private fun BubbleRow(bubble: ChatBubble) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = if (bubble.fromUser) Arrangement.End else Arrangement.Start,
    ) {
        Surface(
            shape = MaterialTheme.shapes.medium,
            color = if (bubble.fromUser) {
                MaterialTheme.colorScheme.primaryContainer
            } else {
                MaterialTheme.colorScheme.surfaceVariant
            },
        ) {
            Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp)) {
                SelectionContainer {
                    if (bubble.fromUser) {
                        Text(bubble.text, style = MaterialTheme.typography.bodyMedium)
                    } else {
                        AssistantReplyText(bubble.text)
                    }
                }
                bubble.deliveryIssue?.let { issue ->
                    Text(if (issue == ChatDeliveryIssue.Rejected) "전송되지 않음" else "전송 미확인",
                        style = MaterialTheme.typography.labelSmall)
                }
            }
        }
    }
}

@Composable
private fun AssistantReplyText(reply: String) {
    val linkColor = MaterialTheme.colorScheme.primary
    val annotated = remember(reply, linkColor) {
        buildAnnotatedString {
            parseAssistantReply(reply).forEach { span ->
                when (span.style) {
                    ReplyStyle.Link -> withLink(
                        LinkAnnotation.Url(
                            checkNotNull(span.url),
                            TextLinkStyles(style = SpanStyle(color = linkColor, textDecoration = TextDecoration.Underline)),
                        ),
                    ) { append(span.text) }
                    ReplyStyle.Bold, ReplyStyle.Heading -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(span.text) }
                    ReplyStyle.Code -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { append(span.text) }
                    ReplyStyle.Plain -> append(span.text)
                }
            }
        }
    }
    Text(annotated, style = MaterialTheme.typography.bodyMedium)
}

@Composable
private fun ApprovalCard(
    approval: ApprovalDto,
    availability: ApprovalAvailability,
    onApprove: () -> Unit,
    onReject: () -> Unit,
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.errorContainer,
        ),
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Text(
                text = "승인 필요 · 위험도 ${approval.risk.uppercase()}",
                style = MaterialTheme.typography.labelLarge,
            )
            Spacer(Modifier.height(4.dp))
            Text(approval.summary, style = MaterialTheme.typography.titleMedium)
            Text(
                text = "도구: ${approval.toolName}",
                style = MaterialTheme.typography.bodySmall,
            )
            approval.arguments.forEach { (key, value) ->
                Text(
                    text = "· $key = $value",
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            Text(
                text = "만료: ${approval.expiresAt}",
                style = MaterialTheme.typography.bodySmall,
            )
            val enabled = availability == ApprovalAvailability.Actionable
            when (availability) {
                ApprovalAvailability.Submitting -> Text("처리 중…", style = MaterialTheme.typography.bodySmall)
                ApprovalAvailability.Expired -> Text("만료된 승인 요청입니다.", style = MaterialTheme.typography.bodySmall)
                ApprovalAvailability.RefreshRequired -> Text("대기 목록을 확인한 뒤 처리할 수 있습니다.", style = MaterialTheme.typography.bodySmall)
                ApprovalAvailability.Actionable -> Unit
            }
            Spacer(Modifier.height(12.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Button(onClick = onApprove, enabled = enabled, modifier = Modifier.weight(1f)) {
                    Text("승인")
                }
                OutlinedButton(onClick = onReject, enabled = enabled, modifier = Modifier.weight(1f)) {
                    Text("거절")
                }
            }
        }
    }
}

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
