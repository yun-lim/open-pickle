package com.openpickle.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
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
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.SecureFlagPolicy
import com.openpickle.app.R
import com.openpickle.app.data.VaultDelete
import com.openpickle.app.data.VaultInputClient
import com.openpickle.app.data.VaultItem
import com.openpickle.app.data.VaultListClient
import com.openpickle.app.data.VaultListState
import com.openpickle.app.data.momentText
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.time.ZonedDateTime
import kotlinx.coroutines.launch

private data class VaultNotice(val text: String, val isError: Boolean = true)

internal val VaultItem.hostsText: String get() = domains.joinToString(", ")

private fun VaultItem.createdText(now: ZonedDateTime): String = momentText(createdAt, now) ?: "확인할 수 없음"

/** 볼트 시트. 저장한 항목을 보고 지운다. 값은 서버가 돌려주지 않는다. 추가와 고치기는 [VaultInputDialog] 에서 한다. */
@Composable
internal fun VaultSheet(client: VaultListClient, input: VaultInputClient, onBack: () -> Unit, onDismiss: () -> Unit) {
    var generation by remember(client) { mutableIntStateOf(0) }
    var state by remember(client, generation) { mutableStateOf<VaultListState?>(null) }
    var adding by remember { mutableStateOf(false) }
    var showingUses by remember { mutableStateOf(false) }
    var fixing by remember { mutableStateOf<VaultItem?>(null) }
    var deleting by remember { mutableStateOf<VaultItem?>(null) }
    var busy by remember { mutableStateOf(false) }
    var notice by remember { mutableStateOf<VaultNotice?>(null) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(client, generation) { state = client.list() }

    if (adding || fixing != null) {
        // 저장됐는지 모르는 채로 닫아도 목록에서 바로 확인할 수 있게 다시 읽는다.
        VaultInputDialog(input, fixing) {
            adding = false
            fixing = null
            generation++
        }
        return
    }

    if (showingUses) {
        VaultUsesSheet(client, onBack = { showingUses = false }, onDismiss)
        return
    }

    fun delete(item: VaultItem) {
        if (busy) return
        busy = true
        notice = null
        scope.launch {
            val result = try {
                client.delete(item.id)
            } finally {
                busy = false
            }
            deleting = null
            notice = when (result) {
                VaultDelete.Deleted -> VaultNotice("'${item.label}' 항목을 지웠습니다.", isError = false)
                VaultDelete.NotFound -> VaultNotice("이미 지워진 항목입니다.")
                VaultDelete.Unconfirmed -> VaultNotice("지워졌는지 확인하지 못했습니다. 목록에 남아 있으면 다시 지워 주세요.")
                VaultDelete.Disabled -> VaultNotice("이 서버에서 볼트를 사용할 수 없습니다.")
                VaultDelete.SignInRequired -> VaultNotice("서버 주소와 토큰을 확인하세요.")
                VaultDelete.InsecureConnection -> VaultNotice("HTTPS 서버 연결이 필요합니다.")
                VaultDelete.Unavailable -> VaultNotice("지우지 못했습니다. 다시 시도해 주세요.")
            }
            generation++
        }
    }

    OpenPickleSheet(
        onDismiss = onDismiss,
        onBack = onBack,
        dismissible = !busy,
        securePolicy = SecureFlagPolicy.SecureOn,
        confirm = deleting?.let { item ->
            SheetConfirm(
                question = "'${item.label}' 항목을 지울까요? 비서가 이 값을 더는 쓸 수 없고, 되돌릴 수 없습니다.",
                action = if (busy) "지우는 중…" else "지우기",
                enabled = !busy,
                onConfirm = { delete(item) },
                onCancel = { deleting = null },
                // 이름이 같은 항목이 둘일 수 있다.
                details = listOf("허용 호스트" to item.hostsText, "만든 날" to item.createdText(ZonedDateTime.now())),
            )
        },
        actions = { close ->
            SecondaryButton(
                "추가",
                {
                    notice = null
                    adding = true
                },
                Modifier.weight(1f),
                enabled = state != VaultListState.Disabled,
            )
            PrimaryButton("닫기", close, Modifier.weight(1.4f))
        },
    ) {
        Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
            SheetTitle("볼트", Modifier.weight(1f))
            if (!busy && (state is VaultListState.Available || state == VaultListState.Unavailable)) {
                IconAction(
                    R.drawable.ic_refresh, "새로고침",
                    {
                        deleting = null
                        notice = null
                        generation++
                    },
                    Modifier.offset(x = 14.dp),
                )
            }
        }
        Text(
            "서버에 암호화해 저장한 항목 · 값은 다시 볼 수 없습니다",
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
        // 항목을 모두 지웠어도 그전에 쓴 기록은 볼 수 있다.
        if (state is VaultListState.Available) {
            PlainTextButton(
                "쓴 기록 보기",
                {
                    notice = null
                    deleting = null
                    showingUses = true
                },
                Modifier.offset(x = (-10).dp),
                enabled = !busy,
            )
        } else {
            Spacer(Modifier.height(10.dp))
        }
        notice?.let { SheetNotice(it.text, it.isError, Modifier.padding(bottom = 10.dp)) }
        HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
        when (val current = state) {
            null -> SheetSkeleton("볼트 항목을 확인하는 중…")
            VaultListState.Disabled -> SheetMessage("이 서버에서 볼트를 사용할 수 없습니다.")
            VaultListState.SignInRequired -> SheetMessage("목록을 읽을 수 없습니다. 서버 주소와 토큰을 확인하세요.")
            VaultListState.InsecureConnection -> SheetMessage("볼트를 쓰려면 HTTPS 서버 연결이 필요합니다.")
            VaultListState.Unavailable -> SheetMessage("볼트 목록을 확인하지 못했습니다. 새로고침해 보세요.")
            is VaultListState.Available -> if (current.items.isEmpty()) {
                SheetMessage("저장한 항목이 없습니다.", R.drawable.ic_lock)
            } else {
                val now = ZonedDateTime.now()
                current.items.forEachIndexed { index, item ->
                    if (index > 0) HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
                    VaultRow(
                        item, now, enabled = !busy,
                        onFix = {
                            notice = null
                            deleting = null
                            fixing = item
                        },
                        onDelete = {
                            notice = null
                            deleting = item
                        },
                    )
                }
            }
        }
    }
}

@Composable
private fun VaultRow(
    item: VaultItem,
    now: ZonedDateTime,
    enabled: Boolean,
    onFix: () -> Unit,
    onDelete: () -> Unit,
) {
    val ink = MaterialTheme.colorScheme.onSurface
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
        Column(
            Modifier.weight(1f).padding(top = 13.dp, bottom = 14.dp),
            verticalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            Text(item.label, style = MaterialTheme.typography.titleSmall)
            SheetValueRow("유형", item.kindText, ink)
            SheetValueRow("허용 호스트", item.hostsText, ink)
            item.loginHost?.let { SheetValueRow("저장한 곳", it, ink) }
            SheetValueRow("만든 날", item.createdText(now), ink)
        }
        Column(Modifier.padding(top = 2.dp).offset(x = 10.dp), horizontalAlignment = Alignment.End) {
            PlainTextButton(
                text = "지우기",
                onClick = onDelete,
                modifier = Modifier.semantics { contentDescription = "${item.label} 지우기" },
                enabled = enabled,
            )
            if (item.knownKind != null) PlainTextButton(
                text = "고치기",
                onClick = onFix,
                modifier = Modifier.semantics { contentDescription = "${item.label} 고치기" },
                enabled = enabled,
            )
        }
    }
}
