package com.openpickle.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.HorizontalDivider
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
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.RULE_MAX_CHARS
import com.openpickle.app.data.RuleClient
import com.openpickle.app.data.RuleItem
import com.openpickle.app.data.RuleListState
import com.openpickle.app.data.RuleWriteResult
import com.openpickle.app.data.lengthNotice
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import kotlinx.coroutines.launch

private data class RuleEdit(val rule: RuleItem, val text: String = rule.instruction) {
    val changed get() = text.trim() != rule.instruction
}

/** 규칙 시트. 채팅에서 "앞으로 이렇게 해 줘"라고 한 것을 보고, 켜고 끄고, 고치고, 지운다. */
@Composable
internal fun RuleSheet(client: RuleClient, onBack: () -> Unit, onDismiss: () -> Unit) {
    var generation by remember(client) { mutableIntStateOf(0) }
    var state by remember(client) { mutableStateOf<RuleListState?>(null) }
    var edit by remember { mutableStateOf<RuleEdit?>(null) }
    var busy by remember { mutableStateOf(false) }
    var confirmingDelete by remember { mutableStateOf(false) }
    var notice by remember { mutableStateOf<String?>(null) }
    // 켜거나 끄고 답을 받지 못한 규칙. 바꾸려던 대로 적혀 있고, 다시 읽은 목록과 견줘 알릴 말을 정한다.
    var unsure by remember { mutableStateOf<RuleItem?>(null) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(client, generation) {
        val read = client.list()
        state = read
        val asked = unsure
        if (asked != null && read is RuleListState.Available) {
            val now = read.items.find { it.id == asked.id }
            notice = when {
                now == null -> "이미 지워진 규칙입니다."
                now.enabled == asked.enabled -> null
                else -> "바뀌지 않았습니다. 다시 눌러 주세요."
            }
            unsure = null
        }
    }

    fun open(next: RuleEdit?, message: String? = null) {
        edit = next
        unsure = null
        confirmingDelete = false
        notice = message
    }

    fun change(items: (List<RuleItem>) -> List<RuleItem>) {
        (state as? RuleListState.Available)?.let { state = RuleListState.Available(items(it.items)) }
    }

    /** 한 번에 하나만 보낸다. 실패하면 쓰던 글을 그대로 두고 이유를 보인다. */
    fun send(unconfirmed: String, failed: String, asked: RuleItem? = null, call: suspend () -> RuleWriteResult) {
        if (busy) return
        busy = true
        notice = null
        unsure = null
        scope.launch {
            val result = try {
                call()
            } finally {
                busy = false
            }
            when (result) {
                is RuleWriteResult.Saved -> {
                    change { items -> items.map { if (it.id == result.rule.id) result.rule else it } }
                    open(null)
                }
                RuleWriteResult.Deleted -> {
                    change { items -> items.filter { it.id != edit?.rule?.id } }
                    open(null)
                }
                RuleWriteResult.NotFound -> {
                    open(null, "이미 지워진 규칙입니다.")
                    generation++
                }
                is RuleWriteResult.Rejected -> notice = result.message
                RuleWriteResult.SignInRequired -> notice = "서버 주소와 토큰을 확인하세요."
                RuleWriteResult.InsecureConnection -> notice = "HTTPS 서버 연결이 필요합니다."
                RuleWriteResult.Unavailable -> notice = failed
                RuleWriteResult.Unconfirmed -> {
                    notice = unconfirmed
                    unsure = asked
                    if (edit == null) generation++
                }
            }
        }
    }

    fun toggle(rule: RuleItem) = send(
        unconfirmed = "바뀌었는지 확인하지 못했습니다. 새로고침해 확인해 주세요.",
        failed = "규칙을 바꾸지 못했습니다. 다시 시도해 주세요.",
        asked = rule.copy(enabled = !rule.enabled),
    ) { client.setEnabled(rule.id, !rule.enabled) }

    fun save(current: RuleEdit) = send(
        unconfirmed = "저장됐는지 확인하지 못했습니다. 연결을 확인하고 다시 저장해 주세요.",
        failed = "저장하지 못했습니다. 다시 시도해 주세요.",
    ) { client.update(current.rule.id, current.text.trim()) }

    fun delete(rule: RuleItem) = send(
        unconfirmed = "지워졌는지 확인하지 못했습니다. 다시 시도해 주세요.",
        failed = "지우지 못했습니다. 다시 시도해 주세요.",
    ) { client.delete(rule.id) }

    val current = edit
    val tooLong = current?.let { lengthNotice(it.text.trim(), RULE_MAX_CHARS) }
    OpenPickleSheet(
        onDismiss = onDismiss,
        onBack = onBack,
        dismissible = !busy && current?.changed != true,
        unsaved = current?.changed == true,
        confirm = current?.takeIf { confirmingDelete }?.let {
            SheetConfirm(
                question = "이 규칙을 지울까요? 잘못 지웠으면 바로 채팅에서 \"방금 지운 규칙 되돌려 줘\"라고 말해 주세요.",
                action = if (busy) "지우는 중…" else "지우기",
                enabled = !busy,
                onConfirm = { delete(it.rule) },
                onCancel = { confirmingDelete = false },
            )
        },
        actions = { close ->
            if (current == null) {
                SecondaryButton("닫기", close, Modifier.weight(1f), enabled = !busy)
            } else {
                SecondaryButton("취소", { open(null) }, Modifier.weight(1f), enabled = !busy)
                PrimaryButton(
                    if (busy) "확인하는 중…" else "저장",
                    { save(current) },
                    Modifier.weight(1.4f),
                    enabled = !busy && current.changed && current.text.isNotBlank() && tooLong == null,
                )
            }
        },
    ) {
        if (current == null) {
            RuleList(
                state, notice, busy,
                onRefresh = {
                    state = null
                    notice = null
                    generation++
                },
                onOpen = { open(RuleEdit(it)) },
                onToggle = ::toggle,
            )
        } else {
            SheetTitle("규칙 고치기")
            val works = if (current.rule.enabled) "비서가 다음 답부터 이대로 합니다." else "꺼 둔 규칙입니다. 목록에서 켜야 비서가 이대로 합니다."
            Text(
                "$works 저장할 때 지킬 수 있는 규칙인지 확인하느라 20초쯤 걸릴 수 있습니다.",
                modifier = Modifier.padding(top = 4.dp, bottom = 12.dp),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            SheetField(
                value = current.text,
                onValueChange = {
                    edit = current.copy(text = it)
                    notice = null
                },
                label = "규칙",
                enabled = !busy,
                singleLine = false,
                minLines = 3,
            )
            (notice ?: tooLong)?.let { SheetNotice(it, isError = true, Modifier.padding(top = 10.dp)) }
            if (current.rule.said.isNotBlank()) {
                Text(
                    "내가 한 말",
                    modifier = Modifier.padding(top = 14.dp, bottom = 3.dp),
                    style = MaterialTheme.typography.bodySmall,
                    color = LocalOpenPickleColors.current.inkTertiary,
                )
                Text(current.rule.said, style = MaterialTheme.typography.bodyMedium)
            }
            PlainTextButton(
                "이 규칙 지우기",
                { confirmingDelete = true },
                Modifier.padding(top = 6.dp).offset(x = (-10).dp),
                enabled = !busy,
            )
        }
    }
}

@Composable
private fun RuleList(
    state: RuleListState?,
    notice: String?,
    busy: Boolean,
    onRefresh: () -> Unit,
    onOpen: (RuleItem) -> Unit,
    onToggle: (RuleItem) -> Unit,
) {
    val hairline = LocalOpenPickleColors.current.hairline
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        SheetTitle("규칙", Modifier.weight(1f))
        if (!busy && (state is RuleListState.Available || state == RuleListState.Unavailable)) {
            IconAction(R.drawable.ic_refresh, "새로고침", onRefresh, Modifier.offset(x = 14.dp))
        }
    }
    Text(
        "앞으로 이렇게 해 달라고 한 것 · 누르면 고칠 수 있습니다",
        modifier = Modifier.padding(bottom = 10.dp),
        style = MaterialTheme.typography.bodySmall,
        color = LocalOpenPickleColors.current.inkTertiary,
    )
    notice?.let { SheetNotice(it, isError = true, Modifier.padding(bottom = 10.dp)) }
    HorizontalDivider(color = hairline)
    when (state) {
        null -> SheetSkeleton("규칙을 확인하는 중…")
        RuleListState.Unsupported -> SheetMessage("이 서버에는 규칙이 없습니다. 서버를 업데이트하면 쓸 수 있습니다.")
        RuleListState.SignInRequired -> SheetMessage("규칙을 읽을 수 없습니다. 서버 주소와 토큰을 확인하세요.")
        RuleListState.InsecureConnection -> SheetMessage("규칙을 보려면 HTTPS 서버 연결이 필요합니다.")
        RuleListState.Unavailable -> SheetMessage("규칙을 확인하지 못했습니다. 새로고침해 보세요.")
        is RuleListState.Available -> if (state.items.isEmpty()) {
            SheetMessage("아직 규칙이 없습니다. 채팅에서 \"앞으로 이렇게 해 줘\"라고 말하면 여기에 모입니다.", R.drawable.ic_rule)
        } else {
            state.items.forEachIndexed { index, rule ->
                if (index > 0) HorizontalDivider(color = hairline)
                RuleRow(rule, busy, onOpen = { onOpen(rule) }, onToggle = { onToggle(rule) })
            }
        }
    }
}

@Composable
private fun RuleRow(rule: RuleItem, busy: Boolean, onOpen: () -> Unit, onToggle: () -> Unit) {
    val extras = LocalOpenPickleColors.current
    val quiet = if (rule.enabled) MaterialTheme.colorScheme.onSurfaceVariant else extras.inkTertiary
    val toggleLabel = if (rule.enabled) "끄기" else "켜기"
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
        Column(
            modifier = Modifier
                .weight(1f)
                .clickable(enabled = !busy, onClickLabel = "고치기", role = Role.Button, onClick = onOpen)
                .padding(top = 13.dp, bottom = 14.dp),
            verticalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            Text(
                rule.instruction,
                style = MaterialTheme.typography.bodyMedium,
                color = if (rule.enabled) MaterialTheme.colorScheme.onSurface else quiet,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
            )
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                Box(Modifier.size(5.dp).background(if (rule.enabled) extras.success else extras.minor, CircleShape))
                Text(if (rule.enabled) "켜짐" else "꺼짐", style = MaterialTheme.typography.bodySmall, color = quiet)
            }
        }
        PlainTextButton(
            text = toggleLabel,
            onClick = onToggle,
            modifier = Modifier.padding(top = 2.dp).offset(x = 10.dp)
                .semantics { contentDescription = "${rule.instruction} $toggleLabel" },
            enabled = !busy,
        )
    }
}
