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
import androidx.compose.material3.Checkbox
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.SCHEDULE_DAILY
import com.openpickle.app.data.SCHEDULE_INTERVAL
import com.openpickle.app.data.SCHEDULE_ONCE
import com.openpickle.app.data.ScheduleDraft
import com.openpickle.app.data.ScheduleListClient
import com.openpickle.app.data.ScheduleListState
import com.openpickle.app.data.ScheduleSummary
import com.openpickle.app.data.ScheduleWrite
import com.openpickle.app.data.ScheduleWriteOutcome
import com.openpickle.app.data.conditionLabel
import com.openpickle.app.data.deviceTimeZone
import com.openpickle.app.data.scheduleWhenLabel
import com.openpickle.app.data.scheduleWrite
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import com.openpickle.app.ui.theme.tabular
import kotlinx.coroutines.launch

/** 스케줄 시트. 목록을 보고, 켜고 끄고, 새 스케줄을 만든다. */
@Composable
internal fun ScheduleListDialog(client: ScheduleListClient, onDismiss: () -> Unit) {
    var generation by remember(client) { mutableIntStateOf(0) }
    var state by remember(client, generation) { mutableStateOf<ScheduleListState?>(null) }
    var draft by remember { mutableStateOf<ScheduleDraft?>(null) }
    var saving by remember { mutableStateOf(false) }
    var busyId by remember { mutableStateOf<String?>(null) }
    var notice by remember { mutableStateOf<String?>(null) }
    val timezone = remember { deviceTimeZone() }
    val scope = rememberCoroutineScope()

    LaunchedEffect(client, generation) { state = client.list() }

    fun explain(result: ScheduleWriteOutcome, fallback: String) {
        notice = when (result) {
            is ScheduleWriteOutcome.Rejected -> result.message
            ScheduleWriteOutcome.SignInRequired -> "서버 주소와 토큰을 확인하세요."
            ScheduleWriteOutcome.InsecureConnection -> "HTTPS 서버 연결이 필요합니다."
            ScheduleWriteOutcome.Unsupported -> "이 서버에서는 스케줄을 바꿀 수 없습니다."
            else -> fallback
        }
    }

    fun save() {
        val current = draft ?: return
        if (saving) return
        when (val write = scheduleWrite(current, timezone)) {
            is ScheduleWrite.Invalid -> notice = write.message
            is ScheduleWrite.Ready -> {
                saving = true
                notice = null
                scope.launch {
                    val result = client.create(write.body)
                    saving = false
                    if (result is ScheduleWriteOutcome.Saved) {
                        draft = null
                        generation++
                    } else {
                        explain(result, "스케줄을 만들지 못했습니다. 다시 시도해 주세요.")
                    }
                }
            }
        }
    }

    fun toggle(schedule: ScheduleSummary) {
        if (busyId != null || saving) return
        busyId = schedule.id
        notice = null
        scope.launch {
            val result = client.setEnabled(schedule.id, !schedule.enabled)
            busyId = null
            if (result is ScheduleWriteOutcome.Saved) generation++ else {
                explain(result, "스케줄을 바꾸지 못했습니다. 다시 시도해 주세요.")
            }
        }
    }

    OpenPickleSheet(
        onDismiss = onDismiss,
        dismissible = !saving,
        actions = { close ->
            if (draft == null) {
                SecondaryButton("추가", { draft = ScheduleDraft(); notice = null }, Modifier.weight(1f))
                PrimaryButton("닫기", close, Modifier.weight(1.4f))
            } else {
                SecondaryButton("취소", { draft = null; notice = null }, Modifier.weight(1f), enabled = !saving)
                PrimaryButton(
                    text = if (saving) "저장 중…" else "저장",
                    onClick = ::save,
                    modifier = Modifier.weight(1.4f),
                    enabled = !saving,
                )
            }
        },
    ) {
        val current = draft
        if (current == null) {
            ScheduleListContent(
                state = state,
                notice = notice,
                busyId = busyId,
                onRefresh = { generation++ },
                onToggle = ::toggle,
            )
        } else {
            ScheduleEditor(current, notice, saving, onChange = { draft = it })
        }
    }
}

@Composable
internal fun ScheduleListContent(
    state: ScheduleListState?,
    notice: String? = null,
    busyId: String? = null,
    onRefresh: () -> Unit,
    onToggle: (ScheduleSummary) -> Unit = {},
) {
    val hairline = LocalOpenPickleColors.current.hairline
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        SheetTitle("스케줄", Modifier.weight(1f))
        if (state is ScheduleListState.Available || state == ScheduleListState.Unavailable) {
            IconAction(R.drawable.ic_refresh, "새로고침", onRefresh, Modifier.offset(x = 14.dp))
        }
    }
    Text(
        "서버에 등록된 스케줄 · 여기서 켜고 끌 수 있습니다",
        modifier = Modifier.padding(bottom = 10.dp),
        style = MaterialTheme.typography.bodySmall,
        color = LocalOpenPickleColors.current.inkTertiary,
    )
    notice?.let { Notice(it, MaterialTheme.colorScheme.error, Modifier.padding(bottom = 10.dp)) }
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
                ScheduleListRow(schedule, busy = busyId == schedule.id, onToggle = { onToggle(schedule) })
            }
        }
    }
}

