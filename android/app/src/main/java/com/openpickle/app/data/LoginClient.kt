package com.openpickle.app.data

import java.io.IOException
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.OkHttpClient

/** 비서가 로그인이나 결제 화면에서 멈추고 띄운 카드. 사이트는 서버가 지금 연 페이지의 주소로 정한다. */
@Serializable
internal data class LoginRequest(
    val id: String,
    /** 저장한 로그인을 쓸 수 있는 도메인과, 지금 열린 페이지의 호스트. 이야기하던 사이트가 없었으면 비어 있고 사용자가 적는다. */
    val site: String?,
    val host: String?,
    val status: String,
    @SerialName("expires_at") val expiresAt: String,
    @SerialName("task_id") val taskId: String? = null,
    /** 주소를 다시 봐야 하는 까닭. */
    val caution: String? = null,
    /** 저장한 뒤 바로 할 일. 없으면 저장만 할 수 있다. */
    val action: String? = null,
    /** 고칠 볼트 항목의 이름. 없으면 새로 저장한다. */
    @SerialName("item_label") val itemLabel: String? = null,
    /** 지금 화면에서 막히는 로그인과 다른 길. 없으면 비어 있다. */
    val note: String = "",
    /** 저장하면서 [action] 까지 하라고 했는지. */
    @SerialName("log_in") val logIn: Boolean = false,
    /** 저장할 것. `card` 면 결제 카드다. */
    val kind: String = "login",
) {
    val waiting: Boolean get() = status == "waiting"
    val isCard: Boolean get() = kind == "card"
}

@Serializable
internal data class LoginEventData(val login: LoginRequest)

@Serializable
private data class LoginList(val items: List<LoginRequest>)

internal sealed interface LoginReply {
    data class Ok(val login: LoginRequest) : LoginReply

    /** 다른 기기에서 끝냈거나, 시간이 지났거나, 서버가 다시 시작했다. */
    data object Ended : LoginReply
    data object SignInRequired : LoginReply
    data object InsecureConnection : LoginReply

    /** 서버가 받지 않았다. */
    data class Rejected(val message: String?) : LoginReply

    /** 답을 받지 못했다. 서버가 이미 저장했을 수도 있다. 다시 보내도 한 번만 저장한다. */
    data object Unconfirmed : LoginReply
}

/** 로그인 카드. 적은 값은 [save] 로만, HTTPS 로만 보내고 오류나 기록에 남기지 않는다. */
internal class LoginClient(val settings: ConnectionSettings, client: OkHttpClient = OkHttpClient()) {
    private val http = RuntimeHttp(settings, client)
    val secure: Boolean = normalizeRuntimeUrl(settings.runtimeUrl)?.startsWith("https://") == true

    /** 지금 사용자를 기다리는 것들. 확인하지 못하면 [IOException] 을 던진다. 이 기능이 없는 서버면 비어 있다. */
    suspend fun waiting(): List<LoginRequest> {
        val reply = http.send("GET", PATH, plain = true) as? RuntimeReply.Answered
        if (reply?.code == 404) return emptyList()
        return reply?.takeIf { it.code == 200 }
            ?.let { runCatching { RuntimeJson.decodeFromString<LoginList>(it.body).items }.getOrNull() }
            ?: throw IOException("로그인 카드를 확인하지 못했습니다")
    }

    /** [username] 과 인증 앱 설정 키([key])가 비어 있으면 저장해 둔 것을 그대로 둔다. [site] 는 사이트가 빈 카드에서만 적는다. */
    suspend fun save(
        id: String, username: String, password: String, logIn: Boolean, site: String? = null, key: String = "",
    ): LoginReply {
        val values = buildMap {
            if (site != null) put("site", JsonPrimitive(site))
            if (username.isNotEmpty()) put("username", JsonPrimitive(username))
            put("password", JsonPrimitive(password))
            if (key.isNotEmpty()) put(TOTP.name, JsonPrimitive(key))
            put("log_in", JsonPrimitive(logIn))
        }
        return send(id, "save", JsonObject(values))
    }

    /** 결제 카드. [fields] 에 없는 값은 저장해 둔 것을 그대로 둔다. */
    suspend fun saveCard(id: String, fields: Map<String, String>, fill: Boolean): LoginReply =
        send(id, "save", JsonObject(fields.mapValues { JsonPrimitive(it.value) } + ("log_in" to JsonPrimitive(fill))))

    /** 저장하지 않고 직접 하거나([direct]) 그만둔다. 같은 결과는 여러 번 알려도 된다. */
    suspend fun finish(id: String, direct: Boolean): LoginReply =
        send(id, "finish", JsonObject(mapOf("result" to JsonPrimitive(if (direct) "direct" else "canceled"))), plain = true)

    private suspend fun send(id: String, what: String, body: JsonObject, plain: Boolean = false): LoginReply =
        when (val reply = http.send("POST", "$PATH/${pathSegment(id)}/$what", body, plain)) {
            RuntimeReply.SignInRequired -> LoginReply.SignInRequired
            RuntimeReply.InsecureConnection -> LoginReply.InsecureConnection
            RuntimeReply.NoAnswer -> LoginReply.Unconfirmed
            is RuntimeReply.Answered -> when (reply.code) {
                200 -> runCatching { LoginReply.Ok(RuntimeJson.decodeFromString<LoginRequest>(reply.body)) }
                    .getOrDefault(LoginReply.Unconfirmed)
                404, 409, 410 -> LoginReply.Ended
                400, 422 -> LoginReply.Rejected(RuntimeHttpException(reply.code, reply.body).errorMessage)
                else -> LoginReply.Unconfirmed
            }
        }

    private companion object {
        const val PATH = "/api/v1/vault/logins"
    }
}
