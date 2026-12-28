package com.openpickle.app.data

import java.io.IOException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.flow

internal sealed interface ChatConnectionEvent {
    data object Connecting : ChatConnectionEvent
    data class Message(val event: RuntimeApiClient.WsEvent) : ChatConnectionEvent
    data class Retrying(val delayMillis: Long) : ChatConnectionEvent
    data object Unavailable : ChatConnectionEvent
}

internal class ChatReconnectStopped : IOException()

internal fun chatRetryDelayMillis(attempt: Int): Long =
    (1_000L shl attempt.coerceIn(0, 5)).coerceAtMost(30_000L)

/** Reconnects only the read stream and never repeats a chat message or approval decision. */
internal fun reconnectChat(
    connect: () -> Flow<RuntimeApiClient.WsEvent>,
    monotonicMillis: () -> Long = { System.nanoTime() / 1_000_000L },
): Flow<ChatConnectionEvent> = flow {
    var attempt = 0
    while (true) {
        emit(ChatConnectionEvent.Connecting)
        var failure: IOException? = null
        var readyAt: Long? = null
        connect().catch { error ->
            // Catch only upstream connection failures, never cancellation or UI errors.
            if (error !is IOException) throw error
            failure = error
        }.collect { event ->
            if (event.type == "session.ready" && readyAt == null) readyAt = monotonicMillis()
            emit(ChatConnectionEvent.Message(event))
        }
        if (failure is ChatReconnectStopped) {
            emit(ChatConnectionEvent.Unavailable)
            return@flow
        }
        // A socket that immediately drops after its handshake must still back off.
        if (readyAt?.let { monotonicMillis() - it >= 30_000L } == true) attempt = 0
        val waitMillis = chatRetryDelayMillis(attempt)
        emit(ChatConnectionEvent.Retrying(waitMillis))
        delay(waitMillis)
        attempt = (attempt + 1).coerceAtMost(5)
    }
}
