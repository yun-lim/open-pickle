package com.openpickle.app.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.openpickle.app.R
import com.openpickle.app.data.ConnectorClient
import com.openpickle.app.data.ConnectorInfo
import com.openpickle.app.data.ConnectorOutcome
import com.openpickle.app.data.ConnectorState
import com.openpickle.app.data.momentText
import com.openpickle.app.data.scopeText
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.time.ZonedDateTime
import kotlinx.coroutines.launch

/** Google 계정 연결 시트. 동의는 브라우저에서 하고, 앱으로 돌아오면 상태를 다시 읽는다. */
@Composable
internal fun GoogleSheet(client: ConnectorClient, onBack: () -> Unit, onDismiss: () -> Unit) {
    var generation by remember(client) { mutableIntStateOf(0) }
    var state by remember(client) { mutableStateOf<ConnectorState?>(null) }
    var busy by remember { mutableStateOf(false) }
    var confirming by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<String?>(null) }
    var result by remember { mutableStateOf<String?>(null) }
    // 링크를 열었을 때의 상태. 상태가 그대로면 아직 끝나지 않은 것이다.
    var opened by remember { mutableStateOf<ConnectorInfo?>(null) }
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val google = (state as? ConnectorState.Available)?.google

    // 처음 열 때와 브라우저에서 돌아올 때 읽는다.
    LifecycleResumeEffect(client) {
        generation++
        onPauseOrDispose {}
    }
    LaunchedEffect(client, generation) { if (generation > 0) state = client.google() }

    fun send(failed: String, call: suspend () -> ConnectorOutcome) {
        if (busy) return
        busy = true
        problem = null
        result = null
        opened = null
        scope.launch {
            val outcome = try {
                call()
            } finally {
                busy = false
            }
            confirming = false
            when (outcome) {
                is ConnectorOutcome.Link ->
                    if (context.openBrowser(outcome.url)) opened = google else problem = "주소를 열 브라우저가 없습니다."
                is ConnectorOutcome.Disconnected -> result = if (outcome.revoked) {
                    "연결을 해제했습니다."
                } else {
                    "서버에서 연결을 지웠지만 Google 쪽 권한은 취소하지 못했습니다. Google 계정의 보안 설정에서 지워 주세요."
                }
                ConnectorOutcome.NotConnected -> result = "이미 해제되어 있습니다."
                is ConnectorOutcome.Rejected -> problem = outcome.message
                ConnectorOutcome.UnsafeLink -> problem = "서버의 공개 주소가 HTTPS 가 아니어서 연결할 수 없습니다. 서버 설정을 확인하세요."
                ConnectorOutcome.SignInRequired -> problem = "서버 주소와 토큰을 확인하세요."
                ConnectorOutcome.InsecureConnection -> problem = "HTTPS 서버 연결이 필요합니다."
                ConnectorOutcome.Unavailable -> problem = failed
            }
            if (outcome !is ConnectorOutcome.Link) generation++
        }
    }

    val canConnect = google != null && google.configured && (!google.connected || google.missingScopes.isNotEmpty())
    OpenPickleSheet(
        onDismiss = onDismiss,
        onBack = onBack,
        dismissible = !busy,
        actions = { close ->
            SecondaryButton("닫기", close, Modifier.weight(1f), enabled = !busy)
            if (canConnect) {
                PrimaryButton(
                    text = if (busy) "처리 중…" else if (google?.connected == true) "다시 연결하기" else "연결하기",
                    onClick = { send("연결 주소를 받지 못했습니다. 다시 시도해 주세요.", client::authorize) },
                    modifier = Modifier.weight(1.45f),
                    enabled = !busy,
                )
            }
        },
    ) {
        Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
            SheetTitle("Google 연결", Modifier.weight(1f))
            if (!busy && (state is ConnectorState.Available || state == ConnectorState.Unavailable)) {
                IconAction(
                    R.drawable.ic_refresh, "새로고침",
                    {
                        state = null
                        generation++
                    },
                    Modifier.offset(x = 14.dp),
                )
            }
        }
        Text(
            "비서가 일정, 메일, 할 일을 보고 정리하고, 드라이브의 파일을 찾아 읽습니다. 메일을 보내거나 일정을 바꾸기 전에는 승인을 받고, 드라이브의 파일은 바꾸지 않습니다.",
            modifier = Modifier.padding(bottom = 12.dp),
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
        when (val current = state) {
            null -> SheetSkeleton("연결 상태를 확인하는 중…", rows = 1)
            ConnectorState.Unsupported -> SheetMessage("이 서버는 Google 연결을 지원하지 않습니다.")
            ConnectorState.SignInRequired -> SheetMessage("상태를 읽을 수 없습니다. 서버 주소와 토큰을 확인하세요.")
            ConnectorState.InsecureConnection -> SheetMessage("HTTPS 서버 연결이 필요합니다.")
            ConnectorState.Unavailable -> SheetMessage("연결 상태를 확인하지 못했습니다. 새로고침해 보세요.")
            is ConnectorState.Available -> when {
                !current.google.configured ->
                    SheetMessage("서버에 Google 설정이 없습니다. 서버에 클라이언트 ID 와 볼트 키를 넣으면 연결할 수 있습니다.")
                !current.google.connected -> SheetMessage("연결된 계정이 없습니다.")
                else -> ConnectedAccount(current.google)
            }
        }
        if (opened != null && opened == google) {
            SheetNotice(
                "브라우저에서 동의를 마치고 돌아오세요. 모든 항목에 체크해야 합니다. 주소는 10분 안에 한 번만 쓸 수 있어, 끝내지 못했으면 다시 눌러 주세요.",
                isError = false,
                modifier = Modifier.padding(top = 10.dp),
            )
        }
        result?.let { SheetNotice(it, isError = false, Modifier.padding(top = 10.dp)) }
        problem?.let { SheetNotice(it, isError = true, Modifier.padding(top = 10.dp)) }
        if (google?.connected == true) {
            if (confirming) {
                Text(
                    "연결을 해제할까요? 비서가 일정, 메일, 할 일, 드라이브를 볼 수 없게 됩니다.",
                    modifier = Modifier.padding(top = 14.dp),
                    style = MaterialTheme.typography.bodyMedium,
                )
                Row(Modifier.padding(top = 6.dp).offset(x = (-10).dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    PlainTextButton(
                        "해제하기",
                        { send("해제됐는지 확인하지 못했습니다. 다시 시도해 주세요.", client::disconnect) },
                        enabled = !busy,
                    )
                    PlainTextButton("그만두기", { confirming = false }, enabled = !busy)
                }
            } else {
                PlainTextButton("연결 해제", { confirming = true }, Modifier.padding(top = 6.dp).offset(x = (-10).dp), !busy)
            }
        }
    }
}

