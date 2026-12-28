package com.openpickle.app.ui

import com.openpickle.app.data.RuntimeApiClient.ChatMessageDto
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** 서버가 내보낸 대화에서 글로 옮기는 것. */
@Serializable
internal data class ExportedChat(
    @SerialName("exported_at") val exportedAt: String = "",
    val messages: List<ChatMessageDto>,
)

private const val QUOTE_CHARS = 60
private val dayFormat = DateTimeFormatter.ofPattern("yyyy년 M월 d일 EEEE", Locale.KOREAN)
private val timeFormat = DateTimeFormatter.ofPattern("a h:mm", Locale.KOREAN)

/** 내보낸 대화를 누구나 읽을 글로 옮긴다. 비서의 글은 화면에 보이는 대로 적고, 눌러 볼 수 없으므로 링크의 주소를 모두 적는다. */
internal fun chatText(chat: ExportedChat, zone: ZoneId = ZoneId.systemDefault()): String = buildString {
    val bubbles = chat.messages.toBubbles()
    val quotes = quotes(bubbles)
    appendLine("오픈 피클 대화")
    serverTime(chat.exportedAt)?.atZone(zone)?.let { appendLine("내보낸 때: ${dayFormat.format(it)} ${timeFormat.format(it)}") }
    appendLine("글 ${bubbles.size}개. 사진과 파일은 이름만 적혀 있습니다.")
    var day: LocalDate? = null
    for (bubble in bubbles) {
        val at = bubble.createdAt?.atZone(zone)
        if (at != null && at.toLocalDate() != day) {
            day = at.toLocalDate()
            append("\n\n──── ${dayFormat.format(at)} ────\n")
        }
        appendLine()
        appendLine(listOfNotNull(if (bubble.fromUser) "나" else "오픈 피클", at?.let(timeFormat::format)).joinToString(" · "))
        quotes[bubble.id]?.let { appendLine("(\"${it.line.shortened()}\"에 답장)") }
        val text = if (bubble.fromUser) bubble.text else replyPlainText(bubble.text, ReplySpan::withAddress)
        if (text.isNotBlank()) appendLine(text.trim())
        bubble.attachments.forEach { appendLine("[${fileLabel(it)}] ${it.name}") }
    }
}

private fun String.shortened(): String {
    if (length <= QUOTE_CHARS) return this
    val end = if (this[QUOTE_CHARS - 1].isHighSurrogate()) QUOTE_CHARS - 1 else QUOTE_CHARS
    return substring(0, end).trim() + "…"
}

/** 이름을 붙인 링크는 화면에 "이름 (사이트)" 로 보인다. 그 자리에 주소를 모두 적는다. */
private fun ReplySpan.withAddress(): String =
    if (style == ReplyStyle.Link && ' ' in text) "${text.substringBeforeLast(" (")} ($url)" else text
