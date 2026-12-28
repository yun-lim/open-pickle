package com.openpickle.app.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class AttachmentFilesTest {
    @Test
    fun `photos shrink to the long side and keep their shape`() {
        assertEquals(2_048 to 1_536, fitWithin(4_032, 3_024, 2_048))
        assertEquals(1_536 to 2_048, fitWithin(3_024, 4_032, 2_048))
        assertEquals(800 to 600, fitWithin(800, 600, 2_048))
        assertEquals(2_048 to 1, fitWithin(20_000, 3, 2_048))
    }

    @Test
    fun `scenes are spread over the whole video and a short one has fewer`() {
        assertEquals(List(24) { it * 150_000 }, sceneTimes(3_600_000))
        assertEquals(listOf(0, 500, 1_000, 1_500, 2_000, 2_500), sceneTimes(3_000))
        assertEquals(listOf(0), sceneTimes(300))
        assertEquals("a day does not overflow", 82_800_000, sceneTimes(86_400_000).last())
    }

    @Test
    fun `a file name cannot leave its folder and keeps its extension`() {
        assertEquals("1월 가계부.xlsx", localFileName("1월 가계부.xlsx"))
        assertEquals("_.._etc_passwd", localFileName("/../etc/passwd"))
        assertEquals("file", localFileName(".."))
        assertEquals("a_b.pdf", localFileName("a\u0000b.pdf"))
        val long = localFileName("가".repeat(300) + ".pdf")
        assertTrue(long.endsWith(".pdf") && long.toByteArray().size <= 255)
        assertEquals(60, localFileName("a".repeat(300)).length)
    }
}
