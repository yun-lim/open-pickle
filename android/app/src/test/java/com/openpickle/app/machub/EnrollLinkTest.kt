package com.openpickle.app.machub

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class EnrollLinkTest {
    private val fields = linkedMapOf(
        "v" to "1", "e" to "enr_" + "a".repeat(32), "s" to "AAAQEAYEAUDAOCAJ", "x" to "nd_testmac",
        "k" to "xk_" + "b".repeat(32), "t" to "token-1", "n" to "nd_testserver",
    )

    private fun link(changes: Map<String, String?> = emptyMap(), base: String = "https://mac.example.test:8443/enroll"): String =
        base + "#" + (fields + changes).filterValues { it != null }.map { (k, v) -> "$k=$v" }.joinToString("&")

    private fun error(text: String) = assertThrows(LinkException::class.java) { parseEnrollLink(text) }.error

    @Test fun `reads a full link with surrounding whitespace`() {
        val ticket = parseEnrollLink("  ${link()}\n")
        assertEquals("https://mac.example.test:8443", ticket.origin)
        assertEquals("nd_testmac", ticket.executorNodeId)
        assertEquals("nd_testserver", ticket.commanderNodeId)
        assertEquals("token-1", ticket.pairingToken)
        assertArrayEquals(ByteArray(10) { it.toByte() }, ticket.secret)
        ticket.wipe()
        assertTrue(ticket.secret.all { it == 0.toByte() })
    }

    @Test fun `leaves the default port out of the origin`() {
        assertEquals("https://mac.example.test", parseEnrollLink(link(base = "https://mac.example.test:443/enroll")).origin)
    }

    @Test fun `rejects addresses that are not an enrollment link`() {
        listOf(
            "", "hello", link(base = "http://mac.example.test/enroll"), link(base = "https://mac.example.test/other"),
            link(base = "https://mac.example.test/enroll?x=1"), link(base = "https://user@mac.example.test/enroll"),
            "https://mac.example.test/enroll",
        ).forEach { assertEquals(it, LinkError.NotALink, error(it)) }
    }

    @Test fun `rejects damaged fragments and unknown versions`() {
        fields.keys.filter { it != "v" }.forEach { assertEquals(it, LinkError.BadLink, error(link(mapOf(it to null)))) }
        val damaged = listOf(
            link() + "&t=again", link(mapOf("z" to "1")), link(mapOf("s" to "AAAA")), link(mapOf("s" to "aaaqeayeaudaocaj")),
            link(mapOf("s" to "AAAQEAYEAUDAOCAJB")), link(mapOf("t" to "a%20b")), link(mapOf("k" to "ck_" + "b".repeat(32))),
            link(mapOf("t" to "a".repeat(257))),
        )
        damaged.forEach { assertEquals(it, LinkError.BadLink, error(it)) }
        assertEquals(LinkError.UnsupportedVersion, error(link(mapOf("v" to "2"))))
    }

    @Test fun `secret never appears in printed values`() {
        val ticket = parseEnrollLink(link())
        assertFalse(ticket.toString().contains("AAAQEAYEAUDAOCAJ"))
        val failure = assertThrows(LinkException::class.java) { parseEnrollLink(link(mapOf("k" to "bad"))) }
        assertFalse(failure.toString().contains("AAAQEAYEAUDAOCAJ"))
    }

    @Test fun `device label fits the schema for long and odd model names`() {
        listOf("Pixel 9", "가".repeat(200), "a\u0000b", "").forEach {
            val label = deviceLabel(it)
            assertTrue(label, label.length in 1..64 && utf8(label).size <= 128 && label.none(Char::isISOControl))
        }
    }
}
