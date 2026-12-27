package com.openpickle.app.data

import java.net.InetAddress
import java.net.ServerSocket
import kotlin.concurrent.thread
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import org.junit.Assert.assertEquals
import org.junit.Test

class RuntimeHttpTest {
    @Test
    fun `서버가 쉬는 연결을 끊은 뒤에도 다음 요청은 새로 연결해 보낸다`() {
        ServerSocket(0, 5, InetAddress.getLoopbackAddress()).use { server ->
            // 연결을 계속 쓸 것처럼 답하고 바로 끊는다.
            thread(isDaemon = true) {
                runCatching {
                    while (true) server.accept().use { socket ->
                        val input = socket.getInputStream().bufferedReader()
                        while (input.readLine().isNotEmpty()) Unit
                        socket.getOutputStream().write("HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok".toByteArray())
                    }
                }
            }
            val local = OkHttpClient.Builder().addInterceptor { chain ->
                val url = chain.request().url.newBuilder().scheme("http").host("127.0.0.1").port(server.localPort).build()
                chain.proceed(chain.request().newBuilder().url(url).build())
            }.build()
            val http = RuntimeHttp(ConnectionSettings("https://example.test", "fixture-only"), local)
            runBlocking {
                assertEquals(RuntimeReply.Answered(200, "ok"), http.send("GET", "/a"))
                assertEquals(RuntimeReply.Answered(200, "ok"), http.send("DELETE", "/a"))
            }
        }
    }
}
