package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.ChatMessageDto
import com.openpickle.app.data.RuntimeApiClient.ChatMessageList
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import kotlin.random.Random
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** 찾은 옛 글과 최근 글 사이를 채우는 순수 함수. 서버처럼 쪽을 나눠 준다. */
class SkippedHistoryTest {
    private val start = Instant.parse("2026-12-01T00:00:00Z")

    /** 다섯 번째마다 툴 기록이라 채팅에 그리지 않는다. */
    private val all = (0 until 100).map {
        val role = if (it % 5 == 4) "tool" else if (it % 2 == 0) "user" else "assistant"
        ChatMessageDto("m$it", "c", role, "글 $it", createdAt = start.plusSeconds(60L * it).toString())
    }

    private fun shownFrom(from: Int, to: Int = all.size) = (from until to).filter { it % 5 != 4 }.map { "m$it" }

    private fun before(id: String?, size: Int): ChatMessageList {
        val end = if (id == null) all.size else all.indexOfFirst { it.id == id }
        val from = maxOf(0, end - size)
        return ChatMessageList(all.subList(from, end), nextCursor = if (from > 0) all[from].id else null)
    }

    private fun from(id: String, size: Int): ChatMessageList {
        val from = all.indexOfFirst { it.id == id }
        val end = minOf(all.size, from + size)
        return ChatMessageList(
            all.subList(from, end), if (from > 0) all[from].id else null, if (end < all.size) all[end].id else null,
        )
    }

    private fun recent(size: Int = 10) = before(null, size).let { mergeServerHistory(emptyList(), it.items).bubbles to it.nextCursor }

    private fun List<ChatBubble>.ids() = map { it.id }

    private fun number(id: String) = id.drop(1).toInt()

    /** 빈 곳에는 정말 빠진 글이 있고, 그 줄은 빠진 글이 들어갈 자리에 있다. */
    private fun assertGap(name: String, bubbles: List<ChatBubble>, skipped: SkippedHistory) {
        val missing = number(skipped.newer) until number(skipped.older)
        assertTrue(name, !missing.isEmpty() && bubbles.none { number(it.id) in missing })
        val at = bubbles.indexOfFirst { it.id == skipped.after }
        assertTrue(name, number(bubbles[at].id) < missing.first)
        // 최근 글이 모두 툴 기록이면 빈 곳 뒤에 보이는 글이 없다.
        bubbles.getOrNull(at + 1)?.let { assertTrue(name, number(it.id) > missing.last) }
    }

    @Test
    fun `옛 글은 최근 글 앞에 놓이고 사이는 빈 곳으로 남는다`() {
        val (recent, cursor) = recent()
        val past = openPast(recent, null, cursor, from("m20", 10))
        assertEquals(shownFrom(20, 30) + shownFrom(90), past.bubbles.ids())
        // m29 는 툴 기록이라 보이는 마지막 글은 m28 이다. 빠진 글은 m30 부터다.
        assertEquals(SkippedHistory("m28", "m30", "m90"), past.skipped)
        assertEquals("m20", past.olderCursor)
    }

    @Test
    fun `최근 글까지 닿으면 빈 곳이 없다`() {
        val (recent, cursor) = recent()
        val touching = openPast(recent, null, cursor, from("m85", 10))
        assertEquals(shownFrom(85), touching.bubbles.ids())
        assertNull(touching.skipped)
        assertEquals("m85", touching.olderCursor)
        val next = openPast(recent, null, cursor, from("m80", 10))
        assertEquals("바로 앞까지 닿아도", shownFrom(80) to null, next.bubbles.ids() to next.skipped)
        val first = openPast(recent, null, cursor, from("m0", 100))
        assertEquals(shownFrom(0) to null, first.bubbles.ids() to first.skipped)
        assertNull(first.olderCursor)
    }

