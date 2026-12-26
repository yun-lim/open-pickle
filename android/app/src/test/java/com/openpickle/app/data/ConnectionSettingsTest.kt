package com.openpickle.app.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ConnectionSettingsTest {
    @Test
    fun `https and allowed cleartext addresses are normalized`() {
        assertEquals("https://pickle.example.com", normalizeRuntimeUrl(" https://pickle.example.com/ "))
        assertEquals("https://example.com/pickle", normalizeRuntimeUrl("https://example.com/pickle/"))
        assertEquals("http://host.tail1234.ts.net:8000", normalizeRuntimeUrl("http://host.tail1234.ts.net:8000"))
        assertEquals("http://127.0.0.1:8000", normalizeRuntimeUrl("http://127.0.0.1:8000"))
    }

    @Test
    fun `addresses the app cannot or should not use are rejected`() {
        listOf(
            "",
            "pickle.example.com",
            "ws://pickle.example.com",
            "http://pickle.example.com",
            "http://ts.net.example.com",
            "https://user:pass@example.com",
            "https://example.com?token=abc",
        ).forEach { assertNull(it, normalizeRuntimeUrl(it)) }
    }

    @Test
    fun `tokens that cannot be sent in a header are rejected`() {
        assertTrue(isValidToken("abc_DEF-123"))
        assertFalse(isValidToken(""))
        assertFalse(isValidToken("한글토큰"))
        assertFalse(isValidToken("two words"))
    }

    @Test
    fun `token is not included in the string form`() {
        assertFalse(ConnectionSettings("https://example.com", "secret").toString().contains("secret"))
    }
}
