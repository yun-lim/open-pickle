package com.openpickle.app.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.Crossfade
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.MotionDurationScale
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.openpickle.app.R
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import com.openpickle.app.ui.theme.tabular
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.roundToInt
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** 답의 진행을 들을 수 있는지. Lost 는 저절로 다시 연결하지 않는 것이다. */
internal enum class LiveLink { Online, Connecting, Lost }

/** 이보다 오래 걸리면 지난 시간을 보인다. */
private const val SHOW_ELAPSED_AFTER = 10

/** 펼칠 때 지금까지 한 일에 잡아 두는 줄 수. 그때까지 한 일이 많으면 [MOST_STEPS] 까지 늘린다. */
private const val LEAST_STEPS = 3
private const val MOST_STEPS = 6

internal fun liveText(live: LiveAnswer, link: LiveLink): String = when {
    live.phase == LivePhase.Stopped -> "하지 않고 멈췄습니다."
    live.stopping -> "멈추고 있습니다."
    link == LiveLink.Connecting -> "서버에 연결하고 있습니다."
    link == LiveLink.Lost -> "연결이 끊겨 진행 상황을 볼 수 없습니다."
    live.phase == LivePhase.Queued -> "순서를 기다리고 있습니다."
    live.phase == LivePhase.Approval -> "승인을 기다리고 있습니다."
    else -> live.doing ?: if (live.job == null) "답을 준비하고 있습니다" else "준비하고 있습니다"
}

internal fun elapsedText(seconds: Long): String = when {
    seconds < 60 -> "${seconds}초"
    seconds < 3_600 -> "${seconds / 60}분 ${seconds % 60}초"
    else -> "${seconds / 3_600}시간 ${seconds / 60 % 60}분"
}

/** 물결의 [index] 번째 점이 떠 있는 높이(0~1). [phase] 는 한 번 오르내리는 동안 0에서 1로 간다. */
internal fun dotLift(phase: Float, index: Int): Float = (1 - cos(2 * PI * (phase - index * 0.16f)).toFloat()) / 2

/** 휴대폰에서 애니메이션을 껐는지. */
@Composable
internal fun motionOff(): Boolean = rememberCoroutineScope().coroutineContext[MotionDurationScale]?.scaleFactor == 0f

/**
 * 비서의 말풍선. 답을 기다리는 동안에는 옅은 바탕 안에서 진행을 알리고, 첫 글자가 오면 바탕과 여백이 걷히며 답이 된다.
 * 답을 쓰다가 다른 일을 하면 그 글 아래에서 알린다. [still] 이면 아래의 승인 버튼이 움직이지 않게 한 번에 바뀐다.
 * 맡긴 일은 실수로 멈추지 않게 펼친 뒤에만 멈추기([onStop])가 보인다.
 */
@Composable
internal fun AssistantBubble(
    live: LiveAnswer?,
    written: Boolean,
    link: LiveLink,
    still: Boolean,
    clock: () -> Long,
    onToggleSteps: () -> Unit,
    modifier: Modifier = Modifier,
    onStop: (() -> Unit)? = null,
    answer: @Composable () -> Unit,
) {
    val waiting = live != null && !written
    val cut = still || motionOff()
    val target = if (waiting) 1f else 0f
    val moving by animateFloatAsState(target, tween(200), label = "bubble")
    val filled = if (cut) target else moving
    val side = 1.dp + 13.dp * filled
    val edge = 8.dp * filled
    // 하는 일의 글이 짧아지거나 길어질 때 멈추기가 옆으로 움직이지 않게 답 너비를 채운다. 멈추기가 없어지거나 답이 와도 바탕이 다 걷힐 때까지 그대로 둔다.
    val wide = live?.job == null || live.open
    val shape = MaterialTheme.shapes.large
    Column(
        modifier
            .background(LocalOpenPickleColors.current.surfaceSubtle.copy(alpha = filled), shape)
            .then(if (waiting) Modifier.clip(shape) else Modifier)
            .easeShrink(enabled = !cut)
            .then(if (wide && filled > 0f) Modifier.fillMaxWidth() else Modifier),
    ) {
        if (written) {
            Box(Modifier.padding(side, edge).then(if (filled > 0f) Modifier.graphicsLayer { alpha = 1 - filled } else Modifier)) { answer() }
        }
        if (live != null) {
            val stop = onStop?.takeIf { live.phase != LivePhase.Stopped && !live.stopping && (live.job == null || live.open) }
            if (waiting || !live.typing || live.stopping || link != LiveLink.Online) {
                LiveLine(live, link, still = cut, clock, onToggleSteps, side, if (written) 8.dp else edge, wide, stop)
            } else if (stop != null) {
                // 걷히는 여백만큼 겹쳐 두어, 첫 글자가 올 때 커졌다가 다시 줄지 않게 한다.
                StopButton("답 멈추기", stop, Modifier.layout { button, constraints ->
                    val placeable = button.measure(constraints)
                    val over = 2 * edge.roundToPx()
                    layout(placeable.width, placeable.height - over) { placeable.place(0, -over) }
                }, label = "멈추기")
            }
        }
    }
}

