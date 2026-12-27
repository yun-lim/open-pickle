package com.openpickle.app.machub

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

/** MacHub 저장소의 고정 벡터와 바이트 단위로 맞춘다. */
class MacHubVectorTest {
    private val approvals = vectors("approval-sig-v1")
    private val menus = vectors("approval-menu-v1")
    private val tools = vectors("approval-mcp-v1")
    private val seals = vectors("executor-seal-v1")
    private val deviceAuth = vectors("device-auth-v1")
    private val enroll = vectors("enroll-app-v3")
    private val deviceKey = approvals.obj("registered_keys").obj("k1")
    private val pinned = seals.obj("pinned_executor_key").let {
        checkNotNull(PinnedExecutorKey.of(it.str("key_id"), b64uDecode(it.str("x963_b64u"))))
    }

    @Test fun `canonical JSON matches every valid case and rejects every invalid case`() {
        val vectors = vectors("jcs-v1")
        vectors.records("valid").forEach {
            assertEquals(it.str("name"), it.str("canonical"), canonicalize(parseStrict(it.str("input"))))
        }
        vectors.records("invalid").forEach {
            val error = assertThrows(it.str("name"), JcsException::class.java) { canonicalize(parseStrict(it.str("input"))) }
            assertEquals(it.str("name"), it.str("error").replace("_", ""), error.error.name.lowercase())
        }
    }

    private fun payload(canonical: Record, crop: ByteArray, approvalId: String): Record = mapOf(
        "approval_id" to approvalId,
        "facts_canonical" to canonical.str("facts_canonical"),
        "action_canonical" to canonical.str("action_canonical"),
        "target_rect_hash" to canonical.str("target_rect_hash"),
        "crop_jpeg_b64u" to b64uEncode(crop),
        "request_expires_at" to "2026-12-18T07:14:56.123Z",
    )

    @Test fun `approval preimages match and signatures verify for all approval kinds`() {
        val cases = approvals.records("cases").filter { it["kind"] == DEVICE_SIG_ALG } +
            approvals.records("navigation_cases") + menus.records("menu_cases") + tools.records("mcp_cases")
        assertEquals(6, cases.size)
        for (case in cases) {
            val inputs = case.obj("inputs")
            val expected = case.obj("expected")
            val crop = hexDecode(inputs.str("crop_jpeg_hex"))
            val prepared = prepareApproval(
                payload(expected, crop, inputs.str("approval_id")),
                inputs.str("lease_id"), inputs["epoch_id"] as Long, "nd_macmini",
            )
            val preimage = approvalPreimage(prepared, inputs["signed_at_ms"] as Long, inputs.str("key_id"))
            assertEquals(case.str("name"), expected.str("display_digest"), hexEncode(prepared.displayDigest))
            assertEquals(case.str("name"), expected.str("preimage_hex"), hexEncode(preimage))
            val publicKey = publicKeyFromX963(hexDecode(deviceKey.str("x963_hex")))
            assertTrue(verifyP1363(publicKey, hexDecode(case.obj("signature").str("p1363_hex")), preimage))
            assertNotNull(buildMacCard(prepared))

            val signer = SoftwareSigner.fromVector(deviceKey)
            val signed = signApproval(prepared, signer, inputs["signed_at_ms"] as Long)
            assertEquals(inputs["key_id"], signed["key_id"])
            assertTrue(verifyP1363(publicKey, b64uDecode(signed.obj("signature").str("p1363_b64u")), preimage))
        }
    }

    @Test fun `tampered element approvals are rejected with the vector's code`() {
        val base = approvals.records("cases").first().obj("request_params").obj("payload")
        val cases = approvals.records("negative_cases").filter { it["stage"] == "commander" && "request_payload" in it.obj("apply") }
        assertEquals(12, cases.size)
        for (case in cases) {
            val payload = Schema.validated("SafetyRequestApprovalPayload", base + case.obj("apply").obj("request_payload"))
            val code = if (payload == null) "schema" else {
                assertThrows(case.str("name"), ApprovalRejected::class.java) {
                    prepareApproval(payload, "ls_0089", 19, "nd_macmini")
                }.code.name.replace(Regex("(?<=[a-z])(?=[A-Z])"), "_").lowercase()
            }
            assertEquals(case.str("name"), case.obj("expected").str("code"), code)
        }
    }

