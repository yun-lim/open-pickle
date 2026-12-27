package com.openpickle.app.machub

import android.content.Context
import kotlinx.serialization.Serializable
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/** 연결 하나의 공개 정보. QR 비밀·페어링 토큰·개인키는 들어가지 않는다. */
@Serializable
internal data class MacLinkRecord(
    val isLinked: Boolean,
    val enrollId: String,
    val executorNodeId: String,
    val executorKeyId: String,
    val executorPublicKey: String,
    val commanderNodeId: String,
    val deviceKeyId: String,
    val agentKeyId: String,
    val keyAlias: String,
) {
    fun pinnedKey(): PinnedExecutorKey? = runCatching { b64uDecode(executorPublicKey) }.getOrNull()
        ?.let { PinnedExecutorKey.of(executorKeyId, it) }
}

internal interface MacLinkStore {
    fun load(): MacLinkRecord?
    fun save(record: MacLinkRecord?)
}

/** 서버 주소별로 저장한다. 앱 백업은 매니페스트에서 꺼져 있어 이 값도 백업되지 않는다. */
internal class PreferencesMacLinkStore(context: Context, serverUrl: String) : MacLinkStore {
    private val prefs = context.getSharedPreferences("mac_link", Context.MODE_PRIVATE)
    private val key = "link:$serverUrl"

    override fun load(): MacLinkRecord? =
        prefs.getString(key, null)?.let { runCatching { Json.decodeFromString<MacLinkRecord>(it) }.getOrNull() }

    override fun save(record: MacLinkRecord?) {
        // 앱이 바로 종료돼도 등록이 어긋나지 않도록 저장이 끝난 뒤에 다음 단계로 간다.
        prefs.edit().apply {
            if (record == null) remove(key) else putString(key, Json.encodeToString(record))
        }.commit()
    }
}
