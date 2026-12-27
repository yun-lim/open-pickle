package com.openpickle.app.machub

import java.math.BigInteger
import java.security.AlgorithmParameters
import java.security.GeneralSecurityException
import java.security.KeyFactory
import java.security.PublicKey
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECFieldFp
import java.security.spec.ECGenParameterSpec
import java.security.spec.ECParameterSpec
import java.security.spec.ECPoint
import java.security.spec.ECPublicKeySpec

internal const val DEVICE_KEY_PREFIX = "ck_"
internal const val EXECUTOR_KEY_PREFIX = "xk_"
private const val COORDINATE_BYTES = 32
private const val X963_BYTES = 65
private const val P1363_BYTES = 64
private const val KEY_ID_HEX_CHARS = 32

/** 이 폰의 기기 키. 개인키는 구현 밖으로 나오지 않는다. */
internal interface DeviceSigner {
    val publicX963: ByteArray
    val keyId: String get() = keyId(DEVICE_KEY_PREFIX, publicX963)

    /** ES256 서명(r‖s 64바이트). 미리 해시하지 않은 원문을 받는다. */
    fun sign(message: ByteArray): ByteArray
}

/** 기기 키 보관소. 운영에서는 Android Keystore, 테스트에서는 메모리다. */
internal interface DeviceKeyStore {
    fun create(alias: String): DeviceSigner
    fun load(alias: String): DeviceSigner?
    fun delete(alias: String)
}

/** 키 id = 접두사 + hex(SHA-256(x963)) 앞 32자 */
internal fun keyId(prefix: String, publicX963: ByteArray): String =
    prefix + hexEncode(sha256(publicX963)).take(KEY_ID_HEX_CHARS)

private val p256: ECParameterSpec by lazy {
    AlgorithmParameters.getInstance("EC").run {
        init(ECGenParameterSpec("secp256r1"))
        getParameterSpec(ECParameterSpec::class.java)
    }
}

private fun fixedBytes(value: BigInteger): ByteArray {
    val raw = value.toByteArray().dropWhile { it == 0.toByte() }
    if (raw.size > COORDINATE_BYTES) throw EncodingException("integer too long")
    return ByteArray(COORDINATE_BYTES - raw.size) + raw.toByteArray()
}

internal fun x963(key: ECPublicKey): ByteArray =
    concat(byteArrayOf(4), fixedBytes(key.w.affineX), fixedBytes(key.w.affineY))

/** X9.63 비압축 공개키를 읽는다. P-256 곡선 위의 점이 아니면 거부한다. */
internal fun publicKeyFromX963(bytes: ByteArray): PublicKey {
    if (bytes.size != X963_BYTES || bytes[0] != 4.toByte()) throw EncodingException("x963 framing")
    val x = BigInteger(1, bytes.copyOfRange(1, 1 + COORDINATE_BYTES))
    val y = BigInteger(1, bytes.copyOfRange(1 + COORDINATE_BYTES, X963_BYTES))
    val prime = (p256.curve.field as ECFieldFp).p
    val right = (x.pow(3) + p256.curve.a * x + p256.curve.b).mod(prime)
    if (x >= prime || y >= prime || y.pow(2).mod(prime) != right) throw EncodingException("point not on curve")
    return KeyFactory.getInstance("EC").generatePublic(ECPublicKeySpec(ECPoint(x, y), p256))
}

/** DER SEQUENCE{INTEGER r, INTEGER s} → r‖s. P-256 서명은 짧은 길이 표기만 쓴다. */
internal fun derToP1363(der: ByteArray): ByteArray {
    fun byteAt(index: Int): Int = der.getOrNull(index)?.let { it.toInt() and 0xff } ?: throw EncodingException("der length")
    if (byteAt(0) != 0x30 || byteAt(1) != der.size - 2) throw EncodingException("der sequence")
    var offset = 2
    fun integer(): ByteArray {
        if (byteAt(offset) != 0x02) throw EncodingException("der integer")
        val length = byteAt(offset + 1)
        val end = offset + 2 + length
        if (length == 0 || length > COORDINATE_BYTES + 1 || end > der.size) throw EncodingException("der integer length")
        val value = BigInteger(der.copyOfRange(offset + 2, end))
        if (value.signum() <= 0) throw EncodingException("der integer sign")
        offset = end
        return fixedBytes(value)
    }
    val r = integer()
    val s = integer()
    if (offset != der.size) throw EncodingException("der trailing bytes")
    return r + s
}

private fun p1363ToDer(signature: ByteArray): ByteArray {
    if (signature.size != P1363_BYTES) throw EncodingException("p1363 length")
    fun integer(from: Int): ByteArray {
        val value = BigInteger(1, signature.copyOfRange(from, from + COORDINATE_BYTES)).toByteArray()
        return byteArrayOf(0x02, value.size.toByte()) + value
    }
    val body = integer(0) + integer(COORDINATE_BYTES)
    return byteArrayOf(0x30, body.size.toByte()) + body
}

internal fun verifyP1363(publicKey: PublicKey, signature: ByteArray, message: ByteArray): Boolean = try {
    val der = p1363ToDer(signature)
    Signature.getInstance("SHA256withECDSA").run {
        initVerify(publicKey)
        update(message)
        verify(der)
    }
} catch (_: GeneralSecurityException) {
    false
} catch (_: EncodingException) {
    false
}
