package com.openpickle.app.ui.old

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.*
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import com.openpickle.app.ui.theme.MonoCodeSpan

import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

internal enum class ReplyStyle { Plain, Heading, Bold, Code, Link }

internal data class ReplySpan(val text: String, val style: ReplyStyle = ReplyStyle.Plain, val url: String? = null)

private val inlineMarkup = Regex("""\[([^\[\]\n]{1,240})]\((https?://[^\s()<>]+)\)|https?://[^\s<>`\[\]\"*]+|\*\*([^*\n]+)\*\*|`([^`\n]+)`""", RegexOption.IGNORE_CASE)
private val heading = Regex("""^#{1,6}\s+""")
private val bullet = Regex("""^(\s*)[-*]\s+""")

/** 답을 위에서부터 그릴 조각. 표의 첫 줄은 제목이다. */
internal sealed interface ReplyBlock {
    data class Prose(val spans: List<ReplySpan>) : ReplyBlock
    data class Table(val rows: List<List<List<ReplySpan>>>) : ReplyBlock
    data object Rule : ReplyBlock
}

private val tableRule = Regex("""^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$""")
private val rule = Regex("""^\s*(-{3,}|\*{3,}|_{3,})\s*$""")
private val cellBreak = Regex("""<br\s*/?>""", RegexOption.IGNORE_CASE)
private val columnEdge = Regex("""(?<!\\)\|""")

internal fun parseReplyBlocks(text: String): List<ReplyBlock> = buildList {
    val lines = text.lines()
    val prose = mutableListOf<String>()
    fun flush() {
        val body = prose.dropWhile(String::isBlank).dropLastWhile(String::isBlank)
        if (body.isNotEmpty()) add(ReplyBlock.Prose(parseAssistantReply(body.joinToString("\n"))))
        prose.clear()
    }
    var inCode = false
    var at = 0
    while (at < lines.size) {
        val line = lines[at]
        val next = lines.getOrNull(at + 1)
        if (line.trimStart().startsWith("```")) inCode = !inCode
        when {
            inCode -> prose += line
            '|' in line && next != null && '|' in next && tableRule.matches(next) &&
                cells(line).size == cells(next).size -> {
                flush()
                val body = lines.drop(at + 2).takeWhile { '|' in it }
                val width = cells(line).size
                add(ReplyBlock.Table((listOf(line) + body).map { row -> fit(cells(row), width).map(::parseAssistantReply) }))
                at += 1 + body.size
            }
            rule.matches(line) -> {
                flush()
                add(ReplyBlock.Rule)
            }
            else -> prose += line
        }
        at++
    }
    flush()
}

private fun cells(row: String): List<String> =
    row.trim().removePrefix("|").replace(Regex("""(?<!\\)\|$"""), "").split(columnEdge)
        .map { it.trim().replace("\\|", "|").replace(cellBreak, "\n") }

/** 모델이 칸을 빠뜨리거나 더 적어도 내용을 버리지 않는다. */
private fun fit(row: List<String>, width: Int): List<String> =
    if (row.size <= width) row + List(width - row.size) { "" }
    else row.take(width - 1) + row.drop(width - 1).joinToString(" | ")

/** 한글은 두 칸으로 센 가장 긴 줄의 너비. */
internal fun displayWidth(text: String): Int =
    text.lines().maxOf { line -> line.length + line.count { it.code >= 0x1100 } }

private const val LONGEST_WORD = 160f

/**
 * 표의 칸 너비. words 는 칸마다 가장 긴 낱말, lines 는 가장 긴 줄의 너비다.
 * 낱말이 끊기지 않는 너비를 먼저 주고, 남는 너비는 조금만 더 있으면 한 줄이 되는 칸부터 채운다.
 */
internal fun columnWidths(words: List<Float>, lines: List<Float>, available: Float): List<Float> {
    val least = words.map { minOf(it, LONGEST_WORD) }
    if (lines.sum() <= available) return lines.map { it * available / lines.sum() }
    if (least.sum() > available) return least.zip(lines) { word, line -> maxOf(word, minOf(line, LONGEST_WORD)) }
    val widths = least.toMutableList()
    var spare = available - least.sum()
    least.indices.sortedBy { lines[it] - least[it] }.forEachIndexed { done, column ->
        val more = minOf(lines[column] - least[column], spare / (least.size - done))
        widths[column] += more
        spare -= more
    }
    return widths
}