@Composable
private fun ConnectedAccount(google: ConnectorInfo) {
    val scheme = MaterialTheme.colorScheme
    Column(Modifier.padding(vertical = 13.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
        SheetValueRow("계정", google.account?.ifBlank { null } ?: "확인할 수 없음", scheme.onSurface)
        SheetValueRow("연결한 날", momentText(google.connectedAt, ZonedDateTime.now()) ?: "확인할 수 없음", scheme.onSurface)
        if (google.missingScopes.isNotEmpty()) {
            SheetValueRow(
                "빠진 권한", google.missingScopes.joinToString(", ", transform = ::scopeText),
                LocalOpenPickleColors.current.warning,
            )
            Text(
                if (google.onlyDriveMissing) {
                    "일정, 메일, 할 일은 지금도 됩니다. 드라이브의 파일까지 찾고 읽으려면 다시 연결하면서 동의 화면의 모든 항목에 체크해 주세요."
                } else {
                    "다시 연결하면서 동의 화면의 모든 항목에 체크해 주세요."
                },
                modifier = Modifier.padding(top = 4.dp),
                style = MaterialTheme.typography.bodySmall,
                color = scheme.onSurfaceVariant,
            )
        }
    }
}

/** 예외 글에 주소가 들어가므로 기록하지 않는다. */
private fun Context.openBrowser(url: String): Boolean = try {
    startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE))
    true
} catch (_: ActivityNotFoundException) {
    false
}
