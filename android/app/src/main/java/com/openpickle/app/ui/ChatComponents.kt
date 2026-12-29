package com.openpickle.app.ui

import android.os.SystemClock
import androidx.compose.animation.Crossfade
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.text
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.openpickle.app.R
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.RuntimeApiClient.ApprovalCardDto
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.ChatUserStyle
import com.openpickle.app.ui.theme.ComposerMultilineShape
import com.openpickle.app.ui.theme.ComposerShape
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import com.openpickle.app.ui.theme.MonoStyle
import com.openpickle.app.ui.theme.tabular
import java.time.Instant
import kotlinx.coroutines.delay

private const val SOUND_WAVE_MAX_BARS = 160
private const val SOUND_WAVE_STEP_MS = 80L

internal data class ChatBubble(
    val id: String,
    val fromUser: Boolean,
    val text: String,
    val deliveryIssue: ChatDeliveryIssue? = null,
    val isError: Boolean = false,
    val attachments: List<FileDto> = emptyList(),
    /** 서버에 저장된 시각. 아직 저장되지 않았으면(보내는 중, 쓰는 중) null. */
    val createdAt: Instant? = null,
    val taskId: String? = null,
    /** 서버 시각으로 이 뒤에 보냈다. 서버의 옛 글을 방금 보낸 글로 잘못 보지 않게 한다. */
    val sentAfter: Instant? = null,
    /** 답을 준비하거나 쓰는 동안의 상태. */
    val live: LiveAnswer? = null,
    /** 답을 기다리던 말풍선의 id. 답이 그 자리를 이어받았을 때만 있다. */
    val slot: String? = null,
    /** 이 글이 답장한 글의 id. */
    val replyTo: String? = null,
    /** 하던 답에 합쳐진 말이면 그 답의 태스크 id. 이 말의 태스크에는 따로 답이 없다. */
    val answeredBy: String? = null,
)

/** Rejected 는 서버가 거절한 것, NotSent 는 서버에 닿지 못해 보내지 않은 것, Unconfirmed 는 결과를 모르는 것. */
internal enum class ChatDeliveryIssue { Rejected, NotSent, Unconfirmed }

internal data class FailedChatDraft(
    val text: String,
    val issue: ChatDeliveryIssue,
    val bubbleId: String,
    val clientMessageId: String,
    val attachments: List<FileDto> = emptyList(),
    val replyTo: String? = null,
)

internal enum class ConnectionTone { Connected, Pending, Failed }

internal data class ConnectionStatus(val label: String, val tone: ConnectionTone)

@Composable
internal fun ChatTopBar(
    connected: Boolean,
    onOpenSettings: () -> Unit,
    onFind: () -> Unit,
) {
    val success = LocalOpenPickleColors.current.success
    Row(
        modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp).padding(start = 22.dp, end = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Row(Modifier.weight(1f), verticalAlignment = Alignment.CenterVertically) {
            Text(
                stringResource(R.string.app_name),
                style = MaterialTheme.typography.titleLarge,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.semantics { heading() },
            )
            if (connected) {
                Box(
                    Modifier
                        .padding(start = 8.dp)
                        .size(6.dp)
                        .background(success, CircleShape)
                        .semantics {
                            role = Role.Image
                            contentDescription = "실시간 연결됨"
                        },
                )
            }
        }
        IconAction(R.drawable.ic_search, "지난 글 찾기", onFind)
        IconAction(R.drawable.ic_sliders, "설정", onOpenSettings)
    }
}

/**
 * 정상 연결이면 아무것도 표시하지 않는다. 단, 연결은 살아 있어도 승인 목록을 다시 불러와야 하는
 * 경우가 있으므로 [canRetryNow]이면 항상 "다시 연결"을 남긴다.
 */
