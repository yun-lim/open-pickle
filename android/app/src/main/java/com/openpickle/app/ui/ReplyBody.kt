package com.openpickle.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.ParagraphStyle
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.LineHeightStyle
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextIndent
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.openpickle.app.ui.theme.LocalOpenPickleColors
import com.openpickle.app.ui.theme.MonoCodeSpan

private val WholeLines = LineHeightStyle(LineHeightStyle.Alignment.Center, LineHeightStyle.Trim.None)
/** 글자보다 낮은 줄은 Compose 가 글자 위쪽이 잘리지 않게 다시 높인다. 위를 맞추면 정한 높이 그대로다. */
private val LowLines = LineHeightStyle(LineHeightStyle.Alignment.Bottom, LineHeightStyle.Trim.None)

@Composable
internal fun AssistantReplyText(reply: String, arriving: Boolean) {
    val blocks = remember(reply, arriving) { parseReplyBlocks(reply, arriving) }
    Column {
        blocks.forEachIndexed { index, block ->
            val isHeading = block is ReplyBlock.Prose && block.spans.firstOrNull()?.style == ReplyStyle.Heading
            // 간격을 글로 두어야 여러 조각을 함께 복사할 때 줄이 나뉜다.
            if (index > 0) {
                Text("\n", Modifier.height(with(LocalDensity.current) { (if (isHeading) 18 else 12).sp.toDp() }).clearAndSetSemantics {})
            }
            when (block) {
                is ReplyBlock.Prose -> ReplyProse(block.spans, MaterialTheme.colorScheme.onSurface)
                is ReplyBlock.Quote -> Row(Modifier.height(IntrinsicSize.Min)) {
                    Box(Modifier.width(2.dp).fillMaxHeight().background(LocalOpenPickleColors.current.minor))
                    ReplyProse(block.spans, MaterialTheme.colorScheme.onSurfaceVariant, Modifier.padding(start = 10.dp))
                }
                is ReplyBlock.Table -> ReplyTable(block.rows)
                ReplyBlock.Rule -> HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            }
        }
    }
}

/** 복사할 때 줄바꿈이 남도록 글 하나로 그린다. 묶음 사이의 줄바꿈은 낮은 줄로 그려 간격으로 쓴다. */
@Composable
private fun ReplyProse(spans: List<ReplySpan>, ink: Color, modifier: Modifier = Modifier) {
    val measurer = rememberTextMeasurer()
    val density = LocalDensity.current
    val body = MaterialTheme.typography.bodyLarge.copy(lineHeightStyle = WholeLines)
    val title = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.Bold)
    val widths = remember(density, body) { mutableMapOf<String, TextUnit>() }
    val text = remember(spans, ink, density, body, title) {
        fun widthOf(marker: String) = widths.getOrPut(marker) {
            with(density) { measurer.measure("$marker.", body).getHorizontalPosition(marker.length, usePrimaryDirection = true).toSp() }
        }
        buildAnnotatedString {
            replyParagraphs(spans).forEach { paragraph ->
                if (paragraph.gap > 0) {
                    val low = (paragraph.gap.toFloat() / (paragraph.breaks + 1)).sp
                    withStyle(ParagraphStyle(lineHeight = low, lineHeightStyle = LowLines)) {
                        append("\n".repeat(paragraph.breaks))
                    }
                }
                val indent = if (paragraph.marker.isEmpty()) TextIndent.None else TextIndent(restLine = widthOf(paragraph.marker))
                val lineHeight = if (paragraph.isHeading) title.lineHeight else body.lineHeight
                withStyle(ParagraphStyle(lineHeight = lineHeight, textIndent = indent)) {
                    withStyle(if (paragraph.isHeading) title.toSpanStyle() else SpanStyle()) { appendReply(paragraph.spans, ink) }
                }
            }
        }
    }
    Text(text, modifier, color = ink, style = body)
}

private fun AnnotatedString.Builder.appendReply(spans: List<ReplySpan>, ink: Color) = spans.forEach { span ->
    val weight = if (span.strong || span.style == ReplyStyle.Bold) FontWeight.Bold else null
    when (span.style) {
        ReplyStyle.Link -> withLink(
            LinkAnnotation.Url(
                checkNotNull(span.url),
                TextLinkStyles(SpanStyle(color = ink, fontWeight = weight, textDecoration = TextDecoration.Underline)),
            ),
        ) { append(span.text) }
        ReplyStyle.Code ->
            withStyle(SpanStyle(fontFamily = FontFamily.Monospace, fontSize = MonoCodeSpan.fontSize, fontWeight = weight)) { append(span.text) }
        else -> withStyle(SpanStyle(fontWeight = weight)) { append(span.text) }
    }
}

/** 낱말이 칸 안에서 끊기지 않게 하고, 그러면 화면에 다 들어가지 않는 표는 가로로 민다. */
@Composable
private fun ReplyTable(rows: List<List<List<ReplySpan>>>) {
    val measurer = rememberTextMeasurer()
    val density = LocalDensity.current
    val style = MaterialTheme.typography.bodyMedium.copy(fontWeight = FontWeight.Bold)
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
                        val ink = if (index == 0) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface
                        Text(
                            remember(cell, ink) { buildAnnotatedString { appendReply(cell, ink) } },
                            modifier = Modifier.width(widths[column].dp).padding(end = 10.dp),
                            style = MaterialTheme.typography.bodyMedium,
                            fontWeight = if (index == 0) FontWeight.SemiBold else null,
                            color = ink,
                        )
                    }
                }
                if (index < rows.lastIndex) HorizontalDivider(color = line)
            }
        }
    }
}
