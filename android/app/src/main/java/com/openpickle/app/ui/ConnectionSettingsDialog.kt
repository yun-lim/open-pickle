package com.openpickle.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.isValidToken
import com.openpickle.app.data.normalizeRuntimeUrl

@Composable
fun ConnectionSettingsDialog(
    current: ConnectionSettings?,
    onSave: (ConnectionSettings) -> Unit,
    onDismiss: () -> Unit,
    onOpenVault: (() -> Unit)? = null,
    onOpenSchedules: (() -> Unit)? = null,
) {
    var url by remember { mutableStateOf(current?.runtimeUrl.orEmpty()) }
    var token by remember { mutableStateOf(current?.apiToken.orEmpty()) }
    val normalizedUrl = normalizeRuntimeUrl(url)
    val trimmedToken = token.trim()

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("서버 연결") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = url,
                    onValueChange = { url = it },
                    label = { Text("서버 주소") },
                    placeholder = { Text("https://example.ts.net") },
                    isError = url.isNotBlank() && normalizedUrl == null,
                    supportingText = {
                        Text("https:// 주소를 입력하세요. http:// 는 Tailscale(*.ts.net)에서만 됩니다.")
                    },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                    singleLine = true,
                )
                OutlinedTextField(
                    value = token,
                    onValueChange = { token = it },
                    label = { Text("토큰") },
                    supportingText = { Text("서버의 OPEN_PICKLE_API_TOKEN 값") },
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    singleLine = true,
                )
                onOpenSchedules?.let { TextButton(onClick = it) { Text("저장된 서버의 스케줄") } }
            }
        },
        confirmButton = {
            TextButton(
                enabled = normalizedUrl != null && isValidToken(trimmedToken),
                onClick = {
                    normalizedUrl?.let { onSave(ConnectionSettings(it, trimmedToken)) }
                },
            ) { Text("저장") }
        },
        dismissButton = {
            Row {
                onOpenVault?.let { TextButton(onClick = it) { Text("볼트") } }
                TextButton(onClick = onDismiss) { Text("취소") }
            }
        },
    )
}
