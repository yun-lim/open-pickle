package com.openpickle.app.ui

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.geometry.isSpecified
import androidx.compose.ui.input.pointer.AwaitPointerEventScope
import androidx.compose.ui.input.pointer.PointerEvent
import androidx.compose.ui.input.pointer.PointerInputChange
import com.openpickle.app.data.HandoverInput
import kotlin.math.abs
import kotlin.math.min

/**
 * 폰에 그린 브라우저 화면의 자리. 손가락이 닿은 곳을 화면 크기에 대한 비율로 바꾼다.
 *
 * [area] 는 지금 보이는 칸, [tallest] 는 키보드가 없을 때 가장 컸던 칸의 높이다. 키보드가 칸을 줄여도
 * 그림은 줄이지 않고 가려진 만큼 밀어서 본다. [guessed] 는 키보드가 뜬 채로 처음 재어 [tallest] 를 아직 모르는 때다.
 */
internal data class PageView(
    private val width: Int,
    private val height: Int,
    val area: Size = Size.Zero,
    private val tallest: Float = 0f,
    val scale: Float = 1f,
    val origin: Offset = Offset.Zero,
    private val guessed: Boolean = false,
) {
    /** 확대한 그림의 크기. */
    val size: Size
        get() {
            val fit = min(area.width / width.coerceAtLeast(1), tallest / height.coerceAtLeast(1)) * scale
            return Size(width * fit, height * fit)
        }

    /**
     * [touched] 는 마지막으로 누른 자리(비율)다. 칸이 줄어 가려졌으면 보이게 옮긴다.
     * [typing] 이면 아래 버튼이 숨어, 키보드가 뜨고 지는 순간의 칸이 처음보다 크다. 그 높이는 기억하지 않는다.
     */
    fun resized(area: Size, touched: Offset?, typing: Boolean = false): PageView {
        val settling = guessed && !typing
        if (area == this.area && !settling) return this
        val tallest = when {
            area.width != this.area.width || settling -> area.height
            typing -> tallest
            else -> maxOf(tallest, area.height)
        }
        val next = copy(area = area, tallest = tallest, guessed = typing && (guessed || area.width != this.area.width))
        val y = touched?.let { next.origin.y + it.y * next.size.height }
        if (y == null || y in 0f..area.height) return next.placed()
        return next.copy(origin = next.origin + Offset(0f, area.height / 2 - y)).placed()
    }

    /** 두 손가락의 가운데 [center] 를 붙잡은 채 [pan] 만큼 옮기고 [by] 배로 키운다. */
    fun zoomed(center: Offset, pan: Offset, by: Float): PageView {
        // 손가락이 한꺼번에 바뀐 순간에는 가운데를 알 수 없다.
        if (!center.isSpecified) return this
        val next = (scale * by).coerceIn(1f, MAX_SCALE)
        return copy(scale = next, origin = center + pan - (center - origin) * (next / scale)).placed()
    }

    /** 작은 쪽은 가운데 놓고, 넘치는 쪽은 빈 곳이 보이지 않게 한다. */
    private fun placed(): PageView {
        fun axis(area: Float, length: Float, start: Float) =
            if (length <= area) (area - length) / 2 else start.coerceIn(area - length, 0f)
        return copy(origin = Offset(axis(area.width, size.width, origin.x), axis(min(area.height, tallest), size.height, origin.y)))
    }

    private fun ratio(touch: Offset) = Offset((touch.x - origin.x) / size.width, (touch.y - origin.y) / size.height)

    /** 그림 밖이면 null 이다. */
    fun ratioAt(touch: Offset): Offset? = ratio(touch).takeIf { it.x in 0f..1f && it.y in 0f..1f }

    /** 손가락 하나로 [from] 에서 [to] 까지 한 일. [swipe] 가 없으면 누른 것이다. */
    fun input(from: Offset, to: Offset, swipe: Swipe?): HandoverInput? {
        // 스크롤은 그림이 손가락을 따라오는 방향이다. 위로 밀면 아래쪽이 보인다.
        if (swipe == Swipe.Scroll) {
            return HandoverInput.Scroll(((from.y - to.y) / size.height).coerceIn(-1f, 1f))
        }
        val start = ratioAt(from) ?: return null
        if (swipe == null) return HandoverInput.Tap(start.x, start.y)
        val end = ratio(to)
        return HandoverInput.Drag(start.x, start.y, end.x.coerceIn(0f, 1f), end.y.coerceIn(0f, 1f))
    }

    private companion object {
        const val MAX_SCALE = 5f
    }
}

internal enum class Swipe { Scroll, Drag }

/** 옆으로 밀면 끌기, 위아래로 밀면 스크롤이다. 길게 누른 뒤에는 어느 쪽으로 밀어도 끌기다. */
internal fun swipeOf(moved: Offset, held: Boolean): Swipe =
    if (held || abs(moved.x) > abs(moved.y)) Swipe.Drag else Swipe.Scroll

/** 손가락 하나가 [from] 에 닿아 [to] 에서 떨어졌다. [swipe] 가 없으면 누른 것이다. */
internal class Touch(val from: Offset, val to: Offset, val swipe: Swipe?)

/** [down] 부터 손가락이 모두 떨어질 때까지 따라간다. 두 손가락을 썼거나 시스템이 가져간 동작이면 null 이다. */
internal suspend fun AwaitPointerEventScope.awaitTouch(
    down: PointerInputChange,
    onPinch: (PointerEvent) -> Unit,
    onDrag: (from: Offset, to: Offset) -> Unit,
): Touch? {
    var to = down.position
    var swipe: Swipe? = null
    var pinched = false
    do {
        val event = awaitPointerEvent()
        // 뒤로 밀기나 화면 꺼짐으로 취소된 것도 손을 뗀 것처럼 오지만, 이미 쓴 것으로 표시되어 있다.
        if (event.changes.any { it.isConsumed }) return null
        if (event.changes.count { it.pressed } > 1) {
            pinched = true
            onPinch(event)
        }
        val finger = event.changes.firstOrNull { it.id == down.id }
        if (!pinched && finger != null) {
            to = finger.position
            val moved = to - down.position
            if (swipe == null && moved.getDistance() > viewConfiguration.touchSlop) {
                val held = finger.uptimeMillis - down.uptimeMillis >= viewConfiguration.longPressTimeoutMillis
                swipe = swipeOf(moved, held)
            }
            if (swipe == Swipe.Drag) onDrag(down.position, to)
        }
        event.changes.forEach { it.consume() }
    } while (event.changes.any { it.pressed })
    return if (pinched) null else Touch(down.position, to, swipe)
}
