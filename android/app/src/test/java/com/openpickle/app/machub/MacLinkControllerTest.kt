package com.openpickle.app.machub

import com.openpickle.app.data.ChatConnectionEvent
import com.openpickle.app.data.RuntimeApiClient.WsEvent
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private const val SECRET = "AAAQEAYEAUDAOCAJ"
private const val ENROLL_ID = "enr_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

/** 서버와 맥을 함께 흉내 낸다. */
private class FakeServer(val mac: FakeMac, private val now: () -> Long) : MacHubApi {
    val agent = SoftwareSigner.generate()
    var executorX963 = mac.publicX963
    var submitReply: () -> Record = { mapOf("status" to "pending_local_confirmation") }
    var statusReply: Record = mapOf("status" to "pending", "connected" to true)
    var pending: List<Record> = emptyList()
    var tamperNonce = false
    var resolve: (Record) -> Record = {
        mapOf("approval_id" to it["approval_id"], "status" to if (it["decision"] == "approve") "accepted" else "denied_recorded")
    }
    var disconnectFailure: MacHubRefused? = null
    val sent = mutableListOf<Record>()
    var fetches = 0
    var statement: Record? = null
    val seenText = StringBuilder()

    private fun publicKey(prefix: String, x963: ByteArray) =
        mapOf("key_id" to keyId(prefix, x963), "public_key_x963_b64u" to b64uEncode(x963))

    override suspend fun prepareEnroll(ticket: EnrollTicket): Record =
        mapOf("agent_key" to publicKey("ck_", agent.publicX963), "executor_key" to publicKey("xk_", executorX963))

    override suspend fun submitEnroll(statementCanonical: String, bindTag: ByteArray, deviceSignature: ByteArray): Record {
        seenText.append(statementCanonical).append(b64uEncode(bindTag))
        val parsed = checkNotNull(asObject(parseStrict(statementCanonical)))
        statement = parsed
        val key = publicKeyFromX963(b64uDecode(parsed.obj("device_key").str("public_key_x963_b64u")))
        assertTrue(verifyP1363(key, deviceSignature, enrollPreimage(statementCanonical)))
        return submitReply()
    }

    fun enrollResult(status: String = "enrolled", reason: String? = null): Record = mac.seal(
        mapOf(
            "enroll_id" to ENROLL_ID, "executor_node_id" to EXECUTOR_NODE, "commander_node_id" to COMMANDER_NODE, "status" to status,
        ) + if (status == "enrolled") {
            mapOf(
                "device_key_id" to checkNotNull(statement).obj("device_key")["key_id"],
                "agent_key_id" to checkNotNull(statement).obj("agent_key")["key_id"],
            )
        } else {
            mapOf("reject_reason" to reason)
        },
        SealContext.ENROLL_RESULT, now(),
    )

    override suspend fun status() = statusReply
    override suspend fun disconnect() {
        disconnectFailure?.let { throw it }
    }

