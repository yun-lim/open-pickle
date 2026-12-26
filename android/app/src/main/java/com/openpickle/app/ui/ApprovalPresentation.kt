package com.openpickle.app.ui

import java.time.Duration
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive

/** [remaining]은 만료되었으면 null이다. */
internal data class ApprovalExpiry(val remaining: String?, val clock: String)

private val expiryClock = DateTimeFormatter.ofPattern("HH:mm")

internal fun approvalExpiry(expiresAt: String, now: Instant, zone: ZoneId = ZoneId.systemDefault()): ApprovalExpiry? {
    val expiry = try {
        OffsetDateTime.parse(expiresAt).toInstant()
    } catch (_: DateTimeParseException) {
        return null
    }
    val seconds = Duration.between(now, expiry).seconds
    val remaining = if (now.isBefore(expiry)) "%02d:%02d".format(java.util.Locale.ROOT, seconds / 60, seconds % 60) else null
    return ApprovalExpiry(remaining, expiry.atZone(zone).format(expiryClock))
}

/**
 * 평범한 한 줄 문자열만 따옴표 없이 보여 준다. 눈으로 구분되지 않는 앞뒤 공백이나 줄바꿈이 있으면
 * 실제로 실행될 값을 정확히 확인할 수 있게 JSON 표기를 유지한다.
 */
internal fun approvalValueText(value: JsonElement): String {
    val text = (value as? JsonPrimitive)?.takeIf { it.isString }?.content ?: return value.toString()
    val plain = text.isNotEmpty() && text == text.trim() && text.none { it.isISOControl() || it == '\u2028' || it == '\u2029' }
    return if (plain) text else value.toString()
}
