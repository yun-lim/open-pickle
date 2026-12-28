package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.ChatMessageDto
import com.openpickle.app.data.RuntimeApiClient.TaskDto
import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** 보내자마자 생기는 비서의 말풍선이 답이 되거나 없어지기까지. */
class LiveAnswerTest {
    private fun at(minute: Int): Instant = Instant.parse("2026-12-27T01:00:00Z").plusSeconds(minute * 60L)

    private fun saved(id: String, role: String, minute: Int, task: String? = null) = ChatMessageDto(
        id = id, conversationId = "c", role = role, text = id, taskId = task, createdAt = at(minute).toString(),
    )

    private fun question(id: String, minute: Int) = ChatBubble(id, true, id, createdAt = at(minute))

    private fun error(task: String?, text: String, minute: Int = 9) =
        ChatBubble("err", false, text, isError = true, createdAt = at(minute), taskId = task)

    private fun List<ChatBubble>.ids() = map { it.id }

    private fun List<ChatBubble>.live() = mapNotNull { it.live }

    /** 질문 하나를 보내고 접수된 채팅. */
    private fun asked(sent: String = "u-1", task: String = "t1", before: List<ChatBubble> = emptyList(), minute: Int = 1) =
        bindLive(
            confirmSent(startLive(addBubble(before, ChatBubble(sent, true, sent)), sent, 0), sent, "q-$task", at(minute)),
            sent, task, 0, ended = false,
        )

    @Test
    fun `보내자마자 말풍선이 생기고 답이 그 자리를 이어받는다`() {
        val sent = startLive(listOf(ChatBubble("u-1", true, "질문")), "u-1", 0)
        val row = sent.last().rowKey
        assertTrue(sent.last().preparing)
        var bubbles = updateLive(bindLive(sent, "u-1", "t1", 0, ended = false), "t1", 5) { it.start("웹 검색") }
        assertEquals("웹 검색", bubbles.last().live?.doing)
        bubbles = applyDelta(bubbles, "a1", "찾아", "t1")
        assertEquals(listOf("u-1", "a1"), bubbles.ids())
        assertEquals(row, bubbles.last().rowKey)
        assertEquals(listOf("웹 검색"), bubbles.last().live?.done)
        bubbles = finalizeBubble(applyDelta(bubbles, "a1", "봤어요", "t1"), "a1", "찾아봤어요", createdAt = at(2), taskId = "t1")
        assertEquals("찾아봤어요", bubbles.last().text)
        assertEquals(row, bubbles.last().rowKey)
        assertNull(bubbles.last().live)
        // 서버에서 다시 읽어도 같은 줄이라 읽던 자리가 움직이지 않는다.
        bubbles = confirmSent(bubbles, "u-1", "q1", at(1))
        val read = mergeServerHistory(bubbles, listOf(saved("q1", "user", 1, "t1"), saved("a1", "assistant", 2, "t1"))).bubbles
        assertEquals(listOf("q1", "a1"), read.ids())
        assertEquals(row, read.last().rowKey)
    }

    @Test
    fun `답을 쓰다가 도구를 쓰면 쓴 글을 두고 그 아래에서 알린다`() {
        var bubbles = applyDelta(asked(), "a1", "찾아볼게요.", "t1")
        assertTrue(bubbles.last().live!!.typing)
        bubbles = updateLive(bubbles, "t1", 0) { it.start("웹 검색") }
        assertEquals("찾아볼게요.", bubbles.last().text)
        assertEquals(LiveAnswer(0, doing = "웹 검색"), bubbles.last().live)
        bubbles = updateLive(bubbles, "t1", 0) { it.start("웹페이지 읽기 · example.com") }
        assertEquals(listOf("웹 검색"), bubbles.last().live?.done)
        bubbles = finalizeBubble(bubbles, "a1", "고쳐 쓴 답", taskId = "t1")
        assertEquals(listOf("웹 검색", "웹페이지 읽기 · example.com"), bubbles.last().live?.done)
        assertTrue(bubbles.last().live!!.typing)
    }

