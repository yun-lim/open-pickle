package com.openpickle.app.machub

import java.lang.Character.UnicodeScript

/** 글자로 분류되지만 아무것도 그리지 않는 문자(한글 채움 문자, 점자 빈칸). */
private val INVISIBLE_LETTERS = setOf(0x115f, 0x1160, 0x3164, 0xffa0, 0x2800)
private val HIDDEN_TYPES = setOf(
    Character.CONTROL, Character.FORMAT, Character.LINE_SEPARATOR, Character.PARAGRAPH_SEPARATOR,
    Character.PRIVATE_USE, Character.UNASSIGNED, Character.SURROGATE, Character.SPACE_SEPARATOR,
).map(Byte::toInt).toSet()
private val LOOKALIKE_SCRIPTS = setOf(
    UnicodeScript.CYRILLIC, UnicodeScript.GREEK, UnicodeScript.ARMENIAN, UnicodeScript.CHEROKEE,
)
private val RTL_SCRIPTS = setOf(
    UnicodeScript.HEBREW, UnicodeScript.ARABIC, UnicodeScript.SYRIAC, UnicodeScript.THAANA, UnicodeScript.NKO,
)

internal enum class TextWarning(val text: String) {
    HiddenChars("보이지 않는 문자가 들어 있습니다."),
    LookalikeScript("영문과 닮은 다른 나라 문자가 들어 있습니다."),
    RtlText("오른쪽에서 왼쪽으로 쓰는 문자가 들어 있습니다."),
    Fullwidth("전각 문자가 들어 있습니다."),
}

/** 서명된 글을 화면에 그릴 수 있게 바꾼 것. 숨은 문자는 사라지지 않고 표기로 드러난다. */
internal data class VisibleText(val text: String, val warnings: Set<TextWarning>)

private fun isHidden(codePoint: Int): Boolean = codePoint != ' '.code && (
    Character.getType(codePoint) in HIDDEN_TYPES || codePoint in INVISIBLE_LETTERS ||
        codePoint in 0xfe00..0xfe0f || codePoint in 0xe0100..0xe01ef
    )

/** 원문의 어떤 글자도 조용히 버리지 않는다. 해시는 언제나 원래 바이트로 계산한다. */
internal fun visualize(raw: String): VisibleText {
    val warnings = sortedSetOf<TextWarning>()
    val text = buildString {
        raw.codePoints().forEach { codePoint ->
            when {
                codePoint == '\n'.code -> append("↵\n")
                codePoint == '\t'.code -> append('→')
                isHidden(codePoint) -> {
                    warnings += TextWarning.HiddenChars
                    append("⟦U+%04X⟧".format(java.util.Locale.ROOT, codePoint))
                }
                else -> appendCodePoint(codePoint)
            }
            val script = UnicodeScript.of(codePoint)
            if (script in LOOKALIKE_SCRIPTS) warnings += TextWarning.LookalikeScript
            if (script in RTL_SCRIPTS) warnings += TextWarning.RtlText
            if (codePoint in 0xff01..0xff5e) warnings += TextWarning.Fullwidth
        }
    }
    return VisibleText(text, warnings)
}
