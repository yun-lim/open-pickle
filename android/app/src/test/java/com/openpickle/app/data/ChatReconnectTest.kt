package com.openpickle.app.data

import java.io.IOException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.take
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class ChatReconnectTest {
    @Test
    fun `backoff doubles and then stays at thirty seconds`() {
        val expected = listOf(1_000L, 2_000L, 4_000L, 8_000L, 16_000L, 30_000L, 30_000L)
        assertEquals(expected, expected.indices.map(::chatRetryDelayMillis))
    }

    @Test
    fun `clean closure reconnects and delivers events without replaying earlier ones`() = runTest {
        val event = RuntimeApiClient.WsEvent(type = "session.ready")
        var connections = 0
        val result = reconnectChat(connect = {
            connections++
            if (connections == 1) emptyFlow() else flow { emit(event) }
        }).take(4).toList()

        assertEquals(
            listOf(
                ChatConnectionEvent.Connecting,
                ChatConnectionEvent.Retrying(1_000L),
                ChatConnectionEvent.Connecting,
                ChatConnectionEvent.Message(event),
            ),
            result,
        )
        assertEquals(1_000L, currentTime)
        assertEquals(2, connections)
    }

    @Test
    fun `brief connections back off and a stable ready connection resets backoff`() = runTest {
        var connections = 0
        val result = reconnectChat(
            connect = {
                flow {
                    connections++
                    emit(RuntimeApiClient.WsEvent(type = "session.ready"))
                    if (connections == 3) delay(30_000L)
                    throw IOException("offline fixture")
                }
            },
            monotonicMillis = { currentTime },
        ).take(9).toList()

        assertEquals(
            listOf(1_000L, 2_000L, 1_000L),
            result.filterIsInstance<ChatConnectionEvent.Retrying>().map { it.delayMillis },
        )
        assertEquals(33_000L, currentTime)
        assertEquals(3, connections)
    }

    @Test
    fun `permanent errors end the stream without scheduling another attempt`() = runTest {
        var connections = 0
        val result = reconnectChat(connect = {
            flow {
                connections++
                throw ChatReconnectStopped()
            }
        }).toList()

        assertEquals(listOf(ChatConnectionEvent.Connecting, ChatConnectionEvent.Unavailable), result)
        assertEquals(1, connections)
        assertEquals(0L, currentTime)
    }
}
