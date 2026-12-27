package com.openpickle.app.ui

import androidx.annotation.DrawableRes
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.ScheduleDraft
import com.openpickle.app.data.ScheduleListClient
import com.openpickle.app.data.ScheduleListState
import com.openpickle.app.data.ScheduleSummary
import com.openpickle.app.data.ScheduleWrite
import com.openpickle.app.data.ScheduleWriteOutcome
import com.openpickle.app.data.conditionLabel
import com.openpickle.app.data.deviceTimeZone
import com.openpickle.app.data.lastResultLine
import com.openpickle.app.data.momentText
import com.openpickle.app.data.newScheduleDraft
import com.openpickle.app.data.nextRunText
import com.openpickle.app.data.runsInPast
import com.openpickle.app.data.scheduleDraft
import com.openpickle.app.data.schedulePatch
import com.openpickle.app.data.scheduleWhenText
import com.openpickle.app.data.scheduleWrite
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import com.openpickle.app.ui.theme.tabular
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZonedDateTime
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private const val PAST_TIME = "이미 지난 시각입니다. 새로 골라 주세요."

/** 고치는 중인 스케줄. [schedule] 이 null 이면 새로 만든다. */
private data class ScheduleEdit(
    val schedule: ScheduleSummary?,
    val before: ScheduleDraft,
    val draft: ScheduleDraft = before,
    /** 만들기를 보냈지만 만들어졌는지 모르는 상태. */
    val unsure: Boolean = false,
) {
    val changed get() = draft != before
}

private data class ScheduleNotice(val text: String, val isError: Boolean = true)