    @Test fun `tampered menu and tool approvals are rejected`() {
        val cases = menus.records("negative_cases") + tools.records("negative_cases")
        assertEquals(12, cases.size)
        for (case in cases) {
            val apply = case.obj("apply")
            assertThrows(case.str("name"), ApprovalRejected::class.java) {
                prepareApproval(
                    payload(apply, hexDecode(apply.str("crop_jpeg_hex")), approvalId(1)), "ls_1", 1, "nd_macmini",
                )
            }
        }
    }

    @Test fun `facts and actions outside the schema are rejected`() {
        // 대상 기술자는 폰이 직접 만들므로 앱 스키마에 넣지 않았다.
        val cases = (menus.records("schema_rejects") + tools.records("schema_rejects"))
            .filterNot { it.str("type").endsWith("TargetDescriptor") }
        assertEquals(9, cases.size)
        cases.forEach { assertFalse(it.str("name"), Schema.matches(it.str("type"), it["value"])) }
    }

    @Test fun `executor seals verify only for their own context and pinned key`() {
        for (case in seals.records("cases")) {
            val sealed = case.obj("sealed")
            val context = case.str("context")
            assertTrue(case.str("name"), verifyExecutorSeal(sealed, context, pinned) is SealCheck.Valid)
            assertEquals(SealCheck.Rejected(SealFailure.SealInvalid), verifyExecutorSeal(sealed, "other.context", pinned))
        }
        val verdicts = mapOf(
            "accept" to null, "reject_seal_invalid" to SealFailure.SealInvalid,
            "reject_unpinned_key" to SealFailure.UnpinnedKey, "reject_missing_seal" to SealFailure.MissingSeal,
        )
        for (case in seals.records("negative_cases")) {
            val check = verifyExecutorSeal(case["sealed"], case.str("verify_context"), pinned)
            assertEquals(case.str("name"), verdicts.getValue(case.str("expected")), (check as? SealCheck.Rejected)?.reason)
        }
    }

    @Test fun `sealed wire payloads match the bundled schema`() {
        val definitions = mapOf(
            SealContext.REQUEST_APPROVAL to "SafetyRequestApprovalPayload",
            SealContext.FETCH_PENDING to "SafetyFetchPendingResult",
            SealContext.ENROLL_RESULT to "NodeEnrollResultPayload",
        )
        val cases = seals.records("cases").filter { it.str("context") in definitions }
        assertEquals(6, cases.size)
        cases.forEach { assertTrue(it.str("name"), Schema.matches(definitions.getValue(it.str("context")), it["sealed"])) }
    }

    @Test fun `fetch pending request signature covers the vector's bytes`() {
        val case = deviceAuth.records("cases").first { it["name"] == "fetch_pending" }
        val signed = case.obj("signed")
        val auth = signed.obj("device_auth")
        val body = signed - "device_auth"
        val key = publicKeyFromX963(hexDecode(deviceKey.str("x963_hex")))
        val time = auth["signed_at_ms"] as Long
        val preimage = envelopePreimage(
            "machub.device-request.v1", SealContext.FETCH_PENDING, auth.str("key_id"), time, body,
        )
        assertTrue(verifyP1363(key, b64uDecode(auth.str("p1363_b64u")), preimage))
        val ours = signDeviceRequest(body, SealContext.FETCH_PENDING, SoftwareSigner.fromVector(deviceKey), time)
        assertTrue(verifyP1363(key, b64uDecode(ours.obj("device_auth").str("p1363_b64u")), preimage))
        assertEquals(auth["key_id"], ours.obj("device_auth")["key_id"])
    }

