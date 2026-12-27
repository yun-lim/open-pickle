package com.openpickle.app.ui

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.machub.CardState
import com.openpickle.app.machub.MacApproval
import com.openpickle.app.machub.MacLinkController
import com.openpickle.app.machub.MacLinkState
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.time.Instant

private const val MAX_CROP_SIDE = 4096

/** 맥 승인 영역이 목록에서 차지하는 항목 수. 최신 대화로 스크롤할 위치를 셀 때 쓴다. */
internal val MacLinkState.feedItemCount: Int get() = approvals.size + if (noticeText == null) 0 else 1

private val MacLinkState.noticeText: String?
    get() = when {
        unverifiedCount > 0 -> "맥의 요청 ${unverifiedCount}건은 진짜인지 확인하지 못해 승인할 수 없습니다. 맥에서 직접 확인하세요."
        else -> approvalNotice
    }

internal fun LazyListScope.macApprovalItems(state: MacLinkState, controller: MacLinkController) {
    state.noticeText?.let { text ->
        item(key = "mac-notice") {
            Notice(text, LocalOpenPickleColors.current.warning, Modifier.padding(top = 10.dp))
        }
    }
    items(state.approvals, key = { "mac:${it.id}" }) { approval ->
        Box(Modifier.padding(top = 10.dp)) {
            MacApprovalCard(
                approval = approval,
                executorNowMs = state.executorNowMs,
                isOnline = state.isOnline,
                onApprove = { controller.approve(approval.id) },
                onDeny = { controller.deny(approval.id) },
                onDismiss = { controller.dismiss(approval.id) },
            )
        }
    }
}

/** 맥이 봉인한 승인 요청 카드. 폰에서 확인을 마친 사실만 그리고, 그릴 수 없으면 [승인]을 내놓지 않는다. */
@Composable
internal fun MacApprovalCard(
    approval: MacApproval,
    executorNowMs: Long?,
    isOnline: Boolean,
    onApprove: () -> Unit,
    onDeny: () -> Unit,
    onDismiss: () -> Unit,
) {
    val extras = LocalOpenPickleColors.current
    val scheme = MaterialTheme.colorScheme
    val card = approval.card
    val crop = remember(approval.id) { card.crop?.let(::decodeCrop) }
    val isPending = approval.state == CardState.Pending
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(extras.card, MaterialTheme.shapes.large)
            .border(1.dp, extras.hairline, MaterialTheme.shapes.large)
            .padding(start = 16.dp, top = 13.dp, end = 16.dp, bottom = 12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(painterResource(R.drawable.ic_shield), null, Modifier.size(13.dp), tint = scheme.onSurfaceVariant)
            Text(
                if (approval.state.awaitsOutcome) "맥 승인 필요" else "맥 승인 결과",
                modifier = Modifier.padding(start = 5.dp),
                style = MaterialTheme.typography.labelSmall,
                fontWeight = FontWeight.SemiBold,
                color = scheme.onSurfaceVariant,
            )
        }
        Text(card.title, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.titleMedium)
        if (approval.state.awaitsOutcome) MacCardFacts(approval, crop)
        HorizontalDivider(Modifier.padding(top = 7.dp, bottom = 8.dp), color = extras.hairlineSoft)
        val cropUnreadable = card.crop != null && crop == null
        if (!isPending) {
            ApprovalStatusLine(approval.stateText, stateColor(approval.state))
        } else if (cropUnreadable) {
            ApprovalStatusLine("화면 조각을 열 수 없어 승인할 수 없습니다. 맥에서 직접 확인하세요.", scheme.error)
        } else if (!isOnline) {
            ApprovalStatusLine("서버와 다시 연결되면 처리할 수 있습니다.", extras.warning)
        }
        if (isPending && executorNowMs != null) {
            ApprovalExpiryRow(
                Instant.ofEpochMilli(approval.prepared.expiresAtMs).toString(), Instant.ofEpochMilli(executorNowMs),
            )
        }
        Row(
            modifier = Modifier.fillMaxWidth().padding(top = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (approval.state.isOpen) {
                SecondaryButton("거절", onDeny, Modifier.weight(1f), isPending && isOnline)
                if (!cropUnreadable) PrimaryButton("승인", onApprove, Modifier.weight(1f), isPending && isOnline)
            } else {
                SecondaryButton("닫기", onDismiss, Modifier.weight(1f))
            }
        }
    }
}

@Composable
private fun MacCardFacts(approval: MacApproval, crop: ImageBitmap?) {
    val extras = LocalOpenPickleColors.current
    val card = approval.card
    crop?.let {
        Image(
            bitmap = it,
            contentDescription = "맥이 보낸 대상 화면 조각",
            modifier = Modifier
                .padding(top = 10.dp, bottom = 3.dp)
                .fillMaxWidth()
                .heightIn(max = 180.dp)
                .clip(MaterialTheme.shapes.medium)
                .background(extras.surfaceSubtle),
            contentScale = ContentScale.Fit,
        )
    }
    Column(Modifier.padding(top = 7.dp)) {
        card.rows.forEach { ApprovalDetail(it.label, it.value, it.mono) }
    }
    if (card.screenRows.isNotEmpty()) {
        CardSection("화면에 적힌 글 · 맥이 확인한 내용 아님")
        card.screenRows.forEach { ApprovalDetail(it.label, it.value, it.mono) }
    }
    if (card.reasons.isNotEmpty()) {
        CardSection("승인이 필요한 이유")
        card.reasons.forEach { Text(it, Modifier.padding(vertical = 2.dp), style = MaterialTheme.typography.bodyMedium) }
    }
    card.cautions.forEach {
        Text(it, Modifier.padding(top = 6.dp), style = MaterialTheme.typography.bodySmall, color = extras.warning)
    }
}

@Composable
private fun CardSection(title: String) {
    Text(
        title,
        modifier = Modifier.padding(top = 10.dp, bottom = 2.dp),
        style = MaterialTheme.typography.labelMedium,
        color = LocalOpenPickleColors.current.inkTertiary,
    )
}

@Composable
private fun stateColor(state: CardState) = when (state) {
    CardState.ExecutionFailed, CardState.Invalid, CardState.TargetChanged, CardState.Expired ->
        MaterialTheme.colorScheme.error
    CardState.Unconfirmed -> LocalOpenPickleColors.current.warning
    else -> MaterialTheme.colorScheme.onSurface
}

/** 크기를 먼저 확인하고 푼다. JPEG 로 열리지 않으면 null 이다. */
private fun decodeCrop(jpeg: ByteArray): ImageBitmap? {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size, bounds)
    val usable = bounds.outMimeType == "image/jpeg" &&
        bounds.outWidth in 1..MAX_CROP_SIDE && bounds.outHeight in 1..MAX_CROP_SIDE
    return if (usable) BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size)?.asImageBitmap() else null
}
