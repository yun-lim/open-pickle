package com.openpickle.app.ui

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.pm.PackageManager
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.AttachmentProblem
import com.openpickle.app.data.ChatConnectionEvent
import com.openpickle.app.data.ChatSessionStore
import com.openpickle.app.data.MAX_ATTACHMENTS
import com.openpickle.app.data.RecentConversation
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.data.RuntimeApiClient.ApprovalEventData
import com.openpickle.app.data.RuntimeApiClient.ChatAcceptedData
import com.openpickle.app.data.RuntimeApiClient.ChatCompletedData
import com.openpickle.app.data.RuntimeApiClient.ChatDeltaData
import com.openpickle.app.data.RuntimeApiClient.ErrorEventData
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.data.RuntimeApiClient.TaskEventData
import com.openpickle.app.data.RuntimeApiClient.ToolStartedData
import com.openpickle.app.data.RuntimeHttpException
import com.openpickle.app.data.newClientMessageId
import com.openpickle.app.data.rememberConversation
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.decodeFromJsonElement

/** 히스토리 복원으로 한 번에 불러오는 메시지 수(서버 상한 500). */
private const val HISTORY_LIMIT = 200

/**
 * 채팅 + 승인 카드 화면 (docs/DESIGN.md v3). 표시 요소는 ChatComponents.kt 에 있다.
 *
 * - 메시지 전송: REST POST /api/v1/chat/messages (202) 후 WS 로 chat.delta 수신.
 *   매 전송에 UUID `client_message_id` 를 붙이고(재시도는 같은 값), 실패한 초안은 따로 안내하며 입력은 잠그지 않는다.
 * - 대화 영속: 마지막 conversationId 와 최근 대화 목록을 [ChatSessionStore] 에 저장하고,
 *   첫 연결·재연결(`session.ready`) 때 `GET /api/v1/chat/messages` 로 서버 기록을 복원·병합한다.
 * - 다른 대화의 `chat.delta` / `chat.completed` 는 현재 conversationId 와 다르면 버린다.
 * - 고위험 작업: approval.requested 이벤트가 오면 승인 카드가 뜨고,
 *   [승인] / [거절] 터치가 POST /api/v1/approvals/{id}/decision 으로 전달된다.
 */
