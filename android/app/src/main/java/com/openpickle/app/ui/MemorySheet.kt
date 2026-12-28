package com.openpickle.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.MemoryClient
import com.openpickle.app.data.MemoryItem
import com.openpickle.app.data.MemoryListState
import com.openpickle.app.data.MemoryWriteResult
import com.openpickle.app.data.filterMemories
import com.openpickle.app.data.ids
import com.openpickle.app.data.memoryLengthNotice
import com.openpickle.app.data.memoryStamp
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import kotlinx.coroutines.launch

/** 편집 중인 기억. [id] 가 null 이면 새로 추가하는 것이다. */
private data class MemoryDraft(
    val id: String?,
    val text: String,
    /** 추가하려고 처음 보내기 전부터 있던 기억의 id. 그때 목록을 읽지 못했으면 null 이다. */
    val known: Set<String>? = null,
    /** 추가하려고 보냈지만 저장됐는지 모르는 글. */
    val tried: List<String> = emptyList(),
    val before: String = text,
)

/**
 * 기억 시트. 보기·찾기·추가·고치기·지우기를 한 화면에서 한다.
 * 찾기는 서버가 아니라 이 기기에서 한다(서버 목록 API 에 검색 인자가 없다).
 */
@Composable
internal fun MemorySheet(client: MemoryClient, onBack: () -> Unit, onDismiss: () -> Unit) {
    var generation by remember(client) { mutableIntStateOf(0) }
    var state by remember(client, generation) { mutableStateOf<MemoryListState?>(null) }
    var query by remember { mutableStateOf("") }
    var draft by remember { mutableStateOf<MemoryDraft?>(null) }
    var saving by remember { mutableStateOf(false) }
    var confirmingDelete by remember { mutableStateOf(false) }
    var notice by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(client, generation) { state = client.list() }

    fun leaveEditor() {
        if (draft?.tried?.isNotEmpty() == true) generation++
        draft = null
        confirmingDelete = false
        notice = null
    }

    fun save() {
        val current = draft ?: return
        val text = current.text.trim()
        if (text.isEmpty() || saving) return
        // 서버가 422 로만 답하는 길이 초과를 여기서 먼저 알려 준다.
        memoryLengthNotice(text)?.let { notice = it; return }
        saving = true
        notice = null
        // 한 번 보낸 뒤에 읽은 목록에는 그 글이 들어 있을 수 있어, 처음 보낼 때의 목록만 쓴다.
        val known = if (current.tried.isEmpty()) state.ids() else current.known
        scope.launch {
            val result = if (current.id == null) client.add(text, known, current.tried) else client.update(current.id, text)
            saving = false
            when (result) {
                is MemoryWriteResult.Saved -> {
                    // 추가한 기억이 남아 있는 찾기 글에 가려지지 않게 한다.
                    if (current.id == null) query = ""
                    leaveEditor()
                    generation++
                }
                MemoryWriteResult.NotFound -> {
                    leaveEditor()
                    notice = "이 기억은 이미 지워졌습니다."
                    generation++
                }
                is MemoryWriteResult.Rejected -> notice = result.message
                MemoryWriteResult.SignInRequired -> notice = "서버 주소와 토큰을 확인하세요."
                MemoryWriteResult.InsecureConnection -> notice = "HTTPS 서버 연결이 필요합니다."
                MemoryWriteResult.Unconfirmed -> {
                    if (current.id == null) draft = current.copy(known = known, tried = current.tried + text)
                    notice = "저장됐는지 확인하지 못했습니다. 연결을 확인하고 다시 저장해 주세요."
                }
                else -> notice = "저장하지 못했습니다. 다시 시도해 주세요."
            }
        }
    }

    fun delete() {
        val current = draft ?: return
        val id = current.id ?: return
        if (saving) return
        saving = true
        scope.launch {
            val result = client.delete(id)
            saving = false
            when (result) {
                MemoryWriteResult.Deleted, MemoryWriteResult.NotFound -> {
                    leaveEditor()
                    generation++
                }
                MemoryWriteResult.SignInRequired -> notice = "서버 주소와 토큰을 확인하세요."
                MemoryWriteResult.InsecureConnection -> notice = "HTTPS 서버 연결이 필요합니다."
                MemoryWriteResult.Unconfirmed -> notice = "지워졌는지 확인하지 못했습니다. 다시 시도해 주세요."
                else -> notice = "지우지 못했습니다. 다시 시도해 주세요."
            }
        }
    }

    val editing = draft != null
    OpenPickleSheet(
        onDismiss = onDismiss,
        onBack = onBack,
        dismissible = !saving,
        unsaved = draft?.let { it.text != it.before } == true,
        actions = { close ->
            if (editing) {
                SecondaryButton("취소", ::leaveEditor, Modifier.weight(1f), enabled = !saving)
                PrimaryButton(
                    text = if (saving) "저장 중…" else "저장",
                    onClick = ::save,
                    modifier = Modifier.weight(1.4f),
                    enabled = !saving && draft?.text?.isNotBlank() == true &&
                        memoryLengthNotice(draft?.text?.trim().orEmpty()) == null,
                )
            } else {
                SecondaryButton("추가", {
                    draft = MemoryDraft(null, "")
                    notice = null
                }, Modifier.weight(1f))
                PrimaryButton("닫기", close, Modifier.weight(1.4f))
            }
        },
    ) {
        if (draft == null) {
            MemoryListHeader(
                query = query,
                onQueryChange = { query = it },
                onRefresh = { generation++ },
                canRefresh = state is MemoryListState.Available || state == MemoryListState.Unavailable,
            )
            HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
            notice?.let { Notice(it, MaterialTheme.colorScheme.error, Modifier.padding(top = 10.dp)) }
            when (val current = state) {
                null -> MemorySkeleton()
                MemoryListState.SignInRequired -> MemoryMessage("기억을 읽을 수 없습니다. 서버 주소와 토큰을 확인하세요.")
                MemoryListState.InsecureConnection -> MemoryMessage("기억을 보려면 HTTPS 서버 연결이 필요합니다.")
                MemoryListState.Unavailable -> MemoryMessage("기억 목록을 확인하지 못했습니다. 새로고침해 보세요.")
                is MemoryListState.Available -> {
                    val shown = filterMemories(current.items, query)
                    when {
                        current.items.isEmpty() -> MemoryMessage("저장된 기억이 없습니다.")
                        shown.isEmpty() -> MemoryMessage("찾은 기억이 없습니다.")
                        else -> shown.forEachIndexed { index, item ->
                            if (index > 0) HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
                            MemoryRow(item) {
                                notice = null
                                draft = MemoryDraft(item.id, item.content)
                            }
                        }
                    }
                }
            }
        } else {
            val current = draft ?: return@OpenPickleSheet
            SheetTitle(if (current.id == null) "기억 추가" else "기억 고치기")
            Text(
                "여기 적은 내용을 비서가 다음 대화부터 참고합니다.",
                modifier = Modifier.padding(top = 4.dp, bottom = 12.dp),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            SheetField(
                value = current.text,
                onValueChange = { draft = current.copy(text = it) },
                label = "내용",
                placeholder = "예: 나는 매운 음식을 잘 못 먹는다",
                enabled = !saving,
                singleLine = false,
                minLines = 3,
            )
            // 저장을 누르기 전에도, 글자 수가 넘으면 무엇이 문제인지 보여 준다.
            (notice ?: memoryLengthNotice(current.text.trim()))?.let {
                Notice(it, MaterialTheme.colorScheme.error, Modifier.padding(top = 10.dp))
            }
            if (current.id != null) {
                if (confirmingDelete) {
                    Text(
                        "이 기억을 지울까요? 되돌릴 수 없습니다.",
                        modifier = Modifier.padding(top = 14.dp),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    Row(
                        modifier = Modifier.padding(top = 6.dp),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        PlainTextButton("지우기", ::delete, enabled = !saving)
                        PlainTextButton("그만두기", { confirmingDelete = false }, enabled = !saving)
                    }
                } else {
                    PlainTextButton(
                        "이 기억 지우기",
                        { confirmingDelete = true },
                        Modifier.padding(top = 6.dp).offset(x = (-10).dp),
                        enabled = !saving,
                    )
                }
            }
        }
    }
}

@Composable
private fun MemoryListHeader(
    query: String,
    onQueryChange: (String) -> Unit,
    onRefresh: () -> Unit,
    canRefresh: Boolean,
) {
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        SheetTitle("기억", Modifier.weight(1f))
        if (canRefresh) IconAction(R.drawable.ic_refresh, "새로고침", onRefresh, Modifier.offset(x = 14.dp))
    }
    Text(
        "서버에 저장된 장기 기억 · 여기서 고치고 지울 수 있습니다",
        modifier = Modifier.padding(bottom = 10.dp),
        style = MaterialTheme.typography.bodySmall,
        color = LocalOpenPickleColors.current.inkTertiary,
    )
    SheetField(
        value = query,
        onValueChange = onQueryChange,
        label = "찾기",
        placeholder = "내용으로 찾기",
        modifier = Modifier.padding(bottom = 10.dp),
    )
}

@Composable
private fun MemoryRow(item: MemoryItem, onOpen: () -> Unit) {
    val stamp = memoryStamp(item)
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(role = Role.Button, onClick = onOpen)
            .semantics(mergeDescendants = true) { contentDescription = item.content }
            .padding(top = 12.dp, bottom = 13.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(
            item.content,
            style = MaterialTheme.typography.bodyMedium,
            maxLines = 3,
            overflow = TextOverflow.Ellipsis,
        )
        if (stamp != null) {
            Text(
                stamp,
                style = MaterialTheme.typography.bodySmall,
                color = LocalOpenPickleColors.current.inkTertiary,
            )
        }
    }
}

@Composable
private fun MemoryMessage(text: String) {
    Row(
        modifier = Modifier.padding(vertical = 18.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(
            painterResource(R.drawable.ic_alert_circle),
            null,
            Modifier.size(18.dp),
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(text, style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
private fun MemorySkeleton() {
    val block = LocalOpenPickleColors.current.userBubble
    Column(Modifier.fillMaxWidth().semantics { contentDescription = "기억을 확인하는 중…" }) {
        repeat(3) {
            Column(Modifier.padding(vertical = 14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Spacer(Modifier.fillMaxWidth(0.7f).height(12.dp).background(block, MaterialTheme.shapes.small))
                Spacer(Modifier.fillMaxWidth(0.4f).height(12.dp).background(block, MaterialTheme.shapes.small))
            }
        }
    }
}
