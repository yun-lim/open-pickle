package com.openpickle.app.data

import java.time.ZoneId
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class MemoryClientTest {
    private val json = Json { ignoreUnknownKeys = true }

    private fun item(id: String, content: String, updated: String = "2026-12-27T08:00:00+00:00") =
        MemoryItem(id = id, content = content, createdAt = updated, updatedAt = updated)

    @Test
    fun `서버 목록 응답을 읽는다`() {
        val payload = """
            {"items":[{"id":"mem_1","content":"매운 음식을 잘 못 먹는다",
            "created_at":"2026-12-27T07:00:00+00:00","updated_at":"2026-12-27T08:00:00+00:00"},
            {"id":"mem_2","content":"주말에는 늦잠을 잔다"}]}
        """.trimIndent()
        val items = json.decodeFromString<MemoryListPayload>(payload).items
        assertEquals(2, items.size)
        assertEquals("mem_1", items[0].id)
        assertEquals("주말에는 늦잠을 잔다", items[1].content)
        // 서버가 시각을 빼고 보내도 목록은 읽혀야 한다.
        assertEquals("", items[1].updatedAt)
    }

    @Test
    fun `찾기는 앞뒤 공백을 지우고 대소문자를 무시한다`() {
        val items = listOf(item("1", "Lives in Seoul"), item("2", "매운 음식을 잘 못 먹는다"))
        assertEquals(items, filterMemories(items, "   "))
        assertEquals(listOf(items[0]), filterMemories(items, " seoul "))
        assertEquals(listOf(items[1]), filterMemories(items, "매운"))
        assertEquals(emptyList<MemoryItem>(), filterMemories(items, "김치"))
    }

    @Test
    fun `찾은 순서는 서버가 준 순서 그대로다`() {
        val items = listOf(item("1", "비 오는 날을 좋아한다"), item("2", "비 오는 날엔 산책"))
        assertEquals(listOf("1", "2"), filterMemories(items, "비 오는").map { it.id })
    }

    @Test
    fun `수정 시각은 기기 시간대로 보여 준다`() {
        val seoul = ZoneId.of("Asia/Seoul")
        val memory = item("1", "내용", updated = "2026-12-27T08:00:00+00:00")
        assertEquals("2026-12-27 17:00", memoryStamp(memory, seoul))
    }

    @Test
    fun `시각이 없거나 깨졌으면 표시하지 않는다`() {
        assertNull(memoryStamp(MemoryItem("1", "내용"), ZoneId.of("Asia/Seoul")))
        assertNull(memoryStamp(item("1", "내용", updated = "어제"), ZoneId.of("Asia/Seoul")))
    }
}
