package com.openpickle.app.ui

import androidx.compose.foundation.layout.padding
import androidx.compose.material3.HorizontalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.ChatRecords
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.ConnectorClient
import com.openpickle.app.data.ConnectorState
import com.openpickle.app.data.JobListState
import com.openpickle.app.data.MemoryClient
import com.openpickle.app.data.MemoryListState
import com.openpickle.app.data.PhoneSettingsStore
import com.openpickle.app.data.RuleClient
import com.openpickle.app.data.RuleListState
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.ScheduleListClient
import com.openpickle.app.data.ScheduleListState
import com.openpickle.app.data.VaultInputClient
import com.openpickle.app.data.VaultListClient
import com.openpickle.app.data.VaultListState
import com.openpickle.app.data.readJobs
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient

/** 설정과 거기서 여는 화면. */
internal enum class SettingsPage { Home, Schedules, Jobs, Memories, Rules, Google, Vault, Conversation, Server, Phone }

/** 설정의 줄마다 보일 지금 상태. 아직 모르거나 읽지 못했으면 null 이고 아무것도 보이지 않는다. */
internal class SettingsStatus {
    var schedules by mutableStateOf<String?>(null)
    var jobs by mutableStateOf<String?>(null)

    /** 맡긴 일의 목록이 없던 때의 서버면 그 줄을 보이지 않는다. */
    var hasJobs by mutableStateOf(true)
    var memories by mutableStateOf<String?>(null)
    var rules by mutableStateOf<String?>(null)

    /** 규칙이 없던 때의 서버면 그 줄을 보이지 않는다. */
    var hasRules by mutableStateOf(true)
    var google by mutableStateOf<String?>(null)
    var vault by mutableStateOf<String?>(null)
    var server by mutableStateOf<String?>(null)
    var phone by mutableStateOf<String?>(null)
}

private fun countText(count: Int) = if (count == 0) "없음" else "${count}개"

internal fun ScheduleListState.statusText(): String? = (this as? ScheduleListState.Available)?.let { countText(it.items.size) }

internal fun JobListState.statusText(): String? = (this as? JobListState.Available)?.run {
    val left = items.count { !it.ended }
    if (left > 0) "${left}개 남음" else if (items.isEmpty()) "없음" else "모두 끝남"
}

internal fun MemoryListState.statusText(): String? = (this as? MemoryListState.Available)?.let { countText(it.items.size) }

/** 끈 규칙은 지키지 않으므로 켜 둔 것만 센다. */
internal fun RuleListState.statusText(): String? = (this as? RuleListState.Available)?.run {
    val on = items.count { it.enabled }
    if (on == 0 && items.isNotEmpty()) "모두 꺼짐" else countText(on)
}

internal fun VaultListState.statusText(): String? = when (this) {
    is VaultListState.Available -> countText(items.size)
    VaultListState.Disabled -> "쓸 수 없음"
    else -> null
}

internal fun ConnectorState.statusText(): String? = (this as? ConnectorState.Available)?.google?.run {
    when {
        !configured -> "쓸 수 없음"
        !connected -> "연결 안 됨"
        onlyDriveMissing -> "드라이브 빠짐"
        missingScopes.isNotEmpty() -> "권한 부족"
        else -> "연결됨"
    }
}

/** 다른 줄의 상태를 읽어 보고 서버에 닿는지 안다. */
internal fun ScheduleListState.serverText(): String? = when (this) {
    is ScheduleListState.Available, ScheduleListState.Unsupported -> "연결됨"
    ScheduleListState.SignInRequired -> "토큰 확인 필요"
    ScheduleListState.Unavailable -> "연결 안 됨"
    ScheduleListState.InsecureConnection -> null
}

/**
 * 설정과 거기서 여는 시트. 한 번에 하나([page])만 보인다. 안쪽 시트에서 뒤로 가면 설정으로, 바깥을 누르면 채팅으로 간다.
 * 아직 연결하지 않았으면([saved] 가 null) 서버 연결만 보인다. [onOpenResult] 는 맡긴 일의 결과가 있는 글의 id 를 받는다.
 */
