package com.openpickle.app.ui

import androidx.compose.animation.Crossfade
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.selection.SelectionContainer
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
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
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
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.openpickle.app.R
import com.openpickle.app.data.AttachmentFiles
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.ui.theme.ChatUserStyle
import com.openpickle.app.ui.theme.ComposerMultilineShape
import com.openpickle.app.ui.theme.ComposerShape
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import com.openpickle.app.ui.theme.MonoCodeSpan
import com.openpickle.app.ui.theme.MonoStyle
import com.openpickle.app.ui.theme.tabular
import java.time.Instant

internal data class ChatBubble(
    val id: String,
    val fromUser: Boolean,
    val text: String,
    val deliveryIssue: ChatDeliveryIssue? = null,
    val isError: Boolean = false,
    val attachments: List<FileDto> = emptyList(),
)

internal enum class ChatDeliveryIssue { Rejected, Unconfirmed }

internal data class FailedChatDraft(
    val text: String,
    val issue: ChatDeliveryIssue,
    val bubbleId: String,
    val clientMessageId: String,
    val attachments: List<FileDto> = emptyList(),
    val spoken: Boolean = false,
)

internal enum class ConnectionTone { Connected, Pending, Failed }

internal data class ConnectionStatus(val label: String, val tone: ConnectionTone)

