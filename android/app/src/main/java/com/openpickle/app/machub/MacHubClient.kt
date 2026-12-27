package com.openpickle.app.machub

import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.isValidToken
import com.openpickle.app.data.normalizeRuntimeUrl
import com.openpickle.app.data.oneShotRuntimePost
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

/** 서버가 요청을 받았지만 처리하지 않았다. [detail] 은 서버가 준 안내로, 승인 카드에는 쓰지 않는다. */
internal class MacHubRefused(val status: Int, val detail: String?, val code: String? = null) : IOException("machub HTTP $status") {
    /** 서버 오류는 맥에 닿은 뒤에도 날 수 있다. 서버가 "보내지 못했다"고 밝힌 때만 확실한 실패다. */
    val isUncertain: Boolean get() = status >= 500 && code !in UNSENT_CODES
}

private val UNSENT_CODES = setOf("machub_unreachable", "vault_disabled")
private const val UNCERTAIN_EFFECT = "uncertain_effect"

/** 답을 받지 못했거나 읽을 수 없다. 서버가 처리했는지는 알 수 없다. */
internal class MacHubUnreachable(cause: Throwable? = null) : IOException("machub unreachable", cause)

internal interface MacHubApi {
    suspend fun prepareEnroll(ticket: EnrollTicket): Map<String, Any?>
    suspend fun submitEnroll(statementCanonical: String, bindTag: ByteArray, deviceSignature: ByteArray): Map<String, Any?>
    suspend fun status(): Map<String, Any?>
    suspend fun disconnect()

    /** 맥에 그대로 전달하는 호출. 결과는 봉인을 확인하기 전의 원본이다. */
    suspend fun relay(method: String, payload: Map<String, Any?>): Map<String, Any?>
}

/** `/api/v1/machub` REST. 응답은 중복 키와 부동소수를 거부하는 엄격 파서로 읽는다. */
internal class MacHubClient(
    private val settings: ConnectionSettings,
    client: OkHttpClient = OkHttpClient(),
) : MacHubApi {
    private val http = client.newBuilder()
        .readTimeout(REPLY_TIMEOUT_SECONDS, TimeUnit.SECONDS).callTimeout(REPLY_TIMEOUT_SECONDS, TimeUnit.SECONDS)
        .followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false).build()

    override suspend fun prepareEnroll(ticket: EnrollTicket): Map<String, Any?> = post(
        "/enroll/prepare",
        mapOf(
            "origin" to ticket.origin,
            "pairing_token" to ticket.pairingToken,
            "commander_node_id" to ticket.commanderNodeId,
            "executor_node_id" to ticket.executorNodeId,
            "executor_key_id" to ticket.executorKeyId,
        ),
    )

    override suspend fun submitEnroll(
        statementCanonical: String,
        bindTag: ByteArray,
        deviceSignature: ByteArray,
    ): Map<String, Any?> = post(
        "/enroll/submit",
        mapOf(
            "statement_canonical" to statementCanonical,
            "bind_tag" to b64uEncode(bindTag),
            "device_sig" to b64uEncode(deviceSignature),
        ),
    )

    override suspend fun status(): Map<String, Any?> = parsed(execute(request("").get().build()))

    override suspend fun disconnect() {
        execute(request("").delete().build())
    }

    override suspend fun relay(method: String, payload: Map<String, Any?>): Map<String, Any?> {
        val response = post("/relay", mapOf("method" to method, "payload" to payload))
        asObject(response["error"])?.let { error ->
            throw if (error["detail"] == UNCERTAIN_EFFECT) MacHubUnreachable() else MacHubRefused(200, null)
        }
        return asObject(response["result"]) ?: throw MacHubUnreachable()
    }

    private suspend fun post(path: String, body: Map<String, Any?>): Map<String, Any?> =
        parsed(execute(request(path).post(oneShotRuntimePost(canonicalize(body))).build()))

    private fun request(path: String): Request.Builder {
        val base = normalizeRuntimeUrl(settings.runtimeUrl) ?: throw MacHubUnreachable()
        if (!isValidToken(settings.apiToken)) throw MacHubRefused(401, null)
        return Request.Builder().url("$base/api/v1/machub$path").header("Authorization", "Bearer ${settings.apiToken}")
    }

    private fun parsed(body: String): Map<String, Any?> = try {
        asObject(parseStrict(body)) ?: throw MacHubUnreachable()
    } catch (error: JcsException) {
        throw MacHubUnreachable(error)
    }

    private suspend fun execute(request: Request): String = suspendCancellableCoroutine { continuation ->
        val call = http.newCall(request)
        continuation.invokeOnCancellation { call.cancel() }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                if (continuation.isActive) continuation.resumeWithException(MacHubUnreachable(e))
            }

            override fun onResponse(call: Call, response: Response) {
                val result = runCatching { response.use(::readBody) }
                if (!continuation.isActive) return
                result.fold(continuation::resume) { error ->
                    continuation.resumeWithException(error as? MacHubRefused ?: MacHubUnreachable(error))
                }
            }
        })
    }

    private fun readBody(response: Response): String {
        val source = checkNotNull(response.body).source()
        if (source.request(MAX_RESPONSE_BYTES + 1)) throw IOException("response too large")
        val body = source.readUtf8()
        if (!response.isSuccessful) throw refusal(response.code, body)
        return body
    }

    private fun refusal(status: Int, body: String): MacHubRefused {
        val error = runCatching { asObject(asObject(parseStrict(body))?.get("error")) }.getOrNull()
        val message = (error?.get("message") as? String)?.takeIf(String::isNotBlank)
        return MacHubRefused(
            status, message?.let { visualize(it.take(MAX_MESSAGE_CHARS)).text }, error?.get("code") as? String,
        )
    }

    private companion object {
        /** 서버가 맥에 접속(15초)하고 맥의 답(20초)을 기다리는 시간보다 길다. */
        const val REPLY_TIMEOUT_SECONDS = 45L

        /** 대기 요청 8건(건당 화면 조각 약 350 KB)이 들어가는 크기. */
        const val MAX_RESPONSE_BYTES = 6L * 1024 * 1024
        const val MAX_MESSAGE_CHARS = 200
    }
}
