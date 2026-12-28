package com.openpickle.app.ui

import android.app.DatePickerDialog
import android.app.TimePickerDialog
import android.content.Context
import android.content.res.Resources
import android.text.format.DateFormat
import android.widget.TextView
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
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
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.SCHEDULE_CONDITION_MAX_CHARS
import com.openpickle.app.data.SCHEDULE_DAILY
import com.openpickle.app.data.SCHEDULE_INTERVAL
import com.openpickle.app.data.SCHEDULE_MONTHLY
import com.openpickle.app.data.SCHEDULE_ONCE
import com.openpickle.app.data.SCHEDULE_WEEKLY
import com.openpickle.app.data.ScheduleDraft
import com.openpickle.app.data.WEEKDAY_NAMES
import com.openpickle.app.data.WORKDAYS
import com.openpickle.app.data.clockText
import com.openpickle.app.data.dayText
import com.openpickle.app.data.monthDayText
import com.openpickle.app.data.parseDailyTime
import com.openpickle.app.data.parseRunAt
import com.openpickle.app.data.runAtText
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import com.openpickle.app.ui.theme.tabular
import java.time.LocalDate
import java.time.LocalTime

private val TYPES = listOf(
    SCHEDULE_ONCE to "한 번",
    SCHEDULE_DAILY to "매일",
    SCHEDULE_WEEKLY to "매주",
    SCHEDULE_MONTHLY to "매월",
    SCHEDULE_INTERVAL to "간격",
)

