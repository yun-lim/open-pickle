package com.openpickle.app.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.Handover
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.HandoverEventData
import com.openpickle.app.data.HandoverInput
import com.openpickle.app.data.HandoverReply
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.decodeFromJsonElement

private const val ENDED = "시간이 지났거나 이미 끝난 확인입니다."
private const val SIGN_IN = "서버 연결 인증을 확인하세요."
private const val NOT_OPENED = "직접 확인할 화면을 불러오지 못했습니다. 앱을 나갔다가 다시 열어 주세요."
private const val OPENS_NEXT = "이 화면을 닫으면 방금 누른 직접 확인이 열립니다."
private const val NOT_YET = "화면이 바뀌고 있습니다. 새 화면이 오면 다시 눌러 주세요."
private const val WAIT = "잠시 뒤 눌러 주세요."
private const val MOVED = "화면이 바뀌어 누르지 않았습니다. 다시 눌러 주세요."
private val eventJson = Json { ignoreUnknownKeys = true }

/** 사용자를 기다리는 브라우저 화면들과 지금 연 화면. 끝난 것은 [onStatus] 로 한 번만 알린다. */
@Stable
internal class BrowserHandovers(
    val client: HandoverClient,
    private val openedId: MutableState<String?>,
    val sessions: HandoverSessions,
    private val onStatus: (String) -> Unit,
    /** 직접 로그인하겠다고 해서 곧 화면을 넘길 태스크. 화면이 오기 전에 폰을 돌려도 남는다. */
    private val expected: MutableState<String?> = mutableStateOf(null),
) {
    constructor(client: HandoverClient, openedId: MutableState<String?>, onStatus: (String) -> Unit) :
        this(client, openedId, HandoverSessions.app, onStatus)

    var waiting by mutableStateOf(emptyList<Handover>())
        private set

    val opened: Handover? get() = waiting.firstOrNull { it.id == openedId.value }

    /** 연 화면이 아직 목록에 없다. 화면을 새로 만든 뒤 목록을 받기 전에 그렇다. */
    val opening: Boolean get() = openedId.value != null && opened == null

    /** 연 화면을 닫은 뒤에 열 것. */
    private var next: String? = null

    /** [taskId] 가 화면을 넘기면 카드를 누르지 않아도 연다. [direct] 가 아니면 그러기로 한 것을 잊는다. */
    fun openNext(taskId: String?, direct: Boolean = true) {
        if (direct) expected.value = taskId else if (expected.value == taskId) expected.value = null
        openExpected()
    }

    private fun openExpected() {
        val handover = waiting.firstOrNull { it.taskId != null && it.taskId == expected.value } ?: return
        expected.value = null
        open(handover.id)
    }

    /**
     * 알림에서 왔으면 아직 모르는 [id] 일 수 있다. 그때는 [sync] 로 확인되면 열린다.
     * 다른 화면이 열려 있으면 쓰던 글과 보내는 중인 입력을 잃지 않게, 그것을 닫은 뒤에 연다.
     */
    fun open(id: String) {
        val now = opened
        if (now == null || now.id == id) {
            openedId.value = id
        } else {
            next = id
            sessions.tell(now.id, OPENS_NEXT)
        }
    }

    fun close() {
        openedId.value = next
        next = null
    }

    /** 앱을 다시 열거나 다시 연결했을 때 놓친 것을 맞춘다. 확인하지 못하면 알던 것을 그대로 둔다. */
    suspend fun sync() {
        do {
            val known = waiting
            val listed = try {
                client.waiting()
            } catch (_: IOException) {
                if (openedId.value != null && opened == null) onStatus(NOT_OPENED)
                return
            }
            // 읽는 사이 이벤트로 바뀌었으면 늦은 목록으로 덮지 않고 다시 읽는다.
            val current = waiting === known
            if (current) {
                waiting = listed
                if (listed.none { it.id == next }) next = null
                openExpected()
                if (openedId.value != null && opened == null) {
                    close()
                    onStatus(ENDED)
                }
            }
        } while (!current)
    }

    /** `browser.handover.*` 이벤트의 data. */
    fun onEvent(data: JsonObject?) {
        val event = data?.let { runCatching { eventJson.decodeFromJsonElement<HandoverEventData>(it) }.getOrNull() }
        if (event != null) update(event.handover)
    }

    fun update(handover: Handover) {
        if (!handover.waiting) {
            return remove(
                handover.id,
                when (handover.status) {
                    "done" -> "끝났다고 알렸습니다. 비서가 이어서 합니다."
                    "canceled" -> "직접 확인을 그만두었습니다."
                    "expired" -> "직접 확인할 시간이 지났습니다."
                    else -> ENDED
                },
            )
        }
        waiting = if (waiting.any { it.id == handover.id }) {
            waiting.map { if (it.id == handover.id) handover else it }
        } else {
            waiting + handover
        }
        openExpected()
    }

    /** 서버가 끝났다고만 하고 어떻게 끝났는지는 알려 주지 않았다. */
    fun ended(id: String) = remove(id, ENDED)

    suspend fun cancel(handover: Handover) = when (val reply = client.finish(handover.id, done = false)) {
        is HandoverReply.Ok -> update(reply.value)
        HandoverReply.Ended -> ended(handover.id)
        HandoverReply.SignInRequired -> onStatus(SIGN_IN)
        else -> onStatus("그만둔다고 알리지 못했습니다. 다시 눌러 주세요.")
    }

    /** 연 화면이 끝날 때마다 카드와 안내를 맞춘다. */
    suspend fun listen() = sessions.collect(client) { end ->
        when {
            end.untold != null -> onStatus(end.untold)
            end.handover != null -> update(end.handover)
            else -> ended(end.id)
        }
    }

    private fun remove(id: String, text: String) {
        // 폰을 돌린 직후에는 열려 있던 것도 아직 목록에 없다.
        if (waiting.none { it.id == id } && openedId.value != id) return
        waiting = waiting.filter { it.id != id }
        if (next == id) next = null
        if (openedId.value == id) close()
        onStatus(text)
    }
}