@Composable
internal fun ChatTopBar(
    connected: Boolean,
    onOpenSettings: () -> Unit,
    onNewConversation: () -> Unit = {},
    onOpenConversations: () -> Unit = {},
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
        IconAction(R.drawable.ic_new_chat, "새 대화", onNewConversation)
        IconAction(R.drawable.ic_conversations, "대화 목록", onOpenConversations)
        IconAction(R.drawable.ic_sliders, "서버 연결 설정", onOpenSettings)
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
internal fun BubbleRow(bubble: ChatBubble, files: AttachmentFiles? = null, onProblem: (String) -> Unit = {}) {
    when {
        bubble.fromUser -> UserBubbleRow(bubble, files, onProblem)
        bubble.isError -> Row(
            modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Icon(
                painterResource(R.drawable.ic_alert_circle), null,
                Modifier.padding(top = 2.dp).size(16.dp), tint = MaterialTheme.colorScheme.error,
            )
            SelectionContainer {
                Text(bubble.text, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error)
            }
        }
        else -> Column(Modifier.padding(start = 1.dp, end = 1.dp, top = 8.dp)) {
            SelectionContainer { AssistantReplyText(bubble.text) }
            if (bubble.attachments.isNotEmpty()) {
                MessageFiles(bubble.attachments, files, Alignment.Start, onProblem, Modifier.padding(top = 10.dp))
            }
        }
    }
}

@Composable
private fun UserBubbleRow(bubble: ChatBubble, files: AttachmentFiles?, onProblem: (String) -> Unit) {
    val extras = LocalOpenPickleColors.current
    BoxWithConstraints(Modifier.fillMaxWidth().padding(top = 18.dp)) {
        Column(
            modifier = Modifier.align(Alignment.CenterEnd).widthIn(max = maxWidth * 0.84f),
            horizontalAlignment = Alignment.End,
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            if (bubble.attachments.isNotEmpty()) MessageFiles(bubble.attachments, files, Alignment.End, onProblem)
            if (bubble.text.isNotBlank()) SelectionContainer {
                Text(
                    bubble.text,
                    modifier = Modifier
                        .background(extras.userBubble, MaterialTheme.shapes.large)
                        .padding(horizontal = 14.dp, vertical = 8.dp),
                    style = ChatUserStyle,
                )
            }
            bubble.deliveryIssue?.let { issue ->
                val rejected = issue == ChatDeliveryIssue.Rejected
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

@Composable
private fun AssistantReplyText(reply: String) {
    val blocks = remember(reply) { parseReplyBlocks(reply) }
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        blocks.forEach { block ->
            when (block) {
                is ReplyBlock.Prose -> Text(replyText(block.spans), style = MaterialTheme.typography.bodyLarge)
                is ReplyBlock.Table -> ReplyTable(block.rows)
                ReplyBlock.Rule -> HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            }
        }
    }
}

/** 낱말이 칸 안에서 끊기지 않게 하고, 그러면 화면에 다 들어가지 않는 표는 가로로 민다. */
@Composable
private fun ReplyTable(rows: List<List<List<ReplySpan>>>) {
    val measurer = rememberTextMeasurer()
    val density = LocalDensity.current
    val style = MaterialTheme.typography.bodyMedium.copy(fontWeight = FontWeight.SemiBold)
    val line = MaterialTheme.colorScheme.outlineVariant
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val widths = remember(rows, maxWidth, density, style) {
            fun widest(texts: List<String>) = with(density) {
                texts.distinct().sortedByDescending(::displayWidth).take(3)
                    .maxOf { measurer.measure(it, style, softWrap = false).size.width }.toDp().value + 12
            }
            val columns = rows.first().indices.map { column -> rows.map { row -> row[column].joinToString("") { it.text } } }
            columnWidths(
                words = columns.map { cells -> widest(cells.flatMap { it.split(' ', '\n') }) },
                lines = columns.map { cells -> widest(cells.flatMap(String::lines)) },
                available = maxWidth.value,
            )
        }
        Column(Modifier.horizontalScroll(rememberScrollState()).width(widths.sum().dp)) {
            rows.forEachIndexed { index, row ->
                Row(Modifier.fillMaxWidth().padding(vertical = 8.dp).semantics(mergeDescendants = true) {}) {
                    row.forEachIndexed { column, cell ->
                        Text(
                            replyText(cell),
                            modifier = Modifier.width(widths[column].dp).padding(end = 10.dp),
                            style = MaterialTheme.typography.bodyMedium,
                            fontWeight = if (index == 0) FontWeight.SemiBold else null,
                            color = if (index == 0) MaterialTheme.colorScheme.onSurfaceVariant
                            else MaterialTheme.colorScheme.onSurface,
                        )
                    }
                }
                if (index < rows.lastIndex) HorizontalDivider(color = line)
            }
        }
    }
}

@Composable
private fun replyText(spans: List<ReplySpan>): AnnotatedString {
    val ink = MaterialTheme.colorScheme.onSurface
    return remember(spans, ink) {
        buildAnnotatedString {
            spans.forEach { span ->
                when (span.style) {
                    ReplyStyle.Link -> withLink(
                        LinkAnnotation.Url(
                            checkNotNull(span.url),
                            TextLinkStyles(style = SpanStyle(color = ink, textDecoration = TextDecoration.Underline)),
                        ),
                    ) { append(span.text) }
                    ReplyStyle.Bold, ReplyStyle.Heading ->
                        withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append(span.text) }
                    ReplyStyle.Code ->
                        withStyle(SpanStyle(fontFamily = FontFamily.Monospace, fontSize = MonoCodeSpan.fontSize)) { append(span.text) }
                    ReplyStyle.Plain -> append(span.text)
                }
            }
        }
    }
}

private val EmphasizedDecelerate = CubicBezierEasing(0.05f, 0.7f, 0.1f, 1f)

@Composable
internal fun ApprovalCard(
    approval: ApprovalDto,
    availability: ApprovalAvailability,
    now: Instant,
    onApprove: () -> Unit,
    onReject: () -> Unit,
) {
    val extras = LocalOpenPickleColors.current
    val scheme = MaterialTheme.colorScheme
    var appeared by rememberSaveable { mutableStateOf(false) }
    val appear = remember { Animatable(if (appeared) 1f else 0f) }
    LaunchedEffect(Unit) {
        appeared = true
        appear.animateTo(1f, tween(250, easing = EmphasizedDecelerate))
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
        val risk = approval.risk.uppercase()
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clearAndSetSemantics { contentDescription = "승인 필요, 위험도 $risk" },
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
            Text("위험도", style = MaterialTheme.typography.bodySmall, color = extras.inkTertiary)
            Text(
                risk,
                modifier = Modifier.padding(start = 5.dp),
                style = MaterialTheme.typography.bodySmall.copy(letterSpacing = 0.5.sp),
                fontWeight = FontWeight.Bold,
                color = when (risk) {
                    "LOW" -> scheme.onSurfaceVariant
                    "MEDIUM" -> extras.warning
                    else -> scheme.error
                },
            )
        }
        Text(approval.summary, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.titleMedium)
        Column(Modifier.padding(top = 7.dp)) {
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
            ApprovalAvailability.Expired -> ApprovalStatusLine("만료된 승인 요청입니다.", scheme.error)
            ApprovalAvailability.RefreshRequired ->
                ApprovalStatusLine("대기 목록을 확인한 뒤 처리할 수 있습니다.", extras.warning)
            ApprovalAvailability.Actionable -> Unit
        }
        ApprovalExpiryRow(approval.expiresAt, now)
        Row(
            modifier = Modifier.fillMaxWidth().padding(top = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            val enabled = availability == ApprovalAvailability.Actionable
            SecondaryButton("거절", onReject, Modifier.weight(1f), enabled)
            PrimaryButton("승인", onApprove, Modifier.weight(1f), enabled)
        }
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
private fun ApprovalDetail(key: String, value: String, monospace: Boolean = false) {
    // 글자를 키우면 이름 열도 함께 넓혀 짧은 인자 이름이 중간에서 끊기지 않게 한다.
    val keyWidth = (62.dp * (with(LocalDensity.current) { 12.sp.toDp() } / 12.dp)).coerceIn(62.dp, 104.dp)
    Row(Modifier.fillMaxWidth().padding(vertical = 3.dp).semantics(mergeDescendants = true) {}) {
        Text(
            key,
            modifier = Modifier.width(keyWidth).padding(end = 6.dp).alignByBaseline(),
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(
            value,
            modifier = Modifier.weight(1f).alignByBaseline(),
            style = if (monospace) MonoStyle else MaterialTheme.typography.bodyMedium,
        )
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

@Composable
private fun ApprovalExpiryRow(expiresAt: String, now: Instant) {
    val extras = LocalOpenPickleColors.current
    val quiet = MaterialTheme.typography.bodySmall.tabular()
    val expiry = approvalExpiry(expiresAt, now)
    Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
        if (expiry == null) {
            Text("만료: $expiresAt", style = quiet, color = extras.inkTertiary)
            return@Row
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
    val rejected = issue == ChatDeliveryIssue.Rejected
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
                if (rejected) {
                    "서버가 요청을 거절했습니다. 연결 또는 내용을 확인한 뒤 다시 보낼 수 있습니다."
                } else {
                    "전송 결과를 확인하지 못했습니다. 이미 접수됐을 수 있습니다. 다시 보내면 중복 접수될 수 있습니다."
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
    onSpeak: (() -> Unit)? = null,
    drafts: @Composable (() -> Unit)? = null,
) {
    val extras = LocalOpenPickleColors.current
    val ink = MaterialTheme.colorScheme.onSurface
    var lines by remember { mutableIntStateOf(1) }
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
                value = value,
                onValueChange = onValueChange,
                modifier = Modifier.weight(1f).align(Alignment.CenterVertically),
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
            if (value.isEmpty() && onSpeak != null) {
                IconAction(R.drawable.ic_mic, "말로 입력", onSpeak, Modifier.padding(vertical = 2.dp).offset(x = 6.dp))
            }
            SendButton(if (sending) "전송 중" else "전송", canSend, onSend)
        }
    }
}

/** 듣는 동안 입력 칸을 대신한다. 말을 멈추면 저절로 보내고, 단추로 먼저 보낼 수도 있다. */
@Composable
internal fun ListeningBar(listening: Listening, onCancel: () -> Unit, onFinish: () -> Unit) {
    val extras = LocalOpenPickleColors.current
    val level by animateFloatAsState(listening.level, tween(120), label = "level")
    val shape = if (listening.heard.length > 16) ComposerMultilineShape else ComposerShape
    Row(
        modifier = Modifier
            .padding(start = 16.dp, end = 16.dp, bottom = 4.dp)
            .fillMaxWidth()
            .shadow(6.dp, shape, ambientColor = Color.Black.copy(alpha = 0.3f), spotColor = Color.Black.copy(alpha = 0.3f))
            .background(extras.card, shape)
            .border(1.dp, extras.hairline, shape)
            .heightIn(min = 52.dp)
            .padding(horizontal = 2.dp),
        verticalAlignment = Alignment.Bottom,
    ) {
        IconAction(R.drawable.ic_close, "듣기 취소", onCancel, Modifier.padding(vertical = 2.dp))
        Text(
            listening.heard.ifEmpty { "듣고 있습니다. 말씀하세요." },
            modifier = Modifier.weight(1f).align(Alignment.CenterVertically).padding(vertical = 15.dp)
                .semantics { liveRegion = LiveRegionMode.Polite },
            style = ChatUserStyle,
            color = if (listening.heard.isEmpty()) extras.inkTertiary else MaterialTheme.colorScheme.onSurface,
        )
        Box(contentAlignment = Alignment.Center) {
            Box(Modifier.size(36.dp).graphicsLayer { scaleX = 1f + level * 0.33f; scaleY = scaleX }.background(extras.userBubble, CircleShape))
            SendButton("말을 마치고 보내기", true, onFinish)
        }
    }
}

@Composable
internal fun ReadingRow(onStop: () -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().padding(start = 22.dp, end = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            "답을 읽고 있습니다",
            modifier = Modifier.weight(1f),
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
        PlainTextButton("멈추기", onStop)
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
