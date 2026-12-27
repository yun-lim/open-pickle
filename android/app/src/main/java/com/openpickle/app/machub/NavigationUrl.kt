package com.openpickle.app.machub

import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

private const val MAX_URL_CHARS = 2048
private const val MAX_HOST_CHARS = 253
private const val MAX_PORT = 65_535
private val HOST_LABEL = Regex("[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
private val PORT_TEXT = Regex("[1-9][0-9]{0,4}")
private val DECIMAL = Regex("[0-9]+")

/** 서명된 주소를 직접 읽은 목적지. [url] 은 원문 그대로다. */
internal data class NavigationUrl(val scheme: String, val host: String, val port: Int?, val url: String) {
    val isIpAddress: Boolean get() = host.substringAfterLast('.').all { it in '0'..'9' }
}

private fun isCanonicalIpv4(labels: List<String>): Boolean = labels.size == 4 && labels.all {
    DECIMAL.matches(it) && it.length <= 3 && (it == "0" || !it.startsWith("0")) && it.toInt() <= 255
}

private fun normalizedHost(raw: String): String? {
    val host = raw.map { if (it in 'A'..'Z') it + 32 else it }.joinToString("").removeSuffix(".")
    if (host.isEmpty() || host.length > MAX_HOST_CHARS) return null
    val labels = host.split(".")
    if (!labels.all(HOST_LABEL::matches)) return null
    val last = labels.last()
    if (DECIMAL.matches(last)) return host.takeIf { isCanonicalIpv4(labels) }
    if (last.startsWith("0x")) return null
    return host.takeIf { labels.size >= 2 || host == "localhost" }
}

/**
 * `http(s)://host[:port][/path][?query][#fragment]` 만 읽는다. userinfo·역슬래시·IPv6 괄호·정수 IPv4 는 거부한다.
 * 실행기와 같은 규칙이며, 읽지 못하는 주소는 화면에 그리지도 서명하지도 않는다.
 */
internal fun parseNavigationUrl(url: String): NavigationUrl? {
    if (url.length > MAX_URL_CHARS || !url.all { it in '!'..'~' && it != '\\' }) return null
    val scheme = listOf("https", "http").firstOrNull { url.startsWith("$it://") } ?: return null
    val authority = url.substring(scheme.length + 3).takeWhile { it != '/' && it != '?' && it != '#' }
    val parts = authority.split(":")
    if ('@' in authority || parts.size > 2) return null
    val host = normalizedHost(parts[0]) ?: return null
    val port = parts.getOrNull(1)?.let { text ->
        text.takeIf(PORT_TEXT::matches)?.toInt()?.takeIf { it <= MAX_PORT } ?: return null
    }
    // 다른 파서도 같은 호스트로 읽는지 확인해 파서 차이로 엉뚱한 곳이 보이지 않게 한다.
    val parsed = url.toHttpUrlOrNull() ?: return null
    if (parsed.username.isNotEmpty() || parsed.password.isNotEmpty() || normalizedHost(parsed.host) != host) return null
    return NavigationUrl(scheme, host, port, url)
}
