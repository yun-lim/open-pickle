package com.openpickle.app.ui

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.openpickle.app.data.PhoneAccess
import com.openpickle.app.data.PhoneKind
import com.openpickle.app.data.PhonePermission
import com.openpickle.app.data.PhoneSettingsStore
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import kotlinx.coroutines.launch

private fun PhoneSettingsStore.all() = PhoneKind.entries.associateWith(::access)

/** 설정의 줄에 보일 지금 상태. */
internal fun PhoneSettingsStore.statusText(): String {
    val all = all()
    val on = all.filterValues { it == PhoneAccess.On }.keys
    return when {
        on.size == all.size -> "켜짐"
        on.isNotEmpty() -> "${on.single().label}만"
        PhoneAccess.Ask in all.values -> "처음 쓸 때 물음"
        else -> "꺼짐"
    }
}

/** 폰의 연락처와 캘린더를 찾게 할지 정한다. 권한은 처음 찾을 때나 여기서 켤 때 묻는다. */
@Composable
internal fun PhoneSheet(onBack: () -> Unit, onDismiss: () -> Unit) {
    val context = LocalContext.current
    val settings = remember { PhoneSettingsStore(context) }
    val scope = rememberCoroutineScope()
    var access by remember { mutableStateOf(settings.all()) }
    // 휴대폰 설정에서 권한을 바꾸고 돌아올 때도 다시 읽는다.
    LifecycleResumeEffect(settings) {
        access = settings.all()
        onPauseOrDispose {}
    }

    fun change(kind: PhoneKind, on: Boolean) {
        if (on) settings.turnOn(kind) else settings.turnOff(kind)
        access = settings.all()
        if (access[kind] != PhoneAccess.Ask) return
        scope.launch {
            PhonePermission.ask(kind)
            access = settings.all()
        }
    }

    OpenPickleSheet(
        onDismiss = onDismiss,
        onBack = onBack,
        actions = { close -> SecondaryButton("닫기", close, Modifier.weight(1f)) },
    ) {
        SheetTitle("폰에서 찾기", Modifier.padding(bottom = 6.dp))
        Text(
            "연락처나 일정을 물으면 이 폰 안에서 찾아 맞는 것만 서버로 보냅니다. 고치거나 지우지 않습니다. " +
                "비서가 답에 쓴 번호와 일정은 대화에 남습니다.",
            Modifier.padding(bottom = 10.dp),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        access.forEach { (kind, now) ->
            HorizontalDivider(color = LocalOpenPickleColors.current.hairline)
            PhoneRow(kind, now) { change(kind, it) }
        }
        if (PhoneAccess.Refused in access.values) {
            SheetNotice("허용하지 않은 것은 휴대폰 설정의 권한에서 켜 주세요.", isError = false, Modifier.padding(top = 8.dp))
            PlainTextButton("휴대폰 설정 열기", { context.openAppSettings() })
        }
    }
}

@Composable
private fun PhoneRow(kind: PhoneKind, access: PhoneAccess, onChange: (Boolean) -> Unit) {
    val on = access == PhoneAccess.On
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 56.dp)
            .toggleable(value = on, role = Role.Switch, onValueChange = onChange),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f).padding(vertical = 8.dp)) {
            Text(kind.label, style = MaterialTheme.typography.bodyMedium)
            Text(
                when (access) {
                    PhoneAccess.Ask -> "처음 찾을 때 허용할지 묻습니다"
                    PhoneAccess.Refused -> "허용하지 않음"
                    else -> when (kind) {
                        PhoneKind.Contacts -> "이름, 회사, 전화번호, 이메일"
                        PhoneKind.Calendar -> "캘린더 앱에 보이는 일정"
                    }
                },
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Spacer(Modifier.width(10.dp))
        Switch(checked = on, onCheckedChange = null)
    }
}

private fun Context.openAppSettings() =
    startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)))
