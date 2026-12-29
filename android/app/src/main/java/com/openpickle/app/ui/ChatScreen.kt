package com.openpickle.app.ui

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.pm.PackageManager
import android.net.Uri
import android.os.SystemClock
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
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.LifecycleStartEffect
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.AttachmentProblem
import com.openpickle.app.data.ChatConnectionEvent
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.LoginClient
import com.openpickle.app.data.MAX_ATTACHMENTS
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.data.RuntimeApiClient.ApprovalEventData
import com.openpickle.app.data.RuntimeApiClient.ChatAcceptedData
import com.openpickle.app.data.RuntimeApiClient.ChatCompletedData
import com.openpickle.app.data.RuntimeApiClient.ChatDeltaData
import com.openpickle.app.data.RuntimeApiClient.ChatMergedData
import com.openpickle.app.data.RuntimeApiClient.ConversationDeletedData
import com.openpickle.app.data.RuntimeApiClient.ErrorEventData
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.data.isScenes
import com.openpickle.app.data.RuntimeApiClient.TaskDto
import com.openpickle.app.data.RuntimeApiClient.TaskEventData
import com.openpickle.app.data.RuntimeApiClient.ToolStartedData
import com.openpickle.app.data.RuntimeHttpException
import com.openpickle.app.data.newClientMessageId
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.io.IOException
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.Job
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.decodeFromJsonElement

/** 최근 글과 앞의 글을 한 번에 불러오는 수. */
private const val HISTORY_PAGE = 50

/** 맨 위까지 이만큼 남으면 앞의 글을 미리 불러온다. */
private const val PRELOAD_ROWS = 5

private val ENDED = setOf("completed", "failed", "canceled")

/** 태스크의 상태를 읽지 못했을 때 다시 묻는 횟수와 그 사이. */
private const val TASK_RETRIES = 2
private const val TASK_RETRY_MILLIS = 3_000L

/** 찾아간 글을 칠해 두는 시간. */
private const val FOUND_MILLIS = 2_000L

private const val FOUND_FAILED = "그 자리를 불러오지 못했습니다. 연결을 확인하세요."

/** 알림이 가리키는 답을 찾으려고 앞의 글을 더 불러오는 횟수. */
private const val SEEK_PAGES = 4

/**
 * 하나뿐인 채팅과 승인 카드 화면 (docs/DESIGN.md v3). 표시 요소는 ChatComponents.kt 에 있다.
 *
 * - 메시지 전송: REST POST /api/v1/chat/messages (202) 후 WS 로 chat.delta 수신.
 *   매 전송에 UUID `client_message_id` 를 붙이고(재시도는 같은 값), 실패한 초안은 따로 안내하며 입력은 잠그지 않는다.
 * - 채팅은 서버에 하나뿐이다. id 는 `GET /api/v1/conversations/main` 에서 받고 이 기기에 저장하지 않는다.
 * - 첫 연결·재연결(`session.ready`)과 앱으로 돌아올 때 최근 글을 다시 읽고, 위로 올리면 앞의 글을 이어 읽는다.
 * - 보내자마자 비서의 말풍선이 생겨 답이 나올 때까지 진행을 알린다. 태스크마다 하나다(LiveAnswer.kt).
 * - 뒤에서 도는 일의 `chat.delta` 등은 다른 conversation_id 로 오므로 버리고, 맡긴 일은 지금 하는 일만 한 줄로 보인다.
 *   승인 요청은 어디서 와도 보인다.
 * - 답과 맡긴 일은 그 말풍선에서 멈춘다(POST /api/v1/tasks/{id}/cancel).
 * - 고위험 작업: approval.requested 이벤트가 오면 승인 카드가 뜨고,
 *   [승인] / [거절] 터치가 POST /api/v1/approvals/{id}/decision 으로 전달된다.
 * - [openTask] 는 알림을 눌러 보려는 답의 태스크 id 다. 찾아 보여 준 뒤 [onTaskOpened] 를 부른다.
 * - [openApproval] 은 알림을 눌러 보려는 승인의 id 다. 그 카드를 보여 준 뒤 [onApprovalOpened] 를 부른다.
 * - [openHandover] 는 알림을 눌러 열려는 넘겨받기의 id 다. 연 뒤 [onHandoverOpened] 를 부른다.
 * - [openLogin] 은 알림을 눌러 열려는 로그인 카드의 id 다. 연 뒤 [onLoginOpened] 를 부른다.
 * - [openMessage] 는 맡긴 일 목록에서 고른 결과의 글 id 다. 찾은 글처럼 가서 칠해 둔 뒤 [onMessageOpened] 를 부른다.
 */
