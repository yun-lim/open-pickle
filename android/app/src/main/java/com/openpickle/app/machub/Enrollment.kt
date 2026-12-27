package com.openpickle.app.machub

import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

private const val ENROLL_TAG = "machub.enroll.v3"
private const val ENROLL_BIND_TAG = "machub.enroll-bind.v1"
private const val LINK_VERSION = "1"
private const val BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
private const val MIN_SECRET_BYTES = 10
private const val MAX_SECRET_CHARS = 64
private const val MAX_TOKEN_CHARS = 256
private const val MAX_LABEL_CHARS = 64
private const val MAX_LABEL_BYTES = 128
private const val HTTPS_PORT = 443
private val LINK_KEYS = setOf("v", "e", "s", "x", "k", "t", "n")
private val LINK_PATTERN = Regex("(https://[^/?#]+)/enroll#(.+)")
private val LINK_VALUE = Regex("[A-Za-z0-9_.~-]+")

/** 등록 주소를 읽지 못한 까닭. 주소에는 비밀이 있으므로 입력을 담지 않는다. */
internal enum class LinkError(val text: String) {
    NotALink("맥의 등록 주소가 아닙니다. # 뒤까지 포함한 주소 전체인지 확인하세요."),
    BadLink("등록 주소가 잘렸거나 바뀌었습니다. 맥에서 새 QR을 띄우세요."),
    UnsupportedVersion("이 앱이 모르는 버전의 등록 주소입니다. 앱을 업데이트하세요."),
}

internal class LinkException(val error: LinkError) : IllegalArgumentException(error.name)

/** QR 한 장의 내용. [secret] 은 메모리에만 두고 [wipe] 로 지운다. 로그에 찍히지 않도록 data class 로 만들지 않는다. */
internal class EnrollTicket(
    val origin: String,
    val enrollId: String,
    val secret: ByteArray,
    val executorNodeId: String,
    val executorKeyId: String,
    val pairingToken: String,
    val commanderNodeId: String,
) {
    fun wipe() = secret.fill(0)
}

internal fun parseEnrollLink(input: String): EnrollTicket {
    fun fail(error: LinkError): Nothing = throw LinkException(error)
    val match = LINK_PATTERN.matchEntire(input.trim()) ?: fail(LinkError.NotALink)
    val address = parseNavigationUrl(match.groupValues[1]) ?: fail(LinkError.NotALink)
    val values = LinkedHashMap<String, String>()
    for (pair in match.groupValues[2].split("&")) {
        val key = pair.substringBefore("=", "")
        val value = pair.substringAfter("=", "")
        if (key !in LINK_KEYS || key in values || !LINK_VALUE.matches(value)) fail(LinkError.BadLink)
        values[key] = value
    }
    if (values["v"] != null && values["v"] != LINK_VERSION) fail(LinkError.UnsupportedVersion)
    if (values.keys != LINK_KEYS) fail(LinkError.BadLink)
    val validIds = Schema.matches("EnrollId", values["e"]) && Schema.matches("NodeId", values["x"]) &&
        Schema.matches("ExecutorKeyId", values["k"]) && Schema.matches("NodeId", values["n"])
    val secretText = values.getValue("s")
    if (!validIds || values.getValue("t").length > MAX_TOKEN_CHARS || secretText.length > MAX_SECRET_CHARS) {
        fail(LinkError.BadLink)
    }
    val secret = try {
        decodeBits(secretText, BASE32_ALPHABET, 5)
    } catch (_: EncodingException) {
        fail(LinkError.BadLink)
    }
    if (secret.size < MIN_SECRET_BYTES) fail(LinkError.BadLink)
    val port = address.port?.takeIf { it != HTTPS_PORT }?.let { ":$it" }.orEmpty()
    return EnrollTicket(
        origin = "https://${address.host}$port",
        enrollId = values.getValue("e"),
        secret = secret,
        executorNodeId = values.getValue("x"),
        executorKeyId = values.getValue("k"),
        pairingToken = values.getValue("t"),
        commanderNodeId = values.getValue("n"),
    )
}

/** 맥 화면에 보일 기기 이름. 스키마의 글자·바이트 상한에 맞춰 자른다. */
internal fun deviceLabel(model: String): String {
    var label = "오픈 피클 (${model.filterNot(Char::isISOControl).filterNot(Char::isSurrogate).trim()})"
    while (label.length > MAX_LABEL_CHARS || utf8(label).size > MAX_LABEL_BYTES) label = label.dropLast(1)
    return label
}

/** 등록 문장(EnrollAppStatement v3)의 정규형. */
internal fun buildStatement(
    ticket: EnrollTicket,
    deviceLabel: String,
    devicePublicX963: ByteArray,
    agentPublicX963: ByteArray,
    signedAtMs: Long,
): String {
    fun key(publicX963: ByteArray) = mapOf(
        "key_id" to keyId(DEVICE_KEY_PREFIX, publicX963),
        "public_key_x963_b64u" to b64uEncode(publicX963),
    )
    val statement = mapOf(
        "v" to 3L,
        "enroll_id" to ticket.enrollId,
        "executor_node_id" to ticket.executorNodeId,
        "executor_key_id" to ticket.executorKeyId,
        "device_label" to deviceLabel,
        "device_key" to key(devicePublicX963),
        "agent_key" to key(agentPublicX963),
        "signed_at_ms" to signedAtMs,
    )
    check(Schema.matches("EnrollAppStatement", statement)) { "enroll statement" }
    return canonicalize(statement)
}

internal fun enrollPreimage(statementCanonical: String): ByteArray = concat(lp(ENROLL_TAG), lp(statementCanonical))

/** QR 로만 받은 비밀로 "이 QR 을 읽은 폰이 이 문장을 만들었다"를 묶는다. */
internal fun bindTag(secret: ByteArray, statementCanonical: String): ByteArray = Mac.getInstance("HmacSHA256").run {
    init(SecretKeySpec(secret, "HmacSHA256"))
    doFinal(concat(lp(ENROLL_BIND_TAG), lp(statementCanonical)))
}

internal sealed interface EnrollOutcome {
    data object Enrolled : EnrollOutcome
    data class Rejected(val reason: String?) : EnrollOutcome
}

/** 맥이 봉인한 등록 결과. 봉인과 모든 id 가 이 등록의 것과 같을 때만 결과로 받아들인다. */
internal fun checkEnrollResult(raw: Any?, link: MacLinkRecord, pinned: PinnedExecutorKey): EnrollOutcome? {
    if (verifyExecutorSeal(raw, SealContext.ENROLL_RESULT, pinned) !is SealCheck.Valid) return null
    val result = Schema.validated("NodeEnrollResultPayload", raw) ?: return null
    val sameEnrollment = result["enroll_id"] == link.enrollId &&
        result["executor_node_id"] == link.executorNodeId && result["commander_node_id"] == link.commanderNodeId
    if (!sameEnrollment) return null
    if (result["status"] == "rejected") return EnrollOutcome.Rejected(result["reject_reason"] as String?)
    val sameKeys = result["device_key_id"] == link.deviceKeyId && result["agent_key_id"] == link.agentKeyId
    return EnrollOutcome.Enrolled.takeIf { sameKeys }
}
