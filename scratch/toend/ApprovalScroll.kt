package com.openpickle.app.ui

import androidx.compose.foundation.lazy.LazyListItemInfo
import androidx.compose.foundation.lazy.LazyListLayoutInfo
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow

/**
 * 승인이 끝난 뒤 맨 아래로 따라갈지 정한다.
 *
 * 승인이 도착하면 최근 글 아래의 카드로 목록을 옮긴다. 승인이 끝났을 때 사용자가
 * 카드를 두고 지난 글을 읽고 있으면([cardVisible] 이 거짓) 읽던 자리를 지켜야 한다.
 * 승인 전에 이미 아래를 따라가고 있었더라도 마찬가지다. 만료되거나 다른 기기에서 처리된
 * 승인이 읽던 글을 끌어내리면 안 된다.
 */
internal fun resumeFollowing(followBeforeApproval: Boolean, cardVisible: Boolean): Boolean =
    followBeforeApproval && cardVisible

/**
 * 보낸 글로 옮긴 뒤 따라가기를 멈추고 카드를 붙들지. 보낼 때 이미 있던 카드([shown])가 남아 있을 때만이다.
 * 방금 온 카드 때문에 멈추면 원래 따라가고 있지 않던 것으로 보여, 승인이 끝난 뒤의 답을 따라가지 않는다.
 */
internal fun holdAfterSending(pending: Set<String>, shown: Set<String>): Boolean = pending.any { it in shown }

/** 승인 카드가 버튼까지 보이는지. 화면보다 긴 카드는 위 끝부터 보이면 된다. [end] 는 글이 보이는 아래 끝이다. */
internal fun cardInView(offset: Int, size: Int, end: Int): Boolean = offset == 0 || offset + size <= end

/**
 * 카드를 버튼까지 보이게 둘 자리. 처음 보이는 카드([size] 가 null)와 화면보다 긴 카드는 위 끝에 둔다.
 * 위 끝을 화면 위로 올려 두고 버튼을 보던 카드([topCut])는 길어도 아래 끝을 맞춰, 버튼이 가려진 만큼만 움직이게 한다.
 */
internal fun cardOffset(size: Int?, end: Int, topCut: Boolean = false): Int = when {
    size == null -> 0
    topCut -> end - size
    else -> (end - size).coerceAtLeast(0)
}

/** 버튼까지 보이게 옮기는 중인 카드([wanted])와, 지금 버튼까지 보이는 카드([shown]). */
internal class ApprovalInView {
    var wanted by mutableStateOf<String?>(null)
    var shown: LazyListItemInfo? = null

    /** 카드로 옮기기 전에 그려진 목록. 여기에 카드가 보여도 옮긴 뒤에 보이는지는 모른다. */
    var before: LazyListLayoutInfo? = null
        private set

    /** [key] 카드로 옮긴다. [drawn] 은 지금 그려져 있는 목록이다. */
    fun want(key: String, drawn: LazyListLayoutInfo) {
        wanted = key
        before = drawn
    }

    /** 다른 글로 옮길 때 부른다. 보던 카드를 잊어, 같은 때 안내 줄이 떠서 카드가 가려져도 목록을 카드로 되돌리지 않는다. */
    fun leave() {
        wanted = null
        shown = null
    }
}

/**
 * [view] 의 wanted 에 적힌 승인 카드가 버튼까지 보일 때까지 목록을 옮긴다. 옮기는 사이 글이 더 오면 목록이 옛 자리를
 * 붙들어 카드가 화면 아래에 남을 수 있어서, 그려진 자리를 보고 다시 옮긴다.
 * 버튼까지 보이던 카드가 키보드나 안내 줄에 가려져도 다시 보이게 한다. 사용자가 목록을 움직이면 그만둔다.
 */
internal suspend fun LazyListState.keepApprovalInView(view: ApprovalInView, indexOf: (String) -> Int) {
    var shownEnd = 0
    // 다시 보이게 옮기는 카드의, 가려지기 전 자리.
    var covered: LazyListItemInfo? = null
    snapshotFlow { layoutInfo to isScrollInProgress }.collect { (info, scrolling) ->
        val end = info.viewportEndOffset - info.afterContentPadding
        val cards = info.visibleItemsInfo.filter { it.key.toString().startsWith(APPROVAL_KEY) }
        if (scrolling) {
            view.wanted = null
        } else if (view.wanted == null) {
            covered = view.shown.takeIf { end < shownEnd }
            view.wanted = covered?.key?.toString()
        }
        view.wanted?.let { key ->
            val card = cards.firstOrNull { it.key == key }
            val index = indexOf(key)
            if (index < 0 || (card != null && info !== view.before && cardInView(card.offset, card.size, end))) {
                view.wanted = null
            } else {
                val before = covered?.takeIf { it.key == key }
                // 가려지는 사이 카드에 안내가 붙어 길이가 바뀔 수 있어 지금 길이로 맞춘다.
                val size = before?.let { card?.size ?: it.size }
                requestScrollToItem(index, -cardOffset(size, end, topCut = before != null && before.offset < 0))
            }
        }
        if (view.wanted == null) covered = null
        view.shown = cards.lastOrNull { cardInView(it.offset, it.size, end) }
        shownEnd = end
    }
}
