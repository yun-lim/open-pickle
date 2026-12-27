package com.openpickle.app.machub

import java.math.BigInteger
import java.security.AlgorithmParameters
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.PrivateKey
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.security.spec.ECParameterSpec
import java.security.spec.ECPrivateKeySpec
import java.time.Instant

internal typealias Record = Map<String, Any?>

internal fun vectors(name: String): Record {
    val stream = checkNotNull(object {}.javaClass.getResourceAsStream("/machub/$name.json"))
    return checkNotNull(asObject(parseStrict(stream.bufferedReader().use { it.readText() })))
}

internal fun Record.obj(key: String): Record = checkNotNull(asObject(this[key])) { key }
internal fun Record.str(key: String): String = this[key] as String
internal fun Record.records(key: String): List<Record> = (this[key] as List<*>).map { checkNotNull(asObject(it)) }

internal class SoftwareSigner(private val privateKey: PrivateKey, override val publicX963: ByteArray) : DeviceSigner {
    override fun sign(message: ByteArray): ByteArray = derToP1363(
        Signature.getInstance("SHA256withECDSA").run {
            initSign(privateKey)
            update(message)
            sign()
        },
    )

    companion object {
        /** 벡터 파일에 공개된 시험용 키. */
        fun fromVector(key: Record): SoftwareSigner {
            val p256 = AlgorithmParameters.getInstance("EC").run {
                init(ECGenParameterSpec("secp256r1"))
                getParameterSpec(ECParameterSpec::class.java)
            }
            val scalar = BigInteger(1, b64uDecode(key.obj("private_jwk_test_only").str("d")))
            return SoftwareSigner(
                KeyFactory.getInstance("EC").generatePrivate(ECPrivateKeySpec(scalar, p256)),
                hexDecode(key.str("x963_hex")),
            )
        }

        fun generate(): SoftwareSigner = KeyPairGenerator.getInstance("EC").run {
            initialize(ECGenParameterSpec("secp256r1"))
            generateKeyPair()
        }.let { SoftwareSigner(it.private, x963(it.public as ECPublicKey)) }
    }
}

internal class MemoryKeyStore : DeviceKeyStore {
    val signers = mutableMapOf<String, DeviceSigner>()
    override fun create(alias: String): DeviceSigner = SoftwareSigner.generate().also { signers[alias] = it }
    override fun load(alias: String): DeviceSigner? = signers[alias]
    override fun delete(alias: String) {
        signers -= alias
    }
}

internal class MemoryLinkStore(var record: MacLinkRecord? = null) : MacLinkStore {
    override fun load() = record
    override fun save(record: MacLinkRecord?) {
        this.record = record
    }
}

internal const val EXECUTOR_NODE = "nd_testmac"
internal const val COMMANDER_NODE = "nd_testserver"
internal const val START_MS = 1_800_000_000_000L

/** 봉인을 만들 수 있는 시험용 맥. */
internal class FakeMac(private val signer: DeviceSigner = SoftwareSigner.generate()) {
    val publicX963 = signer.publicX963
    val keyId = keyId(EXECUTOR_KEY_PREFIX, publicX963)
    val pinned = checkNotNull(PinnedExecutorKey.of(keyId, publicX963))

    fun seal(body: Record, context: String, timeMs: Long): Record {
        val signature = signer.sign(envelopePreimage("machub.executor-seal.v1", context, keyId, timeMs, body))
        return body + (
            "executor_seal" to mapOf(
                "key_id" to keyId, "executor_time_ms" to timeMs, "p1363_b64u" to b64uEncode(signature),
            )
            )
    }

    fun requestBody(
        id: Int,
        deviceKeyId: String,
        issuedMs: Long,
        url: String = "https://example.com/doc",
        ttlMs: Long = 300_000,
    ): Record {
        val parsed = checkNotNull(parseNavigationUrl(url))
        val facts = mapOf(
            "surface" to "host", "target_kind" to "navigation", "scheme" to parsed.scheme, "host" to parsed.host,
            "url" to url, "sink_level" to "L2", "sink_reasons" to listOf("financial_domain"), "tainted" to false,
            "taint_sources" to emptyList<String>(), "executor_node_id" to EXECUTOR_NODE,
        ) + (parsed.port?.let { mapOf("port" to it.toLong()) } ?: emptyMap())
        val target = mapOf("surface" to "host", "target_kind" to "navigation", "url" to url)
        return mapOf(
            "approval_id" to approvalId(id),
            "executor_node_id" to EXECUTOR_NODE,
            "sig_version" to 1L,
            "accepted_sig_algs" to listOf(DEVICE_SIG_ALG),
            "facts_canonical" to canonicalize(facts),
            "crop_jpeg_b64u" to "",
            "target_rect_hash" to hexEncode(targetRectHash(target)),
            "action_canonical" to canonicalize(mapOf("kind" to "open_url", "url" to url)),
            "request_issued_at" to timestamp(issuedMs),
            "request_expires_at" to timestamp(issuedMs + ttlMs),
            "request_ttl_ms" to ttlMs.coerceAtMost(600_000),
            "signing_context" to mapOf("task_id" to "tsk_1", "lease_id" to "ls_1", "epoch_id" to 7L),
            "approvers" to listOf(mapOf("key_id" to deviceKeyId, "sig_alg" to DEVICE_SIG_ALG)),
        )
    }

    fun request(id: Int, deviceKeyId: String, issuedMs: Long, sealedMs: Long = issuedMs): Record =
        seal(requestBody(id, deviceKeyId, issuedMs), SealContext.REQUEST_APPROVAL, sealedMs)

    fun stateEvent(id: Int, state: String, sequence: Long, timeMs: Long, reason: String? = null): Record {
        val body = mapOf("approval_id" to approvalId(id), "state" to state) +
            (reason?.let { mapOf("cancel_reason" to it) } ?: emptyMap())
        return seal(
            mapOf("task_id" to "tsk_1", "seq" to sequence, "at" to timestamp(timeMs), "kind" to "approval_state", "body" to body),
            SealContext.TASK_EVENT, timeMs,
        )
    }
}

internal fun approvalId(id: Int): String = "apr_" + id.toString().padStart(32, '0')

internal fun timestamp(ms: Long): String =
    java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'")
        .withZone(java.time.ZoneOffset.UTC).format(Instant.ofEpochMilli(ms))
