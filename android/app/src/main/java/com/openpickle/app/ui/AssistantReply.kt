package com.openpickle.app.ui

import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

internal enum class ReplyStyle { Plain, Heading, Bold, Code, Link }

/** [strong] 은 굵은 글이나 제목 안에 있는 링크와 코드다. */
internal data class ReplySpan(
    val text: String,
    val style: ReplyStyle = ReplyStyle.Plain,
    val url: String? = null,
    val strong: Boolean = false,
)

/** 답에서 링크로 여는 곳. 서버가 읽은 주소인지 볼 때 쓰는 식(server/app/tools/addresses.py)과 같아야 한다. */
private const val LINK = """\[([^\[\]\n]{1,240})]\((https?://[^\s()<>]+)\)"""
private const val BARE_ADDRESS = """https?://[^\s<>"`|\\*\[\]]+"""
private const val CODE_SPAN = """`([^`\n]+)`"""
private val particle = Regex("""(?:'|(?<=[A-Za-z0-9]))(?:에서(?:는|도)?|에(?:는|도)?|은|는|을|를|이|가|으?로(?:는|도)?|와|과|의|도|만|까지|부터|이?라고|입니다|이에요|예요|이고|이며)$""")
private const val MARKS = ".,;:!?'"
private val inlineMarkup = Regex("$LINK|$BARE_ADDRESS|$CODE_SPAN|" + """(?<!\*)(?!(?<=[\p{L}\p{N}])\*+@)\*{2,3}(?!\*)""", RegexOption.IGNORE_CASE)
private val boldName = Regex("""\*{2,3}([^*]+)\*{2,3}""")
private val loneStar = Regex("""(?<!\*)\*(?!\*)""")
private val heading = Regex("""^#{1,6}\s+""")
private val headingMark = Regex("""#{1,6}[\s*]*""")
private val bullet = Regex("""^(\s*)[-*]\s+""")

/** 답을 위에서부터 그릴 조각. 표의 첫 줄은 제목이다. */
internal sealed interface ReplyBlock {
    data class Prose(val spans: List<ReplySpan>) : ReplyBlock
    data class Quote(val spans: List<ReplySpan>) : ReplyBlock
    data class Table(val rows: List<List<List<ReplySpan>>>) : ReplyBlock
    data object Rule : ReplyBlock
}

private val tableRule = Regex("""^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$""")
private val rule = Regex("""^\s*(-{3,}|\*{3,}|_{3,})\s*$""")
private val quote = Regex("""^\s{0,3}(>\s?)+""")
private val cellBreak = Regex("""<br\s*/?>""", RegexOption.IGNORE_CASE)
private val columnEdge = Regex("""(?<!\\)\|""")

/** [arriving] 은 답이 아직 오는 중인지. 그동안은 답의 마지막 줄에서 닫히지 않은 ** 와 글이 아직 없는 제목 표시를 감춘다. */
internal fun parseReplyBlocks(text: String, arriving: Boolean = false): List<ReplyBlock> = buildList {
    val lines = text.lines().let { if (arriving && headingMark.matches(it.last())) it.dropLast(1) + "" else it }
    val prose = mutableListOf<String>()
    fun flush(open: Boolean = false) {
        val body = prose.dropWhile(String::isBlank).dropLastWhile(String::isBlank)
        if (body.isNotEmpty()) add(ReplyBlock.Prose(parseAssistantReply(body.joinToString("\n"), open)))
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
            quote.containsMatchIn(line) -> {
                flush()
                val body = lines.drop(at).takeWhile(quote::containsMatchIn)
                val text = body.joinToString("\n") { quote.replaceFirst(it, "") }.trim('\n')
                at += body.size - 1
                if (text.isNotBlank()) add(ReplyBlock.Quote(parseAssistantReply(text, arriving && at == lines.lastIndex)))
            }
            '|' in line && next != null && '|' in next && tableRule.matches(next) &&
                cells(line).size == cells(next).size -> {
                flush()
                val body = lines.drop(at + 2).takeWhile { '|' in it }
                val width = cells(line).size
                at += 1 + body.size
                val open = arriving && at == lines.lastIndex
                add(ReplyBlock.Table((listOf(line) + body).mapIndexed { index, row ->
                    fit(cells(row), width).map { parseAssistantReply(it, open && index == body.size) }
                }))
            }
            rule.matches(line) -> {
                flush()
                add(ReplyBlock.Rule)
            }
            else -> prose += line
        }
        at++
    }
    flush(arriving && lines.last().isNotBlank())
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

/** 알림처럼 글만 보일 곳에 쓴다. [say] 는 조각 하나를 글로 적는다. */
internal fun replyPlainText(text: String, say: (ReplySpan) -> String = ReplySpan::text): String = parseReplyBlocks(text).mapNotNull { block ->
    when (block) {
        is ReplyBlock.Prose -> block.spans.joinToString("", transform = say)
        is ReplyBlock.Quote -> block.spans.joinToString("", transform = say)
        is ReplyBlock.Table -> block.rows.joinToString("\n") { row ->
            row.map { cell -> cell.joinToString("", transform = say) }.filter(String::isNotBlank).joinToString(" · ")
        }
        ReplyBlock.Rule -> null
    }
}.joinToString("\n\n").trim()

