package com.openpickle.app.data

import java.io.IOException
import java.net.URLEncoder
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import okhttp3.Call
import okhttp3.Callback
import okhttp3.ConnectionPool
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

internal sealed interface RuntimeReply {
    data class Answered(val code: Int, val body: String) : RuntimeReply {
        /** 응답에는 한 번 쓰는 연결 링크가 있을 수 있어 글로 남기지 않는다. */
        override fun toString() = "Answered(code=$code)"
    }

    data object SignInRequired : RuntimeReply
    data object InsecureConnection : RuntimeReply

    /** 답을 받지 못했다. 서버가 요청을 처리했는지는 알 수 없다. */
    data object NoAnswer : RuntimeReply
}

/**
 * 요청마다 새로 연결한다. 이미 끊긴 연결을 다시 쓰면 그 요청은 실패하는데,
 * 두 번 실행될 수 있는 요청은 스스로 다시 보내지 않으므로 처음부터 끊긴 연결을 피한다.
 */
internal fun OkHttpClient.Builder.freshConnections() = connectionPool(ConnectionPool(0, 1, TimeUnit.SECONDS))

/**
 * 설정 화면들이 함께 쓰는 서버 호출. HTTPS 로만 보내고, 다시 보내거나 다른 주소로 따라가지 않는다.
 * 사용자의 값이 없는 요청만 [plain] 으로 HTTPS 가 아닌 서버에도 보낸다.
 */
internal class RuntimeHttp(private val settings: ConnectionSettings, client: OkHttpClient, callSeconds: Long = 20) {
    private val http = client.newBuilder().callTimeout(callSeconds, TimeUnit.SECONDS)
        .followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false)
        .freshConnections().build()

    suspend fun send(method: String, path: String, body: JsonObject? = null, plain: Boolean = false): RuntimeReply {
        val base = normalizeRuntimeUrl(settings.runtimeUrl)?.takeIf { plain || it.startsWith("https://") }
            ?: return RuntimeReply.InsecureConnection
        if (!isValidToken(settings.apiToken)) return RuntimeReply.SignInRequired
        // OkHttp 는 503 에 Retry-After: 0 이 오면 스스로 다시 보낸다. 쓰기는 본문이 없어도 한 번만 보내는 본문을 붙여 막는다.
        val content = body?.toString() ?: "".takeIf { method != "GET" }
        val request = Request.Builder().url("$base$path")
            .header("Authorization", "Bearer ${settings.apiToken}")
            .method(method, content?.let(::oneShotRuntimePost)).build()
        val reply = call(request)
        val denied = reply is RuntimeReply.Answered && (reply.code == 401 || reply.code == 403)
        return if (denied) RuntimeReply.SignInRequired else reply
    }

    private suspend fun call(request: Request): RuntimeReply = suspendCancellableCoroutine { continuation ->
        val call = http.newCall(request)
        continuation.invokeOnCancellation { call.cancel() }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                if (continuation.isActive) continuation.resume(RuntimeReply.NoAnswer)
            }

            override fun onResponse(call: Call, response: Response) {
                val reply = try {
                    response.use {
                        val source = it.body?.source()
                        when {
                            source == null -> RuntimeReply.Answered(it.code, "")
                            source.request(MAX_BYTES + 1) -> RuntimeReply.NoAnswer
                            else -> RuntimeReply.Answered(it.code, source.readUtf8())
                        }
                    }
                } catch (_: IOException) {
                    RuntimeReply.NoAnswer
                }
                if (continuation.isActive) continuation.resume(reply)
            }
        })
    }

    private companion object {
        const val MAX_BYTES = 1024L * 1024
    }
}

internal val RuntimeJson = Json { ignoreUnknownKeys = true }

@Serializable
private data class ApiProblem(val error: ApiProblemBody? = null, val detail: String? = null)

@Serializable
private data class ApiProblemBody(val message: String? = null)

/** 서버가 적어 준 이유. 없거나 읽을 수 없으면 null. */
internal fun serverMessage(body: String): String? = runCatching {
    RuntimeJson.decodeFromString<ApiProblem>(body).let { it.error?.message ?: it.detail }
}.getOrNull()?.takeIf { it.isNotBlank() }

internal fun pathSegment(id: String): String = URLEncoder.encode(id, "UTF-8").replace("+", "%20")
