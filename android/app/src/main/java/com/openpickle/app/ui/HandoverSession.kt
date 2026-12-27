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
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.decodeFromJsonElement

private const val ENDED = "시간이 지났거나 이미 끝난 확인입니다."
private const val SIGN_IN = "서버 연결 인증을 확인하세요."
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
 * 연 화면 하나. [watch] 가 화면을 계속 받고 [work] 가 입력을 누른 순서대로 하나씩 보낸다.
 * [onEnd] 는 끝난 것을 알린다. 어떻게 끝났는지 모르면 null 이다.
 */
@Stable
internal class HandoverSession(
    private val client: HandoverClient,
    private val id: String,
    private val onEnd: (Handover?) -> Unit,
) {
    /** 마지막으로 받은 화면(JPEG). */
    var frame by mutableStateOf<ByteArray?>(null)
        private set

    /** 화면을 받지 못하는 이유. 보이는 화면이 지금 것이 아니므로 입력도 막는다. */
    var problem by mutableStateOf<String?>(null)
        private set

    /** 마지막 입력을 하지 못한 이유. */
    var notice by mutableStateOf<String?>(null)
        private set
    var finishing by mutableStateOf(false)
        private set
    val ready: Boolean get() = frame != null && problem == null && !finishing

    private val refresh = Channel<Unit>(Channel.CONFLATED)
    private val steps = Channel<Step>(Channel.UNLIMITED)

    private class Step(val failed: String, val run: suspend () -> HandoverReply<Any>)

    /** 지금 보낼 수 없으면 false 다. */
    fun send(input: HandoverInput): Boolean {
        if (!ready) return false
        notice = null
        return steps.trySend(
            Step("전달됐는지 확인하지 못했습니다. 화면을 보고 이어서 해 주세요.") { client.send(id, input) },
        ).isSuccess
    }

    /** 앞서 보낸 입력이 모두 전달된 뒤에 알린다. */
    fun finish(done: Boolean) {
        if (finishing) return
        finishing = true
        notice = null
        steps.trySend(Step("알리지 못했습니다. 다시 눌러 주세요.") { client.finish(id, done) })
    }

    suspend fun watch() {
        while (true) {
            when (val reply = client.screen(id)) {
                is HandoverReply.Ok -> {
                    frame = reply.value
                    problem = null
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

    suspend fun work() {
        for (step in steps) {
            val reply = step.run()
            refresh.trySend(Unit)
            if (reply is HandoverReply.Ok) {
                (reply.value as? Handover)?.let(onEnd)
                continue
            }
            // 하나가 빠지면 그 뒤의 입력은 엉뚱한 곳에 들어갈 수 있다.
            while (steps.tryReceive().isSuccess) Unit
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
    }
}