/** Reply text is data: no HTML, images, scripts, or URI schemes other than HTTP(S). */
internal fun parseAssistantReply(text: String, arriving: Boolean = false): List<ReplySpan> = buildList {
    var inCode = false
    val lines = text.lines()
    lines.forEachIndexed { index, original ->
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
        var bold = false
        fun say(words: String) {
            if (words.isNotEmpty()) add(ReplySpan(words, if (bold && !isHeading) ReplyStyle.Bold else style))
        }
        if (isHeading && inlineMarkup.matchesAt(line, 0)) add(ReplySpan("", ReplyStyle.Heading))
        val open = arriving && index == lines.lastIndex
        val matches = inlineMarkup.findAll(line).toList()
        var pos = 0
        matches.forEachIndexed { at, match ->
            say(line.substring(pos, match.range.first))
            pos = match.range.last + 1
            val label = match.groups[1]?.value
            val link = match.groups[2]?.value
            when {
                label != null && link != null -> {
                    val url = safeReplyUrl(link)
                    val name = boldName.replace(label, "$1")
                    if (url == null) say(match.value)
                    else add(ReplySpan("$name (${url.host})", ReplyStyle.Link, url.toString(), bold || isHeading || name != label))
                }
                match.groups[3] != null -> add(ReplySpan(match.groupValues[3], ReplyStyle.Code, strong = bold || isHeading))
                match.value[0] == '*' ->
                    if (bold) bold = false
                    else if (closes(line, matches.subList(at, matches.size)) || open && startsBold(line, match.range)) bold = true
                    else say(match.value)
                else -> {
                    val candidate = bareLinkText(match.value)
                    val url = safeReplyUrl(candidate)
                    if (url == null) say(match.value)
                    else {
                        add(ReplySpan(candidate, ReplyStyle.Link, url.toString(), bold || isHeading))
                        say(match.value.substring(candidate.length))
                    }
                }
            }
        }
        say(line.substring(pos).let { if (bold) it.removeSuffix("*") else it })
    }
}

/** 첫 표시인 ** 를 닫는 표시가 같은 줄에 있는지. 사이에 별 하나가 따로 있으면 파일 경로처럼 표시가 아닌 글이다. */
private fun closes(line: String, matches: List<MatchResult>): Boolean {
    val close = (1..matches.lastIndex).firstOrNull { matches[it].value[0] == '*' } ?: return false
    return matches.subList(0, close + 1).zipWithNext().none { (a, b) ->
        loneStar.containsMatchIn(line.substring(a.range.last + 1, b.range.first))
    }
}

/** 답이 오는 중이라 아직 닫히지 않은 ** 로 굵은 글이 시작되는지. 곱셈(2**3)은 그대로 둔다. */
private fun startsBold(line: String, mark: IntRange): Boolean {
    val before = line.getOrNull(mark.first - 1)
    val after = line.getOrNull(mark.last + 1)
    return when {
        after == null -> true
        after.isWhitespace() -> false
        before == null || !(before.isLetterOrDigit() || before == ')') -> true
        else -> before.code > 127 || after.code > 127
    }
}

/**
 * 간격과 들여쓰기가 같은 줄의 묶음. [marker] 는 글머리나 들여 쓴 빈칸이고, 넘어간 줄은 그 뒤에 맞춘다.
 * [gap] 은 앞 묶음과의 간격(sp), [breaks] 는 그 사이의 줄바꿈 수다.
 */
internal data class ReplyParagraph(
    val spans: List<ReplySpan>,
    val marker: String,
    val isHeading: Boolean,
    val gap: Int,
    val breaks: Int,
)

private val lineStart = Regex("""^\s{0,8}(?:(?:•|\d{1,3}[.)])\s+)?""")

internal fun replyParagraphs(spans: List<ReplySpan>): List<ReplyParagraph> {
    val lines = mutableListOf(mutableListOf<ReplySpan>())
    spans.forEach { if (it.text == "\n") lines += mutableListOf<ReplySpan>() else lines.last() += it }
    return buildList {
        var breaks = 0
        lines.forEach { line ->
            breaks++
            if (line.all { it.text.isBlank() && it.style != ReplyStyle.Code }) return@forEach
            val marker = line.first().takeIf { it.style == ReplyStyle.Plain }?.let { lineStart.find(it.text)?.value }.orEmpty()
            val isHeading = line.any { it.style == ReplyStyle.Heading }
            val before = lastOrNull()
            val gap = when {
                before == null -> 0
                isHeading -> 18
                before.isHeading -> 6
                breaks > 1 -> 12
                marker.isNotBlank() || marker.isEmpty() && before.marker.isNotEmpty() -> 6
                marker != before.marker -> 2
                else -> 0
            }
            if (before != null && gap == 0) {
                set(lastIndex, before.copy(spans = before.spans + ReplySpan("\n") + line))
            } else {
                add(ReplyParagraph(line, marker, isHeading, gap, minOf(breaks, 2)))
            }
            breaks = 0
        }
    }
}

/** 글에 그냥 적은 주소에서 뒤에 붙은 괄호, 문장부호, 조사를 뺀다. */
private fun bareLinkText(text: String): String {
    var depth = 0
    val inside = text.takeWhile { char ->
        depth += when (char) { '(' -> 1; ')' -> -1; else -> 0 }
        depth >= 0
    }
    val marks = MARKS.toCharArray()
    return particle.replace(inside.trimEnd(*marks), "").trimEnd(*marks)
}

private fun safeReplyUrl(text: String) = text.toHttpUrlOrNull()
    ?.takeIf { it.username.isEmpty() && it.password.isEmpty() }
