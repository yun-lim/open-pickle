package com.openpickle.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.ScheduleListClient
import com.openpickle.app.data.ScheduleListState
import com.openpickle.app.data.ScheduleSummary

@Composable
internal fun ScheduleListDialog(client: ScheduleListClient, onDismiss: () -> Unit) {
    var generation by remember(client) { mutableIntStateOf(0) }
    var state by remember(client, generation) { mutableStateOf<ScheduleListState?>(null) }
    LaunchedEffect(client, generation) { state = client.list() }
    val snapshot = state
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("스케줄") },
        text = {
            when (snapshot) {
                null -> Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    CircularProgressIndicator()
                    Text("스케줄을 확인하는 중…")
                }
                ScheduleListState.Unsupported -> Text("이 서버에서 스케줄 목록을 제공하지 않습니다.")
                ScheduleListState.SignInRequired -> Text("목록을 읽을 수 없습니다. 서버 주소와 토큰을 확인하세요.")
                ScheduleListState.InsecureConnection -> Text("스케줄 목록을 보려면 HTTPS 서버 연결이 필요합니다.")
                ScheduleListState.Unavailable -> Text("스케줄 목록을 확인하지 못했습니다. 다시 확인할 수 있습니다.")
                is ScheduleListState.Available -> if (snapshot.items.isEmpty()) {
                    Text("등록된 스케줄이 없습니다.")
                } else {
                    LazyColumn(
                        modifier = Modifier.heightIn(max = 380.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        items(snapshot.items) { schedule ->
                            ScheduleListRow(schedule)
                            HorizontalDivider()
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("닫기") } },
        dismissButton = {
            if (snapshot is ScheduleListState.Available || snapshot == ScheduleListState.Unavailable) {
                TextButton(onClick = { generation++ }) { Text("새로고침") }
            }
        },
    )
}

@Composable
private fun ScheduleListRow(schedule: ScheduleSummary) {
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
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(schedule.title, style = MaterialTheme.typography.titleSmall,
            maxLines = 2, overflow = TextOverflow.Ellipsis)
        Text("$type · ${if (schedule.enabled) "켜짐" else "꺼짐"}")
        if (schedule.enabled) Text("다음 실행: ${schedule.nextRunLabel ?: "확인할 수 없음"}")
        Text("최근 실행: $lastStatus")
    }
}