@Composable
private fun LiveLine(
    live: LiveAnswer,
    link: LiveLink,
    still: Boolean,
    clock: () -> Long,
    onToggleSteps: () -> Unit,
    side: Dp,
    edge: Dp,
    wide: Boolean,
    onStop: (() -> Unit)?,
) {
    val text = liveText(live, link)
    val working = live.phase == LivePhase.Working && link == LiveLink.Online && !live.stopping
    var seconds by remember(live.since) { mutableLongStateOf((clock() - live.since) / 1_000) }
    LaunchedEffect(live.since, working, clock) {
        while (working) {
            val elapsed = clock() - live.since
            seconds = elapsed / 1_000
            delay(1_000 - elapsed.mod(1_000L))
        }
    }
    val steps = live.done.isNotEmpty() || live.job != null
    val quiet = MaterialTheme.colorScheme.onSurfaceVariant
    val style = MaterialTheme.typography.bodyMedium
    val line = with(LocalDensity.current) { MaterialTheme.typography.bodyLarge.lineHeight.toDp() }
    val row = with(LocalDensity.current) { style.lineHeight.toDp() }
    val opened = steps && live.open
    // 멈춘 뒤에는 누를 단추가 없으므로 자리를 잡아 두지 않는다.
    val held = opened && live.phase != LivePhase.Stopped
    val press = if (!steps) Modifier else Modifier.clickable(
        onClickLabel = if (live.open) "지금까지 한 일 접기" else "지금까지 한 일 보기", role = Role.Button, onClick = onToggleSteps,
    )
    val name = SpanStyle(color = MaterialTheme.colorScheme.onSurface)
    Column {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Row(
                Modifier.weight(1f, fill = wide).then(press).padding(side, edge).heightIn(min = if (held) row * 2 else line).clearAndSetSemantics {
                    // 지난 시간은 분이 바뀔 때만 고친다. 도구가 바뀌거나 점이 움직일 때는 읽지 않고, 기다리거나 멈출 때만 알린다.
                    contentDescription = listOfNotNull(
                        live.job?.let { "맡긴 일 $it" },
                        if (working && live.doing != null) "지금 $text" else text,
                        if (working && seconds >= 60) "${seconds / 60}분 지남" else null,
                    ).joinToString(", ")
                    if (steps) stateDescription = if (live.open) "펼침" else "접힘"
                    if (!working && live.phase != LivePhase.Queued) liveRegion = LiveRegionMode.Polite
                },
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                LiveMark(live.phase, link)
                Box(Modifier.weight(1f, fill = false)) {
                    val label: @Composable (String) -> Unit = {
                        val words = buildAnnotatedString {
                            live.job?.let { job -> withStyle(name) { append(job) }; append(" · ") }
                            append(it)
                        }
                        // 지난 시간이 붙어 자리가 좁아져도 줄이 바뀌면 안 된다. 아래에 승인 카드가 있으면 버튼이 밀린다.
                        Text(words, style = style, color = quiet, maxLines = if (still && working) 1 else 2, overflow = TextOverflow.Ellipsis)
                    }
                    if (still) label(text) else Crossfade(text, animationSpec = tween(150), label = "step") { label(it) }
                }
                if (working && seconds >= SHOW_ELAPSED_AFTER) Text(elapsedText(seconds), style = style.tabular(), color = quiet)
                if (steps) {
                    val turned by animateFloatAsState(if (live.open) 180f else 0f, tween(150), label = "chevron")
                    Icon(
                        painterResource(R.drawable.ic_chevron_down), null,
                        Modifier.size(16.dp).graphicsLayer { rotationZ = turned }, tint = quiet,
                    )
                }
            }
            if (onStop != null) StopButton("${live.job ?: "답"} 멈추기", onStop)
        }
        AnimatedVisibility(opened, enter = fadeIn(tween(150)), exit = ExitTransition.None) {
            DoneSteps(live.done, row, held, Modifier.padding(start = side, end = side, bottom = edge))
        }
    }
}

/**
 * 지금까지 한 일. [held] 인 동안 높이가 그대로이고 새로 한 일은 안에서 밀려 올라온다. 목록은 맨 아래에 붙어 있어, 높이가 늘면
 * 위에 있는 멈추기가 누르려는 순간에 올라가 버린다. 반 줄을 더 두어 위로 넘친 일이 있으면 잘린 줄로 알 수 있다.
 */
