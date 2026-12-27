package com.openpickle.app.machub

import java.security.PublicKey

private const val EXECUTOR_SEAL_TAG = "machub.executor-seal.v1"
private const val DEVICE_REQUEST_TAG = "machub.device-request.v1"
private const val SEAL_MEMBER = "executor_seal"
private const val AUTH_MEMBER = "device_auth"

/** 봉인이 덮는 메서드 이름. 다른 메서드의 봉인을 옮겨 붙이면 검증에 실패한다. */
internal object SealContext {
    const val REQUEST_APPROVAL = "safety.request_approval"
    const val FETCH_PENDING = "safety.fetch_pending"
    const val TASK_EVENT = "task.event"
    const val ENROLL_RESULT = "node.enroll_result"
}

/** QR 로 고정한 실행기(맥) 서명 키. */
internal class PinnedExecutorKey(val keyId: String, val publicKey: PublicKey) {
    companion object {
        /** 공개키의 지문이 [keyId] 와 같을 때만 만든다. */
        fun of(keyId: String, publicX963: ByteArray): PinnedExecutorKey? =
            if (keyId(EXECUTOR_KEY_PREFIX, publicX963) != keyId) {
                null
            } else {
                runCatching { PinnedExecutorKey(keyId, publicKeyFromX963(publicX963)) }.getOrNull()
            }
    }
}

internal enum class SealFailure { MissingSeal, UnpinnedKey, SealInvalid }

internal sealed interface SealCheck {
    data class Valid(val executorTimeMs: Long) : SealCheck
    data class Rejected(val reason: SealFailure) : SealCheck
}

internal fun envelopePreimage(tag: String, context: String, keyId: String, timeMs: Long, body: Map<String, Any?>): ByteArray =
    concat(lp(tag), lp(context), lp(keyId), lp(u64(timeMs)), lp(sha256(utf8(canonicalize(body)))))

/** 엄격 파서로 읽은 [sealed] 의 실행기 봉인을 확인한다. */
internal fun verifyExecutorSeal(sealed: Any?, context: String, pinned: PinnedExecutorKey): SealCheck {
    val record = asObject(sealed) ?: return SealCheck.Rejected(SealFailure.SealInvalid)
    if (SEAL_MEMBER !in record) return SealCheck.Rejected(SealFailure.MissingSeal)
    val seal = Schema.validated("ExecutorSeal", record[SEAL_MEMBER])
        ?: return SealCheck.Rejected(SealFailure.SealInvalid)
    if (seal["key_id"] != pinned.keyId) return SealCheck.Rejected(SealFailure.UnpinnedKey)
    val time = seal["executor_time_ms"] as Long
    val valid = try {
        val preimage = envelopePreimage(EXECUTOR_SEAL_TAG, context, pinned.keyId, time, record - SEAL_MEMBER)
        verifyP1363(pinned.publicKey, b64uDecode(seal["p1363_b64u"] as String), preimage)
    } catch (_: IllegalArgumentException) {
        false // 정규화할 수 없는 본문과 잘못된 인코딩은 모두 무효 봉인이다.
    }
    return if (valid) SealCheck.Valid(time) else SealCheck.Rejected(SealFailure.SealInvalid)
}

/** 요청 본문에 기기 키 서명을 붙인다. 요청이 이 폰에서 왔다는 증명이며 승인이 아니다. */
internal fun signDeviceRequest(
    body: Map<String, Any?>,
    context: String,
    signer: DeviceSigner,
    signedAtMs: Long,
): Map<String, Any?> {
    require(AUTH_MEMBER !in body)
    val signature = signer.sign(envelopePreimage(DEVICE_REQUEST_TAG, context, signer.keyId, signedAtMs, body))
    val auth = mapOf("key_id" to signer.keyId, "signed_at_ms" to signedAtMs, "p1363_b64u" to b64uEncode(signature))
    return body + (AUTH_MEMBER to auth)
}
