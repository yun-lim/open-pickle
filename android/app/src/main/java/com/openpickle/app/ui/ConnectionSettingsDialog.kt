package com.openpickle.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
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

/** 서버 주소와 토큰. 아직 연결하지 않았으면 앱을 열 때 바로 뜬다. */
@Composable
internal fun ConnectionSettingsDialog(
    current: ConnectionSettings?,
    onSave: (ConnectionSettings) -> Unit,
    onBack: () -> Unit,
    onDismiss: () -> Unit,
) {
    var url by remember { mutableStateOf(current?.runtimeUrl.orEmpty()) }
    var token by remember { mutableStateOf(current?.apiToken.orEmpty()) }
    var tokenVisible by remember { mutableStateOf(false) }
    val normalizedUrl = normalizeRuntimeUrl(url)
    val trimmedToken = token.trim()

    OpenPickleSheet(
        onDismiss = onDismiss,
        onBack = onBack,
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
            "서버 주소와 토큰은 이 폰에만 저장됩니다.",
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
    }
}