    override suspend fun relay(method: String, payload: Record): Record {
        if (method == SealContext.FETCH_PENDING) {
            fetches++
            val nonce = if (tamperNonce) "A".repeat(22) else payload["nonce"]
            return mac.seal(
                mapOf("executor_node_id" to EXECUTOR_NODE, "nonce" to nonce, "requests" to pending, "omitted_count" to 0L),
                SealContext.FETCH_PENDING, now(),
            )
        }
        sent += payload
        return resolve(payload)
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class MacLinkControllerTest {
    private val mac = FakeMac()
    private val store = MemoryLinkStore()
    private val keys = MemoryKeyStore()

    private fun link(keyId: String = mac.keyId) = "https://mac.example.test/enroll#v=1&e=$ENROLL_ID&s=$SECRET" +
        "&x=$EXECUTOR_NODE&k=$keyId&t=pairing-token&n=$COMMANDER_NODE"

    private fun identity() = checkNotNull(store.record).let { MacIdentity(EXECUTOR_NODE, mac.keyId, it.deviceKeyId) }

    private fun TestScope.server() = FakeServer(mac) { START_MS + currentTime }

    private fun TestScope.controller(server: MacHubApi) = MacLinkController(
        backgroundScope, server, store, keys,
        MacLinkEnvironment("Test Phone", { currentTime }, { START_MS + currentTime }, StandardTestDispatcher(testScheduler)),
    )

    private fun message(type: String, payload: Record? = null) = ChatConnectionEvent.Message(
        WsEvent(type, data = payload?.let { Json.parseToJsonElement(canonicalize(mapOf("payload" to it))) as JsonObject }),
    )

    private fun TestScope.linked(server: FakeServer): MacLinkController {
        val signer = keys.create("key")
        store.record = MacLinkRecord(
            isLinked = true, enrollId = ENROLL_ID, executorNodeId = EXECUTOR_NODE, executorKeyId = mac.keyId,
            executorPublicKey = b64uEncode(mac.publicX963), commanderNodeId = COMMANDER_NODE,
            deviceKeyId = signer.keyId, agentKeyId = "ck_" + "9".repeat(32), keyAlias = "key",
        )
        server.statusReply = mapOf("status" to "linked", "connected" to true, "device_key_id" to signer.keyId)
        return controller(server).also {
            it.onConnection(message("session.ready"))
            runCurrent()
        }
    }

    private fun TestScope.request(id: Int = 1) = mac.request(id, checkNotNull(store.record).deviceKeyId, START_MS + currentTime)
    private fun MacLinkController.cardState() = state.value.approvals.single().state

    @Test fun `fingerprint uses the mac's four character groups`() {
        assertEquals("0123 4567 89ab", fingerprint("xk_0123456789ab"))
    }

    @Test fun `enrolls only after the mac's sealed result and keeps no secret`() = runTest {
        val server = server()
        val controller = controller(server)
        controller.register(link())
        assertEquals(MacLink.Registering, controller.state.value.link)
        runCurrent()
        assertEquals(MacLink.AwaitingMac(identity()), controller.state.value.link)
        assertFalse(checkNotNull(store.record).isLinked)

        controller.onConnection(message("machub.enroll_result", server.enrollResult() + ("commander_node_id" to "nd_other")))
        assertEquals(MacLink.AwaitingMac(identity()), controller.state.value.link)
        controller.onConnection(message("machub.enroll_result", server.enrollResult()))
        runCurrent()
        assertEquals(MacLink.Linked(identity()), controller.state.value.link)
        assertTrue(checkNotNull(store.record).isLinked)
        listOf(SECRET, "pairing-token").forEach {
            assertFalse(store.record.toString().contains(it) || server.seenText.contains(it))
        }
    }

    @Test fun `enrollment stops when the server presents another mac key`() = runTest {
        val server = server().apply { executorX963 = SoftwareSigner.generate().publicX963 }
        val controller = controller(server)
        controller.register(link())
        runCurrent()
        assertEquals(MacLink.None, controller.state.value.link)
        assertNotNull(controller.state.value.linkNotice)
        assertNull(server.statement)
        assertTrue(keys.signers.isEmpty())
    }

    @Test fun `rejected enrollment shows the reason and removes the key`() = runTest {
        val server = server()
        val controller = controller(server)
        controller.register(link())
        runCurrent()
        controller.onConnection(message("machub.enroll_result", server.enrollResult("rejected", "user_declined")))
        assertEquals(MacLink.None, controller.state.value.link)
        assertEquals(ENROLL_REJECT_TEXT["user_declined"], controller.state.value.linkNotice)
        assertNull(store.record)
        assertTrue(keys.signers.isEmpty())
    }

    @Test fun `lost submit reply keeps waiting and finishes from server status after restart`() = runTest {
        val server = server().apply { submitReply = { throw MacHubUnreachable() } }
        controller(server).register(link())
        runCurrent()
        val restarted = controller(server)
        assertEquals(MacLink.AwaitingMac(identity()), restarted.state.value.link)
        server.statusReply = mapOf("status" to "linked", "connected" to true, "enroll_result" to server.enrollResult())
        restarted.refreshLink()
        assertEquals(MacLink.Linked(identity()), restarted.state.value.link)
    }

    @Test fun `server that lost the outcome keeps the enrollment but a definite failure drops it`() = runTest {
        val server = server().apply { submitReply = { throw MacHubRefused(502, "m", "machub_outcome_unknown") } }
        val controller = controller(server)
        controller.register(link())
        runCurrent()
        assertEquals(MacLink.AwaitingMac(identity()), controller.state.value.link)
        // 서버가 앞서 맺은 다른 연결로 돌아갔으면 더 기다리지 않는다.
        server.statusReply = mapOf("status" to "linked", "connected" to true, "device_key_id" to "ck_" + "3".repeat(32))
        controller.refreshLink()
        assertEquals(MacLink.None, controller.state.value.link)

        server.submitReply = { throw MacHubRefused(502, "연결 실패", "machub_unreachable") }
        controller.register(link())
        runCurrent()
        assertEquals("연결 실패", controller.state.value.linkNotice)
        assertTrue(keys.signers.isEmpty())
    }

    @Test fun `refused approval is explained and can be tapped again`() = runTest {
        val server = server().apply { resolve = { throw MacHubRefused(200, null) } }
        val controller = linked(server)
        server.pending = listOf(request())
        controller.fetchPending()
        runCurrent()
        controller.approve(approvalId(1))
        runCurrent()
        assertEquals(CardState.Pending, controller.cardState())
        assertNotNull(controller.state.value.approvalNotice)
    }

    @Test fun `bad address is explained without contacting the server`() = runTest {
        val controller = controller(server())
        controller.register("https://example.test/")
        assertEquals(LinkError.NotALink.text, controller.state.value.linkNotice)
        assertEquals(MacLink.None, controller.state.value.link)
    }

    @Test fun `one tap sends a signature the mac can verify and shows the sealed outcome`() = runTest {
        val server = server()
        val controller = linked(server)
        val request = request()
        controller.onConnection(message("machub.approval_requested", request))
        runCurrent()
        assertEquals(CardState.Pending, controller.cardState())

        controller.approve(approvalId(1))
        controller.approve(approvalId(1))
        runCurrent()
        val sent = server.sent.single()
        val signer = checkNotNull(keys.load("key"))
        val preimage = approvalPreimage(
            prepareApproval(request, "ls_1", 7, EXECUTOR_NODE), sent["signed_at_ms"] as Long, signer.keyId,
        )
        val signature = b64uDecode(sent.obj("signature").str("p1363_b64u"))
        assertTrue(verifyP1363(publicKeyFromX963(signer.publicX963), signature, preimage))
        assertEquals(CardState.Sent, controller.cardState())

        controller.onConnection(message("machub.task_event", mac.stateEvent(1, "executed", 1, START_MS + 5)))
        runCurrent()
        assertEquals(CardState.Executed, controller.cardState())
        controller.dismiss(approvalId(1))
        assertTrue(controller.state.value.approvals.isEmpty())
    }

    @Test fun `unverifiable request is counted but never shown as a card`() = runTest {
        val controller = linked(server())
        controller.onConnection(message("machub.approval_requested", request() + ("target_rect_hash" to "0".repeat(64))))
        runCurrent()
        assertTrue(controller.state.value.approvals.isEmpty())
        assertEquals(1, controller.state.value.unverifiedCount)
    }

    @Test fun `reconnect fetches pending requests and cancels withdrawn ones`() = runTest {
        val server = server()
        val controller = linked(server)
        server.pending = listOf(request())
        controller.onConnection(ChatConnectionEvent.Retrying(1_000))
        assertFalse(controller.state.value.isOnline)
        controller.onConnection(message("session.ready"))
        runCurrent()
        assertEquals(CardState.Pending, controller.cardState())
        server.pending = emptyList()
        controller.onConnection(message("session.ready"))
        runCurrent()
        assertEquals(CardState.Cancelled, controller.cardState())
    }

    @Test fun `pending list with another nonce is ignored`() = runTest {
        val server = server()
        val controller = linked(server)
        server.pending = listOf(request())
        server.tamperNonce = true
        controller.fetchPending()
        runCurrent()
        assertTrue(controller.state.value.approvals.isEmpty())
        assertNotNull(controller.state.value.approvalNotice)
    }

    @Test fun `offline approval sends nothing`() = runTest {
        val server = server()
        val controller = linked(server)
        controller.onConnection(message("machub.approval_requested", request()))
        runCurrent()
        controller.onConnection(ChatConnectionEvent.Unavailable)
        controller.approve(approvalId(1))
        runCurrent()
        assertTrue(server.sent.isEmpty())
        assertEquals(CardState.Pending, controller.cardState())
    }

    @Test fun `stale mac clock is refreshed before signing`() = runTest {
        val server = server()
        val controller = linked(server)
        server.pending = listOf(request())
        controller.fetchPending()
        runCurrent()
        val before = server.fetches
        advanceTimeBy(61_000)
        controller.approve(approvalId(1))
        runCurrent()
        assertEquals(before + 1, server.fetches)
        assertEquals(START_MS + 61_000, server.sent.single()["signed_at_ms"])
    }

    @Test fun `lost approval reply can be retried only while the mac still lists it`() = runTest {
        val server = server().apply { resolve = { throw MacHubUnreachable() } }
        val controller = linked(server)
        val request = request()
        controller.onConnection(message("machub.approval_requested", request))
        runCurrent()
        controller.approve(approvalId(1))
        runCurrent()
        assertEquals(CardState.Unconfirmed, controller.cardState())
        server.pending = listOf(request)
        controller.fetchPending()
        runCurrent()
        assertEquals(CardState.Pending, controller.cardState())
    }

    @Test fun `deny needs no signature`() = runTest {
        val server = server()
        val controller = linked(server)
        controller.onConnection(message("machub.approval_requested", request()))
        runCurrent()
        controller.deny(approvalId(1))
        runCurrent()
        assertEquals(mapOf("approval_id" to approvalId(1), "decision" to "deny"), server.sent.single())
        assertEquals(CardState.Denied, controller.cardState())
    }

    @Test fun `disconnect clears the key only after the server agreed`() = runTest {
        val server = server().apply { disconnectFailure = MacHubRefused(503, null) }
        val controller = linked(server)
        controller.disconnect()
        runCurrent()
        assertNotNull(store.record)
        server.disconnectFailure = null
        controller.disconnect()
        runCurrent()
        assertNull(store.record)
        assertTrue(keys.signers.isEmpty())
        assertEquals(MacLink.None, controller.state.value.link)
    }

    @Test fun `missing device key blocks approval and explains it`() = runTest {
        linked(server())
        keys.signers.clear()
        val restarted = controller(server())
        restarted.onConnection(message("session.ready"))
        runCurrent()
        restarted.onConnection(message("machub.approval_requested", request()))
        runCurrent()
        assertTrue(restarted.state.value.approvals.isEmpty())
        assertNotNull(restarted.state.value.linkNotice)
    }
}
