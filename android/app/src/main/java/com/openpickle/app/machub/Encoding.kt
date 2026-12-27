package com.openpickle.app.machub

import java.nio.ByteBuffer
import java.nio.CharBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest

/** 맥헙 서명 규격 v1 의 바이트 원시형. 규격 밖 입력은 고치지 않고 거부한다. */
internal class EncodingException(message: String) : IllegalArgumentException(message)

private const val B64U_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
private const val HEX_ALPHABET = "0123456789abcdef"
internal const val MAX_SAFE_INTEGER = 9_007_199_254_740_991L

/** 짝 없는 서로게이트를 대체 문자로 바꾸지 않고 거부하는 UTF-8. */
internal fun utf8(text: String): ByteArray = try {
    val encoded = Charsets.UTF_8.newEncoder()
        .onMalformedInput(CodingErrorAction.REPORT)
        .onUnmappableCharacter(CodingErrorAction.REPORT)
        .encode(CharBuffer.wrap(text))
    ByteArray(encoded.remaining()).also(encoded::get)
} catch (_: CharacterCodingException) {
    throw EncodingException("lone surrogate")
}

internal fun concat(vararg parts: ByteArray): ByteArray {
    val out = ByteBuffer.allocate(parts.sumOf { it.size })
    parts.forEach(out::put)
    return out.array()
}

/** LP(x) = U32 big-endian 길이 ‖ x */
internal fun lp(bytes: ByteArray): ByteArray =
    ByteBuffer.allocate(4 + bytes.size).putInt(bytes.size).put(bytes).array()

internal fun lp(text: String): ByteArray = lp(utf8(text))

internal fun u64(value: Long): ByteArray {
    if (value !in 0..MAX_SAFE_INTEGER) throw EncodingException("u64 out of range")
    return ByteBuffer.allocate(8).putLong(value).array()
}

internal fun sha256(bytes: ByteArray): ByteArray = MessageDigest.getInstance("SHA-256").digest(bytes)

internal fun hexEncode(bytes: ByteArray): String = buildString(bytes.size * 2) {
    for (byte in bytes) {
        val value = byte.toInt() and 0xff
        append(HEX_ALPHABET[value shr 4]).append(HEX_ALPHABET[value and 15])
    }
}

/** 소문자 16진만 받는다. */
internal fun hexDecode(text: String): ByteArray {
    if (text.length % 2 != 0) throw EncodingException("hex length")
    return ByteArray(text.length / 2) { i ->
        val high = HEX_ALPHABET.indexOf(text[i * 2])
        val low = HEX_ALPHABET.indexOf(text[i * 2 + 1])
        if (high < 0 || low < 0) throw EncodingException("hex character")
        (high shl 4 or low).toByte()
    }
}

internal fun b64uEncode(bytes: ByteArray): String =
    java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)

/** 패딩·비알파벳·남는 비트가 0 이 아닌 비정규 인코딩을 거부한다. */
internal fun b64uDecode(text: String): ByteArray {
    if (text.length % 4 == 1) throw EncodingException("b64u length")
    return decodeBits(text, B64U_ALPHABET, 6)
}

/** 알파벳 한 글자를 [width] 비트로 읽는다. base64url 과 base32 가 함께 쓴다. */
internal fun decodeBits(text: String, alphabet: String, width: Int): ByteArray {
    val out = ByteArray(text.length * width / 8)
    var accumulator = 0
    var bits = 0
    var index = 0
    for (char in text) {
        val value = alphabet.indexOf(char)
        if (value < 0) throw EncodingException("character")
        accumulator = (accumulator shl width or value) and 0xffff
        bits += width
        if (bits >= 8) {
            bits -= 8
            out[index++] = (accumulator shr bits).toByte()
        }
    }
    if (accumulator and ((1 shl bits) - 1) != 0) throw EncodingException("leftover bits")
    return out
}
