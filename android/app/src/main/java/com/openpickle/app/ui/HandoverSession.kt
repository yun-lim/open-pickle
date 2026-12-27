package com.openpickle.app.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import com.openpickle.app.data.Handover
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.HandoverEventData
import com.openpickle.app.data.HandoverInput
import com.openpickle.app.data.HandoverReply
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.decodeFromJsonElement

private const val ENDED = "시간이 지났거나 이미 끝난 확인입니다."
private const val SIGN_IN = "서버 연결 인증을 확인하세요."
private const val NOT_OPENED = "직접 확인할 화면을 불러오지 못했습니다. 앱을 나갔다가 다시 열어 주세요."
private const val NOT_YET = "화면이 바뀌고 있습니다. 새 화면이 오면 다시 눌러 주세요."
private val eventJson = Json { ignoreUnknownKeys = true }

/** 사용자를 기다리는 브라우저 화면들과 지금 연 화면. 끝난 것은 [onStatus] 로 한 번만 알린다. */
@Stable
internal class BrowserHandovers(
    val client: HandoverClient,
    private val openedId: MutableState<String?>,
    private val onStatus: (String) -> Unit,
) {
    var waiting by mutableStateOf(emptyList<Handover>())
        private set

    val opened: Handover? get() = waiting.firstOrNull { it.id == openedId.value }

    /** 알림에서 왔으면 아직 모르는 [id] 일 수 있다. 그때는 [sync] 로 확인되면 열린다. */
    fun open(id: String) {
        openedId.value = id
    }

    fun close() {
        openedId.value = null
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
    }

    /** 서버가 끝났다고만 하고 어떻게 끝났는지는 알려 주지 않았다. */
    fun ended(id: String) = remove(id, ENDED)

    suspend fun cancel(handover: Handover) = when (val reply = client.finish(handover.id, done = false)) {
        is HandoverReply.Ok -> update(reply.value)
        HandoverReply.Ended -> ended(handover.id)
        HandoverReply.SignInRequired -> onStatus(SIGN_IN)
        else -> onStatus("그만둔다고 알리지 못했습니다. 다시 눌러 주세요.")
    }

    private fun remove(id: String, text: String) {
        if (waiting.none { it.id == id }) return
        waiting = waiting.filter { it.id != id }
        if (openedId.value == id) close()
        onStatus(text)
    }
}

@Composable
internal fun rememberBrowserHandovers(client: HandoverClient, onStatus: (String) -> Unit): BrowserHandovers {
    val opened = rememberSaveable { mutableStateOf<String?>(null) }
    return remember(client) { BrowserHandovers(client, opened, onStatus) }
}

/**
 * 서버가 보낸 화면. [after] 는 이 그림을 청하기 전에 끝난 입력의 수다.
 * [site] 는 그림에 나온 페이지의 호스트이고, 서버가 알려 주지 않으면 null 이다.
 */
internal class Frame(val jpeg: ByteArray, val site: String?, val after: Int)

/**
 * 연 화면 하나. [watch] 가 화면을 계속 받고 [work] 가 입력을 누른 순서대로 하나씩 보낸다.
 * [onEnd] 는 끝난 것을 알린다. 어떻게 끝났는지 모르면 null 이다.
 */
@Stable
internal class HandoverSession(
    private val client: HandoverClient,
    private val id: String,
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
    var finishing by mutableStateOf(false)
        private set
    val ready: Boolean get() = frame != null && problem == null && !finishing

    private val refresh = Channel<Unit>(Channel.CONFLATED)
    private val steps = Channel<Step>(Channel.UNLIMITED)
    private var sent = 0
    private var settled = 0

    private class Step(val failed: String, val run: suspend () -> HandoverReply<Any>)

    /** 보낸 입력이 모두 끝난 뒤에 청한 그림인가. */
    fun isCurrent(frame: Frame?) = frame != null && frame.after == sent

    /**
     * 지금 보낼 수 없으면 false 다. 누르기와 끌기는 손을 댈 때 보던 그림 [seen] 에 앞의 입력이 모두 담겼을 때만
     * 보낸다. 아니면 다음 페이지의 같은 자리에 있는 것을 누르게 된다.
     */
    fun send(input: HandoverInput, seen: Frame? = frame): Boolean {
        if (!ready) return false
        if ((input is HandoverInput.Tap || input is HandoverInput.Drag) && !isCurrent(seen)) {
            notice = NOT_YET
            return false
        }
        notice = null
        sent++
        return steps.trySend(
            Step("전달됐는지 확인하지 못했습니다. 화면을 보고 이어서 해 주세요.") { client.send(id, input) },
        ).isSuccess
    }

    /** 앞서 보낸 입력이 모두 전달된 뒤에 알린다. */
    fun finish(done: Boolean) {
        if (finishing) return
        finishing = true
        notice = null
        sent++
        steps.trySend(Step("알리지 못했습니다. 다시 눌러 주세요.") { client.finish(id, done) })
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
            val after = settled
            when (val reply = screen()) {
                is HandoverReply.Ok -> {
                    val next = Frame(reply.value, reply.site, after)
                    frame = next
                    problem = null
                    if (notice == NOT_YET && isCurrent(next)) notice = null
                }
                // 끝났다고 알리는 중이면 그 답이 어떻게 끝났는지 말해 준다.
                HandoverReply.Ended -> if (!finishing) return onEnd(null)
                HandoverReply.InsecureConnection -> return
                HandoverReply.SignInRequired -> problem = SIGN_IN
                else -> problem = "화면을 받지 못했습니다. 다시 시도하고 있습니다."
            }
            withTimeoutOrNull(REFRESH_MILLIS) { refresh.receive() }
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
            val reply = step.run()
            settled++
            refresh.trySend(Unit)
            if (reply is HandoverReply.Ok) {
                (reply.value as? Handover)?.let(onEnd)
                continue
            }
            // 하나가 빠지면 그 뒤의 입력은 엉뚱한 곳에 들어갈 수 있다.
            while (steps.tryReceive().isSuccess) settled++
            finishing = false
            when (reply) {
                HandoverReply.Ended -> onEnd(null)
                HandoverReply.SignInRequired -> notice = SIGN_IN
                HandoverReply.Rejected -> notice = "지금 화면에서는 할 수 없습니다."
                else -> notice = step.failed
            }
        }
    }

    private companion object {
        const val REFRESH_MILLIS = 1_000L
        const val LATE_MILLIS = 4_000L
    }
}
