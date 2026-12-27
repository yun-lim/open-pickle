package com.openpickle.app.ui

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import com.openpickle.app.data.HandoverInput
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PageViewTest {
    /** 420x800 화면이 1000x1600 칸에 두 배(840x1600)로 놓이고 양옆이 80씩 빈다. */
    private val page = PageView(420, 800).resized(Size(1000f, 1600f), null)

    private fun assertAt(x: Float, y: Float, actual: Offset?) {
        assertEquals(x, actual!!.x, 0.001f)
        assertEquals(y, actual.y, 0.001f)
    }

    @Test fun `a touch becomes a ratio of the page and the empty sides are ignored`() {
        assertEquals(Size(840f, 1600f), page.size)
        assertAt(0f, 0f, page.ratioAt(Offset(80f, 0f)))
        assertAt(0.5f, 0.25f, page.ratioAt(Offset(500f, 400f)))
        assertAt(1f, 1f, page.ratioAt(Offset(920f, 1600f)))
        assertNull(page.ratioAt(Offset(79f, 400f)))
        assertNull(page.ratioAt(Offset(921f, 400f)))
        assertNull(PageView(420, 800).ratioAt(Offset(1f, 1f)))
    }

    @Test fun `the point between two fingers stays under them while zooming and panning`() {
        val center = Offset(300f, 1200f)
        val before = page.ratioAt(center)!!
        val zoomed = page.zoomed(center, Offset(-20f, 30f), 2.5f)
        assertEquals(2.5f, zoomed.scale, 0f)
        assertAt(before.x, before.y, zoomed.ratioAt(center + Offset(-20f, 30f)))
        val further = zoomed.zoomed(Offset(500f, 500f), Offset.Zero, 1.5f)
        assertAt(zoomed.ratioAt(Offset(500f, 500f))!!.x, zoomed.ratioAt(Offset(500f, 500f))!!.y, further.ratioAt(Offset(500f, 500f)))
    }

    @Test fun `zoom has limits and never shows past the page`() {
        assertEquals(page, page.zoomed(Offset(500f, 800f), Offset(200f, 200f), 0.3f))
        val most = page.zoomed(Offset(500f, 800f), Offset.Zero, 100f)
        assertEquals(5f, most.scale, 0f)
        val corner = most.zoomed(Offset(500f, 800f), Offset(99_999f, 99_999f), 1f)
        assertAt(0f, 0f, corner.ratioAt(Offset.Zero))
        val opposite = most.zoomed(Offset(500f, 800f), Offset(-99_999f, -99_999f), 1f)
        assertAt(1f, 1f, opposite.ratioAt(Offset(1000f, 1600f)))
        assertEquals(page.origin, corner.zoomed(Offset(10f, 10f), Offset.Zero, 0.01f).origin)
        assertEquals(most, most.zoomed(Offset.Unspecified, Offset.Zero, 2f))
    }

    @Test fun `the keyboard keeps the size and reveals the touched field`() {
        val low = Offset(0.5f, 0.9f)
        val typing = page.resized(Size(1000f, 600f), low)
        assertEquals(page.size, typing.size)
        assertAt(0.5f, 0.9f, typing.ratioAt(Offset(500f, 440f)))
        // 이미 보이는 칸이면 그림을 옮기지 않는다.
        assertEquals(page.origin, page.resized(Size(1000f, 600f), Offset(0.5f, 0.1f)).origin)
        assertEquals(page, typing.resized(Size(1000f, 1600f), low))
        // 크기가 그대로면 사용자가 옮겨 둔 자리를 지킨다.
        val moved = page.zoomed(Offset(500f, 0f), Offset.Zero, 3f)
        assertEquals(moved, moved.resized(moved.area, low))
    }

    @Test fun `closing the keyboard brings back the first size and place`() {
        // 키보드가 떠 있는 동안에는 아래 버튼이 숨어, 뜨고 지는 순간의 칸이 처음보다 크다.
        for (touched in listOf(null, Offset(0.5f, 0.9f))) {
            var view = page
            for (height in listOf(1880f, 1200f, 900f, 1200f, 1890f)) {
                view = view.resized(Size(1000f, height), touched, typing = true)
                assertEquals(page.size, view.size)
                if (height > 1600f) assertEquals(page.origin, view.origin)
            }
            assertEquals(page, view.resized(Size(1000f, 1600f), touched))
        }
    }

    @Test fun `a page first seen with the keyboard open fits once it closes`() {
        val typing = PageView(420, 800).resized(Size(1000f, 600f), null, typing = true)
        assertEquals(Size(315f, 600f), typing.size)
        assertEquals(page, typing.resized(Size(1000f, 1600f), null))
    }

    @Test fun `a page first seen while the keyboard is closing fits once it closes`() {
        // 버튼이 아직 숨어 있어 처음 잰 칸이 닫은 뒤의 칸보다 크다.
        val closing = PageView(420, 800).resized(Size(1000f, 1890f), null, typing = true)
        assertEquals(page, closing.resized(Size(1000f, 1600f), null))
        // 버튼이 다시 나온 만큼 키보드가 내려가 칸의 크기가 그대로인 때도 같다.
        assertEquals(page, closing.resized(Size(1000f, 1600f), null, typing = true).resized(Size(1000f, 1600f), null))
        // 닫은 뒤에는 머리말이 길어져도 그림이 줄지 않는다.
        assertEquals(page.size, closing.resized(Size(1000f, 1600f), null).resized(Size(1000f, 1560f), null).size)
    }

    @Test fun `one finger taps scrolls or drags`() {
        val from = Offset(500f, 400f)
        assertEquals(HandoverInput.Tap(0.5f, 0.25f), page.input(from, from, null))
        assertNull(page.input(Offset(10f, 400f), Offset(10f, 400f), null))
        assertEquals(HandoverInput.Scroll(0.25f), page.input(from, from - Offset(0f, 400f), Swipe.Scroll))
        assertEquals(HandoverInput.Scroll(-0.25f), page.input(from, from + Offset(0f, 400f), Swipe.Scroll))
        assertEquals(HandoverInput.Drag(0.5f, 0.25f, 1f, 0.5f), page.input(from, Offset(990f, 800f), Swipe.Drag))
        assertNull(page.input(Offset(10f, 400f), from, Swipe.Drag))
        val zoomed = page.zoomed(from, Offset.Zero, 2f)
        assertEquals(HandoverInput.Scroll(0.125f), zoomed.input(from, from - Offset(0f, 400f), Swipe.Scroll))
    }

    @Test fun `a sideways or held swipe drags`() {
        assertEquals(Swipe.Drag, swipeOf(Offset(-30f, 10f), held = false))
        assertEquals(Swipe.Scroll, swipeOf(Offset(10f, -30f), held = false))
        assertEquals(Swipe.Drag, swipeOf(Offset(10f, -30f), held = true))
        assertTrue(page.input(Offset(500f, 400f), Offset(500f, 800f), swipeOf(Offset(0f, 400f), held = true)) is HandoverInput.Drag)
    }
}
