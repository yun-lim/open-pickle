package com.openpickle.app.ui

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
}
