package com.openpickle.app.ui

import androidx.annotation.DrawableRes
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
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
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.ScheduleListClient
import com.openpickle.app.data.ScheduleListState
import com.openpickle.app.data.ScheduleSummary
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import com.openpickle.app.ui.theme.tabular

@Composable
internal fun ScheduleListDialog(client: ScheduleListClient, onDismiss: () -> Unit) {
    var generation by remember(client) { mutableIntStateOf(0) }
    var state by remember(client, generation) { mutableStateOf<ScheduleListState?>(null) }
    LaunchedEffect(client, generation) { state = client.list() }

    OpenPickleSheet(
        onDismiss = onDismiss,
        actions = { close -> SecondaryButton("닫기", close, Modifier.weight(1f)) },
    ) {
        ScheduleListContent(state, onRefresh = { generation++ })
    }
}

@Composable
internal fun ScheduleListContent(state: ScheduleListState?, onRefresh: () -> Unit) {
    val hairline = LocalOpenPickleColors.current.hairline
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        SheetTitle("스케줄", Modifier.weight(1f))
        if (state is ScheduleListState.Available || state == ScheduleListState.Unavailable) {
            IconAction(R.drawable.ic_refresh, "새로고침", onRefresh, Modifier.offset(x = 14.dp))
        }
    }
    Text(
        "서버에 등록된 스케줄 · 읽기 전용",
        modifier = Modifier.padding(bottom = 10.dp),
        style = MaterialTheme.typography.bodySmall,
        color = LocalOpenPickleColors.current.inkTertiary,
    )
    HorizontalDivider(color = hairline)
    when (state) {
        null -> ScheduleSkeleton()
        ScheduleListState.Unsupported -> ScheduleMessage("이 서버에서 스케줄 목록을 제공하지 않습니다.")
        ScheduleListState.SignInRequired -> ScheduleMessage("목록을 읽을 수 없습니다. 서버 주소와 토큰을 확인하세요.")
        ScheduleListState.InsecureConnection -> ScheduleMessage("스케줄 목록을 보려면 HTTPS 서버 연결이 필요합니다.")
        ScheduleListState.Unavailable -> {
            ScheduleMessage("스케줄 목록을 확인하지 못했습니다. 다시 확인할 수 있습니다.")
            PlainTextButton("새로고침", onRefresh, Modifier.offset(x = (-10).dp))
        }
        is ScheduleListState.Available -> if (state.items.isEmpty()) {
            ScheduleMessage("등록된 스케줄이 없습니다.", R.drawable.ic_clock)
        } else {
            state.items.forEachIndexed { index, schedule ->
                if (index > 0) HorizontalDivider(color = hairline)
                ScheduleListRow(schedule)
            }
        }
    }
}

@Composable
private fun ScheduleMessage(text: String, @DrawableRes icon: Int = R.drawable.ic_alert_circle) {
    Row(
        modifier = Modifier.padding(vertical = 18.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(painterResource(icon), null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(text, style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
private fun ScheduleSkeleton() {
    val block = LocalOpenPickleColors.current.userBubble
    Column(Modifier.fillMaxWidth().semantics { contentDescription = "스케줄을 확인하는 중…" }) {
        repeat(3) {
            Column(Modifier.padding(vertical = 16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Spacer(Modifier.fillMaxWidth(0.6f).height(12.dp).background(block, MaterialTheme.shapes.small))
                Spacer(Modifier.fillMaxWidth(0.4f).height(12.dp).background(block, MaterialTheme.shapes.small))
            }
        }
    }
}

@Composable
private fun ScheduleListRow(schedule: ScheduleSummary) {
    val extras = LocalOpenPickleColors.current
    val scheme = MaterialTheme.colorScheme
    val type = when (schedule.type) {
        "once" -> "한 번"
        "interval" -> "반복"
        "daily" -> "매일"
        else -> "유형 미확인"
    }
    val lastStatus = when (schedule.lastStatus) {
        "running" -> "실행 중"
        "completed" -> "완료"
        "failed" -> "실패"
        null -> "아직 없음"
        else -> "상태 미확인"
    }
    val lastColor = when (schedule.lastStatus) {
        "running" -> scheme.onSurface
        "failed" -> scheme.error
        null -> extras.inkTertiary
        else -> scheme.onSurfaceVariant
    }
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .semantics(mergeDescendants = true) {}
            .padding(top = 13.dp, bottom = 14.dp),
        verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        Text(schedule.title, style = MaterialTheme.typography.titleSmall,
            maxLines = 2, overflow = TextOverflow.Ellipsis)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
            Text(type, style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant)
            Text("·", Modifier.clearAndSetSemantics {}, style = MaterialTheme.typography.bodySmall, color = extras.minor)
            Box(Modifier.size(5.dp).background(if (schedule.enabled) extras.success else extras.minor, CircleShape))
            Text(
                if (schedule.enabled) "켜짐" else "꺼짐",
                style = MaterialTheme.typography.bodySmall,
                color = if (schedule.enabled) scheme.onSurfaceVariant else extras.inkTertiary,
            )
        }
        if (schedule.enabled) {
            ScheduleValue("다음 실행", schedule.nextRunLabel ?: "확인할 수 없음", scheme.onSurface)
        }
        ScheduleValue(
            "최근 실행", lastStatus, lastColor,
            emphasized = schedule.lastStatus == "running" || schedule.lastStatus == "failed",
        )
    }
}

@Composable
private fun ScheduleValue(label: String, value: String, color: Color, emphasized: Boolean = false) {
    Row {
        Text(
            label,
            modifier = Modifier.widthIn(min = 64.dp).padding(end = 8.dp).alignByBaseline(),
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
        Text(
            value,
            modifier = Modifier.weight(1f).alignByBaseline(),
            style = MaterialTheme.typography.bodyMedium.tabular(),
            fontWeight = if (emphasized) FontWeight.SemiBold else FontWeight.Normal,
            color = color,
        )
    }
}