@Composable
internal fun ConnectionStatusLine(status: ConnectionStatus, canRetryNow: Boolean, onRetry: () -> Unit) {
    val visible = status.takeIf { it.tone != ConnectionTone.Connected || canRetryNow }
    Crossfade(visible to canRetryNow, animationSpec = tween(150), label = "connection") { (shown, retry) ->
        if (shown != null) {
            Row(
                modifier = Modifier.fillMaxWidth().heightIn(min = 24.dp).padding(start = 22.dp, end = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(
                    Modifier.size(6.dp).background(
                        if (shown.tone == ConnectionTone.Failed) MaterialTheme.colorScheme.error
                        else LocalOpenPickleColors.current.warning,
                        CircleShape,
                    ),
                )
                Text(
                    shown.label,
                    modifier = Modifier
                        .weight(1f)
                        .padding(start = 8.dp)
                        .semantics { liveRegion = LiveRegionMode.Polite },
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                if (retry) PlainTextButton("다시 연결", onRetry)
            }
        }
    }
}

@Composable
internal fun BubbleRow(
    bubble: ChatBubble,
    files: AttachmentFiles? = null,
    link: LiveLink = LiveLink.Online,
    still: Boolean = false,
    clock: () -> Long = SystemClock::elapsedRealtime,
    onToggleSteps: () -> Unit = {},
    onView: (FileDto) -> Unit = {},
    quote: Quote? = null,
    onOpenQuote: (String) -> Unit = {},
    onReply: (() -> Unit)? = null,
    onStop: (() -> Unit)? = null,
    found: Boolean = false,
    onNotice: (String?) -> Unit = {},
) = ReplyMenu(onReply) {
    when {
        bubble.fromUser -> UserBubbleRow(bubble, files, onView, quote, onOpenQuote, onReply, found, onNotice)
        // 인용은 바로 위의 다른 답이 아니라 아래의 답에 붙어 보여야 한다.
        else -> Column(Modifier.fillMaxWidth().padding(top = if (quote == null) 8.dp else 14.dp).foundMark(found)) {
            quote?.let { QuoteLine(it, onOpenQuote, Modifier.padding(start = 1.dp)) }
            if (bubble.isError) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Icon(
                    painterResource(R.drawable.ic_alert_circle), null,
                    Modifier.padding(top = 2.dp).size(16.dp), tint = MaterialTheme.colorScheme.error,
                )
                SelectionContainer {
                    Text(bubble.text, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error)
                }
            } else AssistantBubble(
                bubble.live, written = bubble.text.isNotBlank() || bubble.attachments.isNotEmpty(),
                link, still, clock, onToggleSteps,
                // 답이 인용으로 시작하면 질문 인용의 옆줄과 이어져 하나로 보인다.
                Modifier.padding(top = if (quote != null && bubble.text.startsWith(">")) 8.dp else 0.dp),
                onStop,
            ) {
                Column {
                    val reply = steadyReply(onReply)
                    SelectionContainer {
                        AssistantReplyText(bubble.text, arriving = bubble.live?.typing == true, reply)
                    }
                    if (bubble.attachments.isNotEmpty()) {
                        MessageFiles(
                            bubble.attachments, files, Alignment.Start, onNotice, onView, Modifier.padding(top = 10.dp),
                            large = true, onReply = onReply,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun UserBubbleRow(
    bubble: ChatBubble,
    files: AttachmentFiles?,
    onView: (FileDto) -> Unit,
    quote: Quote?,
    onOpenQuote: (String) -> Unit,
    onReply: (() -> Unit)?,
    found: Boolean,
    onNotice: (String?) -> Unit,
) {
    val extras = LocalOpenPickleColors.current
    BoxWithConstraints(Modifier.fillMaxWidth().padding(top = 18.dp).foundMark(found)) {
        Column(
            modifier = Modifier.align(Alignment.CenterEnd).widthIn(max = maxWidth * 0.84f),
            horizontalAlignment = Alignment.End,
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            quote?.let { QuoteLine(it, onOpenQuote) }
            if (bubble.attachments.isNotEmpty()) {
                MessageFiles(bubble.attachments, files, Alignment.End, onNotice, onView, onReply = onReply)
            }
            if (bubble.text.isNotBlank()) SelectionContainer {
                Text(
                    bubble.text,
                    modifier = Modifier
                        .replyAction(onReply)
                        .background(extras.userBubble, MaterialTheme.shapes.large)
                        .padding(horizontal = 14.dp, vertical = 8.dp),
                    style = ChatUserStyle,
                )
            }
            bubble.deliveryIssue?.let { issue ->
                val rejected = issue != ChatDeliveryIssue.Unconfirmed
                Text(
                    if (rejected) "전송되지 않음" else "전송 미확인",
                    modifier = Modifier.padding(end = 2.dp),
                    style = MaterialTheme.typography.labelMedium,
                    fontWeight = FontWeight.SemiBold,
                    color = if (rejected) MaterialTheme.colorScheme.error else extras.warning,
                )
            }
        }
    }
}

private val EmphasizedDecelerate = CubicBezierEasing(0.05f, 0.7f, 0.1f, 1f)

/** 새 승인 카드가 뜬 자리를 이어 누른 손가락을 무시하는 시간. */
private const val NEW_CARD_GUARD_MS = 700L

/** [isNew] 는 앱을 연 뒤에 온 카드인지이다. */
@Composable
internal fun ApprovalCard(
    approval: ApprovalDto,
    availability: ApprovalAvailability,
    now: Instant,
    isNew: Boolean,
    onApprove: () -> Unit,
    onReject: () -> Unit,
    files: AttachmentFiles? = null,
    onView: (FileDto) -> Unit = {},
) {
    val extras = LocalOpenPickleColors.current
    val scheme = MaterialTheme.colorScheme
    var appeared by rememberSaveable { mutableStateOf(false) }
    val appear = remember { Animatable(if (appeared) 1f else 0f) }
    var guarded by remember { mutableStateOf(isNew && !appeared) }
    LaunchedEffect(Unit) {
        appeared = true
        appear.animateTo(1f, tween(250, easing = EmphasizedDecelerate))
    }
    LaunchedEffect(Unit) {
        delay(NEW_CARD_GUARD_MS)
        guarded = false
    }
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .graphicsLayer {
                alpha = appear.value
                translationY = (1f - appear.value) * 4.dp.toPx()
            }
            .background(extras.card, MaterialTheme.shapes.large)
            .border(1.dp, extras.hairline, MaterialTheme.shapes.large)
            .padding(start = 16.dp, top = 13.dp, end = 16.dp, bottom = 12.dp),
    ) {
        val plain = approval.card
        val risk = approval.risk.uppercase()
        val tone = when (risk) {
            "LOW" -> scheme.onSurfaceVariant
            "MEDIUM" -> extras.warning
            else -> scheme.error
        }
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clearAndSetSemantics { contentDescription = if (plain == null) "승인 필요, 위험도 $risk" else "승인 필요" },
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(painterResource(R.drawable.ic_shield), null, Modifier.size(13.dp), tint = scheme.onSurfaceVariant)
            Text(
                "승인 필요",
                modifier = Modifier.weight(1f).padding(start = 5.dp),
                style = MaterialTheme.typography.labelSmall,
                fontWeight = FontWeight.SemiBold,
                color = scheme.onSurfaceVariant,
            )
            if (plain == null) {
                Text("위험도", style = MaterialTheme.typography.bodySmall, color = extras.inkTertiary)
                Text(
                    risk,
                    modifier = Modifier.padding(start = 5.dp),
                    style = MaterialTheme.typography.bodySmall.copy(letterSpacing = 0.5.sp),
                    fontWeight = FontWeight.Bold,
                    color = tone,
                )
            }
        }
        Text(plain?.title ?: approval.summary, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.titleMedium)
        if (plain != null) {
            ApprovalEffects(plain.effects, tone)
            PlainApprovalLines(plain, approval.toolName, risk) { ApprovalPhotos(plain.files, files, onView) }
        } else Column(Modifier.padding(top = 7.dp)) {
            ApprovalDetail("도구", approval.toolName, monospace = true)
            approval.arguments.forEach { (key, value) ->
                // steps 는 JSON 이 아니라 한 줄씩 보여 준다.
                val steps = stepLines(key, value)
                if (steps == null) {
                    ApprovalDetail(key, approvalValueText(value))
                } else {
                    ApprovalDetail(key, "${steps.size}단계")
                    steps.forEachIndexed { index, line -> ApprovalStepLine(index + 1, line) }
                }
            }
        }
        HorizontalDivider(Modifier.padding(top = 7.dp, bottom = 8.dp), color = extras.hairlineSoft)
        when (availability) {
            ApprovalAvailability.Submitting -> ApprovalStatusLine("처리 중…", scheme.onSurfaceVariant)
            ApprovalAvailability.Expired -> ApprovalStatusLine(APPROVAL_EXPIRED, scheme.error)
            ApprovalAvailability.RefreshRequired ->
                ApprovalStatusLine("대기 목록을 확인한 뒤 처리할 수 있습니다.", extras.warning)
            ApprovalAvailability.Actionable -> Unit
        }
        ApprovalExpiryRow(approval.expiresAt, now)
        Row(
            modifier = Modifier.fillMaxWidth().ignoreTouch(guarded).padding(top = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            val enabled = availability == ApprovalAvailability.Actionable
            SecondaryButton("거절", onReject, Modifier.weight(1f), enabled)
            PrimaryButton("승인", onApprove, Modifier.weight(1f), enabled)
        }
    }
}

/** 승인하면 일어나는 일. 낱말이 아니라 일 하나를 통째로 다음 줄로 내린다. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ApprovalEffects(effects: List<String>, tone: Color) {
    FlowRow(
        Modifier.padding(top = 2.dp).clearAndSetSemantics { contentDescription = effects.joinToString(", ") },
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        effects.forEachIndexed { index, effect ->
            val text = if (index < effects.lastIndex) "$effect ·" else effect
            Text(text, style = MaterialTheme.typography.labelLarge.copy(fontSize = 13.sp), color = tone)
        }
    }
}

/** 서버가 사람이 읽게 적어 준 줄. 도구 이름, 위험도, id 는 '자세히' 에 접어 둔다. */
@Composable
private fun PlainApprovalLines(card: ApprovalCardDto, toolName: String, risk: String, photos: @Composable () -> Unit) {
    var open by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.padding(top = 7.dp)) {
        card.lines.forEach { ApprovalDetail(it.label, it.text, folds = it.long) }
        photos()
        FoldRow(open, onClick = { open = !open }) {
            Text(
                "자세히",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (open) {
            ApprovalDetail("도구", toolName, monospace = true)
            ApprovalDetail("위험도", risk)
            card.details.forEach { ApprovalDetail(it.label, it.text) }
        }
    }
}

private const val FOLDED_LINES = 6

/** 긴 글은 앞의 몇 줄만 보이고, 가려진 글이 얼마나 되는지와 그 안의 링크와 메일 주소를 함께 알린다. */
@Composable
private fun FoldingText(text: String) {
    var open by rememberSaveable(text) { mutableStateOf(false) }
    // 접었을 때 보이는 글자 수. 모두 보이면 null 이다.
    var cut by rememberSaveable(text) { mutableStateOf<Int?>(null) }
    val hidden = cut?.let { hiddenText(text, it) }
    Column {
        Text(
            text,
            // 화면 읽기 프로그램도 접힌 곳까지만 읽고, 남은 글자 수를 이어 읽는다.
            modifier = if (hidden == null || open) Modifier else Modifier.clearAndSetSemantics {
                this.text = AnnotatedString(text.take(cut ?: text.length))
            },
            style = MaterialTheme.typography.bodyMedium,
            maxLines = if (open) Int.MAX_VALUE else FOLDED_LINES,
            overflow = TextOverflow.Ellipsis,
            onTextLayout = {
                if (!open) cut = if (it.hasVisualOverflow) it.getLineEnd(it.lineCount - 1, visibleEnd = true) else null
            },
        )
        if (hidden != null) FoldRow(
            open,
            onClick = { open = !open },
            Modifier.padding(top = 4.dp).background(LocalOpenPickleColors.current.surfaceSubtle, MaterialTheme.shapes.small)
                .padding(horizontal = 10.dp),
        ) {
            Text(if (open) "접기" else hidden.label, style = MaterialTheme.typography.labelLarge.copy(fontSize = 13.sp))
            if (!open) hidden.warning?.let {
                Text(
                    it,
                    style = MaterialTheme.typography.bodySmall,
                    fontWeight = FontWeight.SemiBold,
                    color = LocalOpenPickleColors.current.warning,
                )
            }
        }
    }
}

@Composable
private fun FoldRow(open: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier, label: @Composable () -> Unit) {
    val turned by animateFloatAsState(if (open) 180f else 0f, tween(150), label = "chevron")
    Row(
        Modifier
            .clip(MaterialTheme.shapes.small)
            .clickable(role = Role.Button, onClick = onClick)
            .semantics { stateDescription = if (open) "펼침" else "접힘" }
            .then(modifier)
            .heightIn(min = 40.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f, fill = false)) { label() }
        Icon(
            painterResource(R.drawable.ic_chevron_down), null,
            Modifier.size(16.dp).graphicsLayer { rotationZ = turned }, tint = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun ApprovalStepLine(number: Int, text: String) {
    Row(
        modifier = Modifier.fillMaxWidth().padding(start = 14.dp, top = 1.dp)
            .semantics(mergeDescendants = true) {},
    ) {
        Text(
            "$number.",
            modifier = Modifier.width(20.dp),
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
        Text(text, modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
private fun ApprovalDetail(key: String, value: String, monospace: Boolean = false, folds: Boolean = false) {
    // 글자를 키우면 이름 열도 함께 넓혀 짧은 인자 이름이 중간에서 끊기지 않게 한다.
    val keyWidth = (62.dp * (with(LocalDensity.current) { 12.sp.toDp() } / 12.dp)).coerceIn(62.dp, 104.dp)
    Row(Modifier.fillMaxWidth().padding(vertical = 3.dp).semantics(mergeDescendants = true) {}) {
        if (key.isNotEmpty()) Text(
            key,
            modifier = Modifier.width(keyWidth).padding(end = 6.dp).alignByBaseline(),
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Box(Modifier.weight(1f).alignByBaseline()) {
            if (folds) FoldingText(value)
            else Text(value, style = if (monospace) MonoStyle else MaterialTheme.typography.bodyMedium)
        }
    }
}

@Composable
private fun ApprovalStatusLine(text: String, color: Color) {
    Text(
        text,
        modifier = Modifier.padding(bottom = 2.dp).semantics { liveRegion = LiveRegionMode.Polite },
        style = MaterialTheme.typography.bodySmall,
        fontWeight = FontWeight.SemiBold,
        color = color,
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ApprovalExpiryRow(expiresAt: String, now: Instant) {
    val extras = LocalOpenPickleColors.current
    val quiet = MaterialTheme.typography.bodySmall.tabular()
    val expiry = approvalExpiry(expiresAt, now)
    // 글자를 크게 쓰면 한 줄에 다 들어가지 않는다. 낱말이 아니라 만료 시각을 통째로 다음 줄로 내린다.
    FlowRow(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
        if (expiry == null) {
            Text("만료: $expiresAt", style = quiet, color = extras.inkTertiary)
            return@FlowRow
        }
        expiry.remaining?.let { remaining ->
            Text(
                "$remaining 남음",
                modifier = Modifier.alignByBaseline(),
                style = MaterialTheme.typography.labelLarge.copy(fontSize = 13.sp).tabular(),
            )
            Text("·", Modifier.alignByBaseline().clearAndSetSemantics {}, style = quiet, color = extras.minor)
        }
        Text("${expiry.clock} 만료", Modifier.alignByBaseline(), style = quiet, color = extras.inkTertiary)
    }
}

@Composable
internal fun FailedDraftCard(issue: ChatDeliveryIssue, canRetry: Boolean, onRetry: () -> Unit, onDismiss: () -> Unit) {
    val extras = LocalOpenPickleColors.current
    val rejected = issue != ChatDeliveryIssue.Unconfirmed
    Column(
        Modifier
            .padding(start = 16.dp, end = 16.dp, bottom = 8.dp)
            .fillMaxWidth()
            .background(extras.card, MaterialTheme.shapes.large)
            .border(1.dp, extras.hairline, MaterialTheme.shapes.large)
            .padding(start = 14.dp, top = 12.dp, end = 14.dp),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Icon(
                painterResource(R.drawable.ic_alert_circle), null, Modifier.padding(top = 2.dp).size(16.dp),
                tint = if (rejected) MaterialTheme.colorScheme.error else extras.warning,
            )
            Text(
                when (issue) {
                    ChatDeliveryIssue.Rejected -> "서버가 요청을 거절했습니다. 연결 또는 내용을 확인한 뒤 다시 보낼 수 있습니다."
                    ChatDeliveryIssue.NotSent -> "채팅을 열지 못해 보내지 않았습니다. 연결을 확인한 뒤 다시 보낼 수 있습니다."
                    ChatDeliveryIssue.Unconfirmed -> "전송 결과를 확인하지 못했습니다. 이미 접수됐을 수 있습니다. 다시 보내면 중복 접수될 수 있습니다."
                },
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        // 입력은 잠그지 않는다. 실패한 초안은 이 안내 행에서만 다시 보내거나 지운다.
        Row(Modifier.align(Alignment.End)) {
            PlainTextButton("삭제", onDismiss)
            PlainTextButton("재시도", onRetry, enabled = canRetry)
        }
    }
}

@Composable
internal fun Composer(
    value: String,
    onValueChange: (String) -> Unit,
    sending: Boolean,
    canSend: Boolean,
    onSend: () -> Unit,
    onAttach: () -> Unit = {},
    onDictate: (() -> Unit)? = null,
    focus: FocusRequester = remember { FocusRequester() },
    drafts: @Composable (() -> Unit)? = null,
) {
    val extras = LocalOpenPickleColors.current
    val ink = MaterialTheme.colorScheme.onSurface
    var lines by remember { mutableIntStateOf(1) }
    // 받아쓴 글처럼 밖에서 들어온 글은 끝에 커서를 둔다.
    var field by remember { mutableStateOf(TextFieldValue(value, TextRange(value.length))) }
    if (field.text != value) field = TextFieldValue(value, TextRange(value.length))
    val shape = if (lines > 1 || drafts != null) ComposerMultilineShape else ComposerShape
    Column(
        modifier = Modifier
            .padding(start = 16.dp, end = 16.dp, bottom = 4.dp)
            .fillMaxWidth()
            .shadow(6.dp, shape, ambientColor = Color.Black.copy(alpha = 0.3f), spotColor = Color.Black.copy(alpha = 0.3f))
            .background(extras.card, shape)
            .border(1.dp, extras.hairline, shape),
    ) {
        drafts?.invoke()
        Row(
            modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp).padding(horizontal = 2.dp),
            verticalAlignment = Alignment.Bottom,
        ) {
            IconAction(R.drawable.ic_plus, "파일 첨부", onAttach, Modifier.padding(vertical = 2.dp))
            BasicTextField(
                value = field,
                onValueChange = {
                    field = it
                    if (it.text != value) onValueChange(it.text)
                },
                modifier = Modifier.weight(1f).align(Alignment.CenterVertically).focusRequester(focus),
                textStyle = ChatUserStyle.copy(color = ink),
                cursorBrush = SolidColor(ink),
                maxLines = 4,
                onTextLayout = { lines = it.lineCount },
                decorationBox = { innerTextField ->
                    Box(Modifier.padding(vertical = 15.dp), contentAlignment = Alignment.CenterStart) {
                        if (value.isEmpty()) Text("오픈 피클에게 메시지", style = ChatUserStyle, color = extras.inkTertiary)
                        innerTextField()
                    }
                },
            )
            if (onDictate != null) {
                IconAction(R.drawable.ic_mic, "받아쓰기", onDictate, Modifier.padding(vertical = 2.dp).offset(x = 6.dp))
            }
            SendButton(if (sending) "전송 중" else "전송", canSend, onSend)
        }
    }
}

/** 받아쓰는 동안 입력 칸을 대신한다. 말이 끊겨도 저절로 끝나거나 보내지 않는다. */
@Composable
internal fun DictationBar(level: Float, finishing: Boolean, onCancel: () -> Unit, onStop: () -> Unit, onSend: () -> Unit) {
    val extras = LocalOpenPickleColors.current
    Row(
        modifier = Modifier
            .padding(start = 16.dp, end = 16.dp, bottom = 4.dp)
            .fillMaxWidth()
            .shadow(6.dp, ComposerShape, ambientColor = Color.Black.copy(alpha = 0.3f), spotColor = Color.Black.copy(alpha = 0.3f))
            .background(extras.card, ComposerShape)
            .border(1.dp, extras.hairline, ComposerShape)
            .heightIn(min = 52.dp)
            .padding(horizontal = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconAction(R.drawable.ic_close, "받아쓰기 취소", onCancel)
        SoundWave(
            level = if (finishing) 0f else level,
            modifier = Modifier.weight(1f).height(28.dp).padding(horizontal = 4.dp).semantics {
                liveRegion = LiveRegionMode.Polite
                contentDescription = if (finishing) "글로 바꾸는 중" else "듣고 있습니다"
            },
        )
        if (finishing) {
            Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(Modifier.size(18.dp), color = extras.inkTertiary, strokeWidth = 2.dp)
            }
        } else {
            IconAction(R.drawable.ic_stop, "받아쓰기 중지", onStop)
        }
        SendButton("전송", true, onSend)
    }
}

/** 최근 소리 크기를 오른쪽부터 그린다. */
@Composable
private fun SoundWave(level: Float, modifier: Modifier) {
    val color = LocalOpenPickleColors.current.inkTertiary
    val latest by rememberUpdatedState(level)
    var levels by remember { mutableStateOf(emptyList<Float>()) }
    LaunchedEffect(Unit) {
        while (true) {
            levels = (levels + latest).takeLast(SOUND_WAVE_MAX_BARS)
            delay(SOUND_WAVE_STEP_MS)
        }
    }
    Canvas(modifier) {
        val bar = 3.dp.toPx()
        val step = 7.dp.toPx()
        repeat((size.width / step).toInt()) { fromRight ->
            val height = bar + (size.height - bar) * (levels.getOrNull(levels.lastIndex - fromRight) ?: 0f)
            drawRoundRect(
                color,
                topLeft = Offset(size.width - bar - fromRight * step, (size.height - height) / 2),
                size = Size(bar, height),
                cornerRadius = CornerRadius(bar / 2),
            )
        }
    }
}

@Composable
private fun SendButton(label: String, enabled: Boolean, onSend: () -> Unit) {
    val extras = LocalOpenPickleColors.current
    Box(
        modifier = Modifier
            .padding(vertical = 2.dp)
            .size(48.dp)
            .clip(CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onSend),
        contentAlignment = Alignment.Center,
    ) {
        Box(
            Modifier.size(36.dp).background(if (enabled) extras.cta else extras.sendOff, CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                painterResource(R.drawable.ic_arrow_up),
                contentDescription = label,
                modifier = Modifier.size(18.dp),
                tint = if (enabled) extras.onCta else extras.inkTertiary,
            )
        }
    }
}