    @Test
    fun `다시 연결할 때마다 같은 일을 또 들어도 한 일로 세지 않는다`() {
        val first = LiveAnswer(0).start("웹 검색", 2).start("웹페이지 읽기", 4)
        assertEquals(listOf("웹 검색") to "웹페이지 읽기", first.done to first.doing)
        val back = generateSequence(first) { it.settle().type().start("웹페이지 읽기", 4) }.take(4).toList()
        assertEquals("끊겼다 이어질 때마다", List(4) { first }, back)
        assertEquals("끊기지 않고 또 들음", first, first.start("웹페이지 읽기", 4))
        assertEquals("같은 툴을 또 시작함", listOf("웹 검색", "웹페이지 읽기"), first.start("웹페이지 읽기", 5).done)
        assertEquals("서버가 다시 켜져 번호를 새로 셈", listOf("웹 검색", "웹페이지 읽기"), first.settle().start("지도 보기", 4).done)
    }

    @Test
    fun `번호가 없는 맡긴 일과 옛 서버는 들을 때마다 새로 시작한 일로 본다`() {
        val live = LiveAnswer(0).start("웹 검색").start("웹 검색")
        assertEquals(listOf("웹 검색") to "웹 검색", live.done to live.doing)
        assertEquals(listOf("웹 검색", "웹 검색"), live.settle().start("웹 검색").done)
    }

    @Test
    fun `잇달아 보낸 질문은 태스크마다 말풍선이 하나씩이고 서로의 답을 가져가지 않는다`() {
        var bubbles = asked("u-2", "t2", asked(), 2)
        assertEquals(listOf("q-t1", "q-t2", "live-u-1", "live-u-2"), bubbles.ids())
        repeat(2) { bubbles = updateLive(bubbles, "t2", 0) { it.start("날씨 조회") } }
        assertEquals(listOf(null, "날씨 조회"), bubbles.live().map { it.doing })
        bubbles = applyDelta(bubbles, "a1", "답 1", "t1")
        assertEquals(listOf("q-t1", "q-t2", "a1", "live-u-2"), bubbles.ids())
        bubbles = finalizeBubble(bubbles, "a1", "답 1", createdAt = at(3), taskId = "t1")
        assertEquals(listOf("q-t1", "q-t2", "a1", "live-u-2"), bubbles.ids())
        // 하던 답에 합쳐진 말은 답 없이 끝난다.
        assertEquals(listOf("q-t1", "q-t2", "a1"), dropLive(bubbles, "t2").ids())
        // 뒤에서 끝난 일의 결과는 기다리던 말풍선을 가져가지 않는다.
        val job = finalizeBubble(bubbles, "s", "예약 결과", createdAt = at(4), taskId = "job")
        assertEquals(listOf("q-t1", "q-t2", "a1", "s", "live-u-2"), job.ids())
    }

    @Test
    fun `응답보다 이벤트가 먼저 와도 말풍선은 하나다`() {
        val sent = startLive(listOf(ChatBubble("u-1", true, "질문")), "u-1", 0)
        val early = updateLive(sent, "t1", 9, sending = true) { it.start("웹 검색") }
        assertEquals(early, bindLive(early, "u-1", "t1", 9, ended = false))
        // 답까지 먼저 왔다.
        val answered = finalizeBubble(early, "a1", "답", createdAt = at(2), taskId = "t1")
        assertEquals(answered, bindLive(answered, "u-1", "t1", 9, ended = true))
        // 답 없이 먼저 끝났다.
        assertEquals(listOf("u-1"), bindLive(dropLive(early, "t1"), "u-1", "t1", 9, ended = true).ids())
        // 하던 답에 합쳐진 것을 다시 읽은 글에서 먼저 알았다.
        val merged = sent.map { if (it.fromUser) it.copy(id = "q1", taskId = "t1", answeredBy = "t0") else it }
        assertEquals(listOf("q1"), bindLive(merged, "u-1", "t1", 9, ended = false).ids())
        // 같은 때 다른 기기에서 보낸 글의 태스크를 내 것으로 봤어도 내 말풍선이 따로 생긴다.
        val both = bindLive(updateLive(sent, "other", 9, sending = true) { it }, "u-1", "t1", 9, ended = false)
        assertEquals(listOf(null, "other", "t1"), both.map { it.taskId })
        assertEquals(both.size, both.map { it.rowKey }.toSet().size)
    }

