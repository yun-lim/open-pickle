package com.openpickle.app.ui

import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.isCtrlPressed
import androidx.compose.ui.input.key.isMetaPressed
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.platform.LocalTextToolbar
import androidx.compose.ui.platform.TextToolbar
import androidx.compose.ui.platform.TextToolbarStatus
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.SecureFlagPolicy
import com.openpickle.app.R
import com.openpickle.app.data.TOTP
import com.openpickle.app.data.VaultInputClient
import com.openpickle.app.data.VaultItem
import com.openpickle.app.data.VaultItemChange
import com.openpickle.app.data.VaultItemInput
import com.openpickle.app.data.VaultItemKind
import com.openpickle.app.data.VaultSave
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import kotlinx.coroutines.launch

internal val noVaultTextToolbar = object : TextToolbar {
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

private val LocalSystemToolbar = compositionLocalOf<TextToolbar> { noVaultTextToolbar }

/** 안의 칸에서 복사, 붙여넣기, 잘라내기를 할 수 없다. [TotpKeyField] 에만 붙여넣을 수 있다. */
@Composable
internal fun WithoutClipboard(content: @Composable () -> Unit) = CompositionLocalProvider(
    LocalSystemToolbar provides LocalTextToolbar.current,
    LocalTextToolbar provides noVaultTextToolbar,
    content = content,
)

internal val noClipboardWrites = Modifier.onPreviewKeyEvent {
    (it.isCtrlPressed || it.isMetaPressed) && (it.key == Key.C || it.key == Key.X)
}

@Composable
internal fun SecureCaption() = Row(
    horizontalArrangement = Arrangement.spacedBy(5.dp),
    verticalAlignment = Alignment.CenterVertically,
) {
    val quiet = LocalOpenPickleColors.current.inkTertiary
    Icon(painterResource(R.drawable.ic_lock), null, Modifier.size(12.dp), tint = quiet)
    Text("FLAG_SECURE · 복사/캡처 차단", style = MaterialTheme.typography.bodySmall, color = quiet)
}

/** 인증 앱 설정 키를 적는 칸. 사이트가 보여 주는 긴 글자를 옮길 수 있게 붙여넣기만 연다. */
@Composable
internal fun TotpKeyField(value: String, onValueChange: (String) -> Unit, enabled: Boolean, fixing: Boolean = false) =
    CompositionLocalProvider(LocalTextToolbar provides LocalSystemToolbar.current) {
        PrivateTextInput {
            SheetField(
                value = value,
                onValueChange = { onValueChange(it.take(8_000)) },
                label = TOTP.label + if (fixing) "" else " (선택)",
                modifier = noClipboardWrites,
                hint = "사이트가 인증 앱을 등록할 때 QR코드와 함께 보여 주는 키입니다. 비밀번호와 한 서버에 두는 것이라, 은행이나 메일처럼 " +
                    "중요한 계정은 적지 않는 편이 좋습니다.",
                enabled = enabled,
                visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, autoCorrectEnabled = false),
            )
        }
    }

