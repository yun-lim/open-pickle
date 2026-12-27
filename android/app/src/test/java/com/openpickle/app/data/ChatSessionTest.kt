package com.openpickle.app.data

import java.util.UUID
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

class ChatSessionTest {
    @Test
    fun `client message IDs are unique UUIDs`() {
        val first = newClientMessageId()
        val second = newClientMessageId()
        assertNotEquals(first, second)
        assertEquals(first, UUID.fromString(first).toString())
    }
}
