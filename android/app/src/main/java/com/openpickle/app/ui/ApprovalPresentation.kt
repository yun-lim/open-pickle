package com.openpickle.app.ui

import java.time.Duration
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive

/** 시간이 지난 승인을 알리는 말. 서버가 답과 알림에 남기는 말(approvals.EXPIRED)과 같다. */
internal const val APPROVAL_EXPIRED = "시간이 지나 하지 않았습니다. 다시 하려면 말해 주세요"

/** [remaining]은 만료되었으면 null이다. */
internal data class ApprovalExpiry(val remaining: String?, val clock: String)

private val expiryClock = DateTimeFormatter.ofPattern("HH:mm")

internal fun approvalExpiry(expiresAt: String, now: Instant, zone: ZoneId = ZoneId.systemDefault()): ApprovalExpiry? {
    val expiry = try {
        OffsetDateTime.parse(expiresAt).toInstant()
    } catch (_: DateTimeParseException) {
        return null
    }
    val left = Duration.between(now, expiry)
    val remaining = when {
        !now.isBefore(expiry) -> null
        // 예약 실행과 맡긴 일의 카드는 12시간을 기다린다.
        left.toHours() >= 2 -> "${left.toHours()}시간 ${left.toMinutes() % 60}분"
        else -> "%02d:%02d".format(java.util.Locale.ROOT, left.seconds / 60, left.seconds % 60)
    }
    val at = expiry.atZone(zone)
    val tomorrow = if (at.toLocalDate() == now.atZone(zone).toLocalDate().plusDays(1)) "내일 " else ""
    return ApprovalExpiry(remaining, tomorrow + at.format(expiryClock))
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
