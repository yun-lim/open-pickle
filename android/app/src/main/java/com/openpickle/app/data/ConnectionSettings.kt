package com.openpickle.app.data

import android.content.Context
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

data class ConnectionSettings(val runtimeUrl: String, val apiToken: String) {
    override fun toString(): String = "ConnectionSettings(runtimeUrl=$runtimeUrl)"
}

/** network_security_config.xml 이 평문 HTTP 를 허용하는 주소와 같아야 한다. */
private fun allowsCleartext(host: String): Boolean =
    host in setOf("localhost", "127.0.0.1", "10.0.2.2") || host.endsWith(".ts.net")

/** 저장할 수 있는 서버 주소로 정리한다. 앱이 연결할 수 없는 주소면 null 이다. */
internal fun normalizeRuntimeUrl(input: String): String? {
    val url = input.trim().toHttpUrlOrNull() ?: return null
    if (url.username.isNotEmpty() || url.password.isNotEmpty()) return null
    if (url.query != null || url.fragment != null) return null
    if (!url.isHttps && !allowsCleartext(url.host)) return null
    return url.toString().trimEnd('/')
}

/** Authorization 헤더에 넣을 수 있는 토큰인지 확인한다. */
internal fun isValidToken(token: String): Boolean =
    token.isNotEmpty() && token.all { it in '!'..'~' }

class ConnectionSettingsStore(context: Context) {
    private val prefs = context.getSharedPreferences("connection", Context.MODE_PRIVATE)

    fun load(): ConnectionSettings? {
        val url = prefs.getString("runtime_url", null) ?: return null
        val token = prefs.getString("api_token", null) ?: return null
        return ConnectionSettings(url, token)
    }

    fun save(settings: ConnectionSettings) {
        prefs.edit()
            .putString("runtime_url", settings.runtimeUrl)
            .putString("api_token", settings.apiToken)
            .apply()
    }
}