/** 알림처럼 글만 보일 곳에 쓴다. */
internal fun replyPlainText(text: String): String = parseReplyBlocks(text).mapNotNull { block ->
    when (block) {
        is ReplyBlock.Prose -> block.spans.joinToString("") { it.text }
        is ReplyBlock.Table -> block.rows.joinToString("\n") { row ->
            row.map { cell -> cell.joinToString("") { it.text } }.filter(String::isNotBlank).joinToString(" · ")
        }
        ReplyBlock.Rule -> null
    }
}.joinToString("\n\n").trim()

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
@Composable
internal fun AssistantReplyText(reply: String) {
    val blocks = remember(reply) { parseReplyBlocks(reply) }
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        blocks.forEach { block ->
            when (block) {
                is ReplyBlock.Prose -> Text(replyText(block.spans), style = MaterialTheme.typography.bodyLarge)
                is ReplyBlock.Table -> ReplyTable(block.rows)
                ReplyBlock.Rule -> HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            }
        }
    }
}

/** 낱말이 칸 안에서 끊기지 않게 하고, 그러면 화면에 다 들어가지 않는 표는 가로로 민다. */
@Composable
private fun ReplyTable(rows: List<List<List<ReplySpan>>>) {
    val measurer = rememberTextMeasurer()
    val density = LocalDensity.current
    val style = MaterialTheme.typography.bodyMedium.copy(fontWeight = FontWeight.SemiBold)
    val line = MaterialTheme.colorScheme.outlineVariant
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val widths = remember(rows, maxWidth, density, style) {
            fun widest(texts: List<String>) = with(density) {
                texts.distinct().sortedByDescending(::displayWidth).take(3)
                    .maxOf { measurer.measure(it, style, softWrap = false).size.width }.toDp().value + 12
            }
            val columns = rows.first().indices.map { column -> rows.map { row -> row[column].joinToString("") { it.text } } }
            columnWidths(
                words = columns.map { cells -> widest(cells.flatMap { it.split(' ', '\n') }) },
                lines = columns.map { cells -> widest(cells.flatMap(String::lines)) },
                available = maxWidth.value,
            )
        }
        Column(Modifier.horizontalScroll(rememberScrollState()).width(widths.sum().dp)) {
            rows.forEachIndexed { index, row ->
                Row(Modifier.fillMaxWidth().padding(vertical = 8.dp).semantics(mergeDescendants = true) {}) {
                    row.forEachIndexed { column, cell ->
                        Text(
                            replyText(cell),
                            modifier = Modifier.width(widths[column].dp).padding(end = 10.dp),
                            style = MaterialTheme.typography.bodyMedium,
                            fontWeight = if (index == 0) FontWeight.SemiBold else null,
                            color = if (index == 0) MaterialTheme.colorScheme.onSurfaceVariant
                            else MaterialTheme.colorScheme.onSurface,
                        )
                    }
                }
                if (index < rows.lastIndex) HorizontalDivider(color = line)
            }
        }
    }
}

@Composable
private fun replyText(spans: List<ReplySpan>): AnnotatedString {
    val ink = MaterialTheme.colorScheme.onSurface
    return remember(spans, ink) {
        buildAnnotatedString {
            spans.forEach { span ->
                when (span.style) {
                    ReplyStyle.Link -> withLink(
                        LinkAnnotation.Url(
                            checkNotNull(span.url),
                            TextLinkStyles(style = SpanStyle(color = ink, textDecoration = TextDecoration.Underline)),
                        ),
                    ) { append(span.text) }
                    ReplyStyle.Bold, ReplyStyle.Heading ->
                        withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append(span.text) }
                    ReplyStyle.Code ->
                        withStyle(SpanStyle(fontFamily = FontFamily.Monospace, fontSize = MonoCodeSpan.fontSize)) { append(span.text) }
                    ReplyStyle.Plain -> append(span.text)
                }
            }
        }
    }
}
