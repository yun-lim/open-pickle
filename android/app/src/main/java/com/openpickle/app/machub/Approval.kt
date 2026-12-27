package com.openpickle.app.machub

import java.time.DateTimeException
import java.time.Instant

internal const val DEVICE_SIG_ALG = "webcrypto-es256-p1363"
private const val APPROVAL_TAG = "machub.approval.v1"
private const val DISPLAY_TAG = "machub.approval-display.v1"
private const val TARGET_TAG = "machub.target.v1"
private const val HASH_BYTES = 32

internal enum class RejectCode {
    Schema, Profile, Noncanonical, Encoding, UnknownExecutor, NavigationMismatch, MenuMismatch, McpMismatch,
    ActionFactsMismatch, BadCrop,
}

/** 요청을 그리지도 서명하지도 않는 까닭. 입력값은 담지 않는다. */
internal class ApprovalRejected(val code: RejectCode, val field: String) : IllegalArgumentException("$field: $code")

private fun reject(code: RejectCode, field: String): Nothing = throw ApprovalRejected(code, field)

internal enum class ApprovalKind { Element, Navigation, Menu, Mcp }

/** 검사를 모두 마친 승인 요청. 화면은 [facts]·[action]·[crop] 으로만 그린다. */
internal class PreparedApproval(
    val kind: ApprovalKind,
    val approvalId: String,
    val leaseId: String,
    val epochId: Long,
    val action: Map<String, Any?>,
    val facts: Map<String, Any?>,
    val crop: ByteArray,
    val actionCanonical: String,
    val targetRectHash: ByteArray,
    val displayDigest: ByteArray,
    val expiresAtMs: Long,
)

internal fun targetRectHash(descriptor: Map<String, Any?>): ByteArray =
    sha256(concat(lp(TARGET_TAG), lp(canonicalize(descriptor))))

internal fun displayDigest(factsCanonical: String, crop: ByteArray): ByteArray =
    sha256(concat(lp(DISPLAY_TAG), lp(factsCanonical), lp(crop)))

/** 정규 문자열을 엄격하게 읽고 스키마와 바이트 단위 정규형을 확인한다. */
private fun canonicalField(text: String, field: String, schema: String): Map<String, Any?> {
    val (parsed, canonical) = try {
        parseStrict(text).let { it to canonicalize(it) }
    } catch (_: JcsException) {
        reject(RejectCode.Profile, field)
    }
    val record = Schema.validated(schema, parsed) ?: reject(RejectCode.Schema, field)
    if (canonical != text) reject(RejectCode.Noncanonical, field)
    return record
}

private fun member(text: String, name: String): Any? = try {
    asObject(parseStrict(text))?.get(name)
} catch (_: JcsException) {
    null // 뒤따르는 canonicalField 가 거부한다.
}

private fun kindOf(actionCanonical: String, factsCanonical: String): ApprovalKind = when (member(actionCanonical, "kind")) {
    "mcp_call" -> ApprovalKind.Mcp
    "open_url" -> ApprovalKind.Navigation
    else -> if (member(factsCanonical, "target_kind") == "menu_item") ApprovalKind.Menu else ApprovalKind.Element
}

private fun decoded(field: String, decode: () -> ByteArray): ByteArray = try {
    decode()
} catch (_: EncodingException) {
    reject(RejectCode.Encoding, field)
}

/**
 * 스키마를 통과한 요청 [payload] 를 서명할 수 있는 형태로 검사한다. lease 와 epoch 는 봉인이 덮는 값만 받는다.
 * 서명되는 facts 의 실행기가 연결한 맥이 아니면 거부한다.
 */
internal fun prepareApproval(
    payload: Map<String, Any?>,
    leaseId: String,
    epochId: Long,
    executorNodeId: String,
): PreparedApproval {
    val actionCanonical = payload["action_canonical"] as String
    val factsCanonical = payload["facts_canonical"] as String
    val kind = kindOf(actionCanonical, factsCanonical)
    val action = canonicalField(actionCanonical, "action_canonical", if (kind == ApprovalKind.Mcp) "McpCallAction" else "Action")
    val factsSchema = when (kind) {
        ApprovalKind.Element -> "ApprovalFacts"
        ApprovalKind.Navigation -> "NavigationApprovalFacts"
        ApprovalKind.Menu -> "MenuApprovalFacts"
        ApprovalKind.Mcp -> "McpApprovalFacts"
    }
    val facts = canonicalField(factsCanonical, "facts_canonical", factsSchema)
    if (facts["executor_node_id"] != executorNodeId) reject(RejectCode.UnknownExecutor, "facts_canonical")
    val crop = decoded("crop_jpeg_b64u") { b64uDecode(payload["crop_jpeg_b64u"] as String) }
    val target = decoded("target_rect_hash") { hexDecode(payload["target_rect_hash"] as String) }
    when (kind) {
        ApprovalKind.Element -> checkElement(action, facts, crop)
        ApprovalKind.Navigation -> checkNavigation(action, facts, crop, target)
        ApprovalKind.Menu -> checkMenu(action, facts, crop, target)
        ApprovalKind.Mcp -> checkMcp(action, facts, crop, target)
    }
    val expiresAt = try {
        Instant.parse(payload["request_expires_at"] as String).toEpochMilli()
    } catch (_: DateTimeException) {
        reject(RejectCode.Schema, "request_expires_at")
    }
    return PreparedApproval(
        kind = kind,
        approvalId = payload["approval_id"] as String,
        leaseId = leaseId,
        epochId = epochId,
        action = action,
        facts = facts,
        crop = crop,
        actionCanonical = actionCanonical,
        targetRectHash = target,
        displayDigest = displayDigest(factsCanonical, crop),
        expiresAtMs = expiresAt,
    )
}

