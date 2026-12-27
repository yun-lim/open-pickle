package com.openpickle.app.ui

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.openpickle.app.machub.CardState
import com.openpickle.app.machub.MacApproval
import com.openpickle.app.machub.MacIdentity
import com.openpickle.app.machub.MacLink
import com.openpickle.app.machub.MacLinkState
import com.openpickle.app.machub.b64uEncode
import com.openpickle.app.machub.buildMacCard
import com.openpickle.app.machub.canonicalize
import com.openpickle.app.machub.hexEncode
import com.openpickle.app.machub.parseNavigationUrl
import com.openpickle.app.machub.prepareApproval
import com.openpickle.app.machub.targetRectHash
import java.io.ByteArrayOutputStream
import java.time.Instant

private val previewNow = Instant.parse("2026-12-26T10:40:19Z").toEpochMilli()
private val previewMac = MacIdentity("nd_macmini", "xk_" + "0123456789abcdef".repeat(2), "ck_" + "fedcba9876543210".repeat(2))
private val commonFacts = mapOf(
    "surface" to "host", "sink_level" to "L2", "tainted" to false, "taint_sources" to emptyList<String>(),
    "executor_node_id" to "nd_macmini",
)

private fun previewApproval(
    action: Map<String, Any?>,
    facts: Map<String, Any?>,
    target: Map<String, Any?>,
    crop: ByteArray = ByteArray(0),
    state: CardState = CardState.Pending,
): MacApproval {
    val payload = mapOf(
        "approval_id" to "apr_" + state.name, "action_canonical" to canonicalize(action),
        "facts_canonical" to canonicalize(commonFacts + facts), "crop_jpeg_b64u" to b64uEncode(crop),
        "target_rect_hash" to hexEncode(targetRectHash(mapOf("surface" to "host") + target)),
        "request_expires_at" to "2026-12-26T10:45:00.000Z",
    )
    val prepared = prepareApproval(payload, "ls_1", 1, "nd_macmini")
    return MacApproval(prepared, buildMacCard(prepared), state)
}

private fun navigationApproval(url: String, host: String, state: CardState = CardState.Pending): MacApproval {
    val target = mapOf("target_kind" to "navigation", "url" to url)
    val port = parseNavigationUrl(url)?.port?.let { mapOf("port" to it.toLong()) }.orEmpty()
    val facts = target + port + mapOf("scheme" to "https", "host" to host, "sink_reasons" to listOf("financial_domain"))
    return previewApproval(mapOf("kind" to "open_url", "url" to url), facts, target, state = state)
}

private fun buttonCrop(): ByteArray {
    val bitmap = Bitmap.createBitmap(480, 160, Bitmap.Config.ARGB_8888)
    Canvas(bitmap).apply {
        drawColor(Color.rgb(236, 236, 240))
        drawRoundRect(150f, 50f, 330f, 110f, 14f, 14f, Paint().apply { color = Color.rgb(60, 110, 220) })
        drawText("보내기", 205f, 90f, Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.WHITE; textSize = 26f })
    }
    return ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.JPEG, 85, it) }.toByteArray()
}

@Composable
private fun PreviewCard(approval: MacApproval, isOnline: Boolean = true) =
    MacApprovalCard(approval, previewNow, isOnline, onApprove = {}, onDeny = {}, onDismiss = {})

@PhonePreviews
@Composable
internal fun MacElementApprovalPreview() = PreviewFrame {
    Column(Modifier.padding(20.dp)) {
        PreviewCard(
            previewApproval(
                action = mapOf("kind" to "ax_press", "tier" to "ax"),
                facts = mapOf(
                    "app_bundle_id" to "com.apple.mail", "window_title" to "새 메시지", "ax_role" to "AXButton",
                    "ax_label" to "보내기", "target_bounds" to mapOf("x" to 0L, "y" to 0L, "w" to 10L, "h" to 10L),
                    "tier" to "ax", "sink_reasons" to listOf("mail_send"), "crop_phash" to "dhash64-v1:0000000000000000",
                    "secure_field" to false, "tainted" to true, "taint_sources" to listOf("web_text"),
                ),
                target = emptyMap(),
                crop = buttonCrop(),
            ),
        )
    }
}

@PhonePreviews
@Composable
internal fun MacOtherApprovalsPreview() = PreviewFrame {
    Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        PreviewCard(navigationApproval("https://bank.example.com:8443/transfer?to=example", "bank.example.com"))
        val menu = mapOf(
            "target_kind" to "menu_item", "app_bundle_id" to "com.apple.TextEdit", "menu_path" to listOf("File"),
            "ax_label" to "Export as PDF…", "bar_index" to 2L,
        )
        PreviewCard(
            previewApproval(
                mapOf("kind" to "ax_press", "tier" to "ax"),
                menu + mapOf("tier" to "ax", "sink_reasons" to listOf("dangerous_label")), menu,
            ),
        )
        val tool = mapOf(
            "target_kind" to "mcp_tool", "server_id" to "web.fetch", "tool_name" to "fetch", "isolation" to "net",
            "args_sha256" to "6b684a96d76d".padEnd(64, '0'), "args_bytes" to 53L,
        )
        PreviewCard(
            previewApproval(
                mapOf("kind" to "mcp_call") + tool.filterKeys { it in setOf("server_id", "tool_name", "args_sha256") },
                tool + ("sink_reasons" to listOf("mcp_network_tool")), tool,
            ),
        )
    }
}

@PhonePreviews
@Composable
internal fun MacOutcomePreview() = PreviewFrame {
    Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        PreviewCard(navigationApproval("https://example.com/", "example.com"), isOnline = false)
        listOf(CardState.Sent, CardState.Executed, CardState.ExecutionFailed, CardState.Expired).forEach {
            PreviewCard(navigationApproval("https://example.com/", "example.com", it))
        }
    }
}

@PhonePreviews
@Composable
internal fun MacLinkPreview() = PreviewFrame {
    listOf(
        MacLinkState(),
        MacLinkState(MacLink.None, linkNotice = "맥에서 등록을 취소했습니다."),
        MacLinkState(MacLink.AwaitingMac(previewMac)),
        MacLinkState(MacLink.Linked(previewMac)),
    ).forEach { state ->
        Column(Modifier.padding(horizontal = 22.dp, vertical = 14.dp)) { MacLinkContent(state, "", {}, {}) }
    }
}