    @Test
    fun `다른 옛 글을 찾아가면 앞서 열어 둔 옛 글을 버린다`() {
        val (recent, cursor) = recent()
        val first = openPast(recent, null, cursor, from("m20", 10))
        val second = openPast(first.bubbles, first.skipped, first.olderCursor, from("m50", 10))
        assertEquals(shownFrom(50, 60) + shownFrom(90), second.bubbles.ids())
        assertEquals(SkippedHistory("m58", "m60", "m90"), second.skipped)
        assertEquals("m50", second.olderCursor)
    }

    /** 방금 온 글은 최근 글보다 뒤라 빈 곳을 만들지 않는다. */
    @Test
    fun `최근 글보다 뒤의 글이면 목록에 더하기만 한다`() {
        val older = mergeServerHistory(emptyList(), all.subList(60, 90)).bubbles
        val past = openPast(older, null, "m60", from("m95", 10))
        assertEquals(shownFrom(60, 90) + shownFrom(95), past.bubbles.ids())
        assertEquals(null to "m60", past.skipped to past.olderCursor)
    }

    @Test
    fun `보일 글이 없는 쪽이면 목록을 그대로 둔다`() {
        val (recent, cursor) = recent()
        assertEquals(PastHistory(recent, null, cursor), openPast(recent, null, cursor, from("m24", 1)))
    }

    @Test
    fun `아직 저장되지 않은 글은 맨 뒤에 남는다`() {
        val (recent, cursor) = recent()
        val draft = ChatBubble("u-1", true, "보내는 중")
        val past = openPast(recent + draft, null, cursor, from("m20", 10))
        assertEquals("u-1", past.bubbles.last().id)
        assertEquals("u-1", recentOnly(past.bubbles, past.skipped!!).last().id)
        assertEquals(recent + draft, recentOnly(past.bubbles, past.skipped!!))
    }

    @Test
    fun `어느 쪽부터 채워도 빠짐과 겹침 없이 이어진다`() {
        repeat(300) { seed ->
            val random = Random(seed)
            val (recent, cursor) = recent(random.nextInt(1, 30))
            val target = (0 until 100).filter { it % 5 != 4 }.random(random)
            val past = openPast(recent, null, cursor, from("m$target", random.nextInt(1, 30)))
            var bubbles = past.bubbles
            var skipped = past.skipped
            var pages = 0
            if (skipped != null) assertGap("seed $seed", bubbles, skipped)
            while (skipped != null) {
                val gap = skipped
                val above = random.nextBoolean()
                val size = random.nextInt(1, 30)
                val page = if (above) from(gap.newer, size) else before(gap.older, size)
                val (filled, rest) = fillSkipped(bubbles, gap, page, above)
                bubbles = filled
                skipped = rest
                assertEquals("seed $seed", bubbles.ids().distinct(), bubbles.ids())
                assertEquals("seed $seed", bubbles.ids().sortedBy(::number), bubbles.ids())
                if (rest != null) assertGap("seed $seed", bubbles, rest)
                check(pages++ < 200)
            }
            val from = minOf(target, number(bubbles.first().id))
            assertEquals("seed $seed", shownFrom(from), bubbles.ids())
        }
    }

    @Test
    fun `빈 곳은 옛 글 바로 뒤의 한 줄이고 그 뒤에는 날짜를 다시 보인다`() {
        val (recent, cursor) = recent()
        val past = openPast(recent, null, cursor, from("m20", 3))
        val rows = chatRows(past.bubbles, ZoneOffset.UTC, LocalDate.of(2026, 12, 1), past.skipped!!.after)
        assertEquals(
            listOf("day:m20", "chat:m20", "chat:m21", "chat:m22", "skipped", "day:m90", "chat:m90"),
            rows.take(7).map { it.key },
        )
    }

    @Test
    fun `빈 곳에 다가간 쪽부터 채운다`() {
        assertNull("목록에 없음", nearSkipped(0, 10, -1, 5))
        assertNull("위에서 멀다", nearSkipped(0, 10, 16, 5))
        assertEquals(true, nearSkipped(0, 10, 15, 5))
        assertEquals(true, nearSkipped(10, 20, 15, 5))
        assertEquals(false, nearSkipped(20, 30, 15, 5))
        assertNull("아래에서 멀다", nearSkipped(21, 30, 15, 5))
    }
}
