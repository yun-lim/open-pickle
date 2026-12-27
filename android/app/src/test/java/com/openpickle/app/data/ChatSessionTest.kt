package com.openpickle.app.data

import java.util.UUID
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatSessionTest {
    @Test
    fun `conversation title collapses whitespace and cuts long first messages`() {
        assertEquals("오늘 일정 알려줘", conversationTitle("  오늘   일정\n알려줘  "))
        assertEquals("새 대화", conversationTitle("   "))
        assertEquals(60, conversationTitle("가".repeat(200)).length)
    }

    @Test
    fun `new conversations are remembered at the top and existing ones only move up with time`() {
        val recent = rememberConversation(emptyList(), "conv_1", "첫 질문", 100L)
        assertEquals(listOf(RecentConversation("conv_1", "첫 질문", 100L)), recent)

        val added = rememberConversation(recent, "conv_2", "둘째 대화", 200L)
        assertEquals(listOf("conv_2", "conv_1"), added.map { it.id })

        val touched = rememberConversation(added, "conv_1", "다른 문장", 300L)
        assertEquals(listOf("conv_1", "conv_2"), touched.map { it.id })
        assertEquals("첫 질문", touched.first().title)
        assertEquals(300L, touched.first().updatedAt)
    }

    @Test
    fun `recent list keeps only the newest entries`() {
        var recent = emptyList<RecentConversation>()
        for (i in 1..25) recent = rememberConversation(recent, "conv_$i", "메시지 $i", i.toLong())
        assertEquals(MAX_RECENT_CONVERSATIONS, recent.size)
        assertEquals("conv_25", recent.first().id)
        assertEquals("conv_6", recent.last().id)
    }

    @Test
    fun `stored recent conversations round trip and corrupt values are ignored`() {
        val recent = listOf(RecentConversation("conv_1", "질문 \"따옴표\"", 10L))
        assertEquals(recent, decodeRecentConversations(encodeRecentConversations(recent)))
        assertTrue(decodeRecentConversations(null).isEmpty())
        assertTrue(decodeRecentConversations("not json").isEmpty())
        assertTrue(decodeRecentConversations("""[{"id":"","title":"x"}]""").isEmpty())
    }

    @Test
    fun `client message IDs are unique UUIDs`() {
        val first = newClientMessageId()
        val second = newClientMessageId()
        assertNotEquals(first, second)
        assertEquals(first, UUID.fromString(first).toString())
    }
}