    @Test
    fun `접수되지 않은 글의 말풍선은 없어지고 접수된 것은 남는다`() {
        val sent = startLive(listOf(ChatBubble("u-1", true, "질문")), "u-1", 0)
        assertEquals(listOf("u-1"), cancelLive(sent, "u-1").ids())
        val landed = updateLive(sent, "t1", 0, sending = true) { it }
        assertEquals(landed, cancelLive(landed, "u-1"))
    }

    @Test
    fun `승인을 기다렸다가 이어서 하고 한 일은 남는다`() {
        var bubbles = updateLive(asked(), "t1", 0) { it.start("웹 검색") }
        bubbles = updateLive(bubbles, "t1", 0) { it.enter(LivePhase.Approval) }
        assertEquals(LiveAnswer(0, LivePhase.Approval, done = listOf("웹 검색")), bubbles.last().live)
        bubbles = updateLive(bubbles, "t1", 0) { it.enter(LivePhase.Working) }
        assertEquals(LiveAnswer(0, done = listOf("웹 검색")), bubbles.last().live)
        // 도는 중이라는 알림이 다시 와도 하던 일은 그대로다.
        bubbles = updateLive(bubbles, "t1", 0) { it.start("메일 보내기") }
        assertEquals(bubbles, updateLive(bubbles, "t1", 0) { it.enter(LivePhase.Working) })
    }

    @Test
    fun `실패는 기다리던 자리에서 한 번만 알리고 쓰던 글은 남긴다`() {
        val waiting = asked("u-2", "t2", asked(), 2)
        val row = waiting[2].rowKey
        val failed = failLive(waiting, error("t1", "[오류] 까닭"))
        assertEquals(listOf("[오류] 까닭"), failed.filter { it.rowKey == row }.map { it.text })
        assertEquals(1, failed.live().size)
        assertEquals(failed, failLive(failed, error("t1", "[오류] 까닭")))

        val writing = failLive(applyDelta(asked(), "a1", "쓰던 글", "t1"), error("t1", "[오류] 까닭"))
        assertEquals(listOf("q-t1", "a1", "err"), writing.ids())
        assertTrue(writing.live().isEmpty())
        // 태스크를 모르는 오류는 맨 뒤의 저장된 글 다음에 둔다.
        assertEquals(listOf("q-t1", "err", "live-u-1"), failLive(asked(), error(null, "[오류] x")).ids())
    }

    @Test
    fun `답에 됐는지 모른다고 적혀 있으면 오류로 또 알리지 않는다`() {
        val told = finalizeBubble(asked(), "a1", "메일 보내기\n됐는지 확인하지 못했습니다. $UNSURE_SAID", createdAt = at(2), taskId = "t1")
        assertEquals(told, failLive(told, error("t1", "[오류] 까닭")))
        val other = finalizeBubble(asked(), "a1", "찾은 것", createdAt = at(2), taskId = "t1")
        assertEquals(listOf("q-t1", "a1", "err"), failLive(other, error("t1", "[오류] 까닭")).ids())
    }

    @Test
    fun `멈춘 말풍선은 그 자리에 남고 다음 질문이 그 뒤에 온다`() {
        val stopped = stopLive(updateLive(asked(), "t1", 0) { it.enter(LivePhase.Approval) }, "t1", at(2))
        assertEquals(LivePhase.Stopped, stopped.last().live?.phase)
        assertEquals(listOf("q-t1", "live-u-1", "q-t2", "live-u-2"), asked("u-2", "t2", stopped, 3).ids())
        assertTrue(unansweredTasks(stopped).isEmpty())
    }

    @Test
    fun `끊긴 사이 저장된 답은 기다리던 말풍선의 자리에 온다`() {
        val waiting = updateLive(asked(), "t1", 0) { it.start("웹 검색") }
        // 연결이 끊겨도 첫 글자를 기다리는 말풍선은 끝난 것으로 보지 않는다.
        assertEquals(waiting, stopWriting(waiting, at(1)))
        val read = mergeServerHistory(waiting, listOf(saved("q-t1", "user", 1, "t1"), saved("a1", "assistant", 2, "t1"))).bubbles
        assertEquals(listOf("q-t1", "a1"), read.ids())
        assertEquals(waiting.last().rowKey, read.last().rowKey)
        assertTrue(read.live().isEmpty())
        // 아직 답이 없으면 그대로 기다린다.
        assertEquals(listOf("q-t1", "live-u-1"), mergeServerHistory(waiting, listOf(saved("q-t1", "user", 1, "t1"))).bubbles.ids())
    }