    private fun ticket() = enroll.obj("statement").let {
        EnrollTicket(
            origin = "https://mac.example.test", enrollId = it.str("enroll_id"),
            secret = hexDecode(enroll.str("enroll_secret_hex")), executorNodeId = it.str("executor_node_id"),
            executorKeyId = it.str("executor_key_id"), pairingToken = "t", commanderNodeId = enroll.str("commander_node_id"),
        )
    }

    @Test fun `enrollment statement and proofs match the v3 vector`() {
        val statement = enroll.obj("statement")
        val device = hexDecode(enroll.obj("keys").obj("device_key").str("x963_hex"))
        val agent = hexDecode(enroll.obj("keys").obj("agent_key").str("x963_hex"))
        val canonical = buildStatement(
            ticket(), statement.str("device_label"), device, agent, statement["signed_at_ms"] as Long,
        )
        val expected = enroll.obj("expected")
        assertEquals(expected.str("statement_canonical"), canonical)
        assertEquals(expected.str("enroll_preimage_hex"), hexEncode(enrollPreimage(canonical)))
        assertEquals(expected.str("bind_tag_hex"), hexEncode(bindTag(ticket().secret, canonical)))
        assertTrue(
            verifyP1363(
                publicKeyFromX963(device), hexDecode(enroll.obj("proofs").obj("device_sig").str("p1363_hex")),
                enrollPreimage(canonical),
            ),
        )
        val swapped = enroll.records("negative_cases").first { it["name"] == "server_swaps_device_key" }.obj("app_enrollment")
        assertFalse(b64uEncode(bindTag(ticket().secret, swapped.str("statement_canonical"))) == swapped.str("bind_tag"))
    }

    @Test fun `sealed enrollment result is accepted only for this enrollment and these keys`() {
        val record = enroll.obj("statement").let {
            MacLinkRecord(
                isLinked = false, enrollId = it.str("enroll_id"), executorNodeId = it.str("executor_node_id"),
                executorKeyId = pinned.keyId, executorPublicKey = enroll.obj("executor_key").str("x963_b64u"),
                commanderNodeId = enroll.str("commander_node_id"), deviceKeyId = it.obj("device_key").str("key_id"),
                agentKeyId = it.obj("agent_key").str("key_id"), keyAlias = "a",
            )
        }
        val result = enroll.obj("enroll_result_payload")
        assertEquals(EnrollOutcome.Enrolled, checkEnrollResult(result, record, pinned))
        assertNull(checkEnrollResult(result, record.copy(enrollId = "enr_" + "0".repeat(32)), pinned))
        assertNull(checkEnrollResult(result, record.copy(deviceKeyId = "ck_" + "0".repeat(32)), pinned))
        assertNull(checkEnrollResult(result, record.copy(agentKeyId = "ck_" + "0".repeat(32)), pinned))
        assertNull(checkEnrollResult(result + ("status" to "rejected"), record, pinned))
        assertNull(checkEnrollResult(result - "executor_seal", record, pinned))
    }

    @Test fun `DER conversion pads short integers and rejects malformed signatures`() {
        val short = derToP1363(hexDecode("3006020101020102"))
        assertArrayEquals(ByteArray(31) + 1 + ByteArray(31) + 2, short)
        listOf("", "30", "3006020101020100", "30060201010201", "300602010102010200", "3006020181020102").forEach {
            assertThrows(it, EncodingException::class.java) { derToP1363(hexDecode(it)) }
        }
        repeat(50) { // 앞자리가 0 인 정수가 섞여도 항상 64바이트이고 검증된다.
            val signer = SoftwareSigner.generate()
            val signature = signer.sign(byteArrayOf(it.toByte()))
            assertEquals(64, signature.size)
            assertTrue(verifyP1363(publicKeyFromX963(signer.publicX963), signature, byteArrayOf(it.toByte())))
        }
    }
}
