package com.openpickle.app.ui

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
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.SecureFlagPolicy
import com.openpickle.app.R
import com.openpickle.app.data.VaultListClient
import com.openpickle.app.data.VaultUse
import com.openpickle.app.data.VaultUsesState
import com.openpickle.app.data.momentText
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.time.ZonedDateTime

/** 볼트를 쓴 기록 시트. 비서가 어느 항목을 언제 어느 사이트에 넣었는지 보인다. 볼트 시트에서 연다. */
@Composable
internal fun VaultUsesSheet(client: VaultListClient, onBack: () -> Unit, onDismiss: () -> Unit) {
    var generation by remember(client) { mutableIntStateOf(0) }
    var state by remember(client, generation) { mutableStateOf<VaultUsesState?>(null) }

    LaunchedEffect(client, generation) { state = client.uses() }

    OpenPickleSheet(
        onDismiss = onDismiss,
        onBack = onBack,
        securePolicy = SecureFlagPolicy.SecureOn,
        actions = { close -> PrimaryButton("닫기", close, Modifier.weight(1f)) },
    ) {
        Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
            SheetTitle("쓴 기록", Modifier.weight(1f))
            if (state is VaultUsesState.Available || state == VaultUsesState.Unavailable) {
                IconAction(R.drawable.ic_refresh, "새로고침", { generation++ }, Modifier.offset(x = 14.dp))
            }
        }
        Text(
            "비서가 볼트의 값을 사이트에 넣은 때 · 값은 남기지 않습니다",
            modifier = Modifier.padding(bottom = 10.dp),
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
        HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
        when (val current = state) {
            null -> SheetSkeleton("쓴 기록을 확인하는 중…")
            VaultUsesState.Unsupported -> SheetMessage("이 서버에는 쓴 기록이 없습니다. 서버를 업데이트해 주세요.")
            VaultUsesState.Unavailable -> SheetMessage("쓴 기록을 확인하지 못했습니다. 새로고침해 보세요.")
            is VaultUsesState.Available -> if (current.items.isEmpty()) {
                SheetMessage("아직 쓴 적이 없습니다.", R.drawable.ic_lock)
            } else {
                val now = ZonedDateTime.now()
                current.items.forEachIndexed { index, use ->
                    if (index > 0) HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
                    VaultUseRow(use, now)
                }
            }
        }
    }
}

@Composable
private fun VaultUseRow(use: VaultUse, now: ZonedDateTime) {
    val scheme = MaterialTheme.colorScheme
    Column(Modifier.fillMaxWidth().padding(top = 13.dp, bottom = 14.dp), Arrangement.spacedBy(3.dp)) {
        Text(
            use.label ?: "지운 항목",
            style = MaterialTheme.typography.titleSmall,
            color = if (use.label == null) scheme.onSurfaceVariant else scheme.onSurface,
        )
        SheetValueRow("사이트", use.host, scheme.onSurface)
        SheetValueRow("넣은 칸", use.fieldsText, scheme.onSurface)
        SheetValueRow("때", momentText(use.usedAt, now) ?: "확인할 수 없음", scheme.onSurface)
    }
}
