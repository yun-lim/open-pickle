package com.openpickle.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.isValidToken
import com.openpickle.app.data.normalizeRuntimeUrl
import com.openpickle.app.ui.theme.LocalOpenPickleColors

@Composable
fun ConnectionSettingsDialog(
    current: ConnectionSettings?,
    onSave: (ConnectionSettings) -> Unit,
    onDismiss: () -> Unit,
    onOpenVault: (() -> Unit)? = null,
    onOpenSchedules: (() -> Unit)? = null,
    onOpenMemories: (() -> Unit)? = null,
    onOpenGoogle: (() -> Unit)? = null,
    notificationRow: (@Composable () -> Unit)? = null,
) {
    var url by remember { mutableStateOf(current?.runtimeUrl.orEmpty()) }
    var token by remember { mutableStateOf(current?.apiToken.orEmpty()) }
    var tokenVisible by remember { mutableStateOf(false) }
    val normalizedUrl = normalizeRuntimeUrl(url)
    val trimmedToken = token.trim()

    OpenPickleSheet(
        onDismiss = onDismiss,
        unsaved = url != current?.runtimeUrl.orEmpty() || token != current?.apiToken.orEmpty(),
        actions = { close ->
            SecondaryButton("취소", close, Modifier.weight(1f))
            PrimaryButton(
                text = "저장",
                onClick = { normalizedUrl?.let { onSave(ConnectionSettings(it, trimmedToken)) } },
                modifier = Modifier.weight(1.45f),
                enabled = normalizedUrl != null && isValidToken(trimmedToken),
            )
        },
    ) {
        SheetTitle("서버 연결")
        Text(
            "런타임 주소와 토큰은 이 기기에 저장됩니다.",
            modifier = Modifier.padding(top = 4.dp, bottom = 14.dp),
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Column(verticalArrangement = Arrangement.spacedBy(11.dp)) {
            SheetField(
                value = url,
                onValueChange = { url = it },
                label = "서버 주소",
                placeholder = "https://example.ts.net",
                hint = "https:// 주소를 입력하세요. http:// 는 Tailscale(*.ts.net)에서만 됩니다.",
                isError = url.isNotBlank() && normalizedUrl == null,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
            )
            SheetField(
                value = token,
                onValueChange = { token = it },
                label = "토큰",
                hint = "서버의 OPEN_PICKLE_API_TOKEN 값",
                visualTransformation = if (tokenVisible) VisualTransformation.None else PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                trailing = {
                    IconAction(
                        icon = R.drawable.ic_eye,
                        contentDescription = if (tokenVisible) "토큰 숨기기" else "토큰 표시",
                        onClick = { tokenVisible = !tokenVisible },
                    )
                },
            )
        }
        if (onOpenSchedules != null || onOpenMemories != null || onOpenVault != null) {
            val hairline = LocalOpenPickleColors.current.hairline
            HorizontalDivider(Modifier.padding(top = 14.dp), color = hairline)
            notificationRow?.let {
                it()
                HorizontalDivider(color = hairline)
            }
            onOpenSchedules?.let {
                SheetLinkRow(R.drawable.ic_clock, "저장된 서버의 스케줄", it)
                HorizontalDivider(color = hairline)
            }
            onOpenMemories?.let {
                SheetLinkRow(R.drawable.ic_memory, "기억 관리", it)
                HorizontalDivider(color = hairline)
            }
            onOpenGoogle?.let {
                SheetLinkRow(R.drawable.ic_link, "Google 연결", it)
                HorizontalDivider(color = hairline)
            }
            onOpenVault?.let {
                SheetLinkRow(R.drawable.ic_lock, "볼트", it)
                HorizontalDivider(color = hairline)
            }
        }
    }
}
