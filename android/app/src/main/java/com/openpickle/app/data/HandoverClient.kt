package com.openpickle.app.data

import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

/** 비서가 멈추고 사용자에게 넘긴 브라우저 화면 하나. */
@Serializable
internal data class Handover(
    val id: String,
    val site: String,
    val reason: String,
    val status: String,
    val width: Int,
    val height: Int,
    @SerialName("expires_at") val expiresAt: String,
    /** 이 화면에서 막히는 길과 다른 길. 없으면 비어 있다. */
    val note: String = "",
) {
    /** 화면을 넘긴 태스크. */
    @SerialName("task_id") val taskId: String? = null

    val waiting: Boolean get() = status == "waiting"
}

@Serializable
internal data class HandoverEventData(val handover: Handover)

@Serializable
private data class HandoverList(val items: List<Handover>)

@Serializable
private data class HandoverResult(val result: String)

internal enum class PageKey { Enter, Backspace, Tab }

/** 사용자가 화면에서 한 일. 자리와 거리는 모두 화면 크기에 대한 비율이다. */
@Serializable
internal sealed interface HandoverInput {
    @Serializable
    @SerialName("tap")
    data class Tap(val x: Float, val y: Float) : HandoverInput

    @Serializable
    @SerialName("drag")
    data class Drag(
        val x: Float,
        val y: Float,
        @SerialName("to_x") val toX: Float,
        @SerialName("to_y") val toY: Float,
    ) : HandoverInput

    @Serializable
    @SerialName("scroll")
    data class Scroll(val dy: Float) : HandoverInput

    /** 비밀번호일 수 있다. data class 로 만들면 toString 에 글이 나온다. */
    @Serializable
    @SerialName("text")
    class Text(private val text: String) : HandoverInput {
        override fun toString() = "Text(redacted)"
    }

    @Serializable
    @SerialName("key")
    data class Key(val key: PageKey) : HandoverInput

    @Serializable
    @SerialName("back")
    data object Back : HandoverInput
}

internal sealed interface HandoverReply<out T> {
    /**
     * [site] 는 화면 그림에 나온 페이지의 호스트다. 주소가 없는 페이지면 비어 있고, 서버가 알려 주지 않으면 null 이다.
     * [waitMillis] 는 그 화면을 눌러도 되기까지 남은 시간이고, 서버가 알려 주지 않으면 0 이다.
     * [screen] 은 그 페이지의 번호다. 그 그림을 보고 한 입력과 함께 돌려보낸다.
     */
    data class Ok<T>(
        val value: T,
        val site: String? = null,
        val waitMillis: Long = 0,
        val screen: String? = null,
    ) : HandoverReply<T>

    /** 다른 기기에서 끝냈거나, 시간이 지났거나, 서버가 다시 시작했다. */
    data object Ended : HandoverReply<Nothing>
    data object SignInRequired : HandoverReply<Nothing>
    data object InsecureConnection : HandoverReply<Nothing>

    /** 앞 화면을 보고 누른 것이라 서버가 누르지 않았다. */
    data object Moved : HandoverReply<Nothing>

    /** 서버가 받지 않았다. */
    data object Rejected : HandoverReply<Nothing>

    /** 답을 받지 못했다. 서버가 이미 처리했을 수도 있다. */
    data object Unconfirmed : HandoverReply<Nothing>
}

/**
 * 브라우저 넘겨받기. 화면 그림과 입력은 비밀일 수 있어 볼트 입력처럼 HTTPS 로만 주고받는다.
 * 입력은 다시 보내지 않고, 받은 그림은 저장하지 않는다.
 */