    @Test
    fun `다시 연결되면 기다리던 태스크와 답이 없는 최근 질문을 서버에 묻는다`() {
        assertEquals(setOf("t1", "t2"), unansweredTasks(asked("u-2", "t2", asked(), 2)))
        val history = listOf(saved("q1", "user", 1, "t1"), saved("a1", "assistant", 2, "t1"), saved("q2", "user", 3, "t2"))
        assertEquals(setOf("t2"), unansweredTasks(mergeServerHistory(emptyList(), history).bubbles))
        assertTrue(unansweredTasks(mergeServerHistory(emptyList(), history.take(2)).bubbles).isEmpty())
        // 마지막 말이 하던 답에 합쳐졌으면 그 답의 태스크를 묻는다.
        val merged = listOf(saved("q1", "user", 1, "t1"), saved("q2", "user", 2, "t2").copy(answeredBy = "t1"))
        assertEquals(setOf("t1"), unansweredTasks(mergeServerHistory(emptyList(), merged).bubbles))
        // 나중 질문에 먼저 답했어도 앞의 질문을 함께 묻는다.
        val earlier = listOf(saved("q1", "user", 1, "t1"), saved("q2", "user", 2, "t2"), saved("a2", "assistant", 3, "t2"))
        assertEquals(setOf("t1"), unansweredTasks(mergeServerHistory(emptyList(), earlier).bubbles))
        // 전에 실패한 질문이 쌓여 있어도 최근 것부터 정한 만큼만 묻는다.
        val failed = List(9) { saved("q$it", "user", it, "t$it") }
        assertEquals((4..8).map { "t$it" }, unansweredTasks(mergeServerHistory(emptyList(), failed).bubbles).toList())
    }

    private fun job(id: String, status: String = "running", steps: List<String> = emptyList()) =
        TaskDto(id, kind = "background", status = status, title = "$id 비교", steps = steps)

    @Test
    fun `맡긴 일은 맡긴 자리에 하나씩 있고 대화를 이어 가도 움직이지 않는다`() {
        var bubbles = showJob(asked(task = "t1"), job("j1", "queued"), 0, at(2))
        bubbles = finalizeBubble(bubbles, "a1", "맡았습니다", createdAt = at(3), taskId = "t1")
        bubbles = showJob(bubbles, job("j2"), 0, at(4))
        bubbles = asked("u-2", "t2", bubbles, minute = 5)
        val order = listOf("q-t1", "live-j1", "a1", "live-j2", "q-t2", "live-u-2")
        assertEquals(order, bubbles.ids())
        assertEquals(listOf("j1 비교", "j2 비교"), bubbles.live().mapNotNull { it.job })
        // 상태가 바뀌거나, 다음 툴을 쓰거나, 서버의 글과 다시 합쳐도 그 자리다.
        bubbles = showJob(bubbles, job("j1"), 0, at(2))
        bubbles = updateLive(bubbles, "j1", 0) { it.start("웹 검색") }
        bubbles = mergeServerHistory(bubbles, listOf(saved("q-t1", "user", 1, "t1"), saved("a1", "assistant", 3, "t1"), saved("q-t2", "user", 5, "t2"))).bubbles
        assertEquals(order, bubbles.ids())
        assertEquals("웹 검색", bubbles[1].live?.doing)
        assertEquals("사이에 진행이 있어도 바로 이어진 답이다", emptyMap<String, Quote>(), quotes(bubbles))
        assertEquals("답을 기다리는 질문만 따로 묻는다", setOf("t2"), unansweredTasks(bubbles))
    }

    @Test
    fun `앞의 글을 불러와도 맡긴 일은 맡긴 자리에 있다`() {
        val latest = showJob(listOf(question("q5", 5)), job("j1"), 0, at(2))
        assertEquals(listOf("live-j1", "q5"), latest.ids())
        val read = prependHistory(latest, listOf(saved("q1", "user", 1), saved("a3", "assistant", 3)))
        assertEquals(listOf("q1", "live-j1", "a3", "q5"), read.ids())
    }