@Composable
internal fun rememberBrowserHandovers(client: HandoverClient, onStatus: (String) -> Unit): BrowserHandovers {
    val opened = rememberSaveable { mutableStateOf<String?>(null) }
    val expected = rememberSaveable { mutableStateOf<String?>(null) }
    val handovers = remember(client) { BrowserHandovers(client, opened, HandoverSessions.app, onStatus, expected) }
    LaunchedEffect(handovers) { handovers.listen() }
    return handovers
}

/** 연 화면이 끝났다. 어떻게 끝났는지 모르면 [handover] 가 null 이다. [untold] 는 닫은 뒤 서버에 알리지 못한 까닭이다. */
internal class HandoverEnd(val id: String, val handover: Handover?, val untold: String?)

/**
 * 연 화면들. 채팅 화면이 아니라 앱에 하나만 둔다. "끝났어요"를 누르고 바로 닫거나 폰을 돌려도
 * 끝까지 알리고, 그 결과는 채팅 화면이 받아 갈 때까지 남긴다. 서버가 바뀌면 모두 버린다.
 */
@Stable
internal class HandoverSessions(private val scope: CoroutineScope) {
    private val live = mutableStateMapOf<String, HandoverSession>()
    private val ends = MutableStateFlow(emptyList<HandoverEnd>())
    private var server: ConnectionSettings? = null

    /** 닫은 뒤에도 알리는 중이면 그 화면을 다시 준다. */
    fun find(client: HandoverClient, id: String): HandoverSession = live[id].takeIf { client.settings == server }
        ?: HandoverSession(client, id, onUntold = { end(HandoverEnd(id, null, it)) }) { end(HandoverEnd(id, it, null)) }

    fun finishing(id: String): Boolean = live[id]?.finishing == true

    /** 연 화면의 위 줄에 알린다. */
    fun tell(id: String, text: String) {
        live[id]?.notice = text
    }

    fun show(session: HandoverSession) {
        use(session.client)
        live[session.id] = session
        session.show(scope)
    }

    fun hide(session: HandoverSession) {
        session.hide()
        if (!session.finishing) live.remove(session.id)
    }

    suspend fun collect(client: HandoverClient, take: (HandoverEnd) -> Unit) {
        use(client)
        ends.collect { all ->
            all.forEach(take)
            ends.update { it - all.toSet() }
        }
    }

    /** 주소나 토큰이 달라졌으면 이전 서버에 보내던 것을 멈추고 남은 안내를 비운다. */
    private fun use(client: HandoverClient) {
        if (client.settings == server) return
        server = client.settings
        live.values.forEach(HandoverSession::stop)
        live.clear()
        ends.value = emptyList()
    }