@Composable
internal fun ChatScreen(
    apiClient: RuntimeApiClient,
    handoverClient: HandoverClient,
    onOpenSettings: () -> Unit,
    modifier: Modifier = Modifier,
    openTask: String? = null,
    onTaskOpened: () -> Unit = {},
    openApproval: String? = null,
    onApprovalOpened: () -> Unit = {},
    openHandover: String? = null,
    onHandoverOpened: () -> Unit = {},
    openLogin: String? = null,
    onLoginOpened: () -> Unit = {},
    openMessage: String? = null,
    onMessageOpened: () -> Unit = {},
    onCovered: (covered: Boolean, openCards: Set<String>) -> Unit = { _, _ -> },
) {
    val scope = rememberCoroutineScope()
    val json = remember { Json { ignoreUnknownKeys = true } }
    val listState = rememberLazyListState()

    val context = LocalContext.current
    val files = remember(apiClient) { AttachmentFiles(context, apiClient) }
    LaunchedEffect(files) { files.clearOld() }

    var bubbles by remember { mutableStateOf(listOf<ChatBubble>()) }
    // 카메라를 쓰는 동안 앱이 꺼져도 쓰던 글과 고른 파일을 남긴다.
    var input by rememberSaveable { mutableStateOf("") }
    var replyingTo by rememberSaveable(stateSaver = QuoteSaver) { mutableStateOf(null) }
    var drafts by rememberSaveable(stateSaver = DraftFilesSaver) { mutableStateOf(emptyList()) }
    /** 고른 파일을 올리는 일. 그 파일을 빼면 그만둔다. */
    val uploads = remember { mutableMapOf<Long, Job>() }
    var cameraPhoto by rememberSaveable { mutableStateOf("") }
    var showAttach by remember { mutableStateOf(false) }
    // 가로로 돌려 보아도 닫히지 않는다.
    var viewing by rememberSaveable(stateSaver = FileSaver) { mutableStateOf(null) }
    var conversationId by remember { mutableStateOf<String?>(null) }
    var chatChangedAt by remember { mutableStateOf<Instant?>(null) }
    val uptime: () -> Long = SystemClock::elapsedRealtime
    val serverClock = remember { ServerClock(uptime) }
    val readingHistory = remember { Mutex() }
    var historyLoaded by remember { mutableStateOf(false) }
    var historyProblem by remember { mutableStateOf<HistoryProblem?>(null) }
    val readMark = remember { ReadMark() }
    var olderCursor by remember { mutableStateOf<String?>(null) }
    var olderFailed by remember { mutableStateOf(false) }
    // 찾은 옛 글과 최근 글 사이의 아직 읽지 않은 곳 (SkippedHistory.kt).
    var skipped by remember { mutableStateOf<SkippedHistory?>(null) }
    var skippedFailed by remember { mutableStateOf(false) }
    var finding by rememberSaveable { mutableStateOf(false) }
    var findText by rememberSaveable { mutableStateOf("") }
    // 찾아가서 잠깐 칠해 둔 글.
    var foundId by remember { mutableStateOf<String?>(null) }
    // 이 채팅에서 물어 도는 일. 뒤에서 도는 일과 구분한다.
    val chatTasks = remember { mutableSetOf<String>() }
    var online by remember { mutableStateOf(false) }
    var connection by remember { mutableStateOf(ConnectionStatus("실시간 연결 중…", ConnectionTone.Pending)) }
    var refreshConnection by remember { mutableStateOf(0) }
    var canRetryNow by remember { mutableStateOf(false) }
    var approvalsSynced by remember { mutableStateOf(false) }
    var pendingApprovals by remember { mutableStateOf(emptyMap<String, ApprovalDto>()) }
    // 앱을 열고 처음 읽은 목록에 있던 승인. 그 뒤에 뜬 카드는 잠깐 터치를 받지 않는다.
    var waitingAtOpen by remember { mutableStateOf<Set<String>?>(null) }
    var approvalEvents by remember { mutableStateOf(0) }
    var decidingIds by remember { mutableStateOf(emptySet<String>()) }
    // 됐는지 모르게 끝난 일 (UnsureActions.kt).
    var unsure by remember { mutableStateOf(emptyMap<String, ApprovalDto>()) }
    var unsureEvents by remember { mutableStateOf(0) }
    var tellingIds by remember { mutableStateOf(emptySet<String>()) }
    /** 태스크의 상태를 읽는 사이 이벤트가 왔는지 본다. */
    var taskEvents by remember { mutableStateOf(0) }
    // 파일, 마이크, 승인 기록처럼 답의 진행이 아닌 안내. 진행은 비서의 말풍선에 보인다.
    var notice by remember { mutableStateOf<String?>(null) }
    val handovers = rememberBrowserHandovers(handoverClient) { notice = it }
    val loginClient = remember(handoverClient) { LoginClient(handoverClient.settings) }
    val logins = rememberLoginCards(loginClient, onStatus = { notice = it }, onDirect = handovers::openNext)
    /** 폰을 돌리기 전에 열어 보던 카드나 알림으로 열려는 카드를 아직 열지 못했다. */
    var reopening by remember {
        mutableStateOf(handovers.opening || logins.opening || openHandover != null || openLogin != null)
    }
    var sending by remember { mutableStateOf(false) }
    var nextLocalId by remember { mutableStateOf(0L) }
    var failedDraft by remember { mutableStateOf<FailedChatDraft?>(null) }
    var now by remember { mutableStateOf(Instant.now()) }

    val voiceInput = remember { VoiceInput(context) }
    val inputFocus = remember { FocusRequester() }
    var editDictated by remember { mutableStateOf(false) }
    val endedTasks = remember { mutableSetOf<String>() }
    // 연결된 횟수. 보내는 사이 바뀌었으면 그 말의 이벤트를 놓쳤을 수 있다.
    var sessions by remember { mutableStateOf(0) }

    var followLatest by remember { mutableStateOf(true) }
    // 승인 목록보다 먼저 보인 답. 늦게 온 카드가 목록을 데려가면 이 답으로 되돌린다. 사용자가 다른 데로 가면 비운다.
    var returnTo by remember { mutableStateOf<ChatBubble?>(null) }
    // 마지막으로 보낼 때 나오던 답. 그 답이 맨 끝인 동안에는 맨 아래 대신 보낸 글을 보인다.
    var answerWhenSent by remember { mutableStateOf<String?>(null) }
    // 알림으로 간 답의 끝이 가려 따라가지 않고 있는지. 사용자가 다른 데로 가면 잊는다.
    var cutAnswer by remember { mutableStateOf(false) }
    val approvalInView = remember { ApprovalInView() }
    // 목록에 이미 보인 카드.
    var shownApprovals by remember { mutableStateOf(emptySet<String>()) }
    LaunchedEffect(listState) {
        snapshotFlow { listState.isScrollInProgress }.collect { scrolling ->
            // requestScrollToItem does not start a scroll mutation. An active gesture or fling wins.
            if (scrolling) {
                cutAnswer = false
                answerWhenSent = null
            } else if (listState.layoutInfo.totalItemsCount > 0) {
                followLatest = pendingApprovals.isEmpty() && !listState.canScrollForward
            }
        }
    }
    // 말풍선 안의 밀리는 목록(지금까지 한 일)에서 시작한 끌기는, 남은 만큼 채팅을 옮기지만 isScrollInProgress 를 바꾸지 않는다.
    val dragged = remember(listState) {
        object : NestedScrollConnection {
            var before = 0 to 0
            fun place() = listState.firstVisibleItemIndex to listState.firstVisibleItemScrollOffset

            override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset {
                before = place()
                return Offset.Zero
            }

            override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource): Offset {
                // 표를 옆으로 밀거나 한 일만 움직인 것은 채팅을 옮긴 것이 아니다.
                if (place() != before && !listState.isScrollInProgress) {
                    returnTo = null
                    cutAnswer = false
                    answerWhenSent = null
                    followLatest = pendingApprovals.isEmpty() && !listState.canScrollForward
                }
                return Offset.Zero
            }
        }
    }
    val rows = remember(bubbles, skipped, olderCursor == null) {
        chatRows(bubbles, skippedAfter = skipped?.after, hasOlder = olderCursor != null)
    }
    val quotes = remember(bubbles) { quotes(bubbles) }
    val unsureByTask = remember(unsure) { unsure.values.groupBy { it.taskId } }
    val currentRows by rememberUpdatedState(rows)
    val listedBubbles by rememberUpdatedState(bubbles)
    val tailIndex = (if (olderCursor == null) 0 else 1) + rows.size + pendingApprovals.size - 1

    /** 목록에서 몇 번째 줄인지. 앞의 글을 불러오는 줄, 글과 날짜, 승인 카드 순서다. */
    fun rowIndex(key: String): Int {
        val head = if (olderCursor == null) 0 else 1
        val row = currentRows.indexOfFirst { it.key == key }
        if (row >= 0) return head + row
        val card = pendingApprovals.keys.indexOfFirst { "$APPROVAL_KEY$it" == key }
        return if (card >= 0) head + currentRows.size + card else -1
    }

    /** 이 승인의 카드로 간다. 버튼까지 보일 때까지 옮긴다(ApprovalScroll.kt). */
    fun showCard(id: String) {
        val key = "$APPROVAL_KEY$id"
        val index = rowIndex(key)
        approvalInView.want(key, listState.layoutInfo)
        if (index >= 0) listState.requestScrollToItem(index)
    }

    fun goTo(messageId: String) {
        fun index() = bubbles.firstOrNull { it.id == messageId }?.let { rowIndex(it.rowKey) } ?: -1
        val index = index()
        if (index < 0) return
        approvalInView.leave()
        scope.launch {
            listState.animateScrollToItem(index)
            // 옮기는 사이 앞의 글이 붙었으면 그 번호는 이제 다른 글이다. 목록을 다시 그린 뒤에 확인한다.
            withFrameNanos { }
            val now = index()
            if (now >= 0 && now != index) listState.scrollToItem(now)
        }
    }

    fun replyTo(bubble: ChatBubble) {
        replyingTo = quoteOf(bubble)
        // 입력 칸으로 옮기면 골라 둔 글도 풀린다.
        runCatching { inputFocus.requestFocus() }
    }

    // 화면을 그리기 전에 불러, 목록이 바뀌어도 읽던 글과 승인 버튼이 움직이지 않게 한다.
    val listed = remember(rows, olderCursor == null, unsure) { Any() }
    val drawn = remember { arrayOf(listed) }
    // 알림을 눌러 옮겨 가는 답의 줄. 그려지기 전에 글이 또 바뀌면, 보던 줄로 되돌아가지 않고 이 줄로 간다.
    val goingTo = remember { arrayOf<String?>(null) }
    SideEffect {
        if (drawn[0] !== listed && !followLatest) {
            val visible = listState.layoutInfo.visibleItemsInfo.map { VisibleRow(it.key.toString(), it.offset) }
            // 옮겨 가는 카드도 아직 그려지지 않았으면 번호로만 적혀 있다. 글이 붙으면 그 번호는 다른 글이다.
            val card = approvalInView.wanted.takeUnless { listState.isScrollInProgress }
            val row = goingTo[0]?.let { VisibleRow(it, 0) }
                ?: rowToHold(visible, listState.isScrollInProgress)
                ?: card?.let { VisibleRow(it, 0) }
            row?.let {
                val index = rowIndex(row.key)
                if (index >= 0) listState.requestScrollToItem(index, -row.offset)
            }
        }
        drawn[0] = listed
    }
    LaunchedEffect(listState, bubbles, unsure, tailIndex, followLatest, answerWhenSent) {
        snapshotFlow { listState.layoutInfo.viewportSize.height }.collect { height ->
            if (height > 0 && bubbles.isNotEmpty() && followLatest && !listState.isScrollInProgress) {
                val sent = sentAbove(bubbles, answerWhenSent, pendingApprovals.isNotEmpty())
                    ?.let { rowIndex(it.rowKey) } ?: -1
                if (sent < 0) {
                    listState.requestScrollToItem(tailIndex, SCROLL_TO_END)
                } else {
                    // 아래에 남은 글이 화면보다 짧으면 목록이 맨 아래까지만 옮겨 둘 다 보인다.
                    approvalInView.leave()
                    listState.requestScrollToItem(sent)
                    // 승인 카드가 있으면 한 번만 옮긴다. 그 뒤에는 누르려던 버튼이 움직이지 않게 카드를 붙든다.
                    if (holdAfterSending(pendingApprovals.keys, shownApprovals)) followLatest = false
                }
            }
        }
    }

    // 알림으로 간 답의 끝이 가려 있다가, 위의 상태 줄이나 키보드가 사라져 끝까지 보이면 그때부터 따라간다.
    LaunchedEffect(listState) {
        var before = 0
        snapshotFlow { listState.layoutInfo.viewportSize.height }.collect { height ->
            val whole = !listState.isScrollInProgress && !listState.canScrollForward
            if (cutAnswer && before in 1 until height && whole && pendingApprovals.isEmpty()) followLatest = true
            before = height
        }
    }

    // Show new approvals as soon as the user's gesture finishes. Keep an anchor for the chat above.
    var followBeforeApproval by remember { mutableStateOf(true) }
    var readingBeforeApproval by remember { mutableStateOf<Pair<String, Int>?>(null) }
    // 카드가 사라진 뒤에도 사라지기 직전에 보고 있었는지 알 수 있게, 카드가 있는 동안만 고친다.
    var cardVisible by remember { mutableStateOf(false) }
    LaunchedEffect(listState) {
        snapshotFlow {
            pendingApprovals.isNotEmpty() to
                listState.layoutInfo.visibleItemsInfo.any { it.key.toString().startsWith(APPROVAL_KEY) }
        }.collect { (pending, visible) -> if (pending) cardVisible = visible }
    }
    LaunchedEffect(listState) { listState.keepApprovalInView(approvalInView) { rowIndex(it) } }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    LaunchedEffect(pendingApprovals.keys, openApproval) {
        // 앱이 뒤에 있으면 목록이 그려지지 않아 카드로 옮겨도 남지 않는다. 그사이 온 카드는 앱을 열 때 한꺼번에 본다.
        lifecycle.currentStateFlow.first { it.isAtLeast(Lifecycle.State.STARTED) }
        val before = shownApprovals
        val tapped = openApproval?.takeIf { it in pendingApprovals }
        val arrived = tapped != null || (pendingApprovals.keys - before).isNotEmpty()
        val settled = before.isNotEmpty() && pendingApprovals.isEmpty()
        if (arrived && before.isEmpty()) {
            followBeforeApproval = followLatest
            readingBeforeApproval = null
        }
        shownApprovals = pendingApprovals.keys
        if (arrived) {
            followLatest = false
            snapshotFlow { listState.isScrollInProgress }.first { !it }
            val visible = listState.layoutInfo.visibleItemsInfo
            if (readingBeforeApproval == null) {
                readingBeforeApproval = visible.firstOrNull { it.key.toString().startsWith(CHAT_KEY) }
                    ?.let { it.key.toString() to it.offset }
            }
            // 이미 카드를 보고 있으면 그대로 둔다. 누르려던 버튼이 다른 카드의 버튼으로 바뀌면 안 된다.
            val seen = before.filter { it in pendingApprovals }.map { "$APPROVAL_KEY$it" }
            if (tapped != null || visible.none { it.key in seen }) (tapped ?: pendingApprovals.keys.firstOrNull())?.let(::showCard)
            if (tapped != null) onApprovalOpened()
        } else if (settled) {
            // 카드를 보고 있을 때만 원래대로 따라간다. 사용자가 카드를 두고 지난 글을 읽는 중이면
            // 승인이 만료되거나 다른 기기에서 처리돼도 읽던 자리를 끌어내리지 않는다.
            if (resumeFollowing(followBeforeApproval, cardVisible)) {
                followLatest = true
            } else if (!followBeforeApproval && cardVisible && !listState.isScrollInProgress) {
                readingBeforeApproval?.let { (key, offset) ->
                    val index = rowIndex(key)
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

    suspend fun openChat(): String = conversationId ?: apiClient.mainConversation().let {
        chatChangedAt = serverTime(it.updatedAt)
        conversationId = it.id
        it.id
    }

    /** 최근 글을 다시 읽어 합친다. 못 본 사이 글이 많이 쌓였으면 여기서부터 앞으로 다시 이어 읽는다. */
    suspend fun syncHistory() = readingHistory.withLock {
        readMark.lose(bubbles)
        try {
            val page = apiClient.latestMessages(openChat(), HISTORY_PAGE)
            // 서버의 글이 이것뿐이면, 그보다 앞의 글은 그사이 지운 것이다.
            val gap = page.nextCursor == null || hasGap(readMark.until, page.items)
            val shown = if (page.items.isEmpty()) dropDeleted(bubbles, readMark.until) else bubbles
            val merge = mergeServerHistory(shown, page.items, gap)
            bubbles = merge.bubbles
            if (gap) {
                olderCursor = page.nextCursor
                olderFailed = false
                skipped = null
            }
            // 미확인으로 남은 초안이 서버 기록에서 확인되면 안내 행을 지운다.
            failedDraft?.let { draft -> if (draft.bubbleId in merge.confirmedLocalIds) failedDraft = null }
            readMark.catchUp(bubbles, online)
            historyLoaded = true
            historyProblem = null
        } catch (error: Exception) {
            if (error !is IOException && error !is IllegalArgumentException) throw error
            historyProblem = historyProblem(error, chatOpened = conversationId != null)
        }
    }

    /** 앞의 글을 한 번 더 불러온다. */
    suspend fun loadOlder() = readingHistory.withLock {
        val cursor = olderCursor ?: return@withLock
        olderFailed = false
        try {
            val page = apiClient.listMessages(openChat(), HISTORY_PAGE, cursor)
            bubbles = prependHistory(bubbles, page.items)
            olderCursor = page.nextCursor
        } catch (error: Exception) {
            if (error !is IOException && error !is IllegalArgumentException) throw error
            olderFailed = true
        }
    }

    // 툴 기록만 있어 보일 글이 없는 쪽이면 이어서 더 불러온다.
    LaunchedEffect(olderCursor, olderFailed) {
        if (olderCursor == null || olderFailed) return@LaunchedEffect
        snapshotFlow {
            listState.layoutInfo.totalItemsCount > 0 && listState.firstVisibleItemIndex < PRELOAD_ROWS &&
                (!followLatest || listState.isScrollInProgress || !listState.canScrollForward)
        }.first { it }
        loadOlder()
    }

    LaunchedEffect(skipped, skippedFailed) {
        if (skipped == null || skippedFailed) return@LaunchedEffect
        val fromAbove = snapshotFlow {
            val visible = listState.layoutInfo.visibleItemsInfo
            if (visible.isEmpty()) null
            else nearSkipped(visible.first().index, visible.last().index, rowIndex(ChatRow.Skipped.key), PRELOAD_ROWS)
        }.first { it != null }!!
        readingHistory.withLock {
            val gap = skipped ?: return@withLock
            try {
                val page = if (fromAbove) apiClient.messagesFrom(openChat(), gap.newer, HISTORY_PAGE)
                else apiClient.listMessages(openChat(), HISTORY_PAGE, gap.older)
                val (filled, rest) = fillSkipped(bubbles, gap, page, fromAbove)
                bubbles = filled
                skipped = rest
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                skippedFailed = true
            }
        }
    }

    /** 글이 그려진 뒤의 줄 번호. 먼저 옮기면 그 글을 그릴 때 목록이 읽던 자리로 되돌아간다. */
    suspend fun drawnIndex(bubble: ChatBubble): Int = snapshotFlow {
        if (listedBubbles == bubbles) rowIndex(bubble.rowKey) else -1
    }.first { it >= 0 }

    /**
     * 찾은 글로 가서 잠깐 칠해 둔다. 아직 불러오지 않은 옛 글이면 그 자리부터 불러온다. 가지 못했으면 까닭을 돌려준다.
     * 그사이 승인, 직접 확인, 로그인할 일이 오면 가지 않고 찾기만 닫는다. 옛 글로 옮기면 그 카드가 온 것을 알 수 없다.
     */
    suspend fun openFound(place: FoundPlace): String? {
        fun asked() = pendingApprovals.keys + handovers.waiting.map { it.id } + logins.waiting.map { it.id }
        val before = asked()
        // 최근 글부터 맞춘다. 나중에 맞추면 못 본 글이 많을 때 찾아간 옛 글이 목록에서 빠진다.
        if (!readMark.caughtUp) {
            syncHistory()
            if (historyProblem != null) return FOUND_FAILED
        }
        val target = try {
            readingHistory.withLock {
                if (bubbles.any { it.id == place.messageId }) return@withLock place.messageId
                var page = if (place.messageId != null) apiClient.messagesFrom(openChat(), place.messageId, HISTORY_PAGE)
                else apiClient.messagesSince(openChat(), place.at, HISTORY_PAGE)
                // 툴 기록만 있어 보일 글이 없는 쪽이면 이어서 더 읽는다.
                while (page.items.toBubbles().isEmpty()) {
                    page = apiClient.messagesFrom(openChat(), page.newerCursor ?: return@withLock null, HISTORY_PAGE)
                }
                val past = openPast(bubbles, skipped, olderCursor, page)
                bubbles = past.bubbles
                skipped = past.skipped
                skippedFailed = false
                olderCursor = past.olderCursor
                olderFailed = false
                place.messageId ?: page.items.toBubbles().first().id
            }
        } catch (error: Exception) {
            if (error !is IOException && error !is IllegalArgumentException) throw error
            return FOUND_FAILED
        }
        val bubble = bubbles.firstOrNull { it.id == target } ?: return "그날부터 지금까지 나눈 글이 없습니다."
        val following = followLatest
        followLatest = false
        val index = drawnIndex(bubble)
        if (!before.containsAll(asked())) {
            followLatest = following && pendingApprovals.isEmpty()
            finding = false
            return null
        }
        // 날짜로 갔으면 그 글 위의 날짜부터 보인다.
        val day = if (place.messageId == null) rowIndex("$DAY_KEY${bubble.id}") else -1
        approvalInView.leave()
        cutAnswer = false
        listState.scrollToItem(if (day < 0) index else day)
        followLatest = pendingApprovals.isEmpty() && !listState.canScrollForward
        foundId = bubble.id
        finding = false
        return null
    }
    LaunchedEffect(foundId, finding) {
        if (foundId == null || finding) return@LaunchedEffect
        delay(FOUND_MILLIS)
        foundId = null
    }
    LaunchedEffect(openMessage) {
        if (openMessage == null) return@LaunchedEffect
        returnTo = null
        openFound(FoundPlace(openMessage, Instant.EPOCH))?.let { notice = it }
        onMessageOpened()
    }

    fun cardsSeen() = (approvalsSynced || canRetryNow) && shownApprovals == pendingApprovals.keys

    suspend fun goToAnswer(answer: ChatBubble) {
        val index = drawnIndex(answer)
        val hadCards = shownApprovals.isNotEmpty()
        followLatest = false
        approvalInView.leave()
        // 답이 그려질 때까지 붙든다. 앱을 막 열었으면 그리기 전에 글이 여러 번 바뀔 수 있다.
        val before = listState.layoutInfo
        goingTo[0] = answer.rowKey
        listState.requestScrollToItem(index)
        try {
            snapshotFlow { listState.layoutInfo }.first { it !== before }
        } finally {
            goingTo[0] = null
        }
        // 끝까지 보일 때만 따라간다. 긴 답을 따라가면 읽던 첫 줄에서 끝으로 옮겨 간다.
        val whole = listState.layoutInfo.run {
            visibleItemsInfo.any { it.key == currentRows.lastOrNull()?.key && it.offset + it.size <= viewportEndOffset - afterContentPadding }
        }
        followLatest = whole && shownApprovals.isEmpty()
        cutAnswer = !whole
        // 옮기는 사이 첫 카드가 왔으면 잠시 멈춘 값이 적혀 있다.
        if (whole || !hadCards) followBeforeApproval = whole
    }

    LaunchedEffect(returnTo) {
        val answer = returnTo ?: return@LaunchedEffect
        val moved = snapshotFlow { (listState.isScrollInProgress || finding) to cardsSeen() }
            .first { (moving, seen) -> moving || seen }.first
        if (!moved && pendingApprovals.isNotEmpty()) goToAnswer(answer)
        returnTo = null
    }

    LaunchedEffect(openTask, historyLoaded, online) {
        if (openTask == null || !historyLoaded || !online) return@LaunchedEffect
        fun answer() = bubbles.lastOrNull { !it.fromUser && it.taskId == openTask && !it.preparing }
        // 못 본 글부터 맞춘다. 답을 찾은 뒤에 맞추면 그 답이 빈 구간과 함께 목록에서 빠질 수 있다.
        syncHistory()
        if (!readMark.caughtUp) return@LaunchedEffect
        // 답이 찾아간 옛 글과 최근 글 사이에 있으면 최근 글에서 위로 찾는다.
        readingHistory.withLock {
            val gap = skipped
            if (gap != null && answer() == null) {
                bubbles = recentOnly(bubbles, gap)
                olderCursor = gap.older
                olderFailed = false
                skipped = null
            }
        }
        repeat(SEEK_PAGES) { if (answer() == null && olderCursor != null && !olderFailed) loadOlder() }
        answer()?.let { found ->
            val early = !cardsSeen()
            goToAnswer(found)
            if (early) returnTo = found
        }
        onTaskOpened()
    }

    /** 지난 안내를 지운다. 승인 카드가 남아 있으면 지우지 않아, 누르려던 버튼이 내려가지 않는다. */
    fun clearNotice() {
        if (pendingApprovals.isEmpty()) notice = null
    }

    fun taskError(taskId: String?, message: String?, at: Instant) = ChatBubble(
        id = "err-${nextLocalId++}",
        fromUser = false,
        text = message?.let { "[오류] $it" } ?: "답을 끝내지 못했습니다.",
        isError = true,
        createdAt = at,
        taskId = taskId,
    )

    /** 서버의 시각 [at] 부터 흐른 시간(밀리초). 서버의 시계를 아직 모르면 0 이다. */
    fun passed(at: Instant?): Long =
        at?.let { serverClock.now()?.toEpochMilli()?.minus(it.toEpochMilli()) }?.coerceAtLeast(0) ?: 0

    /** 태스크 하나의 상태를 말풍선에 옮긴다. 맡긴 일은 답이 아니므로 맡긴 자리에 따로 한 줄을 둔다. */
    fun showTask(task: TaskDto, at: Instant) {
        if (task.kind == "background") {
            val asked = serverTime(task.createdAt) ?: at
            bubbles = showJob(bubbles, task, uptime() - passed(asked), asked)
            return
        }
        chatTasks += task.id
        if (task.status in ENDED) endedTasks += task.id
        // 답이 끝났으면 "승인 기록됨 · 도구 실행 결과는 별도 확인" 같은 안내는 할 일이 끝났다.
        if (task.status == "completed" || task.status == "failed") clearNotice()
        bubbles = when (task.status) {
            "completed" -> dropLive(bubbles, task.id)
            "failed" -> failLive(bubbles, taskError(task.id, task.error, at))
            "canceled" -> stopLive(bubbles, task.id, at)
            "waiting_approval" -> updateLive(bubbles, task.id, uptime(), sending) { it.enter(LivePhase.Approval).catchUp(task.steps) }
            else -> updateLive(bubbles, task.id, uptime(), sending) { it.enter(LivePhase.Working).catchUp(task.steps) }
        }
    }

    /**
     * 끊긴 사이 놓친 태스크의 상태를 맞춘다. 앱을 새로 열었으면 답이 없는 최근 질문의 답이 아직 준비 중인지도 본다.
     * [jobs] 면 하고 있는 맡긴 일도 다시 보인다.
     * 읽지 못한 것은 [retries] 번까지 잠시 뒤 다시 묻는다. 그사이 다시 연결되면 그때 모두 새로 묻는다.
     */
    suspend fun syncTasks(tasks: Set<String> = unansweredTasks(bubbles), retries: Int = TASK_RETRIES, jobs: Boolean = true) {
        val session = sessions
        val missed = mutableSetOf<String>()
        var missedJobs = false
        if (jobs) {
            try {
                val running = readSettled({ taskEvents }) { apiClient.listUnfinishedTasks() }.items.filter {
                    it.kind == "background" && it.status !in ENDED && isCurrentConversation(conversationId, it.conversationId)
                }
                bubbles = bubbles.filter { it.live?.job == null || running.any { job -> job.id == it.taskId } }
                running.forEach { showTask(it, Instant.now()) }
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                missedJobs = true
            }
        }
        for (taskId in tasks) {
            val task = try {
                readSettled({ taskEvents }) { apiClient.getTask(taskId) }
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                // 서버가 모르는 태스크는 더 기다려도 답이 오지 않는다.
                if (error is RuntimeHttpException && error.status == 404) bubbles = dropLive(bubbles, taskId) else missed += taskId
                continue
            }
            if (task.status == "completed") {
                // 글을 읽은 뒤에 끝났을 수 있다. 답이 정말 없을 때만 말풍선을 없앤다.
                syncHistory()
                if (historyProblem != null) {
                    missed += taskId
                    continue
                }
            }
            if (bubbles.any { !it.fromUser && it.taskId == taskId && it.live == null }) continue
            val waited = passed(bubbles.lastOrNull { it.fromUser && it.taskId == taskId }?.createdAt)
            val known = bubbles.any { !it.fromUser && it.taskId == taskId }
            // 전에 끝난 일은 지금 알리지 않는다.
            if (!known && task.status in ENDED) continue
            if (!known) bubbles = startLive(bubbles, taskId, uptime() - waited, taskId)
            showTask(task, serverClock.now() ?: Instant.now())
        }
        if ((missed.isEmpty() && !missedJobs) || retries == 0) return
        // 이벤트를 받는 곳에서 부르므로 기다리는 동안 이벤트를 막지 않는다.
        scope.launch {
            delay(TASK_RETRY_MILLIS)
            if (online && sessions == session) syncTasks(missed intersect unansweredTasks(bubbles), retries - 1, missedJobs)
        }
    }

    /** 됐는지 모르게 끝난 일을 다시 읽는다. 읽지 못했으면 보이던 대로 둔다. */
    suspend fun syncUnsure() {
        try {
            unsure = readSettled({ unsureEvents }) { apiClient.listUnsureApprovals() }.items.unsure()
        } catch (error: Exception) {
            if (error !is IOException && error !is IllegalArgumentException) throw error
        }
    }

    /** 대기 중인 승인과 최근 글을 서버에서 다시 읽는다. */
    suspend fun syncChat() {
        approvalsSynced = false
        coroutineScope {
            launch { syncHistory() }
            launch { syncUnsure() }
            coroutineScope {
                launch { handovers.sync() }
                launch { logins.sync() }
                try {
                    pendingApprovals = readSettled({ approvalEvents }) { apiClient.listPendingApprovals() }.items
                        .filter { it.status == "pending" }
                        .associateBy { it.id }
                    if (waitingAtOpen == null) waitingAtOpen = pendingApprovals.keys
                    approvalsSynced = true
                } catch (error: Exception) {
                    if (error !is IOException && error !is IllegalArgumentException) throw error
                }
            }
            reopening = false
        }
        // 읽는 사이 연결이 끊겼으면 연결 상태를 덮어쓰지 않는다.
        if (!online) return
        val problem = historyProblem?.status ?: if (approvalsSynced) null else "승인 목록 확인 실패"
        canRetryNow = problem != null
        connection = if (problem == null) {
            ConnectionStatus("실시간 연결됨", ConnectionTone.Connected)
        } else {
            ConnectionStatus("실시간 연결됨 · $problem", ConnectionTone.Failed)
        }
        // 이벤트를 받는 곳에서 부르므로, 여러 태스크를 묻는 동안 새 글과 승인 카드를 막지 않는다.
        scope.launch { syncTasks() }
    }

    // 앱을 떠난 사이 연결이 조용히 끊겼을 수 있다. 돌아오면 기다리지 않고 바로 다시 읽는다.
    var away by remember { mutableStateOf(false) }
    LifecycleStartEffect(Unit) {
        if (away) {
            away = false
            if (online) scope.launch { syncChat() } else refreshConnection++
        }
        onStopOrDispose { away = true }
    }

    fun upload(draft: DraftFile) {
        val uri = draft.uri ?: return
        fun update(change: (DraftFile) -> DraftFile) {
            drafts = drafts.map { if (it.key == draft.key) change(it) else it }
        }
        update { it.copy(progress = "", problem = null) }
        uploads[draft.key] = scope.launch {
            val name = files.describe(uri).name
            update { it.copy(name = name) }
            try {
                val file = files.upload(uri) { said -> scope.launch { update { it.copy(progress = said) } } }
                update { it.copy(uploaded = file) }
            } catch (problem: AttachmentProblem) {
                update { it.copy(problem = problem.message) }
            }
        }
    }

    fun remove(draft: DraftFile) {
        uploads.remove(draft.key)?.cancel()
        drafts = drafts.filter { it.key != draft.key }
    }

    fun attach(uris: List<Uri>) {
        val room = MAX_ATTACHMENTS - drafts.size
        if (uris.size > room) notice = "파일은 한 번에 ${MAX_ATTACHMENTS}개까지 보낼 수 있습니다."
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
            notice = "이 기기에서 열 수 있는 앱이 없습니다."
        }
    }

    fun dispatchSend(
        bubbleId: String,
        text: String,
        attachments: List<FileDto>,
        clientMessageId: String,
        replyTo: String?,
    ) {
        sending = true
        val session = sessions
        clearNotice()
        // 처음 보낸 글의 답이 이미 와 있을 때 다시 보내도 줄이 겹치지 않게 매번 새 이름을 쓴다. 화면을 다시 만들면
        // nextLocalId 는 처음부터 세므로 쓰지 않는다. 이름이 같으면 전에 가로로 민 표의 자리를 새 답이 이어받는다.
        val attempt = UUID.randomUUID().toString()
        bubbles = startLive(bubbles, attempt, uptime())
        scope.launch {
            var chat: String? = null
            try {
                chat = openChat()
                // 지난 글을 읽기 전에 보냈으면 이 채팅이 마지막으로 바뀐 때까지는 옛 글로 본다.
                bubbles = bubbles.map { if (it.id == bubbleId) it.copy(sentAfter = it.sentAfter ?: chatChangedAt) else it }
                val res = apiClient.sendMessage(text, chat, clientMessageId, attachments.map { it.id }, replyTo)
                bubbles = keepSent(bubbles, ChatBubble(bubbleId, true, text, attachments = attachments, replyTo = replyTo), res.messageId)
                // 서버가 발급한 사용자 메시지 id 로 맞춰야 히스토리 병합이 같은 메시지를 두 번 그리지 않는다.
                bubbles = confirmSent(bubbles, bubbleId, res.messageId, serverTime(res.createdAt), res.taskId)
                chatTasks += res.taskId
                bubbles = bindLive(bubbles, attempt, res.taskId, uptime(), ended = res.taskId in endedTasks)
                // 전에 접수된 글을 다시 보낸 것이거나 그사이 연결이 끊겼으면 그 답은 이미 끝났을 수 있다.
                if (res.status != "queued" || sessions != session) scope.launch { syncTasks() }
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                // A lost response is not proof the server missed the message. Never replay it here.
                val issue = when {
                    chat == null -> ChatDeliveryIssue.NotSent
                    error is RuntimeHttpException && error.chatExplicitlyRejected -> ChatDeliveryIssue.Rejected
                    else -> ChatDeliveryIssue.Unconfirmed
                }
                bubbles = cancelLive(bubbles, attempt).map { if (it.id == bubbleId) it.copy(deliveryIssue = issue) else it }
                failedDraft = FailedChatDraft(text, issue, bubbleId, clientMessageId, attachments, replyTo)
            } finally {
                sending = false
            }
        }
    }

    fun send() {
        val text = input.trim()
        val attachments = drafts.mapNotNull { it.uploaded }
        if ((text.isEmpty() && attachments.isEmpty()) || attachments.size < drafts.size || sending) return
        val quoted = replyingTo?.id
        input = ""
        drafts = emptyList()
        replyingTo = null
        val bubbleId = "u-${nextLocalId++}"
        answerWhenSent = answerInProgress(bubbles)
        bubbles = addBubble(bubbles, newBubble(bubbleId, text, attachments, bubbles, serverClock.now(), quoted))
        returnTo = null
        followLatest = true
        followBeforeApproval = true
        dispatchSend(bubbleId, text, attachments, newClientMessageId(), quoted)
    }

    /** 실패한 초안을 사용자가 직접 다시 보낸다. 자동 재전송은 없다. */
    fun retryFailedDraft() {
        val draft = failedDraft ?: return
        if (sending) return
        failedDraft = null
        answerWhenSent = answerInProgress(bubbles)
        bubbles = bubbles.map { if (it.id == draft.bubbleId) it.copy(deliveryIssue = null) else it }
        returnTo = null
        followLatest = true
        followBeforeApproval = true
        dispatchSend(draft.bubbleId, draft.text, draft.attachments, draft.clientMessageId, draft.replyTo)
    }

    SideEffect {
        voiceInput.onHeard = { heard, sendNow ->
            input = joinWords(input, heard)
            // 파일을 아직 올리는 중이면 글만 남겨 두고 직접 보내게 한다.
            if (sendNow) send() else editDictated = true
        }
        voiceInput.onProblem = { notice = it }
    }
    LaunchedEffect(editDictated) {
        // 넘겨받은 화면은 같은 창을 덮는다. 뒤의 입력 칸에 커서를 두면 그 화면에서 친 비밀번호가 이 칸으로 들어온다.
        if (editDictated && handovers.opened == null && openHandover == null) runCatching { inputFocus.requestFocus() }
        editDictated = false
    }
    DisposableEffect(lifecycle) {
        // 화면을 떠난 동안에는 듣지 않는다.
        val observer = LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_STOP) voiceInput.leave() }
        lifecycle.addObserver(observer)
        onDispose {
            lifecycle.removeObserver(observer)
            voiceInput.cancel()
        }
    }
    fun dictate() {
        notice = null
        voiceInput.start()
    }
    val askMicrophone = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) dictate() else notice = "말로 입력하려면 휴대폰 설정에서 마이크 사용을 허용해 주세요."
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
                notice = when (result.approval.status) {
                    "approved" -> "승인 기록됨 · 도구 실행 결과는 별도 확인"
                    "rejected" -> "거절 기록됨"
                    "expired" -> APPROVAL_EXPIRED
                    else -> "승인 상태: ${result.approval.status}"
                }
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                if (error is IOException && apiClient.resolveApprovalExpiry(approval.id, error)) {
                    pendingApprovals = pendingApprovals - approval.id
                    notice = APPROVAL_EXPIRED
                } else {
                    notice = "승인 처리 결과를 확인하지 못했습니다. 대기 목록을 다시 불러오세요."
                    approvalsSynced = false
                    canRetryNow = true
                }
            } finally {
                decidingIds = decidingIds - approval.id
            }
        }
    }

    /** 됐는지 모르게 끝난 일이 됐는지 알려 준다. 안 됐다고 하면 다시 할지 서버가 새 카드로 묻는다. */
    fun tell(approval: ApprovalDto, done: Boolean) {
        if (approval.id in tellingIds) return
        tellingIds = tellingIds + approval.id
        scope.launch {
            try {
                val told = apiClient.settleApproval(approval.id, done)
                unsureEvents++
                unsure = unsure + (told.id to told)
                clearNotice()
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                // 응답만 놓쳤거나 다른 기기에서 먼저 알려 줬으면 그대로 보인다.
                syncUnsure()
                if (unsure[approval.id]?.settled == null) {
                    notice = if (error is RuntimeHttpException && error.status == 503) {
                        "다시 할 수 있는 일인지 확인하지 못했습니다. 잠시 뒤 다시 눌러 주세요."
                    } else {
                        "알려 주신 것을 적지 못했습니다. 다시 눌러 주세요."
                    }
                }
            } finally {
                tellingIds = tellingIds - approval.id
            }
        }
    }

    /** 답이나 맡긴 일을 멈춘다. 그때까지의 글과 한 일은 서버가 글로 보낸다. */
    fun stop(taskId: String) {
        fun mark(stopping: Boolean) {
            bubbles = bubbles.map { if (!it.fromUser && it.taskId == taskId) it.copy(live = it.live?.copy(stopping = stopping)) else it }
        }
        mark(true)
        scope.launch {
            try {
                val task = apiClient.cancelTask(taskId)
                clearNotice()
                if (task.status in ENDED && bubbles.any { !it.fromUser && it.taskId == taskId && it.live != null }) {
                    // 이벤트가 닿지 않는 동안에도 멈춘 것이 보이게 한다.
                    syncHistory()
                    showTask(task, serverClock.now() ?: Instant.now())
                }
            } catch (error: Exception) {
                if (error !is IOException && error !is IllegalArgumentException) throw error
                mark(false)
                notice = "멈추지 못했습니다. 다시 눌러 주세요."
            }
        }
    }

    LaunchedEffect(apiClient, refreshConnection) {
        apiClient.chatConnection().collect { update ->
            if (update !is ChatConnectionEvent.Message) {
                online = false
                readMark.lose(bubbles)
            }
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
                is ChatConnectionEvent.Message -> update.event.also { serverClock.hear(it.ts) }
            }
            when (event.type) {
                "session.ready" -> {
                    online = true
                    sessions++
                    connection = ConnectionStatus("실시간 연결됨 · 승인 확인 중…", ConnectionTone.Pending)
                    // 끊긴 사이 멈춘 답이 있으면 그 자리에 둔다. 아직 쓰는 중이면 이어서 온다.
                    bubbles = stopWriting(bubbles, bubbles.mapNotNull { it.createdAt }.maxOrNull())
                        .map { it.copy(live = it.live?.settle()?.copy(stopping = false)) }
                    syncChat()
                }
                "chat.accepted" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ChatAcceptedData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            if (isCurrentConversation(conversationId, d.conversationId)) {
                                chatTasks += d.taskId
                                taskEvents++
                                bubbles = updateLive(bubbles, d.taskId, uptime(), sending) { it }
                                // 다른 기기에서 보낸 글이다. 이 이벤트에는 글이 없어 서버에서 읽는다.
                                if (!sending && bubbles.none { it.id == d.messageId }) scope.launch { syncHistory() }
                            }
                        }
                }
                "tool.started" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ToolStartedData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            // 맡긴 일은 따로 만든 대화에서 한다.
                            if (d.taskId != null && (isCurrentConversation(conversationId, d.conversationId) || bubbles.hasJob(d.taskId))) {
                                val step = ToolProgress(d.toolName, d.text).label
                                bubbles = updateLive(bubbles, d.taskId, uptime(), sending) { it.start(step, d.seq) }
                            }
                        }
                }
                "chat.delta" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ChatDeltaData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            if (isCurrentConversation(conversationId, d.conversationId)) {
                                bubbles = updateLive(bubbles, d.taskId, uptime(), sending) { it }
                                bubbles = if (d.replace) {
                                    finalizeBubble(bubbles, d.messageId, d.delta, taskId = d.taskId)
                                } else {
                                    applyDelta(bubbles, d.messageId, d.delta, d.taskId)
                                }
                            }
                        }
                }
                "chat.completed" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ChatCompletedData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            if (isCurrentConversation(conversationId, d.conversationId)) {
                                bubbles = finalizeBubble(
                                    bubbles, d.messageId, d.text, d.attachments, serverTime(event.ts) ?: Instant.now(), d.taskId,
                                )
                                // 뒤에서 끝난 일의 결과가 끼어든 것이면 지금 나오는 답의 안내는 그대로 둔다.
                                if (d.taskId in chatTasks) clearNotice()
                            }
                        }
                }
                "chat.merged" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ChatMergedData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            if (isCurrentConversation(conversationId, d.conversationId)) {
                                taskEvents++
                                endedTasks += d.taskId
                                bubbles = mergeLive(bubbles, d.taskId, d.messageId, d.answeredBy)
                            }
                        }
                }
                "task.updated" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<TaskEventData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            if (isCurrentConversation(conversationId, d.task.conversationId)) {
                                taskEvents++
                                showTask(d.task, serverTime(event.ts) ?: Instant.now())
                                // chat.merged 를 놓쳤어도 하던 답에 합쳐진 말인지는 저장된 글에 있다.
                                if (endedWithoutAnswer(bubbles, d.task)) scope.launch { syncHistory() }
                            }
                        }
                }
                "approval.requested" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ApprovalEventData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            approvalEvents++
                            pendingApprovals = pendingApprovals + (d.approval.id to d.approval)
                        }
                }
                "approval.resolved" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ApprovalEventData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            approvalEvents++
                            pendingApprovals = pendingApprovals - d.approval.id
                            notice = when (d.approval.status) {
                            "expired" -> APPROVAL_EXPIRED
                            "rejected" -> "거절 기록됨"
                            "approved" -> "승인 기록됨 · 도구 실행 결과는 별도 확인"
                            else -> "승인 상태: ${d.approval.status}"
                        }
                        }
                }
                "approval.updated" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ApprovalEventData>(data) }
                        .getOrNull()
                        ?.let { d ->
                            unsureEvents++
                            unsure = unsure + listOf(d.approval).unsure()
                        }
                }
                "conversation.deleted" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ConversationDeletedData>(data) }
                        .getOrNull()
                        ?.takeIf { isCurrentConversation(conversationId, it.conversationId) }
                        ?.let {
                            replyingTo = null
                            // 다시 읽지 못해도 지운 글이 남아 있지 않게 먼저 치운다.
                            bubbles = dropDeleted(bubbles, serverTime(event.ts))
                            olderCursor = null
                            skipped = null
                            scope.launch {
                                files.forget()
                                syncHistory()
                            }
                        }
                }
                "browser.handover.requested", "browser.handover.updated" -> handovers.onEvent(event.data)
                "vault.login.requested", "vault.login.updated" -> logins.onEvent(event.data)
                "error" -> event.data?.let { data ->
                    runCatching { json.decodeFromJsonElement<ErrorEventData>(data) }
                        .getOrNull()
                        // 뒤에서 도는 일의 오류는 이 채팅의 답이 아니다. 알릴 것은 서버가 메시지로 보낸다.
                        ?.takeIf { it.taskId == null || it.taskId in chatTasks }
                        ?.let { d ->
                            bubbles = failLive(bubbles, taskError(d.taskId, d.message, serverTime(event.ts) ?: Instant.now()))
                        }
                }
                else -> Unit
            }
        }
    }

    Column(modifier.fillMaxSize()) {
        ChatTopBar(
            connected = connection.tone == ConnectionTone.Connected,
            onOpenSettings = {
                // 창에 가려 중지할 수 없는 채로 듣지 않는다.
                voiceInput.leave()
                onOpenSettings()
            },
            onFind = {
                voiceInput.leave()
                finding = true
            },
        )
        ConnectionStatusLine(connection, canRetryNow) {
            canRetryNow = false
            refreshConnection++
        }

        val link = when {
            online -> LiveLink.Online
            connection.tone == ConnectionTone.Failed -> LiveLink.Lost
            else -> LiveLink.Connecting
        }
        // 승인 카드와 메시지를 함께 스크롤하고 승인 ID 별로 갱신한다.
        val emptyText = if (bubbles.isNotEmpty() || pendingApprovals.isNotEmpty()) null
        else emptyChatText(historyLoaded, online, historyProblem, hasOlder = olderCursor != null)
        if (emptyText != null) {
            Box(
                modifier = Modifier.weight(1f).fillMaxWidth().padding(horizontal = 24.dp),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    text = emptyText,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                )
            }
        } else LazyColumn(
            state = listState,
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .nestedScroll(dragged),
            contentPadding = PaddingValues(start = 20.dp, end = 20.dp, top = 6.dp, bottom = 10.dp),
        ) {
            if (olderCursor != null) {
                item(key = "older", contentType = "older") {
                    OlderMessagesRow(failed = olderFailed, onRetry = { olderFailed = false })
                }
            }
            items(rows, key = { it.key }, contentType = { (it as? ChatRow.Message)?.bubble?.fromUser }) { row ->
                when (row) {
                    is ChatRow.Day -> DayRow(row.label)
                    ChatRow.Skipped -> SkippedRow(skippedFailed, onRetry = { skippedFailed = false })
                    is ChatRow.Message -> BubbleRow(
                        row.bubble, files, link, still = pendingApprovals.isNotEmpty(), uptime,
                        onToggleSteps = {
                            bubbles = bubbles.map {
                                if (it.rowKey == row.key) it.copy(live = it.live?.run { copy(open = !open) }) else it
                            }
                        },
                        onView = {
                            voiceInput.leave()
                            viewing = it
                        },
                        quote = quotes[row.bubble.id],
                        onOpenQuote = { goTo(it) },
                        onReply = if (canReply(row.bubble)) ({ replyTo(row.bubble) }) else null,
                        onStop = row.bubble.taskId?.let { task -> { stop(task) } },
                        found = row.bubble.id == foundId,
                    ) { notice = it }
                }
                if (row is ChatRow.Message) UnsureActions(unsureUnder(row.bubble, unsureByTask), tellingIds) { item, done -> tell(item, done) }
            }
            items(pendingApprovals.values.toList(), key = { "$APPROVAL_KEY${it.id}" }, contentType = { "approval" }) { approval ->
                Box(Modifier.padding(top = 10.dp)) {
                    ApprovalCard(
                        approval = approval,
                        availability = approvalAvailability(approval, approvalsSynced, approval.id in decidingIds, now),
                        now = now,
                        isNew = approval.id !in waitingAtOpen.orEmpty(),
                        onApprove = { decide(approval, "approve") },
                        onReject = { decide(approval, "reject") },
                        files = files,
                        onView = {
                            voiceInput.leave()
                            viewing = it
                        },
                    )
                }
            }
        }

        HandoverCards(handovers)
        LoginCardRow(logins) { notice = it }
        notice?.let { text ->
            Text(
                text = text,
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

        replyingTo?.let { ReplyingLine(it, onCancel = { replyingTo = null }) }
        if (voiceInput.listening) {
            DictationBar(
                level = voiceInput.level,
                finishing = voiceInput.finishing,
                onCancel = voiceInput::cancel,
                onStop = { voiceInput.finish(send = false) },
                onSend = { voiceInput.finish(send = true) },
            )
        } else Composer(
            value = input,
            onValueChange = { input = it },
            sending = sending,
            canSend = (input.isNotBlank() || drafts.isNotEmpty()) && drafts.all { it.uploaded != null } && !sending,
            onSend = { send() },
            onAttach = { showAttach = true },
            focus = inputFocus,
            onDictate = {
                val allowed = context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
                // 인식기가 없으면 마이크를 묻지 않고 바로 까닭을 알린다.
                if (allowed || !voiceInput.available) dictate() else askMicrophone.launch(Manifest.permission.RECORD_AUDIO)
            },
            drafts = if (drafts.isEmpty()) null else ({
                DraftStrip(drafts, files, onRemove = { remove(it) }, onRetry = { upload(it) })
            }),
        )
    }

    if (finding) {
        FindScreen(
            apiClient, { openChat() }, files, findText,
            approvalWaiting = pendingApprovals.isNotEmpty(),
            handoverWaiting = handovers.waiting.isNotEmpty(),
            loginWaiting = logins.waiting.any { !it.isCard },
            paymentWaiting = logins.waiting.any { it.isCard },
            onQuery = { findText = it },
            onOpen = { openFound(it) },
            onApproval = {
                finding = false
                pendingApprovals.keys.firstOrNull()?.let(::showCard)
            },
            onClose = { finding = false },
        )
    }
    viewing?.let { file ->
        val close = { viewing = null }
        val waiting = @Composable {
            Column(Modifier.padding(horizontal = 20.dp)) {
                WaitingRows(
                    pendingApprovals.isNotEmpty(), handovers.waiting.isNotEmpty(),
                    logins.waiting.any { !it.isCard }, logins.waiting.any { it.isCard },
                    onApproval = {
                        close()
                        pendingApprovals.keys.firstOrNull()?.let(::showCard)
                    },
                    onClose = close,
                )
            }
        }
        if (file.isScenes) ScenesScreen(file, files, waiting, close) else PictureScreen(file, files, waiting, close)
    }
    HandoverScreen(handovers)
    LoginSheet(logins)
    // 기다리는 카드가 가려지는 화면들. 지난 글 찾기는 기다리는 일을 스스로 알린다.
    val openCards = setOfNotNull(handovers.opened?.id, logins.opened?.id)
    val covered = viewing != null || openCards.isNotEmpty() || reopening
    LaunchedEffect(covered, openCards) { onCovered(covered, openCards) }
    // 넘겨받은 화면이 중지 버튼을 가린다. 비밀번호를 넣는 동안 마이크가 켜져 있지 않게 한다.
    LaunchedEffect(handovers.opened != null || logins.opened != null, voiceInput.listening) {
        if (handovers.opened != null || logins.opened != null) voiceInput.leave()
    }
    // 알림을 눌러 답이나 승인을 보러 왔으면 채팅을 가리지 않는다. 쓰던 글이 있을 수 있는 넘겨받은 화면은 닫지 않는다.
    val openSheet = LocalOpenSheet.current
    LaunchedEffect(openTask, openApproval, openHandover, openLogin) {
        if (openTask == null && openApproval == null && openHandover == null && openLogin == null) return@LaunchedEffect
        returnTo = null
        viewing = null
        finding = false
        showAttach = false
        if (openLogin == null && !openSheet.busy) logins.close()
    }
    LaunchedEffect(openHandover) {
        if (openHandover == null) return@LaunchedEffect
        handovers.open(openHandover)
        onHandoverOpened()
    }
    LaunchedEffect(openLogin) {
        if (openLogin == null) return@LaunchedEffect
        logins.open(openLogin, writing = openSheet.busy)
        onLoginOpened()
    }

    if (showAttach) {
        AttachSheet(
            onPhotos = { choose { pickPhotos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo)) } },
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
}

/** 마지막 항목보다 큰 값을 주면 LazyColumn 이 목록 끝에서 멈춘다. */
private const val SCROLL_TO_END = 1_000_000