@Composable
private fun ScheduleEditor(
    draft: ScheduleDraft,
    notice: String?,
    saving: Boolean,
    onChange: (ScheduleDraft) -> Unit,
) {
    SheetTitle("스케줄 추가")
    Text(
        "정한 시각에 비서가 지시한 일을 합니다.",
        modifier = Modifier.padding(top = 4.dp, bottom = 12.dp),
        style = MaterialTheme.typography.bodyMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    SheetField(
        value = draft.title,
        onValueChange = { onChange(draft.copy(title = it)) },
        label = "이름",
        placeholder = "예: 아침 날씨",
        enabled = !saving,
    )
    Spacer(Modifier.height(10.dp))
    SheetField(
        value = draft.prompt,
        onValueChange = { onChange(draft.copy(prompt = it)) },
        label = "무엇을 할지",
        placeholder = "예: 오늘 날씨와 우산이 필요한지 알려 줘",
        enabled = !saving,
        singleLine = false,
        minLines = 2,
    )
    Spacer(Modifier.height(10.dp))
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(2.dp)) {
        listOf(SCHEDULE_ONCE to "한 번", SCHEDULE_INTERVAL to "반복", SCHEDULE_DAILY to "매일").forEach { (type, label) ->
            val selected = draft.type == type
            PlainTextButton(
                text = if (selected) "✓ $label" else label,
                onClick = { onChange(draft.copy(type = type)) },
                enabled = !saving,
            )
        }
    }
    Spacer(Modifier.height(6.dp))
    when (draft.type) {
        SCHEDULE_INTERVAL -> SheetField(
            value = draft.intervalMinutes,
            onValueChange = { onChange(draft.copy(intervalMinutes = it)) },
            label = "간격(분)",
            placeholder = "예: 30",
            hint = "1분 이상",
            enabled = !saving,
        )
        SCHEDULE_DAILY -> SheetField(
            value = draft.dailyTime,
            onValueChange = { onChange(draft.copy(dailyTime = it)) },
            label = "시각",
            placeholder = "예: 09:00",
            hint = "24시간제 HH:MM",
            enabled = !saving,
        )
        else -> SheetField(
            value = draft.runAt,
            onValueChange = { onChange(draft.copy(runAt = it)) },
            label = "시각",
            placeholder = "예: 2026-12-31 09:00",
            hint = "yyyy-MM-dd HH:mm",
            enabled = !saving,
        )
    }
    Spacer(Modifier.height(10.dp))
    SheetField(
        value = draft.condition,
        onValueChange = { onChange(draft.copy(condition = it)) },
        label = "조건 (선택)",
        placeholder = "예: 내일 비가 올 때만",
        enabled = !saving,
        singleLine = false,
        minLines = 1,
    )
    CheckRow(
        text = "조건이 맞으면 스케줄을 멈춘다",
        checked = draft.stopWhenMet,
        enabled = !saving,
        onCheckedChange = { onChange(draft.copy(stopWhenMet = it)) },
    )
    CheckRow(
        text = "지난 실행과 같으면 알리지 않는다",
        checked = draft.silentIfUnchanged,
        enabled = !saving,
        onCheckedChange = { onChange(draft.copy(silentIfUnchanged = it)) },
    )
    notice?.let { Notice(it, MaterialTheme.colorScheme.error, Modifier.padding(top = 10.dp)) }
}

@Composable
private fun CheckRow(text: String, checked: Boolean, enabled: Boolean, onCheckedChange: (Boolean) -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Checkbox(checked = checked, onCheckedChange = onCheckedChange, enabled = enabled)
        Text(text, style = MaterialTheme.typography.bodyMedium)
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
private fun ScheduleListRow(schedule: ScheduleSummary, busy: Boolean, onToggle: () -> Unit) {
    val extras = LocalOpenPickleColors.current
    val scheme = MaterialTheme.colorScheme
    val type = when (schedule.type) {
        "once" -> "한 번"
        "interval" -> "반복"
        "daily" -> "매일"
        else -> "유형 미확인"
    }
    val whenLabel = scheduleWhenLabel(schedule.type, schedule.dailyTime, schedule.intervalSeconds)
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
    Row(
        modifier = Modifier.fillMaxWidth().padding(top = 13.dp, bottom = 6.dp),
        verticalAlignment = Alignment.Top,
    ) {
        Column(
            modifier = Modifier.weight(1f).semantics(mergeDescendants = true) {},
            verticalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            Text(schedule.title, style = MaterialTheme.typography.titleSmall,
                maxLines = 2, overflow = TextOverflow.Ellipsis)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(whenLabel ?: type, style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant)
                Text("·", Modifier.clearAndSetSemantics {}, style = MaterialTheme.typography.bodySmall, color = extras.minor)
                Box(Modifier.size(5.dp).background(if (schedule.enabled) extras.success else extras.minor, CircleShape))
                Text(
                    if (schedule.enabled) "켜짐" else "꺼짐",
                    style = MaterialTheme.typography.bodySmall,
                    color = if (schedule.enabled) scheme.onSurfaceVariant else extras.inkTertiary,
                )
            }
            conditionLabel(schedule.condition, schedule.stopWhenMet, schedule.conditionMet)?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant)
            }
            if (schedule.enabled) {
                ScheduleValue("다음 실행", schedule.nextRunLabel ?: "확인할 수 없음", scheme.onSurface)
            }
            ScheduleValue(
                "최근 실행", lastStatus, lastColor,
                emphasized = schedule.lastStatus == "running" || schedule.lastStatus == "failed",
            )
        }
        PlainTextButton(
            text = when {
                busy -> "바꾸는 중…"
                schedule.enabled -> "끄기"
                else -> "켜기"
            },
            onClick = onToggle,
            enabled = !busy,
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