    private fun end(end: HandoverEnd) {
        live.remove(end.id)?.stop()
        ends.update { it + end }
    }

    companion object {
        val app by lazy { HandoverSessions(MainScope()) }
    }
}

/**
 * 서버가 보낸 화면. [after] 는 이 그림을 청하기 전에 끝난 입력의 수다.
 * [site] 는 그림에 나온 페이지의 호스트이고, [screen] 은 그 페이지의 번호다. 서버가 알려 주지 않으면 null 이다.
 */
internal class Frame(val jpeg: ByteArray, val site: String?, val after: Int, val screen: String? = null)

/**
 * 연 화면 하나. [watch] 가 화면을 계속 받고 [work] 가 입력을 누른 순서대로 하나씩 보낸다.
 * [onEnd] 는 끝난 것을 알린다. 어떻게 끝났는지 모르면 null 이다. [onUntold] 는 닫은 뒤 끝내기를 알리지 못한 까닭이다.
 */
@Stable
internal class HandoverSession(
    val client: HandoverClient,
    val id: String,
    private val onUntold: (String) -> Unit = {},
    private val onEnd: (Handover?) -> Unit,
) {
    /** 마지막으로 받은 화면. */
    var frame by mutableStateOf<Frame?>(null)
        private set

    /** 화면을 받지 못하는 이유. 보이는 화면이 지금 것이 아니므로 입력도 막는다. */
    var problem by mutableStateOf<String?>(null)
        private set

    /** 마지막 입력을 하지 못한 이유. */
    var notice by mutableStateOf<String?>(null)

    /** 막 뜬 창이거나 방금 답한 창 뒤의 화면이라, 눌러도 서버가 아직 받지 않는다. */
    private var holding by mutableStateOf(false)

    /** 지금 할 수 없는 이유 가운데 사용자에게 보일 것. */
    val trouble: String? get() = problem ?: notice ?: WAIT.takeIf { holding }
    var finishing by mutableStateOf(false)
        private set
    val ready: Boolean get() = frame != null && problem == null && !finishing

    private val refresh = Channel<Unit>(Channel.CONFLATED)
    private val steps = Channel<Step>(Channel.UNLIMITED)
    private var sent = 0
    private var settled = 0
    private var work: Job? = null
    private var shown = false
    private var done = false

    private class Step(val failed: String, val input: Boolean, val run: suspend () -> HandoverReply<Any>)

    private val givingUp: Boolean get() = finishing && !done

    /** 다시 보일 때는 하던 [work] 를 이어 간다. */
    fun show(scope: CoroutineScope) {
        shown = true
        if (work == null) work = scope.launch { work() }
    }

    /** 끝내기를 알리는 중이면 마저 알린다. 아니면 남은 입력을 버린다. */
    fun hide() {
        shown = false
        if (!finishing) stop()
    }

    fun stop() {
        work?.cancel()
    }

    /** 보낸 입력이 모두 끝난 뒤에 청한 그림인가. */
    fun isCurrent(frame: Frame?) = frame != null && frame.after == sent

    /**
     * 지금 보낼 수 없으면 false 다. 누르기와 끌기는 손을 댈 때 보던 그림 [seen] 에 앞의 입력이 모두 담겼을 때만
     * 보낸다. 아니면 다음 페이지의 같은 자리에 있는 것을 누르게 된다.
     */
    fun send(input: HandoverInput, seen: Frame? = frame): Boolean {
        if (!ready) return false
        // 누르기는 보내야 서버가 연달아 누르는 것을 안다. 글과 키는 보내면 버려지므로 쓴 것을 남긴다.
        if (holding && (input is HandoverInput.Text || input is HandoverInput.Key)) return false
        if ((input is HandoverInput.Tap || input is HandoverInput.Drag) && !isCurrent(seen)) {
            notice = NOT_YET
            return false
        }
        notice = null
        sent++
        return steps.trySend(
            Step("전달됐는지 확인하지 못했습니다. 화면을 보고 이어서 해 주세요.", input = true) {
                client.send(id, input, seen?.screen)
            },
        ).isSuccess
    }

    /** 끝났으면 앞서 보낸 입력이 모두 전달된 뒤에 알린다. 그만두면 아직 보내지 않은 입력은 버린다. */
    fun finish(done: Boolean) {
        if (finishing) return
        finishing = true
        this.done = done
        notice = null
        if (!done) dropWaiting()
        sent++
        steps.trySend(Step("알리지 못했습니다. 다시 눌러 주세요.", input = false) { tell(done) })
    }

    /** 끝내기는 여러 번 알려도 된다. 연결이 잠깐 끊긴 것이면 다시 알린다. */
    private suspend fun tell(done: Boolean): HandoverReply<Handover> {
        repeat(TELL_RETRIES) {
            val reply = client.finish(id, done)
            if (reply != HandoverReply.Unconfirmed) return reply
            delay(TELL_AGAIN_MILLIS)
        }
        return client.finish(id, done)
    }

    private fun dropWaiting() {
        while (steps.tryReceive().isSuccess) settled++
    }

    /** 화면을 계속 받는다. 멈추면 보이는 화면이 낡으므로, 다시 불러 새 화면이 올 때까지 입력을 막는다. */
    suspend fun watch() = try {
        refreshForever()
    } catch (e: CancellationException) {
        problem = "새 화면을 받고 있습니다…"
        throw e
    }

    private suspend fun refreshForever() {
        while (true) {
            var pause = REFRESH_MILLIS
            val after = settled
            when (val reply = screen()) {
                is HandoverReply.Ok -> {
                    val next = Frame(reply.value, reply.site, after, reply.screen)
                    frame = next
                    problem = null
                    if (notice == NOT_YET && isCurrent(next)) notice = null
                    // 눌러도 되는 때가 더 이르면 그때 새 화면을 받아 안내를 지운다.
                    holding = reply.waitMillis > 0
                    if (holding) pause = minOf(pause, reply.waitMillis)
                }
                // 끝났다고 알리는 중이면 그 답이 어떻게 끝났는지 말해 준다.
                HandoverReply.Ended -> if (!finishing) return onEnd(null)
                HandoverReply.InsecureConnection -> return
                HandoverReply.SignInRequired -> problem = SIGN_IN
                else -> problem = "화면을 받지 못했습니다. 다시 시도하고 있습니다."
            }
            withTimeoutOrNull(pause) { refresh.receive() }
        }
    }

    private suspend fun screen(): HandoverReply<ByteArray> = coroutineScope {
        val late = launch {
            delay(LATE_MILLIS)
            problem = "화면이 늦게 오고 있습니다. 새 화면이 올 때까지 기다려 주세요."
        }
        client.screen(id).also { late.cancel() }
    }

    suspend fun work() {
        for (step in steps) {
            val reply = if (givingUp && step.input) null else step.run()
            settled++
            refresh.trySend(Unit)
            // 그만두면 보내던 입력이 실패했어도 그만둔다고 알린다.
            if (reply == null || givingUp && step.input) continue
            if (reply is HandoverReply.Ok) {
                (reply.value as? Handover)?.let(onEnd)
                continue
            }
            // 하나가 빠지면 그 뒤의 입력은 엉뚱한 곳에 들어갈 수 있다.
            dropWaiting()
            val untold = finishing && !shown
            finishing = false
            when (reply) {
                HandoverReply.Ended -> onEnd(null)
                HandoverReply.SignInRequired -> notice = SIGN_IN
                HandoverReply.Moved -> notice = MOVED
                HandoverReply.Rejected -> notice = "지금 화면에서는 할 수 없습니다."
                else -> notice = step.failed
            }
            if (untold && reply != HandoverReply.Ended) onUntold(untoldText(reply))
        }
    }

    private fun untoldText(reply: HandoverReply<Any>): String {
        val what = if (done) "끝났다고 알리지 못했습니다." else "그만둔다고 알리지 못했습니다."
        val next = when {
            reply == HandoverReply.SignInRequired -> SIGN_IN
            done -> "'직접 하기'를 눌러 화면을 보고 다시 알려 주세요."
            else -> "다시 눌러 주세요."
        }
        return "$what $next"
    }

    private companion object {
        const val TELL_RETRIES = 2
        const val TELL_AGAIN_MILLIS = 2_000L
        const val REFRESH_MILLIS = 1_000L
        const val LATE_MILLIS = 4_000L
    }
}
