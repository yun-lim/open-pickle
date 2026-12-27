package com.openpickle.app.ui

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.pointer.AwaitPointerEventScope
import androidx.compose.ui.input.pointer.PointerEvent
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.PointerId
import androidx.compose.ui.input.pointer.PointerInputChange
import androidx.compose.ui.platform.ViewConfiguration
import androidx.compose.ui.unit.IntSize
import kotlin.coroutines.Continuation
import kotlin.coroutines.EmptyCoroutineContext
import kotlin.coroutines.startCoroutine
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TouchTest {
    /** 정해 둔 손가락 움직임을 차례로 돌려준다. */
    private class Fingers(private val events: ArrayDeque<PointerEvent>) : AwaitPointerEventScope {
        override val size = IntSize(1000, 1600)
        override val density = 1f
        override val fontScale = 1f
        override var currentEvent = events.first()
        override val viewConfiguration = object : ViewConfiguration {
            override val longPressTimeoutMillis = 400L
            override val doubleTapTimeoutMillis = 300L
            override val doubleTapMinTimeMillis = 40L
            override val touchSlop = 8f
        }

        override suspend fun awaitPointerEvent(pass: PointerEventPass): PointerEvent =
            events.removeFirst().also { currentEvent = it }
    }

    private val start = Offset(100f, 100f)
    private val drags = mutableListOf<Pair<Offset, Offset>>()
    private var pinches = 0

    private fun finger(at: Offset, pressed: Boolean, time: Long = 10, id: Long = 1, canceled: Boolean = false) =
        PointerInputChange(PointerId(id), time, at, pressed, 0, start, true, isInitiallyConsumed = canceled)

    private fun touch(vararg events: List<PointerInputChange>): Touch? {
        val gesture: suspend AwaitPointerEventScope.() -> Touch? = {
            awaitTouch(finger(start, true, time = 0), { pinches++ }, { from, to -> drags += from to to })
        }
        var touch: Result<Touch?>? = null
        gesture.startCoroutine(Fingers(ArrayDeque(events.map(::PointerEvent))), Continuation(EmptyCoroutineContext) { touch = it })
        return touch!!.getOrThrow()
    }

    @Test fun `a finger that lifts in place is a tap`() {
        val touch = touch(listOf(finger(start + Offset(3f, 0f), true)), listOf(finger(start + Offset(3f, 0f), false)))
        assertEquals(start, touch!!.from)
        assertNull(touch.swipe)
        assertTrue(drags.isEmpty())
    }

    @Test fun `a gesture the system took away does nothing`() {
        assertNull(touch(listOf(finger(start, false, canceled = true))))
        val moved = start + Offset(60f, 0f)
        assertNull(touch(listOf(finger(moved, true)), listOf(finger(moved, false, canceled = true))))
    }

    @Test fun `a sideways or held finger drags and an upright one scrolls`() {
        val side = start + Offset(60f, 0f)
        assertEquals(Swipe.Drag, touch(listOf(finger(side, true)), listOf(finger(side, false)))!!.swipe)
        assertEquals(listOf(start to side, start to side), drags)
        val down = start + Offset(0f, 60f)
        assertEquals(Swipe.Scroll, touch(listOf(finger(down, true)), listOf(finger(down, false)))!!.swipe)
        assertEquals(Swipe.Drag, touch(listOf(finger(down, true, time = 500)), listOf(finger(down, false, time = 510)))!!.swipe)
    }

    @Test fun `two fingers zoom and send nothing`() {
        val both = listOf(finger(start, true), finger(start + Offset(200f, 0f), true, id = 2))
        assertNull(touch(both, listOf(finger(start, true)), listOf(finger(start, false))))
        assertEquals(1, pinches)
    }
}