/** 화면 조각이 없는 승인: 그릴 사실로 대상 기술자를 다시 만들어 서명되는 해시와 같을 때만 받는다. */
private fun checkTarget(
    code: RejectCode,
    facts: Map<String, Any?>,
    descriptorKeys: List<String>,
    crop: ByteArray,
    target: ByteArray,
) {
    if (crop.isNotEmpty()) reject(code, "crop_jpeg_b64u")
    val descriptor = (listOf("surface", "target_kind") + descriptorKeys).associateWith { facts[it] }
    if (!targetRectHash(descriptor).contentEquals(target)) reject(code, "target_rect_hash")
}

private fun checkNavigation(action: Map<String, Any?>, facts: Map<String, Any?>, crop: ByteArray, target: ByteArray) {
    val code = RejectCode.NavigationMismatch
    val url = parseNavigationUrl(action["url"] as String) ?: reject(code, "action_canonical")
    val sameDestination = facts["url"] == url.url && facts["scheme"] == url.scheme &&
        facts["host"] == url.host && facts["port"] == url.port?.toLong()
    if (!sameDestination) reject(code, "facts_canonical")
    checkTarget(code, facts, listOf("url"), crop, target)
}

private fun checkMenu(action: Map<String, Any?>, facts: Map<String, Any?>, crop: ByteArray, target: ByteArray) {
    val code = RejectCode.MenuMismatch
    if (action["kind"] != "ax_press") reject(code, "action_canonical")
    if (facts["surface"] != "host") reject(code, "facts_canonical")
    checkTarget(code, facts, listOf("app_bundle_id", "menu_path", "ax_label", "bar_index"), crop, target)
}

private fun checkMcp(action: Map<String, Any?>, facts: Map<String, Any?>, crop: ByteArray, target: ByteArray) {
    val code = RejectCode.McpMismatch
    if (listOf("server_id", "tool_name", "args_sha256").any { action[it] != facts[it] }) reject(code, "action_canonical")
    // 터미널 일 칸은 맥의 내장 서버 승인에만 있을 수 있다.
    val strayAgentTask = "agent_task" in facts && facts["server_id"] != "machub.agent"
    if (facts["surface"] != "host" || strayAgentTask) reject(code, "facts_canonical")
    checkTarget(code, facts, listOf("server_id", "tool_name", "isolation", "args_sha256", "args_bytes"), crop, target)
}

/** 서명되는 동작과 사실이 서로 다른 대상을 가리키면 그리지 않는다. */
private fun checkElement(action: Map<String, Any?>, facts: Map<String, Any?>, crop: ByteArray) {
    val surface = facts["surface"]
    val onPhone = surface == "android" || surface == "ios_mirror"
    val consistent = ("secure_field" !in action || action["secure_field"] == facts["secure_field"]) &&
        action["vm_id"] == facts["vm_id"] && ("vm_id" !in action || surface == "vm") &&
        action["device_id"] == facts["device_id"] && ("device_id" in action) == onPhone &&
        (surface == "android") == (facts["tier"] == "adb")
    if (!consistent) reject(RejectCode.ActionFactsMismatch, "action_canonical")
    if (!isJpeg(crop)) reject(RejectCode.BadCrop, "crop_jpeg_b64u")
}

private const val MAX_CROP_BYTES = 262_144

private fun isJpeg(bytes: ByteArray): Boolean {
    fun marker(at: Int, second: Int) = bytes[at] == 0xff.toByte() && bytes[at + 1] == second.toByte()
    return bytes.size in 4..MAX_CROP_BYTES && marker(0, 0xd8) && marker(bytes.size - 2, 0xd9)
}

internal fun approvalPreimage(prepared: PreparedApproval, signedAtMs: Long, keyId: String): ByteArray {
    if (prepared.targetRectHash.size != HASH_BYTES) throw EncodingException("target hash length")
    return concat(
        lp(APPROVAL_TAG),
        lp(prepared.approvalId),
        lp(prepared.leaseId),
        lp(u64(prepared.epochId)),
        lp(prepared.targetRectHash),
        lp(prepared.actionCanonical),
        lp(prepared.displayDigest),
        lp(u64(signedAtMs)),
        lp(keyId),
    )
}

/** [승인] 한 번에 대한 `safety.resolve_approval` payload. */
internal fun signApproval(prepared: PreparedApproval, signer: DeviceSigner, signedAtMs: Long): Map<String, Any?> = mapOf(
    "approval_id" to prepared.approvalId,
    "decision" to "approve",
    "sig_version" to 1L,
    "sig_alg" to DEVICE_SIG_ALG,
    "key_id" to signer.keyId,
    "signed_at_ms" to signedAtMs,
    "signature" to mapOf(
        "p1363_b64u" to b64uEncode(signer.sign(approvalPreimage(prepared, signedAtMs, signer.keyId))),
    ),
)
