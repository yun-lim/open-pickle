package com.openpickle.app.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.RecentConversation
import com.openpickle.app.ui.theme.LocalOpenPickleColors

/**
 * 최근 대화 전환 시트 (docs/DESIGN.md v3, ScheduleListDialog 와 같은 셸).
 * 목록은 이 기기에 저장된 제목·시각만 보여 주고, 고른 대화의 메시지는 서버에서 다시 불러온다.
 * 줄마다 내보내기와 지우기를 둔다. 지우기는 한 번 더 확인하고, 서버가 거절하면 그 이유를 보여 준다.
 */
@Composable
internal fun ConversationListDialog(
    recent: List<RecentConversation>,
    currentConversationId: String?,
    onSelect: (RecentConversation) -> Unit,
    onDismiss: () -> Unit,
    busyId: String? = null,
    notice: String? = null,
    onExport: (RecentConversation) -> Unit = {},
    onDelete: (RecentConversation) -> Unit = {},
) {
    val hairline = LocalOpenPickleColors.current.hairline
    var confirmingId by remember { mutableStateOf<String?>(null) }
    OpenPickleSheet(
        onDismiss = onDismiss,
        dismissible = busyId == null,
        actions = { close -> SecondaryButton("닫기", close, Modifier.weight(1f)) },
    ) {
        SheetTitle("대화 목록")
        Text(
            "최근 대화 · 이 기기에 기록",
            modifier = Modifier.padding(top = 4.dp, bottom = 10.dp),
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
        notice?.let { Notice(it, MaterialTheme.colorScheme.error, Modifier.padding(bottom = 10.dp)) }
        HorizontalDivider(color = hairline)
        if (recent.isEmpty()) {
            Row(
                modifier = Modifier.padding(vertical = 18.dp),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(
                    painterResource(R.drawable.ic_clock), null, Modifier.size(18.dp),
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text("최근 대화가 없습니다.", style = MaterialTheme.typography.bodyMedium)
            }
        } else {
            recent.forEachIndexed { index, conversation ->
                if (index > 0) HorizontalDivider(color = hairline)
                ConversationRow(
                    conversation = conversation,
                    selected = conversation.id == currentConversationId,
                    busy = busyId == conversation.id,
                    confirming = confirmingId == conversation.id,
                    onClick = { onSelect(conversation) },
                    onExport = { confirmingId = null; onExport(conversation) },
                    onAskDelete = { confirmingId = conversation.id },
                    onCancelDelete = { confirmingId = null },
                    onDelete = { confirmingId = null; onDelete(conversation) },
                )
            }
        }
    }
}

@Composable
private fun ConversationRow(
    conversation: RecentConversation,
    selected: Boolean,
    busy: Boolean,
    confirming: Boolean,
    onClick: () -> Unit,
    onExport: () -> Unit,
    onAskDelete: () -> Unit,
    onCancelDelete: () -> Unit,
    onDelete: () -> Unit,
) {
    val extras = LocalOpenPickleColors.current
    val time = conversationTimeLabel(conversation.updatedAt)
    Column(Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(
                modifier = Modifier
                    .weight(1f)
                    .heightIn(min = 48.dp)
                    .clickable(role = Role.Button, enabled = !busy, onClick = onClick)
                    .semantics { if (selected) this.selected = true }
                    .padding(top = 12.dp, bottom = 13.dp),
                verticalArrangement = Arrangement.spacedBy(3.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        conversation.title,
                        modifier = Modifier.weight(1f),
                        style = MaterialTheme.typography.titleSmall,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                    if (selected) {
                        Text(
                            "현재",
                            modifier = Modifier.padding(start = 8.dp),
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                if (time.isNotEmpty()) {
                    Text(time, style = MaterialTheme.typography.bodySmall, color = extras.inkTertiary)
                }
            }
            if (busy) {
                Text(
                    "처리 중…",
                    modifier = Modifier.padding(start = 6.dp),
                    style = MaterialTheme.typography.bodySmall,
                    color = extras.inkTertiary,
                )
            } else {
                IconAction(R.drawable.ic_share, "${conversation.title} 내보내기", onExport)
                IconAction(R.drawable.ic_trash, "${conversation.title} 지우기", onAskDelete)
            }
        }
        if (confirming) {
            Text(
                "이 대화와 첨부 파일을 지울까요? 되돌릴 수 없습니다.",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurface,
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                PlainTextButton("지우기", onDelete)
                PlainTextButton("그만두기", onCancelDelete)
            }
        }
    }
}
