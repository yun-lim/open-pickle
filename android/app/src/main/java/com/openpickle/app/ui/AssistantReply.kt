package com.openpickle.app.ui

import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

internal enum class ReplyStyle { Plain, Heading, Bold, Code, Link }

internal data class ReplySpan(val text: String, val style: ReplyStyle = ReplyStyle.Plain, val url: String? = null)

private val inlineMarkup = Regex("""\[([^\[\]\n]{1,240})]\((https?://[^\s()<>]+)\)|https?://[^\s<>`\[\]\"*]+|\*\*([^*\n]+)\*\*|`([^`\n]+)`""", RegexOption.IGNORE_CASE)
private val heading = Regex("""^#{1,6}\s+""")
private val bullet = Regex("""^(\s*)[-*]\s+""")

/** Reply text is data: no HTML, images, scripts, or URI schemes other than HTTP(S). */
internal fun parseAssistantReply(text: String): List<ReplySpan> = buildList {
    var inCode = false
    text.lineSequence().forEachIndexed { index, original ->
        if (index > 0) add(ReplySpan("\n"))
        if (original.trimStart().startsWith("```")) {
            inCode = !inCode
            return@forEachIndexed
        }
        if (inCode) {
            add(ReplySpan(original, ReplyStyle.Code))
            return@forEachIndexed
        }
        val isHeading = heading.containsMatchIn(original)
        val style = if (isHeading) ReplyStyle.Heading else ReplyStyle.Plain
        val line = if (isHeading) heading.replaceFirst(original, "") else bullet.replaceFirst(original, "\$1• ")
        var pos = 0
        for (match in inlineMarkup.findAll(line)) {
            if (pos < match.range.first) add(ReplySpan(line.substring(pos, match.range.first), style))
            val label = match.groups[1]?.value
            val link = match.groups[2]?.value
            when {
                label != null && link != null -> {
                    val url = safeReplyUrl(link)
                    if (url == null) add(ReplySpan(match.value, style))
                    else add(ReplySpan("$label (${url.host})", ReplyStyle.Link, url.toString()))
                }
                match.groups[3] != null -> add(ReplySpan(match.groupValues[3], ReplyStyle.Bold))
                match.groups[4] != null -> add(ReplySpan(match.groupValues[4], ReplyStyle.Code))
                else -> {
                    val candidate = bareLinkText(match.value)
                    val url = safeReplyUrl(candidate)
                    if (url == null) add(ReplySpan(match.value, style))
                    else {
                        add(ReplySpan(candidate, ReplyStyle.Link, url.toString()))
                        val suffix = match.value.substring(candidate.length)
                        if (suffix.isNotEmpty()) add(ReplySpan(suffix, style))
                    }
                }
            }
            pos = match.range.last + 1
        }
        if (pos < line.length) add(ReplySpan(line.substring(pos), style))
    }
}

private fun bareLinkText(text: String): String {
    var candidate = text.trimEnd('.', ',', ';', ':', '!', '?')
    while (candidate.endsWith(')') && candidate.count { it == ')' } > candidate.count { it == '(' }) {
        candidate = candidate.dropLast(1).trimEnd('.', ',', ';', ':', '!', '?')
    }
    return candidate
}

private fun safeReplyUrl(text: String) = text.toHttpUrlOrNull()
    ?.takeIf { it.username.isEmpty() && it.password.isEmpty() }
