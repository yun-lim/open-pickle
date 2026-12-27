package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.RuntimeApiClient.ApprovalDto
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import com.openpickle.app.data.RuntimeHttpException
import com.openpickle.app.data.oneShotRuntimePost
import java.time.Instant
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread
import kotlinx.coroutines.runBlocking
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class V1ChatPresentationTest {
    @Test fun `long reply retains content and exposes clearly labeled HTTP links`() {
        val longText = (1..160).joinToString("\n") { "- 설명 $it" }
        val spans = parseAssistantReply("## 요약\n**근거**\n$longText\n[문서](https://example.com/guide)\n(https://example.org/test).")
        val readable = spans.joinToString("") { it.text }
        assertTrue(readable.startsWith("요약\n근거\n• 설명 1"))
        assertTrue(readable.contains("• 설명 160"))
        assertTrue(readable.endsWith("문서 (example.com)\n(https://example.org/test)."))
        assertEquals(listOf("https://example.com/guide", "https://example.org/test"), spans.mapNotNull { it.url })
    }

    @Test fun `code, non web schemes, and credential URLs stay inert`() {
        val spans = parseAssistantReply("""
            [open](intent://test) [device](file:///test) [account](https://name:secret@example.com/)
            `https://example.com/inline`
            ```text
            https://example.org/fenced
            ```
        """.trimIndent())
        assertFalse(spans.any { it.url != null })
        assertEquals(2, spans.count { it.style == ReplyStyle.Code })
    }

    private fun ReplyBlock.Table.texts() = rows.map { row -> row.map { cell -> cell.joinToString("") { it.text } } }

    @Test fun `a table becomes rows and cells and keeps its links and bold text`() {
        val blocks = parseReplyBlocks("""
            비교했습니다.

            | 헬스장 | 월 요금 |
            |:---|---:|
            | **튼튼짐** | 55,000원 |
            | [바디랩](https://example.com/lab) | 60,000원<br>3개월부터 |

            ---
            튼튼짐이 쌉니다.
        """.trimIndent())
        assertEquals(4, blocks.size)
        assertEquals("비교했습니다.", (blocks[0] as ReplyBlock.Prose).spans.joinToString("") { it.text })
        val table = blocks[1] as ReplyBlock.Table
        assertEquals(
            listOf(listOf("헬스장", "월 요금"), listOf("튼튼짐", "55,000원"), listOf("바디랩 (example.com)", "60,000원\n3개월부터")),
            table.texts(),
        )
        assertEquals(ReplyStyle.Bold, table.rows[1][0].single().style)
        assertEquals("https://example.com/lab", table.rows[2][0].single().url)
        assertEquals(ReplyBlock.Rule, blocks[2])
        assertEquals("튼튼짐이 쌉니다.", (blocks[3] as ReplyBlock.Prose).spans.joinToString("") { it.text })
    }

    @Test fun `uneven table rows lose nothing`() {
        val table = parseReplyBlocks("날짜 | 할 일\n--- | ---\n월\\|화 | 수영 | 저녁\n수 |").single() as ReplyBlock.Table
        assertEquals(listOf(listOf("날짜", "할 일"), listOf("월|화", "수영 | 저녁"), listOf("수", "")), table.texts())
    }

    @Test fun `pipes and dashes outside a table stay as text`() {
        val code = "```\n| a | b |\n|---|---|\n---\n```"
        listOf("월 | 화 중에 고르세요", "| 항목 | 금액 |", "- 하나\n- 둘", code, "").forEach { text ->
            val blocks = parseReplyBlocks(text)
            assertTrue(text, blocks.all { it is ReplyBlock.Prose })
            assertEquals(
                parseAssistantReply(text).joinToString("") { it.text },
                blocks.joinToString("") { block -> (block as ReplyBlock.Prose).spans.joinToString("") { it.text } },
            )
        }
    }

    @Test fun `table columns keep words whole and scroll only when they must`() {
        assertEquals(listOf(120f, 240f), columnWidths(listOf(30f, 60f), listOf(50f, 100f), 360f))
        // 짧은 칸은 한 줄로 보이고, 긴 설명은 남은 너비에서 줄을 바꾼다.
        assertEquals(listOf(75f, 285f), columnWidths(listOf(50f, 70f), listOf(75f, 1500f), 360f))
        assertEquals(listOf(95f, 90f, 175f), columnWidths(listOf(80f, 90f, 60f), listOf(95f, 90f, 900f), 360f))
        // 낱말을 끊어야만 들어가는 표는 화면보다 넓다. 긴 주소 하나가 표를 끝없이 넓히지는 않는다.
        assertEquals(listOf(90f, 160f, 160f), columnWidths(listOf(70f, 130f, 700f), listOf(90f, 300f, 700f), 320f))
    }

    @Test fun `a notification shows a table without its drawing characters`() {
        assertEquals(
            "오늘 할 일\n\n시간 · 할 일 · 비고\n09:00 · 수영\n\n끝",
            replyPlainText("## 오늘 할 일\n| 시간 | 할 일 | 비고 |\n|---|---|---|\n| 09:00 | **수영** | |\n\n---\n끝"),
        )
    }

    @Test fun `expired or unreadable requests cannot be acted on`() {
        val now = Instant.parse("2026-12-26T09:00:00Z")
        val pending = ApprovalDto("a", "t", "demo", "Review", "medium", status = "pending", expiresAt = "2026-12-26T18:00:01+09:00")
        assertEquals(ApprovalAvailability.Actionable, approvalAvailability(pending, true, false, now))
        assertEquals(ApprovalAvailability.RefreshRequired, approvalAvailability(pending, false, false, now))
        assertEquals(ApprovalAvailability.Submitting, approvalAvailability(pending, true, true, now))
        assertEquals(ApprovalAvailability.Expired, approvalAvailability(pending, true, false, now.plusSeconds(1)))
        assertEquals(ApprovalAvailability.RefreshRequired, approvalAvailability(pending.copy(expiresAt = "?"), true, false, now))
        assertEquals(ApprovalAvailability.RefreshRequired, approvalAvailability(pending.copy(status = "approved"), true, false, now))
    }

    @Test fun `only explicit HTTP 409 expiry means the tool was not run`() {
        assertTrue(RuntimeHttpException(409, """{"error":{"code":"conflict","message":"승인 시간이 만료되어 실행하지 않았습니다"}}""").approvalExpired)
        assertTrue(RuntimeHttpException(409, """{"error":{"code":"approval_expired","message":"expired"}}""").approvalExpired)
        assertFalse(RuntimeHttpException(409, """{"error":{"code":"conflict","message":"Already decided"}}""").approvalExpired)
        assertTrue(RuntimeHttpException(409, """{"detail":"승인 시간이 만료되어 실행하지 않았습니다"}""").approvalExpired)
        assertTrue(RuntimeHttpException(409, """{"detail":{"code":"approval_expired"}}""").approvalExpired)
        assertFalse(RuntimeHttpException(409, """{"detail":"already decided"}""").approvalExpired)
        assertFalse(RuntimeHttpException(503, """{"detail":"approval_expired"}""").approvalExpired)
        assertFalse(RuntimeHttpException(409, "?").approvalExpired)
    }

    @Test fun `chat says rejected only for a matching pre-execution server error`() {
        assertTrue(RuntimeHttpException(401, """{"error":{"code":"unauthorized"}}""").chatExplicitlyRejected)
        assertTrue(RuntimeHttpException(422, """{"error":{"code":"validation_error"}}""").chatExplicitlyRejected)
        assertFalse(RuntimeHttpException(503, """{"error":{"code":"validation_error"}}""").chatExplicitlyRejected)
        assertFalse(RuntimeHttpException(401, "<html>gateway</html>").chatExplicitlyRejected)
    }

    @Test fun `a transient response does not replay chat or approval`() {
        val posts = AtomicInteger(0)
        ServerSocket(0, 10, InetAddress.getByName("127.0.0.1")).use { server ->
            val fixture = thread(name = "loopback-retry-fixture", isDaemon = true) {
                runCatching {
                    while (!server.isClosed) {
                        server.accept().use { call ->
                            call.soTimeout = 2_000
                            val request = call.getInputStream().bufferedReader(Charsets.US_ASCII)
                            if (request.readLine()?.startsWith("POST ") == true) posts.incrementAndGet()
                            var length = 0
                            while (true) {
                                val header = request.readLine().orEmpty()
                                if (header.isEmpty()) break
                                if (header.startsWith("Content-Length:", ignoreCase = true)) {
                                    length = header.substringAfter(':').trim().toInt()
                                }
                            }
                            repeat(length) { request.read() }
                            call.getOutputStream().write(
                                "HTTP/1.1 503 Service Unavailable\r\nRetry-After: 0\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                                    .toByteArray(Charsets.US_ASCII),
                            )
                        }
                    }
                }
            }
            try {
                val api = RuntimeApiClient("http://127.0.0.1:${server.localPort}", "fixture-token")
                val chat = assertThrows(IOException::class.java) { runBlocking { api.sendMessage("fixture") } }
                val approval = assertThrows(IOException::class.java) { runBlocking { api.decideApproval("fixture", "reject") } }
                assertTrue(chat.message.orEmpty().startsWith("HTTP 503"))
                assertTrue(approval.message.orEmpty().startsWith("HTTP 503"))
                assertEquals(2, posts.get())
            } finally {
                server.close()
                fixture.join(2_000)
            }
        }
    }

    @Test fun `ambiguous conflict checks only the target approval and never repeats the decision`() {
        val requests = mutableListOf<String>()
        ServerSocket(0, 10, InetAddress.getByName("127.0.0.1")).use { server ->
            val fixture = thread(name = "loopback-approval-state", isDaemon = true) {
                runCatching {
                    while (!server.isClosed) {
                        server.accept().use { call ->
                            call.soTimeout = 2_000
                            val reader = call.getInputStream().bufferedReader(Charsets.US_ASCII)
                            val line = reader.readLine().orEmpty()
                            synchronized(requests) { requests += line }
                            while (!reader.readLine().isNullOrEmpty()) Unit
                            val id = if (line.contains("fixture-expired")) "fixture-expired" else "fixture-other"
                            val status = if (id == "fixture-expired") "expired" else "approved"
                            val body = """{"id":"$id","task_id":"t","tool_name":"demo","summary":"fixture","risk":"high","status":"$status","expires_at":"2026-12-26T18:00:01+09:00"}"""
                            call.getOutputStream().write(
                                ("HTTP/1.1 200 OK\r\nContent-Length: ${body.length}\r\nConnection: close\r\n\r\n$body")
                                    .toByteArray(Charsets.US_ASCII),
                            )
                        }
                    }
                }
            }
            try {
                val api = RuntimeApiClient("http://127.0.0.1:${server.localPort}", "fixture-token")
                val conflict = RuntimeHttpException(409, """{"error":{"code":"conflict","message":"already decided"}}""")
                assertTrue(runBlocking { api.resolveApprovalExpiry("fixture-expired", conflict) })
                assertFalse(runBlocking { api.resolveApprovalExpiry("fixture-other", conflict) })
                assertFalse(runBlocking { api.resolveApprovalExpiry("fixture-expired", RuntimeHttpException(503, "")) })
                assertTrue(runBlocking { api.resolveApprovalExpiry("fixture-expired", RuntimeHttpException(409, """{"error":{"code":"approval_expired"}}""")) })
                assertEquals(listOf("GET /api/v1/approvals/fixture-expired HTTP/1.1", "GET /api/v1/approvals/fixture-other HTTP/1.1"),
                    synchronized(requests) { requests.toList() })
            } finally {
                server.close()
                fixture.join(2_000)
            }
        }
    }

    @Test fun `chat and decision POST helper marks request body as non-replayable`() {
        val body = oneShotRuntimePost("""{"decision":"approve"}""")
        val sink = Buffer()
        body.writeTo(sink)
        assertTrue(body.isOneShot())
        assertEquals("""{"decision":"approve"}""", sink.readUtf8())
    }
}