/** 스케줄 시트. 목록을 보고, 만들고, 고치고, 켜고 끄고, 지우고, 지금 실행한다. */
@Composable
internal fun ScheduleListDialog(client: ScheduleListClient, onDismiss: () -> Unit) {
    var generation by remember(client) { mutableIntStateOf(0) }
    var state by remember(client) { mutableStateOf<ScheduleListState?>(null) }
    var edit by remember { mutableStateOf<ScheduleEdit?>(null) }
    var busy by remember { mutableStateOf(false) }
    var confirmingDelete by remember { mutableStateOf(false) }
    var notice by remember { mutableStateOf<ScheduleNotice?>(null) }
    val scope = rememberCoroutineScope()
    val items = (state as? ScheduleListState.Available)?.items.orEmpty()

    LaunchedEffect(client, generation) { state = client.list() }

    // 실행 중인 것이 있으면 끝날 때까지 목록을 다시 읽는다.
    val running = items.any { it.lastStatus == "running" }
    LaunchedEffect(client, running) {
        while (running) {
            delay(5_000)
            val listed = client.list()
            if (listed is ScheduleListState.Available && !busy) state = listed
        }
    }

    fun open(next: ScheduleEdit?, message: ScheduleNotice? = null) {
        edit = next
        confirmingDelete = false
        notice = message
    }

    fun show(saved: ScheduleSummary) {
        val replaced = items.map { if (it.id == saved.id) saved else it }
        state = ScheduleListState.Available(if (saved in replaced) replaced else listOf(saved) + items)
    }

    /** 한 번에 하나만 보낸다. 실패하면 입력을 그대로 두고 이유를 보인다. */
    fun send(unconfirmed: String, failed: String, call: suspend () -> ScheduleWriteOutcome, done: (ScheduleWriteOutcome) -> Unit) {
        if (busy) return
        busy = true
        notice = null
        scope.launch {
            val outcome = try {
                call()
            } finally {
                busy = false
            }
            when (outcome) {
                is ScheduleWriteOutcome.Saved, ScheduleWriteOutcome.Done -> done(outcome)
                ScheduleWriteOutcome.NotFound -> {
                    open(null, ScheduleNotice("이미 지워진 스케줄입니다."))
                    generation++
                }
                is ScheduleWriteOutcome.Rejected -> notice = ScheduleNotice(outcome.message)
                ScheduleWriteOutcome.SignInRequired -> notice = ScheduleNotice("서버 주소와 토큰을 확인하세요.")
                ScheduleWriteOutcome.InsecureConnection -> notice = ScheduleNotice("HTTPS 서버 연결이 필요합니다.")
                ScheduleWriteOutcome.Unavailable -> notice = ScheduleNotice(failed)
                ScheduleWriteOutcome.Unconfirmed -> {
                    edit = edit?.copy(unsure = true)
                    notice = ScheduleNotice(unconfirmed)
                }
            }
        }
    }

    fun save() {
        val current = edit ?: return
        val timezone = current.schedule?.timezone ?: deviceTimeZone()
        val body = when (val write = scheduleWrite(current.draft, timezone)) {
            is ScheduleWrite.Invalid -> {
                notice = ScheduleNotice(write.message)
                return
            }
            is ScheduleWrite.Ready -> write.body
        }
        if (runsInPast(current.draft, timezone, Instant.now())) {
            notice = ScheduleNotice(PAST_TIME)
            return
        }
        send(
            unconfirmed = "저장됐는지 확인하지 못했습니다. 연결을 확인하고 다시 저장해 주세요.",
            failed = "저장하지 못했습니다. 다시 시도해 주세요.",
            call = {
                if (current.schedule == null) {
                    client.create(body, items.map { it.id }.toSet(), current.unsure)
                } else {
                    val before = scheduleWrite(current.before, timezone) as? ScheduleWrite.Ready
                    client.update(current.schedule.id, schedulePatch(before?.body, body))
                }
            },
        ) { outcome ->
            if (outcome is ScheduleWriteOutcome.Saved) show(outcome.schedule)
            open(null)
        }
    }

    fun toggle(schedule: ScheduleSummary) {
        val before = scheduleDraft(schedule, LocalDateTime.now())
        val turnedOn = before.copy(enabled = true)
        if (!schedule.enabled && runsInPast(turnedOn, schedule.timezone, Instant.now())) {
            open(ScheduleEdit(schedule, before, turnedOn), ScheduleNotice(PAST_TIME))
            return
        }
        send(
            unconfirmed = "바뀌었는지 확인하지 못했습니다. 새로고침해 확인해 주세요.",
            failed = "스케줄을 바꾸지 못했습니다. 다시 시도해 주세요.",
            call = { client.setEnabled(schedule.id, !schedule.enabled) },
        ) { if (it is ScheduleWriteOutcome.Saved) show(it.schedule) }
    }

    fun runNow(schedule: ScheduleSummary) = send(
        unconfirmed = "실행됐는지 확인하지 못했습니다. 목록에서 최근 실행을 확인해 주세요.",
        failed = "실행하지 못했습니다. 다시 시도해 주세요.",
        call = { client.run(schedule.id) },
    ) {
        open(null, ScheduleNotice("실행을 시작했습니다. 끝나면 최근 실행에 보입니다.", isError = false))
        show(schedule.copy(lastStatus = "running"))
    }

    fun delete(schedule: ScheduleSummary) = send(
        unconfirmed = "지워졌는지 확인하지 못했습니다. 다시 시도해 주세요.",
        failed = "지우지 못했습니다. 다시 시도해 주세요.",
        call = { client.delete(schedule.id) },
    ) {
        open(null)
        state = ScheduleListState.Available(items - schedule)
        generation++
    }

    OpenPickleSheet(
        onDismiss = onDismiss,
        // 고치던 내용이 있으면 바깥을 눌러도 닫지 않는다. 버리려면 취소를 누른다.
        dismissible = !busy && edit?.changed != true,
        actions = { close ->
            if (edit == null) {
                SecondaryButton(
                    "추가",
                    { open(ScheduleEdit(null, newScheduleDraft(LocalDateTime.now()))) },
                    Modifier.weight(1f),
                    enabled = !busy && state is ScheduleListState.Available,
                )
                PrimaryButton("닫기", close, Modifier.weight(1.4f), enabled = !busy)
            } else {
                SecondaryButton("취소", { open(null) }, Modifier.weight(1f), enabled = !busy)
                PrimaryButton(
                    text = if (busy) "처리 중…" else "저장",
                    onClick = ::save,
                    modifier = Modifier.weight(1.4f),
                    enabled = !busy && edit?.changed == true,
                )
            }
        },
    ) {
        val current = edit
        if (current == null) {
            ScheduleListContent(
                state = state,
                notice = notice,
                busy = busy,
                now = ZonedDateTime.now(),
                onRefresh = {
                    state = null
                    notice = null
                    generation++
                },
                onOpen = { open(ScheduleEdit(it, scheduleDraft(it, LocalDateTime.now()))) },
                onToggle = ::toggle,
            )
        } else {
            val schedule = current.schedule
            ScheduleEditor(
                draft = current.draft,
                isNew = schedule == null,
                timezone = schedule?.timezone?.takeIf { it != deviceTimeZone() },
                enabled = !busy,
                onChange = { edit = current.copy(draft = it) },
            )
            notice?.let { NoticeLine(it, Modifier.padding(top = 10.dp)) }
            if (schedule != null) {
                ScheduleActions(
                    canRun = !busy && !current.changed && schedule.enabled,
                    busy = busy,
                    confirmingDelete = confirmingDelete,
                    onRun = { runNow(schedule) },
                    onAskDelete = { confirmingDelete = it },
                    onDelete = { delete(schedule) },
                )
            }
        }
    }
}

