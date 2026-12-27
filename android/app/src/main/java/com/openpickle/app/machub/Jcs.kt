package com.openpickle.app.machub

/** 실패 까닭. 이름은 벡터 jcs-v1.json 의 error 값과 같다. */
internal enum class JcsError {
    Syntax, DuplicateKey, NonInteger, UnsafeInteger, NegativeZero, LoneSurrogate, InvalidKey, DepthExceeded, UnsupportedType,
}

internal class JcsException(val error: JcsError) : IllegalArgumentException(error.name)

private const val MAX_DEPTH = 64
private val KEY_PATTERN = Regex("[a-z][a-z0-9_]{0,63}")
private val NUMBER_PATTERN = Regex("-?(?:0|[1-9][0-9]*)(\\.[0-9]+)?([eE][+-]?[0-9]+)?")

private fun fail(error: JcsError): Nothing = throw JcsException(error)

/**
 * 중복 키·부동소수·-0·안전 범위 밖 정수·짝 없는 서로게이트를 거부하는 JSON 파서.
 * 값은 Map<String, Any?> / List<Any?> / String / Long / Boolean / null 이다.
 */
internal fun parseStrict(text: String): Any? = StrictParser(text).document()

@Suppress("UNCHECKED_CAST")
internal fun asObject(value: Any?): Map<String, Any?>? = value as? Map<String, Any?>

private class StrictParser(private val text: String) {
    private var position = 0

    fun document(): Any? {
        if (!isWellFormed(text)) fail(JcsError.LoneSurrogate)
        skipWhitespace()
        val value = value(0)
        skipWhitespace()
        if (position != text.length) fail(JcsError.Syntax)
        return value
    }

    private fun peek(): Char? = text.getOrNull(position)

    private fun skipWhitespace() {
        while (peek().let { it == ' ' || it == '\t' || it == '\n' || it == '\r' }) position++
    }

    private fun expect(char: Char) {
        if (peek() != char) fail(JcsError.Syntax)
        position++
    }

    private fun value(depth: Int): Any? {
        val char = peek() ?: fail(JcsError.Syntax)
        return when {
            char == '{' -> objectValue(depth + 1)
            char == '[' -> arrayValue(depth + 1)
            char == '"' -> string()
            char == '-' || char in '0'..'9' -> number()
            text.startsWith("true", position) -> true.also { position += 4 }
            text.startsWith("false", position) -> false.also { position += 5 }
            text.startsWith("null", position) -> null.also { position += 4 }
            else -> fail(JcsError.Syntax)
        }
    }

    private fun objectValue(depth: Int): Map<String, Any?> {
        val out = LinkedHashMap<String, Any?>()
        members(depth, '{', '}') {
            if (peek() != '"') fail(JcsError.Syntax)
            val key = string()
            if (out.containsKey(key)) fail(JcsError.DuplicateKey)
            skipWhitespace()
            expect(':')
            skipWhitespace()
            out[key] = value(depth)
        }
        return out
    }

    private fun arrayValue(depth: Int): List<Any?> {
        val out = ArrayList<Any?>()
        members(depth, '[', ']') { out.add(value(depth)) }
        return out
    }

    private inline fun members(depth: Int, open: Char, close: Char, member: () -> Unit) {
        if (depth > MAX_DEPTH) fail(JcsError.DepthExceeded)
        expect(open)
        skipWhitespace()
        if (peek() == close) {
            position++
            return
        }
        while (true) {
            skipWhitespace()
            member()
            skipWhitespace()
            if (peek() != ',') break
            position++
        }
        expect(close)
    }

    private fun number(): Long {
        val match = NUMBER_PATTERN.find(text, position)?.takeIf { it.range.first == position } ?: fail(JcsError.Syntax)
        position += match.value.length
        if (match.groups[1] != null || match.groups[2] != null) fail(JcsError.NonInteger)
        if (match.value == "-0") fail(JcsError.NegativeZero)
        return match.value.toLongOrNull()?.takeIf { it in -MAX_SAFE_INTEGER..MAX_SAFE_INTEGER }
            ?: fail(JcsError.UnsafeInteger)
    }

