package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.ChatMessageDto
import com.openpickle.app.data.RuntimeApiClient.FileDto
import com.openpickle.app.data.RuntimeApiClient.TaskDto
import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ReplyQuoteTest {
    private val saved = Instant.parse("2026-12-27T01:00:00Z")
    private fun asked(id: String, task: String, replyTo: String? = null, answeredBy: String? = null) =
        ChatBubble(id, true, "질문 $id", createdAt = saved, taskId = task, replyTo = replyTo, answeredBy = answeredBy)
    private fun answer(id: String, task: String) = ChatBubble(id, false, "답 $id", createdAt = saved, taskId = task)
    private fun quoted(vararg bubbles: ChatBubble) = quotes(bubbles.toList()).mapValues { it.value.id }

    @Test
    fun `바로 아래에 온 답에는 질문을 달지 않는다`() {
        assertEquals(emptyMap<String, String>(), quoted(asked("q1", "t1"), answer("a1", "t1"), asked("q2", "t2"), answer("a2", "t2")))
    }

    @Test
    fun `질문을 잇달아 보내면 답마다 제 질문을 단다`() {
        assertEquals(
            mapOf("a1" to "q1", "a2" to "q2"),
            quoted(asked("q1", "t1"), asked("q2", "t2"), answer("a1", "t1"), answer("a2", "t2")),
        )
        assertEquals("쓰는 중인 답에도 단다", mapOf("a1" to "q1"),
            quoted(asked("q1", "t1"), asked("q2", "t2"), answer("a1", "t1").copy(createdAt = null)))
    }

    @Test
    fun `예약 결과가 사이에 끼어도 질문을 달고, 예약 결과에는 달지 않는다`() {
        assertEquals(mapOf("a1" to "q1"), quoted(asked("q1", "t1"), answer("r1", "job"), answer("a1", "t1")))
    }

    @Test
    fun `같은 질문의 답이 여럿이거나 오류만 끼었으면 달지 않는다`() {
        val error = ChatBubble("err-1", false, "[오류] 끊겼습니다", isError = true, createdAt = saved)
        assertEquals(emptyMap<String, String>(), quoted(asked("q1", "t1"), answer("a1", "t1"), error, answer("a2", "t1")))
    }

    @Test
    fun `오류와 멈춤에도 어느 질문인지 달고, 첫 글자를 기다리는 말풍선에는 달지 않는다`() {
        val error = ChatBubble("err-1", false, "[오류] 끊겼습니다", isError = true, createdAt = saved, taskId = "t1")
        assertEquals(mapOf("err-1" to "q1", "a2" to "q2"), quoted(asked("q1", "t1"), asked("q2", "t2"), error, answer("a2", "t2")))
        val waiting = ChatBubble("live-1", false, "", taskId = "t1", live = LiveAnswer(0))
        assertEquals(emptyMap<String, String>(), quoted(asked("q1", "t1"), asked("q2", "t2"), waiting))
        val stopped = waiting.copy(createdAt = saved, live = LiveAnswer(0, LivePhase.Stopped))
        assertEquals(mapOf("live-1" to "q1"), quoted(asked("q1", "t1"), asked("q2", "t2"), stopped))
    }

    @Test
    fun `나중 말까지 합쳐 답했으면 달지 않는다`() {
        assertEquals(emptyMap<String, String>(), quoted(asked("q1", "t1"), asked("q2", "t2", answeredBy = "t1"), answer("a1", "t1")))
    }

    @Test
    fun `답장한 글에는 고른 글을 달고, 없는 글이면 달지 않는다`() {
        assertEquals(mapOf("q2" to "a1"), quoted(asked("q1", "t1"), answer("a1", "t1"), asked("q2", "t2", replyTo = "a1")))
        assertEquals(emptyMap<String, String>(), quoted(asked("q2", "t2", replyTo = "gone")))
    }

    @Test
    fun `인용은 첫 줄만 꾸밈 없이 보이고, 글이 없으면 파일 이름을 보인다`() {
        assertEquals("오늘 할 일", quoteOf(ChatBubble("a1", false, "\n## 오늘 할 일\n- **장보기**")).line)
        assertEquals("**별표** 그대로", quoteOf(ChatBubble("q1", true, "**별표** 그대로\n둘째 줄")).line)
        val photo = FileDto("file_1", "영수증.jpg", "image/jpeg")
        assertEquals("영수증.jpg", quoteOf(ChatBubble("q2", true, "", attachments = listOf(photo))).line)
    }

    @Test
    fun `서버에 저장된 글에만 답장할 수 있다`() {
        assertTrue(canReply(answer("a1", "t1")))
        assertFalse("쓰는 중", canReply(answer("a1", "t1").copy(createdAt = null)))
        assertFalse("보내지 못함", canReply(asked("u-1", "t1").copy(createdAt = null, deliveryIssue = ChatDeliveryIssue.Rejected)))
        assertFalse("오류", canReply(answer("err-1", "t1").copy(isError = true)))
        assertFalse("글 없이 멈춤", canReply(answer("live-1", "t1").copy(text = "", live = LiveAnswer(0, LivePhase.Stopped))))
    }

    @Test
    fun `합쳐진 말의 일은 따로 답이 없이 끝난다`() {
        val bubbles = listOf(asked("q1", "t1"), asked("q2", "t2"), answer("a1", "t1"))
        assertTrue(endedWithoutAnswer(bubbles, TaskDto("t2", status = "completed")))
        assertFalse("아직 도는 중", endedWithoutAnswer(bubbles, TaskDto("t2", status = "running")))
        assertFalse("답이 있음", endedWithoutAnswer(bubbles, TaskDto("t1", status = "completed")))
        assertTrue("받다 만 글은 답이 아님", endedWithoutAnswer(bubbles + answer("a2", "t2").copy(createdAt = null), TaskDto("t2", status = "completed")))
        val told = listOf(asked("q1", "t1"), asked("q2", "t2", answeredBy = "t1"))
        assertFalse("합쳐졌다고 이미 들음", endedWithoutAnswer(told, TaskDto("t2", status = "completed")))
    }

    @Test
    fun `보낸 글이 접수되면 태스크와 답장한 글을 지닌다`() {
        val local = newBubble("u-1", "그거 내일로", emptyList(), emptyList(), replyTo = "a1")
        val sent = confirmSent(listOf(local), "u-1", "q2", saved, "t2").single()
        assertEquals(listOf("q2", "t2", "a1"), listOf(sent.id, sent.taskId, sent.replyTo))
    }

    @Test
    fun `서버 기록의 답장과 합쳐진 답을 읽는다`() {
        val merged = ChatMessageDto("q2", "c", "user", "그리고 우산도", taskId = "t2", replyTo = "a0", answeredBy = "t1")
        val received = answer("a2", "t2").copy(createdAt = null)
        val bubble = mergeServerHistory(listOf(received), listOf(merged)).bubbles.single()
        assertEquals("받던 글은 버린다", "q2", bubble.id)
        assertEquals("a0" to "t1", bubble.replyTo to bubble.answeredBy)
    }
}
