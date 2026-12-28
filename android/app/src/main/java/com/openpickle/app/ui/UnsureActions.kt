package com.openpickle.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.ui.theme.LocalOpenPickleColors

/** 됐는지 모르게 끝난 일에 서버가 남기는 답의 끝 문장(approvals.UNSURE_SAID). */
internal const val UNSURE_SAID = "이미 됐을 수 있어 다시 하지 않았습니다. 확인해 보고 됐는지 알려 주세요."

/** 새것부터 받은 승인에서 서버가 결과를 모르는 일만, 오래된 것부터. 옛 서버는 execution 으로 고르지 못해 다른 승인도 준다. */
internal fun List<ApprovalDto>.unsure(): Map<String, ApprovalDto> = asReversed().filter { it.execution == "unknown" }.associateBy { it.id }

/** 답 [bubble] 아래에서 됐는지 알려 줄 일들. 다 쓴 답에만 둔다. */
internal fun unsureUnder(bubble: ChatBubble, byTask: Map<String, List<ApprovalDto>>): List<ApprovalDto> =
    if (bubble.fromUser || bubble.isError || bubble.live != null || bubble.createdAt == null) emptyList()
    else byTask[bubble.taskId].orEmpty()

/** 됐는지 모르게 끝난 일마다 한 줄. 알려 주면 단추 자리에 그 말이 남는다. 하나뿐이면 무슨 일인지는 바로 위의 답에 있다. */
@Composable
internal fun UnsureActions(items: List<ApprovalDto>, telling: Set<String>, onTell: (ApprovalDto, Boolean) -> Unit) {
    if (items.isEmpty()) return
    val muted = LocalOpenPickleColors.current.inkTertiary
    Column(Modifier.fillMaxWidth().padding(start = 1.dp, top = 10.dp), Arrangement.spacedBy(10.dp)) {
        items.forEach { item ->
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                if (items.size > 1) Text(
                    item.summary.lineSequence().first(), style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                when (item.settled) {
                    null -> Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        val enabled = item.id !in telling
                        SecondaryButton("됐음", { onTell(item, true) }, enabled = enabled)
                        SecondaryButton("안 됐음", { onTell(item, false) }, enabled = enabled)
                    }
                    "done" -> Text("됐다고 하셨습니다.", style = MaterialTheme.typography.bodySmall, color = muted)
                    "redone" -> Text("다시 해서 됐습니다.", style = MaterialTheme.typography.bodySmall, color = muted)
                    else -> Text("안 됐다고 하셨습니다.", style = MaterialTheme.typography.bodySmall, color = muted)
                }
            }
        }
    }
}
