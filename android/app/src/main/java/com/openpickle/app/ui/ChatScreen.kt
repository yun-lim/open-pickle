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
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.data.RuntimeApiClient.ApprovalEventData
import com.openpickle.app.data.RuntimeApiClient.ChatAcceptedData
import com.openpickle.app.data.RuntimeApiClient.ChatCompletedData
import com.openpickle.app.data.RuntimeApiClient.ChatDeltaData
import com.openpickle.app.data.RuntimeApiClient.ErrorEventData
import com.openpickle.app.data.RuntimeApiClient.TaskEventData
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
)

@Composable
fun ChatScreen(
    apiClient: RuntimeApiClient,
    onStartVoiceSession: () -> Unit = {},
    onStopVoiceSession: () -> Unit = {},
) {
    val scope = rememberCoroutineScope()
    val json = remember { Json { ignoreUnknownKeys = true } }

    var bubbles by remember { mutableStateOf(listOf<ChatBubble>()) }
    var input by remember { mutableStateOf("") }
    var conversationId by remember { mutableStateOf<String?>(null) }
    var connectionLabel by remember { mutableStateOf("런타임 연결 확인 중…") }
    var pendingApproval by remember { mutableStateOf<ApprovalDto?>(null) }
    var taskStatus by remember { mutableStateOf<String?>(null) }
    var voiceActive by remember { mutableStateOf(false) }

    LaunchedEffect(Unit) {
        runCatching { apiClient.health() }
            .onSuccess { h ->
                connectionLabel = "연결됨 · ${h.service} ${h.version}".trim()
            }
            .onFailure { e ->
                connectionLabel = "연결 안 됨: ${e.message ?: "오류"}"
            }

        // 앱을 다시 열었을 때 아직 대기 중인 승인이 있으면 바로 보여 준다.
        runCatching { apiClient.listPendingApprovals() }
            .onSuccess { pendingApproval = it.items.firstOrNull() }

        // 실시간 이벤트 수신 (스트리밍 응답 + 승인 요청)
        runCatching {
            apiClient.chatEvents().collect { event ->
                when (event.type) {
                    "session.ready" -> connectionLabel = "실시간 연결됨"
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
                                taskStatus = "완료"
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
                            ?.let { d -> pendingApproval = d.approval }
                    }
                    "approval.resolved" -> event.data?.let { data ->
                        runCatching { json.decodeFromJsonElement<ApprovalEventData>(data) }
                            .getOrNull()
                            ?.let { d ->
                                if (pendingApproval?.id == d.approval.id) pendingApproval = null
                                taskStatus = "승인 처리됨: ${d.approval.status}"
                            }
                    }
                    "error" -> event.data?.let { data ->
                        runCatching { json.decodeFromJsonElement<ErrorEventData>(data) }
                            .getOrNull()
                            ?.let { d ->
                                bubbles = bubbles + ChatBubble(
                                    id = "err-${System.currentTimeMillis()}",
                                    fromUser = false,
                                    text = "[오류] ${d.message}",
                                )
                            }
                    }
                    else -> Unit
                }
            }
        }.onFailure { e ->
            connectionLabel = "실시간 연결 끊김: ${e.message ?: "오류"}"
        }
    }

    fun send() {
        val text = input.trim()
        if (text.isEmpty()) return
        input = ""
        bubbles = bubbles + ChatBubble("u-${System.currentTimeMillis()}", true, text)
        scope.launch {
            runCatching { apiClient.sendMessage(text, conversationId) }
                .onSuccess { res ->
                    conversationId = res.conversationId
                    taskStatus = "태스크 ${res.taskId} 접수됨"
                }
                .onFailure { e ->
                    bubbles = bubbles + ChatBubble(
                        id = "err-${System.currentTimeMillis()}",
                        fromUser = false,
                        text = "전송 실패: ${e.message ?: "런타임 연결을 확인하세요"}",
                    )
                }
        }
    }

    fun decide(approval: ApprovalDto, decision: String) {
        scope.launch {
            runCatching { apiClient.decideApproval(approval.id, decision) }
                .onSuccess { pendingApproval = null }
                .onFailure { e -> taskStatus = "승인 처리 실패: ${e.message}" }
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(16.dp),
    ) {
        // 헤더: 이름 + 연결 상태 + 음성 세션 토글
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text("안 기어오르는 오픈 피클", style = MaterialTheme.typography.titleMedium)
                Text(connectionLabel, style = MaterialTheme.typography.bodySmall)
            }
            Button(
                onClick = {
                    if (voiceActive) {
                        onStopVoiceSession()
                        voiceActive = false
                    } else {
                        onStartVoiceSession()
                        voiceActive = true
                    }
                },
            ) {
                Text(if (voiceActive) "음성 끄기" else "음성 세션")
            }
        }

        Spacer(Modifier.height(12.dp))

        // 고위험 작업 승인 카드 (사용자 터치 승인 게이트)
        pendingApproval?.let { approval ->
            ApprovalCard(
                approval = approval,
                onApprove = { decide(approval, "approve") },
                onReject = { decide(approval, "reject") },
            )
            Spacer(Modifier.height(12.dp))
        }

        // 메시지 목록
        LazyColumn(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(bubbles, key = { it.id }) { bubble ->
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
            Button(onClick = { send() }) {
                Text("전송")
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
            Text(
                text = bubble.text,
                modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                style = MaterialTheme.typography.bodyMedium,
            )
        }
    }
}

@Composable
private fun ApprovalCard(
    approval: ApprovalDto,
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
                    text = "· $key = ${value.toString().take(120)}",
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            Text(
                text = "만료: ${approval.expiresAt}",
                style = MaterialTheme.typography.bodySmall,
            )
            Spacer(Modifier.height(12.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Button(onClick = onApprove, modifier = Modifier.weight(1f)) {
                    Text("승인")
                }
                OutlinedButton(onClick = onReject, modifier = Modifier.weight(1f)) {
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