@Composable
private fun DoneSteps(done: List<String>, line: Dp, held: Boolean, modifier: Modifier) {
    val style = MaterialTheme.typography.bodyMedium
    val quiet = MaterialTheme.colorScheme.onSurfaceVariant
    val rows = remember { done.size.coerceIn(LEAST_STEPS, MOST_STEPS) }
    val room = if (held) Modifier.height((line + 6.dp) * (rows + 0.5f)).verticalScroll(rememberScrollState(), reverseScrolling = true) else Modifier
    Column(modifier.fillMaxWidth().then(room)) {
        if (done.isEmpty()) Text("아직 끝낸 일이 없습니다.", Modifier.padding(vertical = 3.dp), style = style, color = quiet)
        done.forEach { step ->
            Row(Modifier.padding(vertical = 3.dp), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
                Box(Modifier.size(MARK_WIDTH, 4.dp), Alignment.Center) { Dot(4, LocalOpenPickleColors.current.minor) }
                Text(step, style = style, color = quiet)
            }
        }
    }
}

/** 누르면 바로 멈춘다. 글이 나오는 동안에는 무엇의 단추인지 알 수 있게 [label] 을 함께 보인다. */
@Composable
private fun StopButton(description: String, onStop: () -> Unit, modifier: Modifier = Modifier, label: String? = null) {
    val quiet = MaterialTheme.colorScheme.onSurfaceVariant
    Row(
        modifier.clip(CircleShape).clickable(role = Role.Button, onClick = onStop)
            .clearAndSetSemantics { contentDescription = description }
            .heightIn(min = 40.dp).widthIn(min = 40.dp).padding(horizontal = if (label == null) 0.dp else 10.dp),
        Arrangement.spacedBy(6.dp, Alignment.CenterHorizontally), Alignment.CenterVertically,
    ) {
        Icon(painterResource(R.drawable.ic_stop), null, Modifier.size(20.dp), tint = quiet)
        label?.let { Text(it, style = MaterialTheme.typography.labelMedium, color = quiet) }
    }
}

private val MARK_WIDTH = 22.dp

@Composable
private fun LiveMark(phase: LivePhase, link: LiveLink) {
    val extras = LocalOpenPickleColors.current
    val quiet = MaterialTheme.colorScheme.onSurfaceVariant
    when {
        phase == LivePhase.Stopped -> Icon(painterResource(R.drawable.ic_stop), null, Modifier.size(15.dp), tint = quiet)
        link != LiveLink.Online -> Dot(6, if (link == LiveLink.Lost) MaterialTheme.colorScheme.error else extras.warning)
        phase == LivePhase.Queued -> Icon(painterResource(R.drawable.ic_clock), null, Modifier.size(15.dp), tint = quiet)
        phase == LivePhase.Approval -> Icon(painterResource(R.drawable.ic_shield), null, Modifier.size(15.dp), tint = quiet)
        else -> WorkingDots(quiet)
    }
}

@Composable
private fun Dot(size: Int, color: Color) {
    Box(Modifier.size(size.dp).background(color, CircleShape))
}

/** 점 셋이 차례로 오르내린다. 그리는 단계에서만 바뀌어 글과 목록은 다시 재지 않는다. 깜빡이지 않는다. */
@Composable
private fun WorkingDots(color: Color) {
    val phase = if (motionOff()) null else rememberInfiniteTransition(label = "working")
        .animateFloat(0f, 1f, infiniteRepeatable(tween(1_300, easing = LinearEasing)), label = "wave")
    Canvas(Modifier.size(MARK_WIDTH, 12.dp)) {
        repeat(3) { index ->
            val lift = phase?.let { dotLift(it.value, index) } ?: 0.5f
            drawCircle(color, 2.5.dp.toPx(), Offset((3 + index * 8).dp.toPx(), (8.5f - 5 * lift).dp.toPx()))
        }
    }
}

/** 줄어들 때만 부드럽게 줄인다. 늘어나는 글은 바로 늘려야 목록이 맨 아래를 따라간다. */
@Composable
private fun Modifier.easeShrink(enabled: Boolean): Modifier {
    val scope = rememberCoroutineScope()
    val room = remember { ShrinkingRoom(scope) }
    return layout { measurable, constraints ->
        val placeable = measurable.measure(constraints)
        layout(placeable.width, placeable.height + room.after(placeable.height, enabled)) { placeable.place(0, 0) }
    }
}

/** 내용이 줄어든 뒤 아래에 잠시 남겨 두는 자리. */
private class ShrinkingRoom(private val scope: CoroutineScope) {
    private val left = Animatable(0f)
    /** 줄어든 바로 그 프레임의 자리. 애니메이션은 다음 프레임부터 움직인다. */
    private var starting: Float? = null
    private var content: Int? = null

    fun after(height: Int, enabled: Boolean): Int {
        val now = starting ?: left.value
        val room = if (enabled) (now + ((content ?: height) - height)).coerceAtLeast(0f) else 0f
        if (room != now) {
            starting = room
            scope.launch {
                left.snapTo(room)
                starting = null
                left.animateTo(0f, tween(200))
            }
        }
        content = height
        return room.roundToInt()
    }
}
