package com.openpickle.app.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ApprovalScrollTest {
    @Test
    fun `카드가 보이면 원래 아래를 따라가던 사람은 다시 따라간다`() {
        assertTrue(resumeFollowing(followBeforeApproval = true, cardVisible = true))
    }

    @Test
    fun `카드를 두고 지난 글을 읽는 중이면 끌어내리지 않는다`() {
        assertFalse(resumeFollowing(followBeforeApproval = true, cardVisible = false))
    }

    @Test
    fun `원래 지난 글을 읽던 사람은 카드가 보여도 아래로 가지 않는다`() {
        assertFalse(resumeFollowing(followBeforeApproval = false, cardVisible = true))
        assertFalse(resumeFollowing(followBeforeApproval = false, cardVisible = false))
    }

    @Test
    fun `보내자마자 온 카드는 따라가기를 멈추지 않고, 보낼 때 이미 있던 카드만 붙든다`() {
        assertFalse(holdAfterSending(pending = emptySet(), shown = emptySet()))
        assertFalse(holdAfterSending(pending = setOf("mail"), shown = emptySet()))
        assertTrue(holdAfterSending(pending = setOf("mail"), shown = setOf("mail")))
        // 끝난 카드 대신 새 카드가 왔다.
        assertFalse(holdAfterSending(pending = setOf("event"), shown = setOf("mail")))
    }

    @Test
    fun `카드의 버튼이 화면 아래로 내려가 있으면 보이는 것으로 치지 않는다`() {
        // 에뮬레이터에서 카드가 목록의 아래 여백에만 걸려 있던 자리다.
        assertFalse(cardInView(offset = 996, size = 637, end = 996))
        assertTrue(cardInView(offset = 359, size = 637, end = 996))
    }

    @Test
    fun `키보드가 올라오면 카드의 아래 끝을 새 화면의 아래 끝에 맞춘다`() {
        val offset = cardOffset(size = 637, end = 996)
        assertEquals(359, offset)
        assertTrue(cardInView(offset, size = 637, end = 996))
    }

    @Test
    fun `화면보다 긴 카드는 위 끝부터 보이고 더 옮기지 않는다`() {
        val offset = cardOffset(size = 1500, end = 996)
        assertEquals(0, offset)
        assertTrue(cardInView(offset, size = 1500, end = 996))
    }

    @Test
    fun `아직 길이를 모르는 카드는 위 끝으로 간다`() {
        assertEquals(0, cardOffset(size = null, end = 996))
    }

    @Test
    fun `버튼까지 내려 둔 긴 카드는 안내 줄이 생겨도 가려진 만큼만 움직인다`() {
        val before = 996 - 1500
        val offset = cardOffset(size = 1500, end = 978, topCut = before < 0)
        assertEquals(before - 18, offset)
        assertTrue(cardInView(offset, size = 1500, end = 978))
    }
}