@Composable
fun ChatScreen(
    apiClient: RuntimeApiClient,
    sessionStore: ChatSessionStore,
    onOpenSettings: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val scope = rememberCoroutineScope()
    val json = remember { Json { ignoreUnknownKeys = true } }
    val listState = rememberLazyListState()

    val context = LocalContext.current
    val files = remember(apiClient) { AttachmentFiles(context, apiClient) }
    LaunchedEffect(files) { files.clearOld() }

    val initialSession = remember(sessionStore) { sessionStore.load() }
    var bubbles by remember { mutableStateOf(listOf<ChatBubble>()) }
    // 카메라를 쓰는 동안 앱이 꺼져도 쓰던 글과 고른 파일을 남긴다.
    var input by rememberSaveable { mutableStateOf("") }
    var drafts by rememberSaveable(stateSaver = DraftFilesSaver) { mutableStateOf(emptyList()) }
    var cameraPhoto by rememberSaveable { mutableStateOf("") }
    var showAttach by remember { mutableStateOf(false) }
    var conversationId by remember { mutableStateOf(initialSession.conversationId) }
    var conversationViewVersion by remember { mutableStateOf(0L) }
    var recentConversations by remember { mutableStateOf(initialSession.recent) }
    var showConversationList by remember { mutableStateOf(false) }
    var connection by remember { mutableStateOf(ConnectionStatus("실시간 연결 중…", ConnectionTone.Pending)) }
    var refreshConnection by remember { mutableStateOf(0) }
    var canRetryNow by remember { mutableStateOf(false) }
    var approvalsSynced by remember { mutableStateOf(false) }
    var pendingApprovals by remember { mutableStateOf(emptyMap<String, ApprovalDto>()) }
    var decidingIds by remember { mutableStateOf(emptySet<String>()) }
    var taskStatus by remember { mutableStateOf<String?>(null) }
    var toolProgress by remember { mutableStateOf<ToolProgress?>(null) }
    var sending by remember { mutableStateOf(false) }
    var nextLocalId by remember { mutableStateOf(0L) }
    var failedDraft by remember { mutableStateOf<FailedChatDraft?>(null) }
    var now by remember { mutableStateOf(Instant.now()) }

    val voiceInput = remember { VoiceInput(context) }
    val voiceOutput = remember { VoiceOutput(context) }
    val canListen = remember { voiceInput.available }
    // 말로 물은 태스크. 그 답만 소리로 읽는다.
    var spokenTask by remember { mutableStateOf<String?>(null) }
    var completedWhileSending by remember { mutableStateOf<ChatCompletedData?>(null) }

    var followLatest by remember { mutableStateOf(true) }
    LaunchedEffect(listState) {
        snapshotFlow { listState.isScrollInProgress }.collect { scrolling ->
            // requestScrollToItem does not start a scroll mutation. An active gesture or fling wins.
            if (!scrolling && listState.layoutInfo.totalItemsCount > 0 && pendingApprovals.isEmpty()) {
                followLatest = !listState.canScrollForward
            }
        }
    }
    val lastBubble = bubbles.lastOrNull()
    val approvalCount = pendingApprovals.size
    val tailIndex = approvalCount + bubbles.lastIndex
    LaunchedEffect(listState, lastBubble, tailIndex, followLatest) {
        snapshotFlow { listState.layoutInfo.viewportSize.height }.collect { height ->
            if (height > 0 && lastBubble != null && followLatest && !listState.isScrollInProgress) {
                listState.requestScrollToItem(tailIndex, SCROLL_TO_END)
            }
        }
    }

    // Show new approvals as soon as the user's gesture finishes. Keep an anchor for the chat below.
    var shownApprovals by remember { mutableStateOf(emptySet<String>()) }
    var followBeforeApproval by remember { mutableStateOf(true) }
    var readingBeforeApproval by remember { mutableStateOf<Pair<Any, Int>?>(null) }
    LaunchedEffect(pendingApprovals.keys) {
        val arrived = (pendingApprovals.keys - shownApprovals).isNotEmpty()
        val settled = shownApprovals.isNotEmpty() && pendingApprovals.isEmpty()
        if (arrived && shownApprovals.isEmpty()) {
            followBeforeApproval = followLatest
            readingBeforeApproval = null
        }
        shownApprovals = pendingApprovals.keys
        if (arrived) {
            followLatest = false
            snapshotFlow { listState.isScrollInProgress }.first { !it }
            if (readingBeforeApproval == null) {
                readingBeforeApproval = listState.layoutInfo.visibleItemsInfo
                    .firstOrNull { it.key.toString().startsWith("chat:") }
                    ?.let { it.key to it.offset }
            }
            listState.requestScrollToItem(0)
        } else if (settled) {
            // 카드가 아직 보일 때만 원래대로 따라간다. 사용자가 카드를 두고 지난 글을 읽는 중이면
            // 승인이 만료되거나 다른 기기에서 처리돼도 읽던 자리를 끌어내리지 않는다.
            val cardVisible = listState.firstVisibleItemIndex == 0 || !listState.canScrollForward
            if (resumeFollowing(followBeforeApproval, cardVisible)) {
                followLatest = true
            } else if (!followBeforeApproval && !listState.isScrollInProgress &&
                listState.firstVisibleItemIndex == 0
            ) {
                readingBeforeApproval?.let { (key, offset) ->
                    val index = bubbles.indexOfFirst { "chat:${it.id}" == key }
                    if (index >= 0) listState.requestScrollToItem(index, -offset)
                }
            }
            readingBeforeApproval = null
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

    fun persist(conversation: String?, recent: List<RecentConversation> = recentConversations) {
        conversationId = conversation
        recentConversations = recent
        sessionStore.save(conversation, recent)
    }

    /** 서버의 대화 기록을 불러와 현재 말풍선에 병합한다. 보던 대화가 바뀌었으면 결과를 버린다. */
    suspend fun syncHistory(target: String?) {
        if (target == null) return
        val page = try {
            apiClient.listMessages(target, limit = HISTORY_LIMIT)
        } catch (error: Exception) {
            if (error !is IOException && error !is IllegalArgumentException) throw error
            return
        }
        if (conversationId != target) return
        val merge = mergeServerHistory(bubbles, page.items)
        bubbles = merge.bubbles
        // 미확인으로 남은 초안이 서버 기록에서 확인되면 안내 행을 지운다.
        failedDraft?.let { draft -> if (draft.bubbleId in merge.confirmedLocalIds) failedDraft = null }
    }

    fun hush() {
        spokenTask = null
        voiceInput.cancel()
        voiceOutput.stop()
    }

    fun startNewConversation() {
        if (conversationId == null && bubbles.isEmpty() && failedDraft == null) return
        hush()
        conversationViewVersion++
        bubbles = emptyList()
        taskStatus = null
        toolProgress = null
        failedDraft = null
        followLatest = true
        persist(null)
    }

    fun openConversation(conversation: RecentConversation) {
        showConversationList = false
        if (conversation.id == conversationId) return
        hush()
        conversationViewVersion++
        bubbles = emptyList()
        taskStatus = null
        toolProgress = null
        failedDraft = null
        followLatest = true
        persist(
            conversation.id,
            rememberConversation(recentConversations, conversation.id, conversation.title, System.currentTimeMillis()),
        )
        scope.launch { syncHistory(conversation.id) }
    }

    fun upload(draft: DraftFile) {
        val uri = draft.uri ?: return
        fun update(change: (DraftFile) -> DraftFile) {
            drafts = drafts.map { if (it.key == draft.key) change(it) else it }
        }
        update { it.copy(problem = null) }
        scope.launch {
            val name = files.describe(uri).name
            update { it.copy(name = name) }
            try {
                val file = files.upload(uri)
                update { it.copy(uploaded = file) }
            } catch (problem: AttachmentProblem) {
                update { it.copy(problem = problem.message) }
            }
        }
    }

    fun attach(uris: List<Uri>) {
        val room = MAX_ATTACHMENTS - drafts.size
        if (uris.size > room) taskStatus = "파일은 한 번에 ${MAX_ATTACHMENTS}개까지 보낼 수 있습니다."
        val added = uris.take(room).map { DraftFile(nextLocalId++, it) }
        drafts = drafts + added
        added.forEach(::upload)
    }

    val pickPhotos = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(MAX_ATTACHMENTS)) { attach(it) }
    val pickFiles = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { attach(it) }
    val takePhoto = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { taken ->
        if (taken) attach(listOf(Uri.parse(cameraPhoto)))
    }

    /** 고르는 앱이 없는 기기에서도 채팅은 계속 쓸 수 있다. */
    fun choose(open: () -> Unit) {
        showAttach = false
        try {
            open()
        } catch (_: ActivityNotFoundException) {
            taskStatus = "이 기기에서 열 수 있는 앱이 없습니다."
        }
    }

    fun dispatchSend(
        bubbleId: String,
        text: String,
        attachments: List<FileDto>,
        clientMessageId: String,
        targetConversation: String?,
        spoken: Boolean,
    ) {
        sending = true
        completedWhileSending = null
        val targetView = conversationViewVersion
        scope.launch {
            try {
                val res = apiClient.sendMessage(text, targetConversation, clientMessageId, attachments.map { it.id }, spoken)
                val stillHere = conversationViewVersion == targetView && conversationId == targetConversation
                if (stillHere) {
                    // 서버가 발급한 사용자 메시지 id 로 맞춰야 히스토리 병합이 같은 메시지를 두 번 그리지 않는다.
                    bubbles = bubbles.map {
                        if (it.id == bubbleId) it.copy(id = res.messageId, deliveryIssue = null) else it
                    }
                    taskStatus = "태스크 ${res.taskId} 접수됨"
                    conversationId = res.conversationId
                    if (spoken) {
                        val early = completedWhileSending?.takeIf { it.taskId == res.taskId }
                        if (early == null) spokenTask = res.taskId else voiceOutput.speak(spokenText(early.text))
                    }
                }
                val title = text.ifBlank { attachments.first().name }
                val recent = rememberConversation(recentConversations, res.conversationId, title, System.currentTimeMillis())
                recentConversations = recent
                sessionStore.save(conversationId, recent)
                if (stillHere && targetConversation == null) {
                    // 새 대화의 첫 스트리밍 이벤트가 이 응답보다 먼저 도착해 버렸을 수 있다.
                    syncHistory(res.conversationId)
                }
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                if (conversationViewVersion != targetView || conversationId != targetConversation) return@launch
                // A lost response is not proof the server missed the message. Never replay it here.
                val issue = if (error is RuntimeHttpException && error.chatExplicitlyRejected) {
                    ChatDeliveryIssue.Rejected
                } else {
                    ChatDeliveryIssue.Unconfirmed
                }
                bubbles = bubbles.map { if (it.id == bubbleId) it.copy(deliveryIssue = issue) else it }
                failedDraft = FailedChatDraft(text, issue, bubbleId, clientMessageId, attachments, spoken)
            } finally {
                sending = false
            }
        }
    }

    fun send(spoken: Boolean = false) {
        val text = input.trim()
        val attachments = drafts.mapNotNull { it.uploaded }
        if ((text.isEmpty() && attachments.isEmpty()) || attachments.size < drafts.size || sending) return
        hush()
        input = ""
        drafts = emptyList()
        val bubbleId = "u-${nextLocalId++}"
        bubbles = bubbles + ChatBubble(bubbleId, true, text, attachments = attachments)
        followLatest = true
        dispatchSend(bubbleId, text, attachments, newClientMessageId(), conversationId, spoken)
    }

    /** 실패한 초안을 사용자가 직접 다시 보낸다. 자동 재전송은 없다. */
    fun retryFailedDraft() {
        val draft = failedDraft ?: return
        if (sending) return
        failedDraft = null
        bubbles = bubbles.map { if (it.id == draft.bubbleId) it.copy(deliveryIssue = null) else it }
        followLatest = true
        dispatchSend(draft.bubbleId, draft.text, draft.attachments, draft.clientMessageId, conversationId, draft.spoken)
    }

    SideEffect {
        voiceInput.onHeard = { heard ->
            input = heard
            // 파일을 아직 올리는 중이면 글만 남겨 두고 직접 보내게 한다.
            send(spoken = true)
        }
        voiceInput.onProblem = { message, heard ->
            if (heard.isNotBlank()) input = heard
            taskStatus = message
        }
        voiceOutput.onProblem = { taskStatus = it }
    }
    DisposableEffect(Unit) {
        onDispose {
            voiceInput.cancel()
            voiceOutput.release()
        }
    }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    DisposableEffect(lifecycle) {
        // 화면을 떠난 동안에는 듣지 않는다.
        val observer = LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_STOP) voiceInput.cancel() }
        lifecycle.addObserver(observer)
        onDispose { lifecycle.removeObserver(observer) }
    }
    fun listen() {
        voiceOutput.stop()
        voiceInput.start()
    }
    val askMicrophone = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) listen() else taskStatus = "말로 입력하려면 휴대폰 설정에서 마이크 사용을 허용해 주세요."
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
                    toolProgress = null
                    connection = ConnectionStatus("연결 끊김 · ${update.delayMillis / 1_000}초 후 재연결", ConnectionTone.Pending)
                    return@collect
                }
                ChatConnectionEvent.Unavailable -> {
                    approvalsSynced = false
                    canRetryNow = true
                    toolProgress = null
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
                    // 첫 연결과 재연결 모두, 저장된 대화의 서버 기록을 다시 맞춘다.
                    syncHistory(conversationId)
                }
                "chat.accepted" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ChatAcceptedData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            // 새 대화의 id 는 전송 응답에서만 받는다. 다른 기기가 시작한 대화일 수도 있다.
                            if (isCurrentConversation(conversationId, d.conversationId)) {
                                taskStatus = "태스크 ${d.taskId} 실행 중…"
                            }
                        }
                }
                "tool.started" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ToolStartedData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            if (isCurrentConversation(conversationId, d.conversationId)) {
                                toolProgress = ToolProgress(d.toolName, d.text)
                            }
                        }
                }
                "chat.delta" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ChatDeltaData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            if (isCurrentConversation(conversationId, d.conversationId)) {
                                // 답이 나오기 시작하면 진행 줄은 할 일이 끝났다.
                                toolProgress = null
                                bubbles = if (d.replace) {
                                    finalizeBubble(bubbles, d.messageId, d.delta)
                                } else {
                                    applyDelta(bubbles, d.messageId, d.delta)
                                }
                            }
                        }
                }
                "chat.completed" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ChatCompletedData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            if (sending) completedWhileSending = d
                            if (isCurrentConversation(conversationId, d.conversationId)) {
                                bubbles = finalizeBubble(bubbles, d.messageId, d.text, d.attachments)
                                taskStatus = "답변 수신됨"
                                toolProgress = null
                            }
                            if (d.taskId == spokenTask) {
                                spokenTask = null
                                voiceOutput.speak(spokenText(d.text))
                            }
                        }
                }
                "task.updated" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<TaskEventData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            if (d.task.conversationId == null || d.task.conversationId == conversationId) {
                                // 실패·취소로 끝나면 chat.completed 가 오지 않는다. 진행 줄을 남기지 않는다.
                                if (d.task.status == "completed" || d.task.status == "failed" || d.task.status == "canceled") {
                                    toolProgress = null
                                }
                                taskStatus = when (d.task.status) {
                                    "completed" -> "답변 수신됨"
                                    "failed" -> "태스크를 마치지 못했습니다."
                                    "canceled" -> "태스크가 취소되었습니다."
                                    "waiting_approval" -> "승인을 기다리는 중입니다."
                                    "queued" -> "태스크 대기 중…"
                                    else -> "태스크 실행 중…"
                                }
                            }
                            if (d.task.id == spokenTask && d.task.status == "failed") {
                                spokenTask = null
                                voiceOutput.speak("답을 끝내지 못했습니다. 화면을 확인해 주세요.")
                            }
                        }
                }
                "approval.requested" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ApprovalEventData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            pendingApprovals = pendingApprovals + (d.approval.id to d.approval)
                            // 승인은 화면을 보고 손으로만 한다.
                            if (d.approval.taskId == spokenTask) {
                                voiceOutput.speak("승인이 필요합니다. 화면에서 내용을 확인해 주세요.")
                            }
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

    Column(modifier.fillMaxSize()) {
        ChatTopBar(
            connected = connection.tone == ConnectionTone.Connected,
            onOpenSettings = onOpenSettings,
            onNewConversation = { startNewConversation() },
            onOpenConversations = { showConversationList = true },
        )
        ConnectionStatusLine(connection, canRetryNow) {
            canRetryNow = false
            refreshConnection++
        }

        // 승인 카드와 메시지를 함께 스크롤하고 승인 ID 별로 갱신한다.
        if (conversationId == null && bubbles.isEmpty() && pendingApprovals.isEmpty()) {
            Box(
                modifier = Modifier.weight(1f).fillMaxWidth().padding(horizontal = 24.dp),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    text = "메시지를 입력해 대화를 시작하세요.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                )
            }
        } else LazyColumn(
            state = listState,
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth(),
            contentPadding = PaddingValues(start = 20.dp, end = 20.dp, top = 6.dp, bottom = 10.dp),
        ) {
            itemsIndexed(pendingApprovals.values.toList(), key = { _, it -> "approval:${it.id}" }, contentType = { _, _ -> "approval" }) { index, approval ->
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
            items(bubbles, key = { "chat:${it.id}" }, contentType = { it.fromUser }) { bubble ->
                BubbleRow(bubble, files) { taskStatus = it }
            }
        }

        toolProgress?.let { progress ->
            Text(
                text = "지금 ${progress.label}",
                modifier = Modifier.padding(start = 22.dp, end = 22.dp, top = 4.dp),
                style = MaterialTheme.typography.bodySmall,
                color = LocalOpenPickleColors.current.inkTertiary,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        }
        if (toolProgress == null) taskStatus?.let { status ->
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
                canRetry = !sending,
                onRetry = { retryFailedDraft() },
                onDismiss = { failedDraft = null },
            )
        }

        if (voiceOutput.speaking) ReadingRow(onStop = voiceOutput::stop)

        val listening = voiceInput.listening
        if (listening != null) {
            ListeningBar(listening, onCancel = voiceInput::cancel, onFinish = voiceInput::finish)
        } else Composer(
            value = input,
            onValueChange = { input = it },
            sending = sending,
            canSend = (input.isNotBlank() || drafts.isNotEmpty()) && drafts.all { it.uploaded != null } && !sending,
            onSend = { send() },
            onAttach = { showAttach = true },
            onSpeak = if (!canListen) null else ({
                if (context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) listen()
                else askMicrophone.launch(Manifest.permission.RECORD_AUDIO)
            }),
            drafts = if (drafts.isEmpty()) null else ({
                DraftStrip(drafts, files, onRemove = { drafts = drafts - it }, onRetry = { upload(it) })
            }),
        )
    }

    if (showAttach) {
        AttachSheet(
            onPhotos = { choose { pickPhotos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) } },
            onCamera = {
                choose {
                    val photo = files.newCameraPhoto()
                    cameraPhoto = photo.toString()
                    takePhoto.launch(photo)
                }
            },
            onFiles = { choose { pickFiles.launch(arrayOf("*/*")) } },
            onDismiss = { showAttach = false },
        )
    }

    if (showConversationList) {
        ConversationListDialog(
            recent = recentConversations,
            currentConversationId = conversationId,
            onSelect = { openConversation(it) },
            onDismiss = { showConversationList = false },
        )
    }
}

/** 마지막 항목보다 큰 값을 주면 LazyColumn 이 목록 끝에서 멈춘다. */
private const val SCROLL_TO_END = 1_000_000
