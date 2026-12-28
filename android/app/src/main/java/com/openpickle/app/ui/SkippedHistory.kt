package com.openpickle.app.ui

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.unit.dp
import com.openpickle.app.data.RuntimeApiClient.ChatMessageList
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import java.time.Instant

/** 찾아갈 곳. [messageId] 가 없으면 [at] 부터 처음 나오는 글이다. */
internal data class FoundPlace(val messageId: String?, val at: Instant)

/**
 * 찾은 옛 글과 최근 글 사이의 아직 읽지 않은 곳. 목록에는 [after] 바로 뒤에 한 줄로 보인다.
 * 빠진 글은 [newer] 부터 [older] 바로 앞까지다. 둘 다 서버의 메시지 id 다.
 */
internal data class SkippedHistory(val after: String, val newer: String, val older: String)

/** 옛 글을 넣은 뒤의 목록. [olderCursor] 는 맨 위의 글보다 앞의 글을 이어 읽는 자리다. */
internal data class PastHistory(val bubbles: List<ChatBubble>, val skipped: SkippedHistory?, val olderCursor: String?)

/** 빈 곳 뒤의 최근 글만. 맡긴 일의 줄은 맡긴 때의 자리에 있으므로 빈 곳 앞에 있어도 남긴다. */
internal fun recentOnly(bubbles: List<ChatBubble>, skipped: SkippedHistory): List<ChatBubble> {
    val last = bubbles.indexOfFirst { it.id == skipped.after }
    return bubbles.filterIndexed { index, bubble -> index > last || bubble.live?.job != null }
}

/**
 * 찾은 글부터 읽은 [page] 를 최근 글 앞에 둔다. 앞서 열어 둔 옛 글은 버린다. 최근 글까지 닿았으면 빈 곳이 없다.
 * [page] 가 최근 글보다 앞이 아니면 이제 막 온 글이라 목록에 더하기만 하고, 보일 글이 없으면 그대로 둔다.
 */
internal fun openPast(
    bubbles: List<ChatBubble>,
    skipped: SkippedHistory?,
    olderCursor: String?,
    page: ChatMessageList,
): PastHistory {
    val recent = if (skipped == null) bubbles else recentOnly(bubbles, skipped)
    val recentFrom = recent.firstOrNull { it.createdAt != null && it.live?.job == null }?.createdAt
    val pageFrom = page.items.firstOrNull()?.let { serverTime(it.createdAt) }
    if (recentFrom != null && pageFrom != null && pageFrom >= recentFrom) {
        return PastHistory(mergeServerHistory(bubbles, page.items).bubbles, skipped, olderCursor)
    }
    val merged = mergeServerHistory(recent, page.items).bubbles
    val last = lastShown(merged, page) ?: return PastHistory(bubbles, skipped, olderCursor)
    val older = skipped?.older ?: olderCursor
    val newer = page.newerCursor
    val reached = older == null || newer == null || newer == older || page.items.any { it.id == older }
    return PastHistory(merged, if (reached) null else SkippedHistory(last, newer!!, older!!), page.nextCursor)
}

/** 빈 곳을 [page] 로 채운다. [fromAbove] 면 옛 글에서 아래로, 아니면 최근 글에서 위로 이어 읽은 것이다. */
internal fun fillSkipped(
    bubbles: List<ChatBubble>,
    skipped: SkippedHistory,
    page: ChatMessageList,
    fromAbove: Boolean,
): Pair<List<ChatBubble>, SkippedHistory?> {
    val merged = mergeServerHistory(bubbles, page.items).bubbles
    val next = if (fromAbove) page.newerCursor else page.nextCursor
    val end = if (fromAbove) skipped.older else skipped.newer
    val rest = when {
        next == null || next == end || page.items.any { it.id == end } -> null
        fromAbove -> skipped.copy(after = lastShown(merged, page) ?: skipped.after, newer = next)
        else -> skipped.copy(older = next)
    }
    return merged to rest
}

/** 툴 기록만 있는 쪽이면 null. */
private fun lastShown(bubbles: List<ChatBubble>, page: ChatMessageList): String? {
    val ids = bubbles.mapTo(HashSet()) { it.id }
    return page.items.lastOrNull { it.id in ids }?.id
}

/** 빈 곳에 다가갔으면 어느 쪽에서 채울지. 옛 글을 보고 있으면 true, 최근 글을 보고 있으면 false, 아직 멀면 null. */
internal fun nearSkipped(firstVisible: Int, lastVisible: Int, at: Int, margin: Int): Boolean? = when {
    at < 0 || lastVisible < at - margin || firstVisible > at + margin -> null
    else -> firstVisible < at
}

/** 옛 글과 최근 글 사이를 불러오는 줄. */
@Composable
internal fun SkippedRow(failed: Boolean, onRetry: () -> Unit) {
    Column(
        modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(top = 18.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Text(
            if (failed) "사이의 대화를 불러오지 못했습니다." else "사이의 대화를 불러오는 중…",
            style = MaterialTheme.typography.bodySmall,
            color = LocalOpenPickleColors.current.inkTertiary,
        )
        if (failed) PlainTextButton("다시 불러오기", onRetry)
    }
}

/** 찾아간 글의 바탕을 잠깐 칠한다. */
@Composable
internal fun Modifier.foundMark(found: Boolean): Modifier {
    val strength by animateFloatAsState(if (found) 1f else 0f, tween(400), label = "found")
    val color = LocalOpenPickleColors.current.hairline
    return drawBehind {
        if (strength == 0f) return@drawBehind
        val spread = 8.dp.toPx()
        drawRoundRect(
            color.copy(alpha = strength),
            Offset(-spread, -spread / 2),
            Size(size.width + 2 * spread, size.height + spread),
            CornerRadius(12.dp.toPx()),
        )
    }
}
