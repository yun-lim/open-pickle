package com.openpickle.app.ui

import android.content.Context
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.SecureFlagPolicy
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import com.openpickle.app.machub.MacIdentity
import com.openpickle.app.machub.MacLink
import com.openpickle.app.machub.MacLinkController
import com.openpickle.app.machub.MacLinkState
import com.openpickle.app.machub.fingerprint
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import kotlinx.coroutines.delay

private const val STATUS_POLL_MS = 3_000L

/** 맥 등록 시트. 붙여넣은 주소에는 등록 비밀이 있어 화면 캡처를 막고 저장 상태에도 남기지 않는다. */
@Composable
internal fun MacLinkDialog(controller: MacLinkController, onDismiss: () -> Unit) {
    val state by controller.state.collectAsState()
    val context = LocalContext.current
    var address by remember { mutableStateOf("") }

    LaunchedEffect(controller, state.link) {
        controller.refreshLink()
        while (state.link is MacLink.AwaitingMac) {
            delay(STATUS_POLL_MS)
            controller.refreshLink()
        }
    }

    fun submit(link: String) {
        address = ""
        controller.register(link)
    }

    OpenPickleSheet(
        onDismiss = onDismiss,
        securePolicy = SecureFlagPolicy.SecureOn,
        actions = { close ->
            SecondaryButton("닫기", close, Modifier.weight(1f))
            if (state.link == MacLink.None) {
                if (address.isBlank()) {
                    PrimaryButton(
                        "QR 스캔",
                        { scanEnrollQr(context, onLink = ::submit, onFailure = controller::showLinkNotice) },
                        Modifier.weight(1f),
                    )
                } else {
                    PrimaryButton("연결", { submit(address) }, Modifier.weight(1f))
                }
            }
        },
    ) {
        MacLinkContent(state, address, onAddressChange = { address = it }, onDisconnect = controller::disconnect)
    }
}

@Composable
internal fun MacLinkContent(
    state: MacLinkState,
    address: String,
    onAddressChange: (String) -> Unit,
    onDisconnect: () -> Unit,
) {
    val scheme = MaterialTheme.colorScheme
    SheetTitle("Mac 연결")
    Text(
        when (state.link) {
            MacLink.None -> "맥에서 [폰 추가]를 열고 화면의 QR을 스캔하세요. 연결하면 맥의 승인 요청을 이 앱에서 처리합니다."
            MacLink.Registering -> "연결을 준비하는 중…"
            is MacLink.AwaitingMac -> "아래 지문이 맥 화면과 같으면 맥에서 [등록]을 누르세요."
            is MacLink.Linked -> "맥의 승인 요청이 채팅 화면 맨 위에 나타납니다."
        },
        modifier = Modifier.padding(top = 4.dp, bottom = 14.dp).semantics { liveRegion = LiveRegionMode.Polite },
        style = MaterialTheme.typography.bodyMedium,
        color = scheme.onSurfaceVariant,
    )
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        when (val link = state.link) {
            MacLink.None -> SheetField(
                value = address,
                onValueChange = onAddressChange,
                label = "또는 주소 붙여넣기",
                placeholder = "https://…/enroll#…",
                hint = "# 뒤까지 포함한 등록 주소 전체를 넣으세요.",
                keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, keyboardType = KeyboardType.Password),
            )
            MacLink.Registering -> Unit
            is MacLink.AwaitingMac -> LinkedMac("확인 대기 중", link.mac, "등록 취소", state.isDisconnecting, onDisconnect)
            is MacLink.Linked -> LinkedMac("연결됨", link.mac, "연결 끊기", state.isDisconnecting, onDisconnect)
        }
        state.linkNotice?.let {
            Notice(it, scheme.onSurface, Modifier.semantics { liveRegion = LiveRegionMode.Polite })
        }
    }
}

@Composable
private fun LinkedMac(status: String, mac: MacIdentity, action: String, busy: Boolean, onDisconnect: () -> Unit) {
    val hairline = LocalOpenPickleColors.current.hairline
    Column {
        HorizontalDivider(color = hairline)
        Column(Modifier.padding(vertical = 8.dp)) {
            ApprovalDetail("상태", status)
            ApprovalDetail("맥", mac.executorNodeId, monospace = true)
            ApprovalDetail("맥의 지문", fingerprint(mac.executorKeyId), monospace = true)
            ApprovalDetail("폰의 지문", fingerprint(mac.deviceKeyId), monospace = true)
        }
        HorizontalDivider(color = hairline)
        PlainTextButton(
            if (busy) "처리 중…" else action, onDisconnect, Modifier.offset(x = (-10).dp), enabled = !busy,
        )
    }
}

/** Play 서비스가 QR 을 읽어 준다. 앱은 카메라 권한을 갖지 않는다. */
private fun scanEnrollQr(context: Context, onLink: (String) -> Unit, onFailure: (String) -> Unit) {
    val options = GmsBarcodeScannerOptions.Builder()
        .setBarcodeFormats(Barcode.FORMAT_QR_CODE)
        .enableAutoZoom()
        .build()
    GmsBarcodeScanning.getClient(context, options).startScan()
        .addOnSuccessListener { code -> onLink(code.rawValue.orEmpty()) }
        .addOnFailureListener { onFailure("이 폰에서 QR 스캐너를 열지 못했습니다. 맥에서 주소를 복사해 붙여넣으세요.") }
}