/** 스케줄 만들기·고치기 입력. [timezone] 은 기기와 다른 시간대의 스케줄일 때만 준다. */
@Composable
internal fun ScheduleEditor(
    draft: ScheduleDraft,
    isNew: Boolean,
    timezone: String?,
    enabled: Boolean,
    onChange: (ScheduleDraft) -> Unit,
) {
    SheetTitle(if (isNew) "스케줄 추가" else "스케줄 고치기", Modifier.bringIntoViewOnce())
    Text(
        "정한 시각에 비서가 시킨 일을 합니다.",
        modifier = Modifier.padding(top = 4.dp, bottom = 12.dp),
        style = MaterialTheme.typography.bodyMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    Column(verticalArrangement = Arrangement.spacedBy(11.dp)) {
        SheetField(
            value = draft.title,
            onValueChange = { onChange(draft.copy(title = it.take(200))) },
            label = "이름",
            placeholder = "예: 아침 날씨",
            enabled = enabled,
        )
        SheetField(
            value = draft.prompt,
            onValueChange = { onChange(draft.copy(prompt = it.take(8_000))) },
            label = "무엇을 할지",
            placeholder = "예: 오늘 날씨와 우산이 필요한지 알려 줘",
            enabled = enabled,
            singleLine = false,
            minLines = 2,
        )
        TypeField(draft, enabled, onChange)
        TimingFields(draft, enabled, onChange)
        timezone?.let {
            Text("$it 시간대 기준입니다.", style = MaterialTheme.typography.bodySmall, color = LocalOpenPickleColors.current.inkTertiary)
        }
        SheetField(
            value = draft.condition,
            onValueChange = { onChange(draft.copy(condition = it.take(SCHEDULE_CONDITION_MAX_CHARS))) },
            label = "조건 (선택)",
            placeholder = "예: 내일 비가 온다",
            hint = "적어 두면 실행할 때마다 확인해 맞을 때만 알립니다.",
            enabled = enabled,
            singleLine = false,
        )
    }
    Column(Modifier.padding(top = 4.dp)) {
        CheckRow("조건이 맞으면 끄기", draft.stopWhenMet, enabled && draft.condition.isNotBlank()) {
            onChange(draft.copy(stopWhenMet = it))
        }
        CheckRow("지난 실행과 같으면 알리지 않기", draft.silentIfUnchanged, enabled) {
            onChange(draft.copy(silentIfUnchanged = it))
        }
        if (!isNew) CheckRow("켜 두기", draft.enabled, enabled) { onChange(draft.copy(enabled = it)) }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun TypeField(draft: ScheduleDraft, enabled: Boolean, onChange: (ScheduleDraft) -> Unit) {
    Column {
        FieldLabel("언제")
        FlowRow(
            Modifier.selectableGroup(),
            horizontalArrangement = Arrangement.spacedBy(5.dp),
            verticalArrangement = Arrangement.spacedBy(5.dp),
        ) {
            TYPES.forEach { (type, label) ->
                val selected = draft.type == type
                Choice(
                    label, selected, enabled,
                    Modifier.selectable(selected, enabled, Role.RadioButton) { onChange(draft.copy(type = type)) },
                )
            }
        }
        if (TYPES.none { it.first == draft.type }) {
            Text(
                "이 앱이 모르는 방식입니다. 고쳐서 저장하려면 새로 골라 주세요.",
                modifier = Modifier.padding(top = 6.dp),
                style = MaterialTheme.typography.bodySmall,
                color = LocalOpenPickleColors.current.warning,
            )
        }
    }
}

@Composable
private fun TimingFields(draft: ScheduleDraft, enabled: Boolean, onChange: (ScheduleDraft) -> Unit) {
    when (draft.type) {
        SCHEDULE_ONCE -> OnceFields(draft, enabled, onChange)
        SCHEDULE_DAILY -> DailyTimeField(draft, enabled, onChange)
        SCHEDULE_WEEKLY -> {
            WeekdayField(draft, enabled, onChange)
            DailyTimeField(draft, enabled, onChange)
        }
        SCHEDULE_MONTHLY -> {
            MonthDayField(draft, enabled, onChange)
            DailyTimeField(draft, enabled, onChange)
        }
        SCHEDULE_INTERVAL -> Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            IntervalField("시간", draft.intervalHours, enabled, Modifier.weight(1f)) {
                onChange(draft.copy(intervalHours = it))
            }
            IntervalField("분마다", draft.intervalMinutes, enabled, Modifier.weight(1f)) {
                onChange(draft.copy(intervalMinutes = it))
            }
        }
    }
}

@Composable
private fun OnceFields(draft: ScheduleDraft, enabled: Boolean, onChange: (ScheduleDraft) -> Unit) {
    val context = LocalContext.current
    val at = parseRunAt(draft.runAt)
    val today = LocalDate.now()
    val current = at ?: today.plusDays(1).atTime(9, 0)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        PickField("날짜", at?.let { dayText(it.toLocalDate(), today) } ?: "고르기", enabled, Modifier.weight(1.5f)) {
            context.pickDate(maxOf(current.toLocalDate(), today)) {
                onChange(draft.copy(runAt = runAtText(it.atTime(current.toLocalTime()))))
            }
        }
        PickField("시각", at?.let { clockText(it.toLocalTime()) } ?: "고르기", enabled, Modifier.weight(1f)) {
            context.pickTime(current.toLocalTime()) {
                onChange(draft.copy(runAt = runAtText(current.toLocalDate().atTime(it))))
            }
        }
    }
}

@Composable
private fun DailyTimeField(draft: ScheduleDraft, enabled: Boolean, onChange: (ScheduleDraft) -> Unit) {
    val context = LocalContext.current
    PickField("시각", draft.dailyTime, enabled) {
        context.pickTime(parseDailyTime(draft.dailyTime) ?: LocalTime.of(9, 0)) {
            onChange(draft.copy(dailyTime = clockText(it)))
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun WeekdayField(draft: ScheduleDraft, enabled: Boolean, onChange: (ScheduleDraft) -> Unit) {
    Column {
        Row(verticalAlignment = Alignment.CenterVertically) {
            FieldLabel("요일", Modifier.weight(1f))
            PlainTextButton("평일만", { onChange(draft.copy(weekdays = WORKDAYS)) }, Modifier.offset(x = 10.dp), enabled)
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            WEEKDAY_NAMES.forEachIndexed { day, name ->
                val selected = day in draft.weekdays
                Choice(
                    name.toString(), selected, enabled,
                    Modifier
                        .semantics { contentDescription = "${name}요일" }
                        .toggleable(selected, enabled, Role.Checkbox) {
                            onChange(draft.copy(weekdays = if (it) draft.weekdays + day else draft.weekdays - day))
                        },
                )
            }
        }
    }
}

@Composable
private fun MonthDayField(draft: ScheduleDraft, enabled: Boolean, onChange: (ScheduleDraft) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    Box {
        PickField("날", "매월 ${monthDayText(draft.monthDay)}", enabled) { expanded = true }
        DropdownMenu(
            expanded = expanded,
            onDismissRequest = { expanded = false },
            containerColor = LocalOpenPickleColors.current.card,
            shape = MaterialTheme.shapes.medium,
        ) {
            (1..31).forEach { day ->
                DropdownMenuItem(
                    text = { Text(monthDayText(day), style = MaterialTheme.typography.bodyMedium) },
                    onClick = {
                        onChange(draft.copy(monthDay = day))
                        expanded = false
                    },
                )
            }
        }
    }
    if (draft.monthDay in 29..30) {
        Text(
            "그날이 없는 달에는 말일에 실행합니다.",
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
    }
}

@Composable
private fun IntervalField(
    label: String,
    value: String,
    enabled: Boolean,
    modifier: Modifier,
    onChange: (String) -> Unit,
) = SheetField(
    value = value,
    onValueChange = { text -> onChange(text.filter { it in '0'..'9' }.take(5)) },
    label = label,
    modifier = modifier,
    placeholder = "0",
    enabled = enabled,
    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
)

@Composable
private fun FieldLabel(text: String, modifier: Modifier = Modifier) = Text(
    text,
    modifier = modifier.padding(bottom = 5.dp),
    style = MaterialTheme.typography.labelMedium,
    color = MaterialTheme.colorScheme.onSurfaceVariant,
)

/** 여러 개 중에서 고르는 칸. 고른 것은 색이 아니라 진한 테두리와 굵은 글씨로 보인다. */
@Composable
internal fun Choice(text: String, selected: Boolean, enabled: Boolean, modifier: Modifier) {
    val extras = LocalOpenPickleColors.current
    val ink = MaterialTheme.colorScheme.onSurface
    val shape = MaterialTheme.shapes.medium
    Box(
        modifier = Modifier
            .clip(shape)
            .then(modifier)
            .background(if (selected) extras.surfaceSubtle else extras.card)
            .border(1.dp, if (selected) ink else extras.hairline, shape)
            .defaultMinSize(minWidth = 40.dp, minHeight = 48.dp)
            .padding(horizontal = 11.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text,
            modifier = Modifier.alpha(if (enabled) 1f else 0.38f),
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
        )
    }
}

/** 누르면 고르는 창이 열리는 칸. 모양은 입력칸과 같다. */
@Composable
private fun PickField(
    label: String,
    value: String,
    enabled: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    Column(
        modifier
            .clip(MaterialTheme.shapes.medium)
            .clickable(enabled = enabled, onClickLabel = "고르기", role = Role.Button, onClick = onClick)
            .alpha(if (enabled) 1f else 0.5f),
    ) {
        FieldLabel(label)
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = 44.dp)
                .border(1.dp, LocalOpenPickleColors.current.hairline, MaterialTheme.shapes.medium)
                .padding(horizontal = 13.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(value, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium.tabular())
            Icon(
                painterResource(R.drawable.ic_chevron_down), null, Modifier.size(16.dp),
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun CheckRow(text: String, checked: Boolean, enabled: Boolean, onCheckedChange: (Boolean) -> Unit) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 48.dp)
            .toggleable(checked, enabled, Role.Checkbox, onCheckedChange)
            .alpha(if (enabled) 1f else 0.5f),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Checkbox(checked = checked, onCheckedChange = null, enabled = enabled)
        Text(text, style = MaterialTheme.typography.bodyMedium)
    }
}

private fun Context.pickDate(current: LocalDate, onPick: (LocalDate) -> Unit) {
    DatePickerDialog(
        this, R.style.Theme_OpenPickle_Picker,
        { _, year, month, day -> onPick(LocalDate.of(year, month + 1, day)) },
        current.year, current.monthValue - 1, current.dayOfMonth,
    ).show()
}

internal fun Context.pickTime(current: LocalTime, onPick: (LocalTime) -> Unit) {
    val dialog = TimePickerDialog(
        this, R.style.Theme_OpenPickle_Picker,
        { _, hour, minute -> onPick(LocalTime.of(hour, minute)) },
        current.hour, current.minute, DateFormat.is24HourFormat(this),
    )
    dialog.show()
    // 안드로이드는 시각을 직접 적는 창의 제목을 흰색으로 굳혀 두었다. 머리를 칠하지 않은 밝은 화면에서는 보이지 않는다.
    val title = Resources.getSystem().getIdentifier("input_header", "id", "android")
    dialog.findViewById<TextView>(title)?.setTextColor(getColor(R.color.ink))
}
