package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.ChatDeltaData
import com.openpickle.app.data.RuntimeApiClient.ChatMessageDto
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.data.RuntimeHttpException
import java.io.IOException
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatTimelineTest {
    private fun msg(id: String, role: String, text: String) =
        ChatMessageDto(id = id, conversationId = "conv_1", role = role, text = text)

    @Test
    fun `server history restores only user and assistant replies in order`() {
        val server = listOf(
            msg("m1", "user", "오늘 일정 알려줘"),
            msg("m2", "tool", "calendar.list: [...]"),
            msg("m3", "system", "system note"),
            msg("m4", "assistant", "오전 10시 회의가 있어요."),
            msg("m5", "assistant", "   "),
        )
        val merge = mergeServerHistory(emptyList(), server)
        assertEquals(
            listOf(
                ChatBubble("m1", true, "오늘 일정 알려줘"),
                ChatBubble("m4", false, "오전 10시 회의가 있어요."),
            ),
            merge.bubbles,
        )
        assertTrue(merge.confirmedLocalIds.isEmpty())
    }

    @Test
    fun `same message id is deduplicated and the server text wins`() {
        val local = listOf(
            ChatBubble("m1", true, "오늘 일정 알려줘"),
            ChatBubble("m4", false, "오전 10시"),
        )
        val server = listOf(
            msg("m1", "user", "오늘 일정 알려줘"),
            msg("m4", "assistant", "오전 10시 회의가 있어요."),
        )
        val merge = mergeServerHistory(local, server)
        assertEquals(
            listOf(
                ChatBubble("m1", true, "오늘 일정 알려줘"),
                ChatBubble("m4", false, "오전 10시 회의가 있어요."),
            ),
            merge.bubbles,
        )
    }

    private val photo = FileDto("file_1", "영수증.jpg", "image/jpeg", 1_200, "image")
    private val report = FileDto("file_2", "보고서.pdf", "application/pdf", 2_621_440, "pdf")

    @Test
    fun `files stay with their message and a message may be only a file`() {
        val server = listOf(
            msg("m1", "user", "").copy(attachments = listOf(photo)),
            msg("m2", "assistant", "만들었습니다.").copy(attachments = listOf(report)),
        )
        val sentTwice = listOf(
            ChatBubble("u-0", true, "", deliveryIssue = ChatDeliveryIssue.Unconfirmed, attachments = listOf(photo)),
            ChatBubble("u-1", true, "", deliveryIssue = ChatDeliveryIssue.Unconfirmed, attachments = listOf(report)),
        )
        val merge = mergeServerHistory(sentTwice, server)
        assertEquals(setOf("u-0"), merge.confirmedLocalIds)
        assertEquals(listOf("m1", "m2", "u-1"), merge.bubbles.map { it.id })
        assertEquals(listOf(listOf(photo), listOf(report), listOf(report)), merge.bubbles.map { it.attachments })

        val streamed = applyDelta(emptyList(), "m2", "만들")
        assertEquals(listOf(report), finalizeBubble(streamed, "m2", "만들었습니다.", listOf(report)).single().attachments)
    }

    @Test
    fun `a file card says what it is`() {
        assertEquals("사진 · 2KB", fileLabel(photo))
        assertEquals("PDF · 2.5MB", fileLabel(report))
        assertEquals("영상 · 3.2MB", fileLabel(FileDto("f", "a.mp4", "video/mp4", 3_355_443, "video")))
        val sheet = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        assertEquals("엑셀 · 1KB", fileLabel(FileDto("f", "a.xlsx", sheet, 10, "text")))
        for ((mime, name) in listOf(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document" to "워드",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation" to "파워포인트",
            "application/hwp+zip" to "한글",
            "application/x-hwp" to "한글",
            "application/vnd.ms-word.document.macroEnabled.12" to "워드",
            "application/vnd.ms-excel.sheet.macroEnabled.12" to "엑셀",
            "application/vnd.ms-powerpoint.presentation.macroEnabled.12" to "파워포인트",
        )) assertEquals(mime, "$name · 32KB", fileLabel(FileDto("f", "a", mime, 32_768, "text")))
        assertEquals("CSV · 0KB", fileLabel(FileDto("f", "a.csv", "text/csv", 0, "text")))
        assertEquals("글 · 1KB", fileLabel(FileDto("f", "a.txt", "text/plain", 1_024, "text")))
    }

    @Test
    fun `optimistic user bubble adopts the server message instead of duplicating`() {
        val local = listOf(ChatBubble("u-0", true, "메일 보내줘", deliveryIssue = ChatDeliveryIssue.Unconfirmed))
        val server = listOf(msg("m1", "user", "메일 보내줘"), msg("m2", "assistant", "보냈어요."))
        val merge = mergeServerHistory(local, server)
        assertEquals(
            listOf(ChatBubble("m1", true, "메일 보내줘"), ChatBubble("m2", false, "보냈어요.")),
            merge.bubbles,
        )
        assertEquals(setOf("u-0"), merge.confirmedLocalIds)
    }

    @Test
    fun `each server message matches at most one local bubble`() {
        val local = listOf(
            ChatBubble("u-0", true, "네"),
            ChatBubble("u-1", true, "네"),
            ChatBubble("u-2", true, "네"),
        )
        val server = listOf(msg("m1", "user", "네"), msg("m2", "user", "네"))
        val merge = mergeServerHistory(local, server)
        assertEquals(
            listOf(ChatBubble("m1", true, "네"), ChatBubble("m2", true, "네"), ChatBubble("u-2", true, "네")),
            merge.bubbles,
        )
        assertEquals(setOf("u-0", "u-1"), merge.confirmedLocalIds)
    }

    @Test
    fun `streaming reply and failed local bubbles stay after the server history`() {
        val local = listOf(
            ChatBubble("m1", true, "질문"),
            ChatBubble("m9", false, "스트리밍 중"),
            ChatBubble("u-3", true, "거절된 초안", deliveryIssue = ChatDeliveryIssue.Rejected),
        )
        val server = listOf(msg("m1", "user", "질문"), msg("m2", "assistant", "이전 답변"))
        val merge = mergeServerHistory(local, server)
        assertEquals(listOf("m1", "m2", "m9", "u-3"), merge.bubbles.map { it.id })
        assertEquals(ChatDeliveryIssue.Rejected, merge.bubbles.last().deliveryIssue)
    }

    @Test
    fun `long history does not confirm a new draft with already known text`() {
        val server = (1..160).map { msg("m$it", "user", "같은 말") }
        val local = server.map { ChatBubble(it.id, true, it.text) }
        val draft = ChatBubble("u-1", true, "같은 말", deliveryIssue = ChatDeliveryIssue.Unconfirmed)
        val rejected = ChatBubble("u-2", true, "같은 말", deliveryIssue = ChatDeliveryIssue.Rejected)
        val merge = mergeServerHistory(local + draft + rejected, server)
        assertEquals(local + draft + rejected, merge.bubbles)
        assertFalse(draft.id in merge.confirmedLocalIds)
        assertFalse(rejected.id in merge.confirmedLocalIds)
    }

    @Test
    fun `only events from the visible conversation are applied`() {
        assertTrue(isCurrentConversation("conv_a", "conv_a"))
        assertFalse(isCurrentConversation("conv_a", "conv_b"))
        assertFalse(isCurrentConversation(null, "conv_a"))
        assertFalse(isCurrentConversation("", "conv_a"))
    }

    @Test
    fun `delta appends and completion replaces the streamed text`() {
        var bubbles = applyDelta(emptyList(), "m2", "오전 ")
        bubbles = applyDelta(bubbles, "m2", "10시")
        assertEquals(listOf(ChatBubble("m2", false, "오전 10시")), bubbles)
        bubbles = finalizeBubble(bubbles, "m2", "오전 10시에 회의가 있어요.")
        assertEquals(listOf(ChatBubble("m2", false, "오전 10시에 회의가 있어요.")), bubbles)
    }

    @Test
    fun `a delta says whether it replaces the text so far`() {
        val body = """{"conversation_id":"c","task_id":"t","message_id":"m2","delta":"등록하지 못했습니다.""""
        val added = Json.decodeFromString<ChatDeltaData>("$body}")
        val replaced = Json.decodeFromString<ChatDeltaData>("""$body,"replace":true}""")
        assertFalse(added.replace)
        assertTrue(replaced.replace)
    }

    private fun at(minute: Int): Instant = Instant.parse("2026-12-27T01:00:00Z").plusSeconds(minute * 60L)

    private fun saved(id: String, role: String, minute: Int, text: String = id) =
        msg(id, role, text).copy(createdAt = at(minute).toString())

    private fun List<ChatBubble>.ids() = map { it.id }

    @Test
    fun `앞에서 이어 읽은 글은 최근 글을 다시 읽어도 제자리에 남는다`() {
        val recent = listOf(saved("m3", "user", 3), saved("m4", "assistant", 4))
        var bubbles = mergeServerHistory(emptyList(), recent, gap = true).bubbles
        bubbles = prependHistory(bubbles, listOf(saved("m1", "user", 1), saved("t", "tool", 2), saved("m3", "user", 3)))
        assertEquals(listOf("m1", "m3", "m4"), bubbles.ids())

        val latest = listOf(saved("m4", "assistant", 4), saved("m5", "assistant", 5))
        assertFalse(hasGap(at(4), latest))
        assertEquals(listOf("m1", "m3", "m4", "m5"), mergeServerHistory(bubbles, latest).bubbles.ids())
    }

    @Test
    fun `못 본 사이 글이 한 쪽보다 많이 쌓이면 사이를 비워 두지 않고 최근 글부터 다시 잇는다`() {
        val local = mergeServerHistory(emptyList(), listOf(saved("m1", "user", 1), saved("m2", "assistant", 2))).bubbles
        val draft = ChatBubble("u-1", true, "보내지 못한 글", deliveryIssue = ChatDeliveryIssue.NotSent)
        val latest = listOf(saved("m60", "user", 60), saved("m61", "assistant", 61))
        assertTrue(hasGap(at(2), latest))
        assertTrue(hasGap(null, latest))
        assertEquals(listOf("m60", "m61", "u-1"), mergeServerHistory(local + draft, latest, gap = true).bubbles.ids())
    }

    @Test
    fun `서버에 글이 하나도 없으면 읽었던 글은 버리고, 저장되지 않은 글과 읽는 사이 온 글은 남긴다`() {
        val read = listOf(ChatBubble("m1", true, "질문", createdAt = at(1)), ChatBubble("m2", false, "답", createdAt = at(2)))
        val draft = ChatBubble("u-1", true, "보내지 못한 글", deliveryIssue = ChatDeliveryIssue.NotSent)
        val fresh = ChatBubble("m9", true, "방금 보낸 글", createdAt = at(9))
        assertEquals(listOf("m9", "u-1"), dropDeleted(read + fresh + draft, readUntil = at(2)).ids())
        assertEquals("처음 읽는 것이면 지운 것이 아니다", listOf("m1", "m2"), dropDeleted(read, readUntil = null).ids())
    }

    @Test
    fun `서버의 글이 앞에서 끊기거나 하나도 없어도 하고 있는 맡긴 일의 줄은 남긴다`() {
        val job = ChatBubble("live-j1", false, "", createdAt = at(1), taskId = "j1", live = LiveAnswer(0, LivePhase.Working, job = "청소기 비교"))
        val latest = listOf(saved("m60", "user", 60))
        assertEquals(listOf("live-j1", "m60"), mergeServerHistory(listOf(job), latest, gap = true).bubbles.ids())
        assertEquals(listOf("live-j1"), dropDeleted(listOf(job), readUntil = at(2)).ids())
    }

    @Test
    fun `앞의 글에 같은 말이 있어도 보내지 못한 글을 접수된 것으로 보지 않는다`() {
        val draft = ChatBubble("u-1", true, "네", deliveryIssue = ChatDeliveryIssue.Unconfirmed)
        assertEquals(listOf("m1", "u-1"), prependHistory(listOf(draft), listOf(saved("m1", "user", 1, "네"))).ids())
        val notSent = draft.copy(deliveryIssue = ChatDeliveryIssue.NotSent)
        val merge = mergeServerHistory(listOf(notSent), listOf(saved("m1", "user", 1, "네")))
        assertEquals(listOf("m1", "u-1"), merge.bubbles.ids())
        assertTrue(merge.confirmedLocalIds.isEmpty())
    }

    @Test
    fun `답이 나오는 중에 예약 결과가 와도 섞이지 않고 서버 순서와 같다`() {
        var bubbles = listOf(ChatBubble("q", true, "질문", createdAt = at(1)))
        bubbles = applyDelta(bubbles, "a", "답의 ", "task_a")
        bubbles = finalizeBubble(bubbles, "s", "아침 브리핑", createdAt = at(2), taskId = "task_s")
        bubbles = applyDelta(bubbles, "a", "뒷부분", "task_a")
        assertEquals(listOf("질문", "아침 브리핑", "답의 뒷부분"), bubbles.map { it.text })

        bubbles = finalizeBubble(bubbles, "a", "답 전체", createdAt = at(3), taskId = "task_a")
        assertEquals(listOf("q", "s", "a"), bubbles.ids())
        val server = listOf(saved("q", "user", 1), saved("s", "assistant", 2), saved("a", "assistant", 3))
        assertEquals(bubbles.ids(), mergeServerHistory(bubbles, server).bubbles.ids())
    }

    @Test
    fun `중간에 멈춘 답은 새 글 뒤로 밀리지 않는다`() {
        var bubbles = listOf(ChatBubble("q", true, "질문", createdAt = at(1)))
        bubbles = applyDelta(bubbles, "a", "메일을 보낼", "task_a")
        assertEquals(null, stopWriting(bubbles, at(2), "다른 일").last().createdAt)
        bubbles = stopWriting(bubbles, at(2), "task_a")
        bubbles = finalizeBubble(bubbles, "s", "예약 결과", createdAt = at(3))
        val server = listOf(saved("q", "user", 1), saved("s", "assistant", 3))
        assertEquals(listOf("q", "a", "s"), mergeServerHistory(bubbles, server).bubbles.ids())
    }

    @Test
    fun `보낸 글이 서버 기록으로 먼저 들어왔으면 하나만 남는다`() {
        val local = ChatBubble("u-1", true, "안녕")
        assertEquals(
            listOf(ChatBubble("m1", true, "안녕", createdAt = at(1))),
            confirmSent(listOf(local), "u-1", "m1", at(1)),
        )
        val known = ChatBubble("m1", true, "안녕", createdAt = at(1))
        assertEquals(listOf(known), confirmSent(listOf(known, local), "u-1", "m1", at(1)))
    }

    @Test
    fun `지난 대화에 있던 같은 글을 방금 보낸 글로 보지 않는다`() {
        val old = saved("m1", "user", 1, "오늘 일정 알려줘")
        val sent = ChatBubble("u-1", true, "오늘 일정 알려줘", sentAfter = at(59))
        for (issue in listOf(null, ChatDeliveryIssue.Unconfirmed)) {
            val merge = mergeServerHistory(listOf(sent.copy(deliveryIssue = issue)), listOf(old), gap = true)
            assertEquals(listOf("m1", "u-1"), merge.bubbles.ids())
            assertTrue(merge.confirmedLocalIds.isEmpty())
        }
        val landed = at(59).plusSeconds(30)
        val merge = mergeServerHistory(listOf(sent), listOf(old, old.copy(id = "m2", createdAt = landed.toString())), gap = true)
        assertEquals(listOf("m1", "m2"), merge.bubbles.ids())
        assertEquals(setOf("u-1"), merge.confirmedLocalIds)
    }

    @Test
    fun `폰의 시계가 서버보다 많이 빨라도 접수된 글은 한 번만 보인다`() {
        // 이 시험이 도는 기계의 시계는 여기 적힌 서버 시각보다 훨씬 빠르다.
        val shown = mergeServerHistory(emptyList(), listOf(saved("m1", "assistant", 1)), gap = true).bubbles
        val lost = newBubble("u-1", "응", emptyList(), shown).copy(deliveryIssue = ChatDeliveryIssue.Unconfirmed)
        val merge = mergeServerHistory(addBubble(shown, lost), listOf(saved("m1", "assistant", 1), saved("m2", "user", 2, "응")))
        assertEquals(listOf("m1", "m2"), merge.bubbles.ids())
        assertTrue("u-1" in merge.confirmedLocalIds)
    }

    @Test
    fun `오래 끊긴 사이 다른 기기에서 보낸 같은 글을 내가 보낸 글로 보지 않는다`() {
        var elapsed = 5_000L
        val clock = ServerClock { elapsed }
        assertNull(clock.now())
        clock.hear(at(1).toString())
        clock.hear("")
        assertEquals(at(1), clock.now())
        // 다섯 시간 끊겨 있다가 "응"을 보냈지만 답을 받지 못했다.
        val sentAt = at(1).plusSeconds(5 * 3_600)
        elapsed += 5 * 3_600_000
        assertEquals(sentAt, clock.now())
        val shown = listOf(ChatBubble("m1", false, "어때요?", createdAt = at(1)))
        val lost = newBubble("u-1", "응", emptyList(), shown, clock.now()).copy(deliveryIssue = ChatDeliveryIssue.Unconfirmed)
        val other = saved("m2", "user", 1, "응").copy(createdAt = at(1).plusSeconds(2 * 3_600).toString())
        val merge = mergeServerHistory(shown + lost, listOf(saved("m1", "assistant", 1), other))
        assertEquals(listOf("m1", "m2", "u-1"), merge.bubbles.ids())
        assertTrue("u-1" !in merge.confirmedLocalIds)

        // 서버에 닿았으면 어림한 시각이 조금 앞서도 내 글로 본다.
        val mine = saved("m3", "user", 1, "응").copy(createdAt = sentAt.minusSeconds(20).toString())
        val landed = mergeServerHistory(shown + lost, listOf(saved("m1", "assistant", 1), other, mine))
        assertEquals(listOf("m1", "m2", "m3"), landed.bubbles.ids())
        // 시각을 어림하지 못하면 화면에 있는 마지막 글 뒤로 본다.
        assertEquals(at(1), newBubble("u-2", "응", emptyList(), shown, null).sentAfter)
        assertNull(newBubble("u-3", "응", emptyList(), emptyList(), sentAt).sentAfter)
    }

    @Test
    fun `방금 전의 같은 글과 새로 보낸 글을 섞지 않는다`() {
        // 1분에 있던 글을 아직 읽지 않은 채로, 채팅이 마지막으로 바뀐 시각만 알고 보냈다.
        val lost = ChatBubble("u-1", true, "응", deliveryIssue = ChatDeliveryIssue.Unconfirmed, sentAfter = at(1))
        val before = mergeServerHistory(listOf(lost), listOf(saved("m1", "user", 1, "응")), gap = true)
        assertEquals(listOf("m1", "u-1"), before.bubbles.ids())
        val landed = mergeServerHistory(listOf(lost), listOf(saved("m1", "user", 1, "응"), saved("m2", "user", 2, "응")), gap = true)
        assertEquals(listOf("m1", "m2"), landed.bubbles.ids())
    }

    @Test
    fun `보낸 시각의 경계는 서버가 주는 백만분의 일 초까지 가린다`() {
        // 채팅이 마지막으로 바뀐 시각에 저장된 글은 보내기 전부터 있던 글이다.
        val edge = java.time.Instant.parse("2026-12-27T01:00:00.123456Z")
        val lost = ChatBubble("u-1", true, "응", deliveryIssue = ChatDeliveryIssue.Unconfirmed, sentAfter = edge)
        val same = saved("m1", "user", 1, "응").copy(createdAt = "2026-12-27T01:00:00.123456Z")
        assertTrue(mergeServerHistory(listOf(lost), listOf(same)).confirmedLocalIds.isEmpty())
        val next = same.copy(createdAt = "2026-12-27T01:00:00.123457+00:00")
        assertEquals(setOf("u-1"), mergeServerHistory(listOf(lost), listOf(next)).confirmedLocalIds)
    }

    @Test
    fun `앞의 글을 더 불러온 뒤에 보내도 마지막 글 뒤에 보낸 것으로 본다`() {
        val latest = mergeServerHistory(emptyList(), listOf(saved("m50", "user", 50, "응"), saved("m51", "assistant", 51)), gap = true).bubbles
        val shown = prependHistory(latest, listOf(saved("m1", "user", 1, "응"), saved("m2", "assistant", 2)))
        assertEquals(at(51), newBubble("u-1", "응", emptyList(), shown).sentAfter)
    }

    @Test
    fun `답이 나오는 중에 보내면 그 답이 끝날 때까지 내 글을 보인다`() {
        var bubbles = listOf(ChatBubble("q1", true, "질문 1", createdAt = at(1)))
        assertNull(answerInProgress(bubbles))
        bubbles = applyDelta(bubbles, "a1", "긴 답", "t1")
        val writing = answerInProgress(bubbles)
        assertEquals("a1", writing)
        bubbles = addBubble(bubbles, newBubble("u-2", "질문 2", emptyList(), bubbles))
        assertEquals("u-2", sentAbove(bubbles, writing, cards = false)?.id)
        // 접수되어 id 가 바뀌고 답이 끝나도 그대로다.
        bubbles = finalizeBubble(confirmSent(bubbles, "u-2", "q2", at(2)), "a1", "긴 답 끝", createdAt = at(3))
        assertEquals("q2", sentAbove(bubbles, writing, cards = false)?.id)
        // 내 글의 답이 나오기 시작하면 다시 맨 아래를 따라간다.
        assertNull(sentAbove(applyDelta(bubbles, "a2", "답 2", "t2"), writing, cards = false))
        // 나오는 답이 없을 때 보낸 글은 맨 아래에 있다.
        val alone = listOf(ChatBubble("q1", true, "질문 1"))
        assertNull(sentAbove(alone, null, cards = false))
        // 승인 카드가 있으면 카드가 그 아래에 있다.
        assertEquals("q1", sentAbove(alone, null, cards = true)?.id)
    }

    @Test
    fun `보낸 말풍선이 없어졌어도 접수되면 다시 보인다`() {
        val sent = ChatBubble("u-1", true, "안녕")
        val bubbles = applyDelta(listOf(ChatBubble("m1", true, "안녕", createdAt = at(1))), "a", "네", "task_a")
        val confirmed = confirmSent(keepSent(bubbles, sent, "m2"), "u-1", "m2", at(2))
        assertEquals(listOf("m1", "m2", "a"), confirmed.ids())
        assertEquals(at(2), confirmed[1].createdAt)
        assertEquals(confirmed, keepSent(confirmed, sent, "m2"))
        assertEquals(bubbles + sent, keepSent(bubbles + sent, sent, "m2"))
    }

    @Test
    fun `답이 나오는 중에 다음 글을 보내도 다시 읽을 때 순서가 같다`() {
        var bubbles = listOf(ChatBubble("q1", true, "질문 1", createdAt = at(1)))
        bubbles = applyDelta(bubbles, "a1", "답 1", "t1")
        bubbles = addBubble(bubbles, ChatBubble("u-2", true, "질문 2"))
        assertEquals(listOf("q1", "u-2", "a1"), bubbles.ids())
        bubbles = applyDelta(bubbles, "a2", "답 2", "t2")
        bubbles = confirmSent(bubbles, "u-2", "q2", at(2))
        assertEquals(listOf("q1", "q2", "a1", "a2"), bubbles.ids())

        val question = listOf(saved("q1", "user", 1), saved("q2", "user", 2))
        assertEquals(bubbles.ids(), mergeServerHistory(bubbles, question).bubbles.ids())
        val inOrder = finalizeBubble(finalizeBubble(bubbles, "a1", "답 1", createdAt = at(3)), "a2", "답 2", createdAt = at(4))
        val server = question + saved("a1", "assistant", 3) + saved("a2", "assistant", 4)
        assertEquals(inOrder.ids(), mergeServerHistory(inOrder, server).bubbles.ids())
        // 나중 질문의 답이 먼저 끝날 수도 있다.
        val swapped = finalizeBubble(finalizeBubble(bubbles, "a2", "답 2", createdAt = at(3)), "a1", "답 1", createdAt = at(4))
        assertEquals(listOf("q1", "q2", "a2", "a1"), swapped.ids())
    }

    @Test
    fun `다시 연결된 뒤 이어지는 답은 그 사이 온 예약 결과 뒤에 남는다`() {
        var bubbles = listOf(ChatBubble("q", true, "질문", createdAt = at(1)))
        bubbles = stopWriting(applyDelta(bubbles, "a", "답의 ", "task_a"), at(1))
        bubbles = finalizeBubble(applyDelta(bubbles, "a", "뒷부분"), "s", "예약 결과", createdAt = at(2))
        assertEquals(listOf("질문", "예약 결과", "답의 뒷부분"), bubbles.map { it.text })
        // 이어지는 글 없이 다 쓴 답만 와도 같다.
        bubbles = finalizeBubble(stopWriting(bubbles, at(1)).sortedBy { it.createdAt }, "a", "답 전체", createdAt = at(3))
        assertEquals(listOf("q", "s", "a"), bubbles.ids())
    }

    /** 서버는 답을 쓰는 중에 연결한 앱에 여기까지의 글을 한 번 보내고 이어 보낸다. */
    @Test
    fun `다시 연결해 여기까지의 글을 받으면 앞의 글과 바꾸고 그 뒤를 잇는다`() {
        val asked = listOf(ChatBubble("q", true, "질문", createdAt = at(1)))
        val cut = stopWriting(applyDelta(asked, "a", "첫째. ", "task_a"), at(1))
        for (before in listOf(asked, cut)) {
            var bubbles = finalizeBubble(before, "a", "첫째. 둘째. ", taskId = "task_a")
            assertEquals(listOf("질문", "첫째. 둘째. "), bubbles.map { it.text })
            bubbles = applyDelta(bubbles, "a", "셋째.", "task_a")
            assertEquals(listOf("질문", "첫째. 둘째. 셋째."), bubbles.map { it.text })
            assertEquals("a", answerInProgress(bubbles))
        }
    }

    @Test
    fun `끊긴 사이 쌓인 글은 그동안 글을 보냈어도 건너뛰지 않는다`() {
        val mark = ReadMark()
        val read = listOf(ChatBubble("m1", true, "질문", createdAt = at(1)))
        mark.lose(read)
        assertEquals(null, mark.until)
        mark.catchUp(read, online = true)
        mark.lose(read)
        mark.lose(read + ChatBubble("m99", true, "끊긴 동안 보낸 글", createdAt = at(99)))
        assertEquals(at(1), mark.until)
        assertTrue(hasGap(mark.until, listOf(saved("m50", "assistant", 50), saved("m99", "user", 99))))

        // 읽는 사이 끊겼으면 그때까지만 읽은 것이다.
        mark.catchUp(read, online = false)
        assertFalse(mark.caughtUp)
        assertEquals(at(1), mark.until)
    }

    @Test
    fun `목록을 읽는 사이 온 승인을 늦은 목록이 지우지 않는다`() = runTest {
        var events = 0
        var reads = 0
        val listed = readSettled({ events }) {
            // 서버가 목록을 읽은 뒤, 그 목록이 닿기 전에 새 승인이 왔다.
            if (++reads == 1) emptyList<String>().also { events++ } else listOf("apr_1")
        }
        assertEquals(listOf("apr_1"), listed)
        assertEquals(2, reads)
    }

    @Test
    fun `빈 채팅과 아직 읽지 못한 채팅을 구분한다`() {
        fun text(loaded: Boolean = false, reading: Boolean = true, problem: HistoryProblem? = null, hasOlder: Boolean = false) =
            emptyChatText(loaded, reading, problem, hasOlder)
        assertEquals("지난 대화를 불러오는 중…", text())
        assertEquals("", text(reading = false))
        assertEquals("메시지를 입력해 대화를 시작하세요.", text(loaded = true))
        assertEquals(HistoryProblem.OldServer.explanation, text(problem = HistoryProblem.OldServer))
        // 최근 50개가 모두 툴 기록이면 빈 채팅이 아니다. 목록을 그려 앞의 글을 이어 읽는다.
        assertEquals(null, text(loaded = true, hasOlder = true))
    }

    @Test
    fun `날짜가 바뀌는 곳에만 이 기기 시간대로 날짜 줄을 넣는다`() {
        val bubbles = listOf(
            ChatBubble("m1", true, "밤", createdAt = Instant.parse("2026-12-26T14:59:00Z")),
            ChatBubble("m2", false, "자정", createdAt = Instant.parse("2026-12-26T15:00:00Z")),
            ChatBubble("m3", true, "아침", createdAt = Instant.parse("2026-12-26T23:00:00Z")),
            ChatBubble("u-1", true, "보내는 중"),
        )
        val rows = chatRows(bubbles, ZoneId.of("Asia/Seoul"), LocalDate.of(2026, 12, 27))
        assertEquals(
            listOf("12월 26일 토요일", "m1", "12월 27일 일요일", "m2", "m3", "u-1"),
            rows.map { if (it is ChatRow.Day) it.label else (it as ChatRow.Message).bubble.id },
        )
        assertEquals(rows.size, rows.map { it.key }.toSet().size)
        assertEquals("2025년 12월 31일 수요일", dayLabel(LocalDate.of(2025, 12, 31), LocalDate.of(2026, 1, 1)))
    }

    @Test
    fun `바로 앞의 글을 아직 읽지 않은 맡긴 일의 줄은 읽을 때까지 보이지 않는다`() {
        fun job(id: String, minute: Int) =
            ChatBubble(id, false, "", createdAt = at(minute), taskId = id, live = LiveAnswer(0, LivePhase.Working, job = id))
        fun shown(bubbles: List<ChatBubble>, after: String?, hasOlder: Boolean) =
            chatRows(bubbles, skippedAfter = after, hasOlder = hasOlder).mapNotNull { (it as? ChatRow.Message)?.bubble?.id }
        val old = listOf(job("j1", 1), ChatBubble("m2", true, "옛 글", createdAt = at(2)), job("j3", 3))
        val recent = listOf(job("j5", 5), ChatBubble("m6", true, "최근 글", createdAt = at(6)), job("j7", 7))
        assertEquals(listOf("j1", "m2", "j3", "j5", "m6", "j7"), shown(old + recent, after = null, hasOlder = false))
        assertEquals(listOf("m2", "j3", "j5", "m6", "j7"), shown(old + recent, after = null, hasOlder = true))
        assertEquals("빈 곳 뒤", listOf("j1", "m2", "m6", "j7"), shown(old + recent, after = "m2", hasOlder = false))
    }

    @Test
    fun `목록이 스스로 지키지 못하는 줄만 붙든다`() {
        val chat = VisibleRow("chat:m1", 40)
        val card = VisibleRow("approval:a", 500)
        assertEquals(null, rowToHold(emptyList(), scrolling = false))
        assertEquals(null, rowToHold(listOf(chat, VisibleRow("chat:m2", 90)), scrolling = false))
        assertEquals(chat, rowToHold(listOf(VisibleRow("older", -8), VisibleRow("day:m1", 20), chat), scrolling = true))
        assertEquals(card, rowToHold(listOf(chat, card), scrolling = false))
        assertEquals(null, rowToHold(listOf(chat, card), scrolling = true))
        assertEquals(null, rowToHold(listOf(card), scrolling = false))
    }

    @Test
    fun `대화 id 가 없는 이벤트는 이 채팅의 것이 아니다`() {
        assertFalse(isCurrentConversation("conv_main", null))
        assertFalse(isCurrentConversation(null, null))
    }

    @Test
    fun `옛 서버와 잠깐의 실패를 구분한다`() {
        for (status in listOf(404, 405)) {
            assertEquals(HistoryProblem.OldServer, historyProblem(RuntimeHttpException(status, ""), chatOpened = false))
        }
        assertEquals(HistoryProblem.Failed, historyProblem(RuntimeHttpException(404, ""), chatOpened = true))
        assertEquals(HistoryProblem.Failed, historyProblem(RuntimeHttpException(503, ""), chatOpened = false))
        assertEquals(HistoryProblem.Failed, historyProblem(IOException(), chatOpened = false))
    }
}