internal class HandoverClient(
    val settings: ConnectionSettings,
    client: OkHttpClient = OkHttpClient(),
) {
    // 서버는 화면 그리기와 입력을 10초까지 하나씩 처리한다. 앞의 것을 기다린 입력도 답을 받게 한다.
    private val http = client.newBuilder().callTimeout(25, TimeUnit.SECONDS).readTimeout(25, TimeUnit.SECONDS)
        .followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false).build()
    // 쉬는 동안 끊긴 연결을 고르면 한 번은 실패한다. 읽기는 다시 보내도 된다.
    private val reads = http.newBuilder().retryOnConnectionFailure(true).build()
    private val json = Json { ignoreUnknownKeys = true }
    private val base: HttpUrl? = normalizeRuntimeUrl(settings.runtimeUrl)?.toHttpUrl()

    val secure: Boolean = base?.isHttps == true

    /** 지금 사용자를 기다리는 것들. 확인하지 못하면 [IOException] 을 던진다. */
    suspend fun waiting(): List<Handover> {
        val reply = call(request()?.get()) { json.decodeFromString<HandoverList>(it.decodeToString()).items }
        return (reply as? HandoverReply.Ok)?.value ?: throw IOException("넘겨받기 목록을 확인하지 못했습니다")
    }

    /** 지금 보이는 화면(JPEG). */
    suspend fun screen(id: String): HandoverReply<ByteArray> {
        if (!secure) return HandoverReply.InsecureConnection
        return call(request(id, "screen")?.get()) { it }
    }

    /** [screen] 은 입력할 때 보던 그림의 번호다. 그사이 페이지가 바뀌었으면 서버가 누르지 않는다. */
    suspend fun send(id: String, input: HandoverInput, screen: String? = null): HandoverReply<Unit> {
        if (!secure) return HandoverReply.InsecureConnection
        val body = oneShotRuntimePost(json.encodeToString(HandoverInput.serializer(), input))
        val request = request(id, "input")?.post(body)
        if (screen != null) request?.header(SCREEN, screen)
        return call(request) {}
    }

    /** 같은 결과는 여러 번 알려도 된다. */
    suspend fun finish(id: String, done: Boolean): HandoverReply<Handover> {
        val result = json.encodeToString(HandoverResult.serializer(), HandoverResult(if (done) "done" else "canceled"))
        return call(request(id, "finish")?.post(oneShotRuntimePost(result))) { json.decodeFromString(it.decodeToString()) }
    }

    private fun request(vararg path: String): Request.Builder? {
        if (base == null || !isValidToken(settings.apiToken)) return null
        val url = base.newBuilder().addPathSegments("api/v1/browser/handovers")
        path.forEach(url::addPathSegment)
        return Request.Builder().url(url.build()).header("Authorization", "Bearer ${settings.apiToken}")
    }

    private suspend fun <T> call(request: Request.Builder?, read: (ByteArray) -> T): HandoverReply<T> {
        if (request == null) return HandoverReply.SignInRequired
        return suspendCancellableCoroutine { continuation ->
            val built = request.build()
            val call = (if (built.method == "GET") reads else http).newCall(built)
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) {
                    if (continuation.isActive) continuation.resume(HandoverReply.Unconfirmed)
                }

                override fun onResponse(call: Call, response: Response) {
                    val reply = response.use {
                        when (it.code) {
                            in 200..299 -> runCatching {
                                val source = requireNotNull(it.body).source()
                                require(!source.request(MAX_BYTES + 1))
                                val wait = it.header("X-Handover-Wait-Ms")?.toLongOrNull() ?: 0
                                val value = read(source.readByteArray())
                                HandoverReply.Ok(value, it.header("X-Handover-Site"), wait, it.header(SCREEN))
                            }.getOrDefault(HandoverReply.Unconfirmed)
                            401, 403 -> HandoverReply.SignInRequired
                            404, 409, 410 -> HandoverReply.Ended
                            412 -> HandoverReply.Moved
                            400, 422 -> HandoverReply.Rejected
                            else -> HandoverReply.Unconfirmed
                        }
                    }
                    if (continuation.isActive) continuation.resume(reply)
                }
            })
        }
    }

    private companion object {
        const val MAX_BYTES = 8L * 1024 * 1024
        const val SCREEN = "X-Handover-Screen"
    }
}
