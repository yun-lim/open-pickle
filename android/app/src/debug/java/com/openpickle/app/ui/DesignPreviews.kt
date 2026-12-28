package com.openpickle.app.ui

import android.content.res.Configuration.UI_MODE_NIGHT_YES
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.Handover
import com.openpickle.app.data.RuntimeApiClient.ApprovalCardDto
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.data.RuntimeApiClient.ApprovalLineDto
import com.openpickle.app.ui.theme.OpenPickleTheme
import java.time.Instant
import kotlinx.serialization.json.JsonPrimitive

@Preview(name = "라이트", widthDp = 390)
@Preview(name = "다크", widthDp = 390, uiMode = UI_MODE_NIGHT_YES)
@Preview(name = "큰 글자", widthDp = 390, fontScale = 2f)
private annotation class PhonePreviews

@Composable
private fun PreviewFrame(content: @Composable () -> Unit) {
    OpenPickleTheme { Surface { Column { content() } } }
}

@PhonePreviews
@Composable
private fun ApprovalPreview() = PreviewFrame {
    val now = Instant.parse("2026-12-26T10:40:19Z")
    ChatTopBar(connected = true, onOpenSettings = {}, onFind = {})
    Column(Modifier.padding(horizontal = 20.dp)) {
        ApprovalCard(
            approval = ApprovalDto(
                id = "a", taskId = "t", toolName = "gmail_send", summary = "메일 보내기 · 확인 요청", risk = "high",
                arguments = mapOf("to" to JsonPrimitive("test@example.com"), "subject" to JsonPrimitive("확인 요청")),
                status = "pending", expiresAt = "2026-12-26T19:45:00+09:00",
                card = ApprovalCardDto(
                    title = "메일 보내기",
                    effects = listOf("메일이 나감", "되돌릴 수 없음"),
                    lines = listOf(
                        ApprovalLineDto("받는 사람", "test@example.com"),
                        ApprovalLineDto("제목", "확인 요청"),
                        ApprovalLineDto("내용", "안녕하세요.\n" + "자료를 확인해 주세요. ".repeat(20) + "https://example.com/guide", long = true),
                    ),
                ),
            ),
            availability = ApprovalAvailability.Actionable,
            now = now,
            isNew = false,
            onApprove = {},
            onReject = {},
        )
        BubbleRow(ChatBubble("u", true, "오늘 일정 알려줘"))
        BubbleRow(ChatBubble("a", false, "**오전 10시** 회의가 있어요. [자료](https://example.com/guide)"))
    }
}

@PhonePreviews
@Composable
private fun HandoverPreview() = PreviewFrame {
    HandoverCard(
        handover = Handover("h", "www.korail.com", "로그인이 필요합니다", "waiting", 420, 800, "2026-12-26T19:45:00+09:00"),
        remaining = "08:41",
        onOpen = {},
        onCancel = {},
    )
}

@PhonePreviews
@Composable
private fun RecoveryPreview() = PreviewFrame {
    ConnectionStatusLine(ConnectionStatus("연결 끊김 · 4초 후 재연결", ConnectionTone.Pending), canRetryNow = true) {}
    Column(Modifier.padding(horizontal = 20.dp)) {
        BubbleRow(ChatBubble("u", true, "메일 보내줘", ChatDeliveryIssue.Unconfirmed))
    }
    FailedDraftCard(ChatDeliveryIssue.Unconfirmed, canRetry = true, onRetry = {}, onDismiss = {})
    Composer("", {}, sending = false, canSend = false, onSend = {})
}