@Composable
internal fun SettingsSheets(
    page: SettingsPage,
    saved: ConnectionSettings?,
    onOpen: (SettingsPage?) -> Unit,
    onSave: (ConnectionSettings) -> Unit,
    onConversationDeleted: () -> Unit,
    onOpenResult: (String) -> Unit,
    http: OkHttpClient = remember { OkHttpClient() },
    notificationRow: @Composable () -> Unit,
) {
    val close = { onOpen(null) }
    if (saved == null) {
        ConnectionSettingsDialog(null, onSave, onBack = close, onDismiss = close)
        return
    }
    val back = { onOpen(SettingsPage.Home) }
    val api = remember(saved) { RuntimeApiClient(saved.runtimeUrl, saved.apiToken) }
    val schedules = remember(saved) { ScheduleListClient(saved, http) }
    val memories = remember(saved) { MemoryClient(saved, http) }
    val rules = remember(saved) { RuleClient(saved, http) }
    val google = remember(saved) { ConnectorClient(saved, http) }
    val vault = remember(saved) { VaultListClient(saved, http) }
    val status = remember(saved) { SettingsStatus() }
    when (page) {
        SettingsPage.Home -> {
            val context = LocalContext.current
            LaunchedEffect(status) {
                status.phone = PhoneSettingsStore(context).statusText()
                coroutineScope {
                    launch {
                        val listed = schedules.list()
                        status.schedules = listed.statusText()
                        status.server = listed.serverText()
                    }
                    launch {
                        val listed = api.readJobs()
                        status.jobs = listed.statusText()
                        status.hasJobs = listed != JobListState.Unsupported
                    }
                    launch { status.memories = memories.list().statusText() }
                    launch {
                        val listed = rules.list()
                        status.rules = listed.statusText()
                        status.hasRules = listed != RuleListState.Unsupported
                    }
                    launch { status.google = google.google().statusText() }
                    launch { status.vault = vault.list().statusText() }
                }
            }
            SettingsSheet(status, notificationRow, onOpen, close)
        }
        SettingsPage.Schedules -> ScheduleListDialog(schedules, back, close)
        SettingsPage.Jobs -> JobSheet(api, onOpenResult, back, close)
        SettingsPage.Memories -> MemorySheet(memories, back, close)
        SettingsPage.Rules -> RuleSheet(rules, back, close)
        SettingsPage.Google -> GoogleSheet(google, back, close)
        SettingsPage.Vault -> {
            val input = remember(saved) { VaultInputClient(saved.runtimeUrl, saved.apiToken) }
            VaultSheet(vault, input, back, close)
        }
        SettingsPage.Conversation -> {
            val context = LocalContext.current
            val records = remember(saved) { ChatRecords(context, api) }
            ConversationSheet(records, onConversationDeleted, back, close)
        }
        SettingsPage.Server -> ConnectionSettingsDialog(saved, onSave, back, close)
        SettingsPage.Phone -> PhoneSheet(back, close)
    }
}

@Composable
private fun SettingsSheet(
    status: SettingsStatus,
    notificationRow: @Composable () -> Unit,
    onOpen: (SettingsPage) -> Unit,
    onDismiss: () -> Unit,
) {
    OpenPickleSheet(
        onDismiss = onDismiss,
        actions = { close -> SecondaryButton("닫기", close, Modifier.weight(1f)) },
    ) {
        SheetTitle("설정", Modifier.padding(bottom = 6.dp))
        notificationRow()
        SettingsRow(R.drawable.ic_clock, "스케줄", "정해 둔 때에 알아서 할 일", status.schedules) { onOpen(SettingsPage.Schedules) }
        if (status.hasJobs) {
            SettingsRow(R.drawable.ic_job, "맡긴 일", "뒤에서 하는 일과 그 결과", status.jobs) { onOpen(SettingsPage.Jobs) }
        }
        SettingsRow(R.drawable.ic_memory, "기억", "비서가 기억하는 나에 대한 것", status.memories) { onOpen(SettingsPage.Memories) }
        if (status.hasRules) {
            SettingsRow(R.drawable.ic_rule, "규칙", "앞으로 이렇게 해 달라고 한 것", status.rules) { onOpen(SettingsPage.Rules) }
        }
        SettingsRow(R.drawable.ic_link, "Google 연결", "일정, 메일, 할 일, 파일", status.google) { onOpen(SettingsPage.Google) }
        SettingsRow(R.drawable.ic_lock, "볼트", "비밀번호, 카드, 주소", status.vault) { onOpen(SettingsPage.Vault) }
        SettingsRow(R.drawable.ic_chat, "대화", "내보내기, 모두 지우기", null) { onOpen(SettingsPage.Conversation) }
        SettingsRow(R.drawable.ic_server, "서버 연결", "서버 주소와 토큰", status.server) { onOpen(SettingsPage.Server) }
        SettingsRow(R.drawable.ic_search, "폰에서 찾기", "폰의 연락처와 캘린더", status.phone) { onOpen(SettingsPage.Phone) }
    }
}

@Composable
private fun SettingsRow(icon: Int, title: String, hint: String, status: String?, onClick: () -> Unit) {
    HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
    SheetLinkRow(icon, title, onClick, hint = hint, status = status)
}
