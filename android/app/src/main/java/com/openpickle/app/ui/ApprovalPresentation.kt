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

/** 문자열은 따옴표 없이, 빈 문자열과 그 밖의 값은 JSON 그대로 보여 준다. */
internal fun approvalValueText(value: JsonElement): String =
    if (value is JsonPrimitive && value.isString && value.content.isNotBlank()) value.content else value.toString()
