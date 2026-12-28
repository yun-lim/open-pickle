package com.openpickle.app.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import okhttp3.OkHttpClient

/** 볼트에 저장한 항목. 서버는 값을 돌려주지 않는다. 여기 없는 필드는 와도 읽지 않고 버린다. */
@Serializable
internal data class VaultItem(
    val id: String,
    val kind: String,
    val label: String,
    val domains: List<String>,
    @SerialName("created_at") val createdAt: String? = null,
    /** 로그인 카드로 저장했으면 그때 열린 페이지의 호스트. */
    @SerialName("login_host") val loginHost: String? = null,
) {
    /** 앱이 모르는 유형이면 null 이다. */
    val knownKind: VaultItemKind? get() = VaultItemKind.entries.find { it.apiName == kind }
    val kindText: String get() = knownKind?.label ?: "유형 미확인"
}

@Serializable
private data class VaultListPayload(val items: List<VaultItem>)

internal sealed interface VaultListState {
    data class Available(val items: List<VaultItem>) : VaultListState

    /** 서버에 볼트가 없거나 볼트 키가 설정되지 않았다. */
    data object Disabled : VaultListState
    data object SignInRequired : VaultListState
    data object InsecureConnection : VaultListState
    data object Unavailable : VaultListState
}

internal enum class VaultDelete {
    Deleted, NotFound, Disabled, SignInRequired, InsecureConnection, Unavailable,

    /** 답을 받지 못해 지워졌는지 모른다. */
    Unconfirmed,
}

/** 저장한 항목을 보고 지운다. 값을 보내는 일은 [VaultInputClient] 와 [LoginClient] 만 한다. */
internal class VaultListClient(settings: ConnectionSettings, client: OkHttpClient = OkHttpClient()) {
    private val http = RuntimeHttp(settings, client)

    suspend fun list(): VaultListState = when (val reply = http.send("GET", PATH)) {
        RuntimeReply.SignInRequired -> VaultListState.SignInRequired
        RuntimeReply.InsecureConnection -> VaultListState.InsecureConnection
        RuntimeReply.NoAnswer -> VaultListState.Unavailable
        is RuntimeReply.Answered -> when {
            reply.code == 200 -> runCatching {
                VaultListState.Available(RuntimeJson.decodeFromString<VaultListPayload>(reply.body).items)
            }.getOrDefault(VaultListState.Unavailable)
            reply.code == 404 || reply.vaultDisabled -> VaultListState.Disabled
            else -> VaultListState.Unavailable
        }
    }

    suspend fun delete(id: String): VaultDelete = when (val reply = http.send("DELETE", "$PATH/${pathSegment(id)}")) {
        RuntimeReply.SignInRequired -> VaultDelete.SignInRequired
        RuntimeReply.InsecureConnection -> VaultDelete.InsecureConnection
        RuntimeReply.NoAnswer -> VaultDelete.Unconfirmed
        is RuntimeReply.Answered -> when {
            reply.code == 204 -> VaultDelete.Deleted
            reply.code == 404 -> VaultDelete.NotFound
            reply.vaultDisabled -> VaultDelete.Disabled
            else -> VaultDelete.Unavailable
        }
    }

    private val RuntimeReply.Answered.vaultDisabled
        get() = code == 503 && classifyVaultSave(code, body) == VaultSave.Unavailable

    private companion object {
        const val PATH = "/api/v1/vault/items"
    }
}