    @Test
    fun `맡긴 일이 끝나면 그 줄은 없어지고 결과는 새 줄로 맨 뒤에 온다`() {
        val running = asked("u-2", "t2", showJob(emptyList(), job("j1"), 0, at(1)), minute = 2)
        val told = finalizeBubble(running, "r1", "마쳤습니다", createdAt = at(3), taskId = "j1")
        assertEquals(listOf("q-t2", "r1", "live-u-2"), told.ids())
        // 줄을 이어받으면 그 줄을 보던 목록이 맨 뒤로 끌려간다.
        assertTrue(told.none { it.rowKey == running.first().rowKey })
        assertEquals(told, showJob(told, job("j1", "completed"), 0, at(1)))
        assertEquals("결과가 온 뒤에 늦게 들은 상태", told, showJob(told, job("j1"), 0, at(1)))
        for (end in listOf("canceled", "failed", "completed")) {
            assertEquals(listOf("q-t2", "live-u-2"), showJob(running, job("j1", end), 0, at(1)).ids())
        }
    }

    @Test
    fun `맡긴 일의 줄은 답으로 세지 않고 끊겼던 답이 이어져도 제자리에 있다`() {
        val bubbles = showJob(asked(task = "t1"), job("j1"), 0, at(2))
        assertTrue(bubbles.first { it.id == "live-j1" }.preparing)
        assertEquals("q-t1", sentAbove(bubbles, null, cards = true)?.id)
        val cut = stopWriting(applyDelta(bubbles, "a1", "쓰던", "t1"), at(1))
        assertEquals(listOf("q-t1", "live-j1", "a1"), applyDelta(cut, "a1", " 글", "t1").ids())
    }

    @Test
    fun `앱을 새로 열면 그때까지 한 일도 보이고 그 뒤에 들은 것은 지우지 않는다`() {
        val live = LiveAnswer(0)
        val read = live.catchUp(listOf("웹 검색", "웹페이지 읽기"))
        assertEquals(listOf("웹 검색") to "웹페이지 읽기", read.done to read.doing)
        assertEquals("다시 연결된 뒤에도 하던 일이 보인다", read, read.settle().catchUp(listOf("웹 검색", "웹페이지 읽기")))
        val later = read.start("표 만들기")
        assertEquals(later, later.catchUp(listOf("웹 검색", "웹페이지 읽기")))
        assertEquals("이벤트에는 한 일이 없다", read, read.catchUp(emptyList()))
        assertTrue(read.type().catchUp(listOf("웹 검색", "웹페이지 읽기", "표 만들기")).typing)
    }

    @Test
    fun `첫 글자를 기다리는 말풍선은 보낸 글을 가리는 답으로 세지 않는다`() {
        val writing = applyDelta(asked(), "a1", "긴 답", "t1")
        val answer = answerInProgress(writing)
        val next = asked("u-2", "t2", writing, 2)
        assertEquals("a1", answer)
        assertEquals("q-t2", sentAbove(next, answer, cards = false)?.id)
        assertNull(sentAbove(applyDelta(next, "a2", "답 2", "t2"), answer, cards = false))
        assertNull(answerInProgress(asked()))
        assertNull(sentAbove(asked(), null, cards = false))
        assertEquals("q-t1", sentAbove(asked(), null, cards = true)?.id)
    }

    @Test
    fun `말풍선에 보이는 글`() {
        val live = LiveAnswer(0)
        assertEquals("답을 준비하고 있습니다", liveText(live, LiveLink.Online))
        assertEquals("웹 검색", liveText(live.start("웹 검색"), LiveLink.Online))
        assertEquals("승인을 기다리고 있습니다.", liveText(live.enter(LivePhase.Approval), LiveLink.Online))
        assertEquals("서버에 연결하고 있습니다.", liveText(live.start("웹 검색"), LiveLink.Connecting))
        assertEquals("연결이 끊겨 진행 상황을 볼 수 없습니다.", liveText(live, LiveLink.Lost))
        assertEquals("하지 않고 멈췄습니다.", liveText(live.enter(LivePhase.Stopped), LiveLink.Lost))
        assertEquals(listOf("12초", "1분 5초", "1시간 2분"), listOf(12L, 65L, 3_725L).map(::elapsedText))
    }
}
