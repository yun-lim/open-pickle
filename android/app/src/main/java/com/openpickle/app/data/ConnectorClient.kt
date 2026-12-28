package com.openpickle.app.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient

/** 서버의 Google 연결 상태. 토큰은 서버에만 있고 앱에 오지 않는다. */
@Serializable
internal data class ConnectorInfo(
    val name: String,
    val configured: Boolean,
    val connected: Boolean,
    val account: String? = null,
    @SerialName("missing_scopes") val missingScopes: List<String> = emptyList(),
    @SerialName("connected_at") val connectedAt: String? = null,
) {
    /** 드라이브를 더하기 전에 연결했다. 일정, 메일, 할 일은 그대로 된다. */
    val onlyDriveMissing get() = missingScopes.isNotEmpty() && missingScopes.all { it.endsWith("/drive.readonly") }
}

@Serializable
private data class ConnectorListPayload(val items: List<ConnectorInfo>)

@Serializable
private class ConnectorLinkPayload(val url: String)

@Serializable
private data class ConnectorDisconnectedPayload(val revoked: Boolean)

internal sealed interface ConnectorState {
    data class Available(val google: ConnectorInfo) : ConnectorState
    data object Unsupported : ConnectorState
    data object SignInRequired : ConnectorState
    data object InsecureConnection : ConnectorState
    data object Unavailable : ConnectorState
}

internal sealed interface ConnectorOutcome {
    /** 한 번 쓰는 주소다. 로그에 찍히지 않게 data class 로 만들지 않는다. */
    class Link(val url: String) : ConnectorOutcome

    /** [revoked] 가 false 면 서버의 연결만 지웠고 Google 쪽 권한은 남아 있을 수 있다. */
    data class Disconnected(val revoked: Boolean) : ConnectorOutcome
    data object NotConnected : ConnectorOutcome
    data class Rejected(val message: String) : ConnectorOutcome

    /** 서버가 HTTPS 가 아닌 주소를 줬다. 폰의 브라우저로 열지 않는다. */
    data object UnsafeLink : ConnectorOutcome
    data object SignInRequired : ConnectorOutcome
    data object InsecureConnection : ConnectorOutcome
    data object Unavailable : ConnectorOutcome
}

internal class ConnectorClient(settings: ConnectionSettings, client: OkHttpClient = OkHttpClient()) {
    private val http = RuntimeHttp(settings, client)

    suspend fun google(): ConnectorState = when (val reply = http.send("GET", PATH)) {
        RuntimeReply.SignInRequired -> ConnectorState.SignInRequired
        RuntimeReply.InsecureConnection -> ConnectorState.InsecureConnection
        RuntimeReply.NoAnswer -> ConnectorState.Unavailable
        is RuntimeReply.Answered -> when (reply.code) {
            404 -> ConnectorState.Unsupported
            200 -> runCatching {
                RuntimeJson.decodeFromString<ConnectorListPayload>(reply.body).items.find { it.name == "google" }
                    ?.let(ConnectorState::Available) ?: ConnectorState.Unsupported
            }.getOrDefault(ConnectorState.Unavailable)
            else -> ConnectorState.Unavailable
        }
    }

    /** 브라우저로 열 연결 주소를 받는다. 10분 안에 한 번만 쓸 수 있어 저장하지 않는다. */
    suspend fun authorize(): ConnectorOutcome = send("POST", "$PATH/google/authorize") { body ->
        val url = RuntimeJson.decodeFromString<ConnectorLinkPayload>(body).url
        if (url.toHttpUrlOrNull()?.isHttps == true) ConnectorOutcome.Link(url) else ConnectorOutcome.UnsafeLink
    }

    suspend fun disconnect(): ConnectorOutcome = send("DELETE", "$PATH/google") { body ->
        ConnectorOutcome.Disconnected(RuntimeJson.decodeFromString<ConnectorDisconnectedPayload>(body).revoked)
    }

    private suspend fun send(method: String, path: String, read: (String) -> ConnectorOutcome): ConnectorOutcome =
        when (val reply = http.send(method, path)) {
            RuntimeReply.SignInRequired -> ConnectorOutcome.SignInRequired
            RuntimeReply.InsecureConnection -> ConnectorOutcome.InsecureConnection
            RuntimeReply.NoAnswer -> ConnectorOutcome.Unavailable
            is RuntimeReply.Answered -> when (reply.code) {
                200 -> runCatching { read(reply.body) }.getOrDefault(ConnectorOutcome.Unavailable)
                404 -> ConnectorOutcome.NotConnected
                409, 422 -> serverMessage(reply.body)?.let(ConnectorOutcome::Rejected) ?: ConnectorOutcome.Unavailable
                else -> ConnectorOutcome.Unavailable
            }
        }

    private companion object {
        const val PATH = "/api/v1/connectors"
    }
}

/** 권한 주소를 사람이 읽는 말로 바꾼다. 모르는 권한은 끝 이름을 그대로 보인다. */
internal fun scopeText(scope: String): String = when (val name = scope.substringAfterLast('/')) {
    "calendar.events" -> "일정 보기와 고치기"
    "calendar.calendarlist.readonly" -> "캘린더 목록 보기"
    "gmail.readonly" -> "메일 읽기"
    "gmail.compose" -> "메일 쓰기와 보내기"
    "tasks" -> "할 일 보기와 고치기"
    "drive.readonly" -> "드라이브 파일 보기"
    else -> name
}
