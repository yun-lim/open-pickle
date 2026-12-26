package com.openpickle.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.isCtrlPressed
import androidx.compose.ui.input.key.isMetaPressed
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.platform.LocalTextToolbar
import androidx.compose.ui.platform.TextToolbar
import androidx.compose.ui.platform.TextToolbarStatus
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.SecureFlagPolicy
import com.openpickle.app.data.VaultInputClient
import com.openpickle.app.data.VaultItemInput
import com.openpickle.app.data.VaultItemKind
import com.openpickle.app.data.VaultSave
import kotlinx.coroutines.launch

private val noVaultTextToolbar = object : TextToolbar {
    override val status: TextToolbarStatus get() = TextToolbarStatus.Hidden
    override fun hide() = Unit
    override fun showMenu(
        rect: Rect,
        onCopyRequested: (() -> Unit)?,
        onPasteRequested: (() -> Unit)?,
        onCutRequested: (() -> Unit)?,
        onSelectAllRequested: (() -> Unit)?,
    ) = Unit
}

@Composable
internal fun VaultInputDialog(client: VaultInputClient, onDismiss: () -> Unit) {
    val scope = rememberCoroutineScope()
    // Do not use rememberSaveable: even one field in saved instance state would persist a secret.
    var kind by remember { mutableStateOf(VaultItemKind.Login) }
    var chooser by remember { mutableStateOf(false) }
    var label by remember { mutableStateOf("") }
    var hosts by remember { mutableStateOf("") }
    var fields by remember { mutableStateOf<Map<String, String>>(emptyMap()) }
    var saving by remember { mutableStateOf(false) }
    var result by remember { mutableStateOf<VaultSave?>(null) }
    val host = client.host
    val blocked = saving || result == VaultSave.Unconfirmed || result == VaultSave.Saved || host == null
    val noClipboardWrites = Modifier.onPreviewKeyEvent {
        (it.isCtrlPressed || it.isMetaPressed) && (it.key == Key.C || it.key == Key.X)
    }

    CompositionLocalProvider(LocalTextToolbar provides noVaultTextToolbar) {
        AlertDialog(
            onDismissRequest = { if (!saving) onDismiss() },
            properties = DialogProperties(
                dismissOnBackPress = !saving,
                dismissOnClickOutside = !saving,
                securePolicy = SecureFlagPolicy.SecureOn,
            ),
            title = { Text("볼트 보안 입력") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(if (host == null) "서버를 HTTPS로 설정해야 저장할 수 있습니다." else "$host 서버의 볼트에만 저장합니다. 이름은 비밀값 없이 입력하세요.")
                    Box {
                        TextButton(enabled = !blocked, onClick = { chooser = true }) { Text("유형: ${kind.label}") }
                        DropdownMenu(expanded = chooser, onDismissRequest = { chooser = false }) {
                            VaultItemKind.entries.forEach { option ->
                                DropdownMenuItem(text = { Text(option.label) }, onClick = {
                                    kind = option
                                    fields = emptyMap()
                                    chooser = false
                                })
                            }
                        }
                    }
                    OutlinedTextField(label, { label = it.take(100) }, modifier = noClipboardWrites,
                        enabled = !blocked, label = { Text("이름") }, singleLine = true,
                        keyboardOptions = KeyboardOptions(autoCorrectEnabled = false))
                    OutlinedTextField(hosts, { hosts = it.take(5_100) }, modifier = noClipboardWrites,
                        enabled = !blocked, label = { Text("허용 호스트 (쉼표로 구분)") }, singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false))
                    kind.fields.forEach { field ->
                        val current = fields[field.name].orEmpty()
                        OutlinedTextField(
                            value = current,
                            onValueChange = { fields = fields + (field.name to it.take(8_000)) },
                            modifier = noClipboardWrites,
                            enabled = !blocked,
                            label = { Text(field.label + if (field.required) "" else " (선택)") },
                            singleLine = true,
                            visualTransformation = PasswordVisualTransformation(),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, autoCorrectEnabled = false),
                        )
                    }
                    val status = when (result) {
                        null -> null
                        VaultSave.Saved -> "볼트에 저장했습니다."
                        VaultSave.SignInRequired -> "서버 연결 인증을 확인하세요."
                        VaultSave.Invalid -> "필수 항목과 허용 호스트를 확인하고 값을 다시 입력하세요."
                        VaultSave.Unavailable -> "이 서버에서 볼트를 사용할 수 없습니다."
                        VaultSave.Unconfirmed -> "저장 결과를 확인하지 못했습니다. 중복 저장을 피하려면 다시 입력하기 전에 서버 볼트 목록을 확인하세요."
                    }
                    status?.let { Text(it) }
                }
            },
            confirmButton = {
                TextButton(enabled = !blocked, onClick = {
                    val item = VaultItemInput.create(kind, label, hosts, fields)
                    if (item == null) {
                        result = VaultSave.Invalid
                    } else {
                        fields = emptyMap()
                        saving = true
                        scope.launch {
                            try {
                                result = client.save(item)
                            } finally {
                                saving = false
                            }
                        }
                    }
                }) { Text(if (saving) "저장 중…" else "볼트에 저장") }
            },
            dismissButton = { TextButton(enabled = !saving, onClick = onDismiss) { Text("닫기") } },
        )
    }
}
