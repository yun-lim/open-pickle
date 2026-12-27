package com.openpickle.app.data

import org.junit.Assert.assertEquals
import org.junit.Test

class ConversationExportNameTest {
    @Test
    fun `서버가 붙이는 이름과 같게 만든다`() {
        assertEquals("conversation-abc-123.json", conversationExportName("abc-123"))
        assertEquals("conversation-conv_01.json", conversationExportName("conv_01"))
    }

    @Test
    fun `파일 이름에 쓸 수 없는 글자는 밑줄로 바꾼다`() {
        assertEquals("conversation-a_b_c.json", conversationExportName("a/b c"))
        assertEquals("conversation-_.json", conversationExportName("가"))
    }

    @Test
    fun `너무 길면 80자까지만 쓰고 비면 conversation 으로 둔다`() {
        assertEquals("conversation-" + "a".repeat(80) + ".json", conversationExportName("a".repeat(120)))
        assertEquals("conversation-conversation.json", conversationExportName(""))
    }
}