/** 볼트에 값을 적는 시트. [item] 이 있으면 그 항목의 적은 값만 바꾼다. 이름과 허용 호스트는 바꾸지 않는다. */
@Composable
internal fun VaultInputDialog(client: VaultInputClient, item: VaultItem? = null, onDismiss: () -> Unit) {
    val scope = rememberCoroutineScope()
    // Do not use rememberSaveable: even one field in saved instance state would persist a secret.
    var kind by remember { mutableStateOf(item?.knownKind ?: VaultItemKind.Login) }
    var label by remember { mutableStateOf("") }
    var hosts by remember { mutableStateOf("") }
    var fields by remember { mutableStateOf<Map<String, String>>(emptyMap()) }
    var removeKey by remember { mutableStateOf(false) }
    var saving by remember { mutableStateOf(false) }
    var result by remember { mutableStateOf<VaultSave?>(null) }
    val host = client.host
    // 고치기는 다시 보내도 같은 값을 한 번 더 적을 뿐이다. 새로 저장하기는 같은 항목이 둘이 될 수 있다.
    val blocked = saving || (result == VaultSave.Unconfirmed && item == null) || result == VaultSave.Saved ||
        result == VaultSave.Gone || host == null

    OpenPickleSheet(
        onDismiss = onDismiss,
        dismissible = !saving,
        unsaved = result != VaultSave.Saved &&
            (label.isNotEmpty() || hosts.isNotEmpty() || removeKey || fields.values.any { it.isNotEmpty() }),
        securePolicy = SecureFlagPolicy.SecureOn,
        actions = { close ->
            SecondaryButton("닫기", close, Modifier.weight(1f), enabled = !saving)
            PrimaryButton(
                text = if (saving) "저장 중…" else "볼트에 저장",
                onClick = {
                    val send: (suspend () -> VaultSave)? = if (item == null) {
                        VaultItemInput.create(kind, label, hosts, fields)?.let { { client.save(it) } }
                    } else {
                        VaultItemChange.create(kind, fields, if (removeKey) setOf(TOTP.name) else emptySet())?.let { { client.update(item.id, it) } }
                    }
                    if (send == null) {
                        result = VaultSave.Invalid
                    } else {
                        fields = emptyMap()
                        saving = true
                        scope.launch {
                            try {
                                result = send()
                            } finally {
                                saving = false
                            }
                        }
                    }
                },
                modifier = Modifier.weight(1.45f),
                enabled = !blocked,
            )
        },
    ) {
        // The sheet has its own window and composition; provide the toolbar where the fields are.
        WithoutClipboard {
            Column {
                SecureCaption()
                SheetTitle(if (item == null) "볼트 보안 입력" else "저장한 값 고치기", Modifier.padding(top = 4.dp))
                if (host == null) {
                    Notice(
                        "서버를 HTTPS로 설정해야 저장할 수 있습니다.",
                        MaterialTheme.colorScheme.error,
                        Modifier.padding(top = 8.dp),
                    )
                } else {
                    Text(
                        if (item == null) "$host 서버의 볼트에만 저장합니다. 이름은 비밀값 없이 입력하세요."
                        else "바꿀 값만 적으세요. 비워 두면 저장해 둔 값을 그대로 씁니다.",
                        modifier = Modifier.padding(top = 4.dp),
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Column(Modifier.padding(top = 14.dp), verticalArrangement = Arrangement.spacedBy(11.dp)) {
                    if (item != null) {
                        Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                            SheetValueRow("이름", item.label, MaterialTheme.colorScheme.onSurface)
                            SheetValueRow("허용 호스트", item.hostsText, MaterialTheme.colorScheme.onSurface)
                        }
                    } else {
                        VaultKindField(kind, enabled = !blocked) {
                            kind = it
                            fields = emptyMap()
                        }
                        SheetField(
                            value = label,
                            onValueChange = { label = it.take(100) },
                            label = "이름",
                            modifier = noClipboardWrites,
                            placeholder = "예: cgv-main",
                            enabled = !blocked,
                            keyboardOptions = KeyboardOptions(autoCorrectEnabled = false),
                        )
                        SheetField(
                            value = hosts,
                            onValueChange = { hosts = it.take(5_100) },
                            label = "허용 호스트 (쉼표로 구분)",
                            modifier = noClipboardWrites,
                            enabled = !blocked,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false),
                        )
                    }
                    kind.fields.forEach { field ->
                        if (field == TOTP) {
                            TotpKeyField(
                                fields[TOTP.name].orEmpty(), { fields = fields + (TOTP.name to it) },
                                enabled = !blocked && !removeKey, fixing = item != null,
                            )
                        } else SheetField(
                            value = fields[field.name].orEmpty(),
                            onValueChange = { fields = fields + (field.name to it.take(8_000)) },
                            label = field.label + if (field.required || item != null) "" else " (선택)",
                            modifier = noClipboardWrites,
                            enabled = !blocked,
                            visualTransformation = PasswordVisualTransformation(),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, autoCorrectEnabled = false),
                        )
                    }
                    if (item != null && TOTP.name in item.fields && result != VaultSave.Saved) {
                        if (removeKey) Notice("저장하면 인증 앱 설정 키를 지웁니다. 그 뒤로는 인증번호를 직접 넣습니다.", MaterialTheme.colorScheme.onSurface)
                        PlainTextButton(
                            if (removeKey) "설정 키를 지우지 않기" else "저장해 둔 설정 키 지우기",
                            {
                                removeKey = !removeKey
                                fields = fields - TOTP.name
                            },
                            Modifier.offset(x = (-10).dp),
                            enabled = !blocked,
                        )
                    }
                    result?.let { VaultResultNotice(it, fixing = item != null) }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun VaultKindField(kind: VaultItemKind, enabled: Boolean, onSelect: (VaultItemKind) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    val extras = LocalOpenPickleColors.current
    ExposedDropdownMenuBox(expanded = expanded, onExpandedChange = { expanded = enabled && it }) {
        Column(
            Modifier
                .menuAnchor(MenuAnchorType.PrimaryNotEditable, enabled)
                .fillMaxWidth()
                .alpha(if (enabled) 1f else 0.5f),
        ) {
            Text(
                "유형",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Row(
                modifier = Modifier
                    .padding(top = 5.dp)
                    .fillMaxWidth()
                    .heightIn(min = 44.dp)
                    .border(1.dp, extras.hairline, MaterialTheme.shapes.medium)
                    .padding(horizontal = 13.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(kind.label, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                Icon(
                    painterResource(R.drawable.ic_chevron_down), null, Modifier.size(16.dp),
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        ExposedDropdownMenu(
            expanded = expanded,
            onDismissRequest = { expanded = false },
            containerColor = extras.card,
            shape = MaterialTheme.shapes.medium,
        ) {
            VaultItemKind.entries.forEach { option ->
                DropdownMenuItem(
                    text = { Text(option.label, style = MaterialTheme.typography.bodyMedium) },
                    onClick = {
                        onSelect(option)
                        expanded = false
                    },
                )
            }
        }
    }
}

@Composable
private fun VaultResultNotice(result: VaultSave, fixing: Boolean) {
    val danger = MaterialTheme.colorScheme.error
    when (result) {
        VaultSave.Saved -> Notice("볼트에 저장했습니다.", MaterialTheme.colorScheme.onSurface)
        VaultSave.SignInRequired -> Notice("서버 연결 인증을 확인하세요.", danger)
        VaultSave.Invalid -> Notice(
            if (fixing) "바꿀 값을 적어 주세요." else "필수 항목과 허용 호스트를 확인하고 값을 다시 입력하세요.",
            danger,
        )
        VaultSave.WrongKey -> Notice(
            "인증 앱 설정 키로 읽을 수 없어 저장하지 않았습니다. 인증 앱에 잠깐 나오는 숫자가 아니라, QR코드와 함께 나오는 글자나 " +
                "otpauth:// 주소를 넣어 주세요. 값은 다시 적어야 합니다.",
            danger,
        )
        VaultSave.Gone -> Notice("이미 지워진 항목입니다.", danger)
        VaultSave.Unavailable -> Notice("이 서버에서 볼트를 사용할 수 없습니다.", danger)
        VaultSave.Unconfirmed -> Notice(
            if (fixing) "바뀌었는지 확인하지 못했습니다. 바꿀 값을 다시 적어 저장하세요."
            else "저장 결과를 확인하지 못했습니다. 중복 저장을 피하려면 다시 입력하기 전에 서버 볼트 목록을 확인하세요.",
            LocalOpenPickleColors.current.warning,
        )
    }
}
