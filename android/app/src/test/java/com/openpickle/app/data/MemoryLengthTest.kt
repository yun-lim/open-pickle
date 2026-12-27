package com.openpickle.app.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class MemoryLengthTest {
    @Test
    fun `500자까지는 그대로 보낸다`() {
        assertNull(memoryLengthNotice("가".repeat(MEMORY_MAX_CHARS)))
        assertNull(memoryLengthNotice("짧은 기억"))
    }

    @Test
    fun `넘으면 지금 글자 수와 함께 알려 준다`() {
        assertEquals(
            "500자까지 적을 수 있습니다 (지금 506자)",
            memoryLengthNotice("가".repeat(506)),
        )
    }

    @Test
    fun `이모지도 한 글자로 센다`() {
        // UTF-16 길이로 세면 1000 이 되어 서버가 받는 500자와 어긋난다.
        assertNull(memoryLengthNotice("😀".repeat(MEMORY_MAX_CHARS)))
        assertEquals(
            "500자까지 적을 수 있습니다 (지금 501자)",
            memoryLengthNotice("😀".repeat(501)),
        )
    }
}