@Composable
private fun NoticeLine(notice: ScheduleNotice, modifier: Modifier = Modifier) = Notice(
    notice.text,
    if (notice.isError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
    modifier,
)

@Composable
private fun ScheduleActions(
    canRun: Boolean,
    busy: Boolean,
    confirmingDelete: Boolean,
    onRun: () -> Unit,
    onAskDelete: (Boolean) -> Unit,
    onDelete: () -> Unit,
) {
    HorizontalDivider(Modifier.padding(top = 10.dp), color = LocalOpenPickleColors.current.hairline)
    PlainTextButton("지금 한 번 실행", onRun, Modifier.offset(x = (-10).dp), enabled = canRun)
    if (!canRun && !busy) {
        Text(
            "켜 둔 채로 저장한 뒤에 실행할 수 있습니다.",
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
    }
    if (confirmingDelete) {
        Text(
            "이 스케줄을 지울까요? 되돌릴 수 없습니다.",
            modifier = Modifier.padding(top = 14.dp),
            style = MaterialTheme.typography.bodyMedium,
        )
        Row(Modifier.padding(top = 6.dp).offset(x = (-10).dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            PlainTextButton("지우기", onDelete, enabled = !busy)
            PlainTextButton("그만두기", { onAskDelete(false) }, enabled = !busy)
        }
    } else {
        PlainTextButton("이 스케줄 지우기", { onAskDelete(true) }, Modifier.offset(x = (-10).dp), enabled = !busy)
    }
}

@Composable
private fun ScheduleListContent(
    state: ScheduleListState?,
    notice: ScheduleNotice?,
    busy: Boolean,
    now: ZonedDateTime,
    onRefresh: () -> Unit,
    onOpen: (ScheduleSummary) -> Unit,
    onToggle: (ScheduleSummary) -> Unit,
) {
    val hairline = LocalOpenPickleColors.current.hairline
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        SheetTitle("스케줄", Modifier.weight(1f))
        if (!busy && (state is ScheduleListState.Available || state == ScheduleListState.Unavailable)) {
            IconAction(R.drawable.ic_refresh, "새로고침", onRefresh, Modifier.offset(x = 14.dp))
        }
    }
    Text(
        "서버에 등록된 스케줄 · 누르면 고칠 수 있습니다",
        modifier = Modifier.padding(bottom = 10.dp),
        style = MaterialTheme.typography.bodySmall,
        color = LocalOpenPickleColors.current.inkTertiary,
    )
    notice?.let { NoticeLine(it, Modifier.padding(bottom = 10.dp)) }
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
                ScheduleListRow(schedule, now, busy, onOpen = { onOpen(schedule) }, onToggle = { onToggle(schedule) })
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
private fun ScheduleListRow(
    schedule: ScheduleSummary,
    now: ZonedDateTime,
    busy: Boolean,
    onOpen: () -> Unit,
    onToggle: () -> Unit,
) {
    val extras = LocalOpenPickleColors.current
    val scheme = MaterialTheme.colorScheme
    val lastStatus = when (schedule.lastStatus) {
        "running" -> "실행 중"
        "completed" -> "완료"
        "failed" -> "실패"
        null -> "아직 없음"
        else -> "상태 미확인"
    }
    val lastRunAt = momentText(schedule.lastRunAt, now).takeIf { schedule.lastStatus != "running" }
    val lastColor = when (schedule.lastStatus) {
        "running" -> scheme.onSurface
        "failed" -> scheme.error
        null -> extras.inkTertiary
        else -> scheme.onSurfaceVariant
    }
    val toggleLabel = if (schedule.enabled) "끄기" else "켜기"
    Row(modifier = Modifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
        Column(
            modifier = Modifier
                .weight(1f)
                .clickable(enabled = !busy, onClickLabel = "고치기", role = Role.Button, onClick = onOpen)
                .padding(top = 13.dp, bottom = 14.dp),
            verticalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            Text(schedule.title, style = MaterialTheme.typography.titleSmall,
                maxLines = 2, overflow = TextOverflow.Ellipsis)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(
                    scheduleWhenText(schedule, now),
                    modifier = Modifier.weight(1f, fill = false),
                    style = MaterialTheme.typography.bodySmall,
                    color = scheme.onSurfaceVariant,
                )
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
                ScheduleValue("다음 실행", nextRunText(schedule, now) ?: "확인할 수 없음", scheme.onSurface)
            }
            ScheduleValue(
                "최근 실행", listOfNotNull(lastStatus, lastRunAt).joinToString(" · "), lastColor,
                emphasized = schedule.lastStatus == "running" || schedule.lastStatus == "failed",
            )
            lastResultLine(schedule)?.let {
                Text(
                    it,
                    style = MaterialTheme.typography.bodySmall,
                    color = scheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
        PlainTextButton(
            text = toggleLabel,
            onClick = onToggle,
            modifier = Modifier.padding(top = 2.dp).offset(x = 10.dp)
                .semantics { contentDescription = "${schedule.title} $toggleLabel" },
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
