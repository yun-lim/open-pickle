package com.openpickle.app.ui

import java.time.Duration
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.util.Locale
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
        else -> "%02d:%02d".format(Locale.ROOT, left.seconds / 60, left.seconds % 60)
    }
    val at = expiry.atZone(zone)
    val tomorrow = if (at.toLocalDate() == now.atZone(zone).toLocalDate().plusDays(1)) "내일 " else ""
    return ApprovalExpiry(remaining, tomorrow + at.format(expiryClock))
}

private const val TOP_DOMAIN = """(?:xn--[a-z0-9-]+|[a-z]{2,}|한국)"""

/** 최상위 도메인이 아니라 파일 이름의 끝에 오는 말. 보고서.pdf 는 눌러도 열리지 않는다. */
private const val FILE_ENDING =
    "(?:pdf|docx?|xlsx?|pptx?|hwpx?|txt|csv|jpe?g|png|gif|webp|heic|svg|html?|xml|json|js|css|exe|apk|gz)(?![a-z0-9-])"

/** 메일 주소(1번 묶음), http 로 시작하는 링크, http 없이 적은 주소의 시작. 메일 앱은 evil.shop 도 눌리게 만든다. */
private val destinationPattern = Regex(
    """((?<![a-z0-9._%+-])[a-z0-9._%+-]++@(?:[\p{L}\p{N}-]+\.){1,30}$TOP_DOMAIN)|https?://""" +
        """|(?<![\p{L}\p{N}@._-])(?:[\p{L}\p{N}-]+\.){1,30}(?!$FILE_ENDING)$TOP_DOMAIN(?![a-z0-9@-])""",
    RegexOption.IGNORE_CASE,
)

/** 이 뒤에 오는 주소는 앞에 적은 링크의 일부이다. 쉼표, 괄호, 가운뎃점으로 붙인 것은 다른 링크로 센다. */
private const val INSIDE_LINK = "/=&?#%:~+"

private data class Destination(val end: Int, val mail: Boolean)

/** 글에 적힌 링크와 메일 주소. 빈칸 없이 붙여 적어도 따로 센다. */
private fun destinationsIn(text: String): List<Destination> {
    val found = mutableListOf<Destination>()
    var wordEnd = 0
    for (match in destinationPattern.findAll(text)) {
        val start = match.range.first
        val mail = match.groups[1] != null
        if (start >= wordEnd) {
            wordEnd = start
            while (wordEnd < text.length && !text[wordEnd].isWhitespace()) wordEnd++
        } else if (!found.last().mail) {
            if (text[start - 1] in INSIDE_LINK) continue
            found[found.lastIndex] = Destination(start, mail = false)
        }
        found += Destination(if (mail) match.range.last + 1 else wordEnd, mail)
    }
    return found
}

/** 접은 글에서 가려진 것. */
internal data class HiddenText(val chars: Int, val links: Int, val addresses: Int) {
    val label: String get() = "나머지 %,d자 보기".format(Locale.ROOT, chars)

    /** 가려진 채로 승인하면 안 될 만한 것. 없으면 null이다. */
    val warning: String?
        get() = listOfNotNull(
            if (links > 0) "링크 ${links}개" else null,
            if (addresses > 0) "메일 주소 ${addresses}개" else null,
        ).takeIf { it.isNotEmpty() }?.joinToString(" · ", prefix = "가려진 ")
}

/** [text]를 [visible]자까지만 보일 때 가려지는 것. 중간에서 잘린 링크와 주소는 끝을 볼 수 없으므로 가려진 것으로 센다. */
internal fun hiddenText(text: String, visible: Int): HiddenText? {
    val rest = text.substring(visible).trim()
    if (rest.isEmpty()) return null
    val (addresses, links) = destinationsIn(text).filter { it.end > visible }.partition { it.mail }
    return HiddenText(rest.codePointCount(0, rest.length), links.size, addresses.size)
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
