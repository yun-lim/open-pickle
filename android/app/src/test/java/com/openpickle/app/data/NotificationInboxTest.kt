package com.openpickle.app.data

import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import com.openpickle.app.data.RuntimeApiClient.OutboxNotificationDto
import com.openpickle.app.data.RuntimeApiClient.OutboxNotificationList
import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class NotificationInboxTest {
    private class State(override var cursor: String? = null, override var started: Boolean = true) : InboxState

    private val outbox = mutableListOf<OutboxNotificationDto>()
    private var approvals = listOf<ApprovalDto>()
    private val shown = mutableListOf<Notice>()

    private fun inbox(state: InboxState) = NotificationInbox(
        state,
        fetch = { sinceId, limit ->
            val from = sinceId?.let { id -> outbox.indexOfFirst { it.id == id } + 1 } ?: 0
            OutboxNotificationList(outbox.drop(from).take(limit))
        },
        pendingApprovals = { approvals },
    )

    private fun answer(id: String) = OutboxNotificationDto(
        id, title = "답변이 왔어요", body = "본문 $id", payload = JsonObject(mapOf("conversation_id" to JsonPrimitive("conv_$id"))),
    )

    private fun approval(id: String, status: String = "pending") = ApprovalDto(
        id, "task", "mail", "메일 발송", "high", status = status, expiresAt = "2026-12-27T12:05:00+09:00",
    )

    @Test
    fun `turning notifications on does not replay the past`() = runTest {
        repeat(NotificationInbox.PAGE_SIZE + 3) { outbox += answer("$it") }
        val state = State(started = false)
        inbox(state).sync(shown::add)
        assertTrue(shown.isEmpty())
        outbox += answer("new")
        inbox(state).sync(shown::add)
        assertEquals(listOf("본문 new"), shown.map { it.text })
    }

    @Test
    fun `the first notification after an empty start is shown`() = runTest {
        val state = State(started = false)
        inbox(state).sync(shown::add)
        assertNull(state.cursor)
        outbox += answer("first")
        inbox(state).sync(shown::add)
        assertEquals(listOf("conv_first"), shown.map { it.conversationId })
    }

    @Test
    fun `everything missed while offline is shown once`() = runTest {
        val state = State()
        repeat(NotificationInbox.PAGE_SIZE * 2) { outbox += answer("$it") }
        inbox(state).sync(shown::add)
        inbox(state).sync(shown::add)
        assertEquals(outbox.map { it.id }, shown.map { it.id })
    }

    @Test
    fun `only approvals that can still be decided are shown`() = runTest {
        outbox += OutboxNotificationDto("1", title = "승인이 필요해요", body = "메일 발송", approvalId = "open")
        outbox += OutboxNotificationDto("2", title = "승인이 필요해요", approvalId = "expired")
        approvals = listOf(approval("open"), approval("expired", status = "expired"))
        inbox(State()).sync(shown::add)
        assertEquals(
            listOf(
                Notice(
                    "1", NoticeKind.Approval, "승인이 필요해요", "메일 발송",
                    approvalId = "open", expiresAt = Instant.parse("2026-12-27T03:05:00Z"),
                ),
            ),
            shown,
        )
    }

    @Test
    fun `a schedule result is a reminder named after the schedule`() = runTest {
        val payload = JsonObject(mapOf("schedule_id" to JsonPrimitive("sch"), "conversation_id" to JsonPrimitive("conv")))
        outbox += OutboxNotificationDto("1", title = "스케줄 · 빨래", body = "꺼내세요", payload = payload)
        inbox(State()).sync(shown::add)
        assertEquals(listOf(Notice("1", NoticeKind.Reminder, "빨래", "꺼내세요", "conv")), shown)
    }

    @Test
    fun `only handovers that still wait are shown`() = runTest {
        fun handover(id: String) = OutboxNotificationDto(
            "n_$id", kind = "browser_handover", title = "직접 확인해 주세요", body = "example.com: 로그인",
            payload = JsonObject(mapOf("handover_id" to JsonPrimitive(id), "conversation_id" to JsonPrimitive("conv"))),
        )
        outbox += listOf(handover("over"), handover("open"))
        NotificationInbox(
            State(),
            fetch = { _, _ -> OutboxNotificationList(outbox) },
            pendingApprovals = { emptyList() },
            waitingHandovers = {
                listOf(Handover("open", "example.com", "로그인", "waiting", 420, 800, "2026-12-27T12:10:00+09:00"))
            },
        ).sync(shown::add)
        assertEquals(
            listOf(
                Notice(
                    "n_open", NoticeKind.Handover, "직접 확인해 주세요", "example.com: 로그인",
                    expiresAt = Instant.parse("2026-12-27T03:10:00Z"), handoverId = "open",
                ),
            ),
            shown,
        )
    }

    @Test
    fun `아직 기다리는 로그인 카드만 알린다`() = runTest {
        fun login(id: String) = OutboxNotificationDto(
            "n_$id", kind = "vault_login", title = "로그인이 필요해요", body = "example.com",
            payload = JsonObject(mapOf("login_id" to JsonPrimitive(id), "conversation_id" to JsonPrimitive("conv"))),
        )
        outbox += listOf(login("over"), login("open"))
        NotificationInbox(
            State(),
            fetch = { _, _ -> OutboxNotificationList(outbox) },
            pendingApprovals = { emptyList() },
            waitingLogins = {
                listOf(LoginRequest("open", "example.com", "www.example.com", "waiting", "2026-12-27T12:10:00+09:00"))
            },
        ).sync(shown::add)
        assertEquals(
            listOf(
                Notice(
                    "n_open", NoticeKind.Login, "로그인이 필요해요", "example.com",
                    expiresAt = Instant.parse("2026-12-27T03:10:00Z"), loginId = "open",
                ),
            ),
            shown,
        )
    }

    @Test
    fun `알림이 떠 있는 카드 가운데 이미 끝난 것을 고른다`() = runTest {
        approvals = listOf(approval("a1"), approval("a2", status = "approved"))
        val inbox = NotificationInbox(
            State(),
            fetch = { _, _ -> error("알림 목록은 읽지 않는다") },
            pendingApprovals = { approvals },
            waitingHandovers = { listOf(Handover("h1", "example.com", "로그인", "waiting", 420, 800, "2026-12-27T12:10:00+09:00")) },
            waitingLogins = { listOf(LoginRequest("l1", "example.com", "example.com", "waiting", "2026-12-27T12:10:00+09:00")) },
        )
        assertEquals(setOf("a2", "a3", "h2", "l2"), inbox.ended(setOf("a1", "a2", "a3", "h1", "h2", "l1", "l2")))
        assertEquals(emptySet<String>(), inbox.ended(setOf("h1")))
    }

    @Test
    fun `떠 있는 카드가 없으면 서버에 묻지 않고, 확인하지 못하면 끝났다고 보지 않는다`() = runTest {
        val offline = NotificationInbox(State(), { _, _ -> throw IOException() }, { throw IOException() })
        assertEquals(emptySet<String>(), offline.ended(emptySet()))
        assertTrue(runCatching { offline.ended(setOf("a1")) }.exceptionOrNull() is IOException)
    }

    @Test
    fun `알림은 채팅에서 답을 찾을 일의 id 를 갖는다`() = runTest {
        val payload = JsonObject(mapOf("schedule_id" to JsonPrimitive("sch"), "task_id" to JsonPrimitive("task_1")))
        outbox += OutboxNotificationDto("1", title = "스케줄 · 빨래", payload = payload)
        inbox(State()).sync(shown::add)
        assertEquals(listOf("task_1"), shown.map { it.taskId })
    }

    @Test
    fun `a failed check is repeated from the same place`() = runTest {
        outbox += OutboxNotificationDto("1", approvalId = "open")
        val state = State()
        var fail = true
        val flaky = NotificationInbox(
            state,
            fetch = { _, _ -> OutboxNotificationList(outbox) },
            pendingApprovals = { if (fail) throw IOException() else listOf(approval("open")) },
        )
        assertTrue(runCatching { flaky.sync(shown::add) }.exceptionOrNull() is IOException)
        assertNull(state.cursor)
        fail = false
        flaky.sync(shown::add)
        assertEquals(listOf("open"), shown.map { it.approvalId })
    }
}
