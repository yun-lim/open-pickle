package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.ChatDeltaData
import com.openpickle.app.data.RuntimeApiClient.ChatMessageDto
import com.openpickle.app.data.RuntimeApiClient.FileDto
import java.time.Instant
import java.time.ZoneId
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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
        val sheet = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        assertEquals("엑셀 · 1KB", fileLabel(FileDto("f", "a.xlsx", sheet, 10, "text")))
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

    @Test
    fun `conversation time label is empty without a timestamp`() {
        assertEquals("", conversationTimeLabel(0L))
        assertEquals(
            "12월 27일 10:42",
            conversationTimeLabel(Instant.parse("2026-12-27T01:42:00Z").toEpochMilli(), ZoneId.of("Asia/Seoul")),
        )
    }
}
