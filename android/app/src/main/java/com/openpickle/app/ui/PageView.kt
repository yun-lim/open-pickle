package com.openpickle.app.ui

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.geometry.isSpecified
import com.openpickle.app.data.HandoverInput
import kotlin.math.abs
import kotlin.math.min

/**
 * 폰에 그린 브라우저 화면의 자리. 손가락이 닿은 곳을 화면 크기에 대한 비율로 바꾼다.
 *
 * [area] 는 지금 보이는 칸, [tallest] 는 지금까지 가장 컸던 칸의 높이다. 키보드가 칸을 줄여도
 * 그림은 줄이지 않고 가려진 만큼 밀어서 본다.
 */
internal data class PageView(
    private val width: Int,
    private val height: Int,
    val area: Size = Size.Zero,
    private val tallest: Float = 0f,
    val scale: Float = 1f,
    val origin: Offset = Offset.Zero,
) {
    /** 확대한 그림의 크기. */
    val size: Size
        get() {
            val fit = min(area.width / width.coerceAtLeast(1), tallest / height.coerceAtLeast(1)) * scale
            return Size(width * fit, height * fit)
        }

    /** [touched] 는 마지막으로 누른 자리(비율)다. 칸이 줄어 가려졌으면 보이게 옮긴다. */
    fun resized(area: Size, touched: Offset?): PageView {
        if (area == this.area) return this
        val next = copy(area = area, tallest = if (area.width == this.area.width) maxOf(tallest, area.height) else area.height)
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
        return copy(origin = Offset(axis(area.width, size.width, origin.x), axis(area.height, size.height, origin.y)))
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