    private fun string(): String {
        expect('"')
        val out = StringBuilder()
        while (true) {
            val char = peek() ?: fail(JcsError.Syntax)
            position++
            when {
                char == '"' -> return out.toString()
                char < ' ' -> fail(JcsError.Syntax)
                char == '\\' -> escape(out)
                else -> out.append(char)
            }
        }
    }

    private fun escape(out: StringBuilder) {
        val char = peek() ?: fail(JcsError.Syntax)
        position++
        when (char) {
            '"', '\\', '/' -> out.append(char)
            'b' -> out.append('\b')
            'f' -> out.append('\u000c')
            'n' -> out.append('\n')
            'r' -> out.append('\r')
            't' -> out.append('\t')
            'u' -> {
                val unit = hexUnit()
                if (unit.isLowSurrogate()) fail(JcsError.LoneSurrogate)
                out.append(unit)
                if (unit.isHighSurrogate()) {
                    if (!text.startsWith("\\u", position)) fail(JcsError.LoneSurrogate)
                    position += 2
                    val low = hexUnit()
                    if (!low.isLowSurrogate()) fail(JcsError.LoneSurrogate)
                    out.append(low)
                }
            }
            else -> fail(JcsError.Syntax)
        }
    }

    private fun hexUnit(): Char {
        if (position + 4 > text.length) fail(JcsError.Syntax)
        val hex = text.substring(position, position + 4)
        if (!hex.all { it in '0'..'9' || it in 'a'..'f' || it in 'A'..'F' }) fail(JcsError.Syntax)
        position += 4
        return hex.toInt(16).toChar()
    }
}

private fun isWellFormed(text: String): Boolean {
    var index = 0
    while (index < text.length) {
        val char = text[index]
        if (char.isLowSurrogate()) return false
        if (char.isHighSurrogate()) {
            if (index + 1 >= text.length || !text[index + 1].isLowSurrogate()) return false
            index++
        }
        index++
    }
    return true
}

/** JCS 프로파일 직렬화(RFC 8785 의 정수 전용 부분집합). */
internal fun canonicalize(value: Any?): String = StringBuilder().also { write(value, 0, it) }.toString()

private fun write(value: Any?, depth: Int, out: StringBuilder) {
    when (value) {
        null -> out.append("null")
        is Boolean -> out.append(value)
        is Int -> out.append(value)
        is Long -> {
            if (value !in -MAX_SAFE_INTEGER..MAX_SAFE_INTEGER) fail(JcsError.UnsafeInteger)
            out.append(value)
        }
        is String -> writeString(value, out)
        is List<*> -> {
            if (depth + 1 > MAX_DEPTH) fail(JcsError.DepthExceeded)
            out.append('[')
            value.forEachIndexed { index, item ->
                if (index > 0) out.append(',')
                write(item, depth + 1, out)
            }
            out.append(']')
        }
        is Map<*, *> -> {
            if (depth + 1 > MAX_DEPTH) fail(JcsError.DepthExceeded)
            val keys = value.keys.map { key ->
                (key as? String)?.takeIf(KEY_PATTERN::matches) ?: fail(JcsError.InvalidKey)
            }.sorted()
            out.append('{')
            keys.forEachIndexed { index, key ->
                if (index > 0) out.append(',')
                writeString(key, out)
                out.append(':')
                write(value[key], depth + 1, out)
            }
            out.append('}')
        }
        else -> fail(JcsError.UnsupportedType)
    }
}

private fun writeString(value: String, out: StringBuilder) {
    if (!isWellFormed(value)) fail(JcsError.LoneSurrogate)
    out.append('"')
    for (char in value) {
        when (char) {
            '"' -> out.append("\\\"")
            '\\' -> out.append("\\\\")
            '\b' -> out.append("\\b")
            '\t' -> out.append("\\t")
            '\n' -> out.append("\\n")
            '\u000c' -> out.append("\\f")
            '\r' -> out.append("\\r")
            else -> if (char < ' ') out.append("\\u%04x".format(java.util.Locale.ROOT, char.code)) else out.append(char)
        }
    }
    out.append('"')
}
