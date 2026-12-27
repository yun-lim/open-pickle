package com.openpickle.app.machub

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ApprovalInboxTest {
    private var elapsed = 0L
    private val mac = FakeMac()
    private val device = "ck_" + "1".repeat(32)
    private val clock = ExecutorClock { elapsed }
    private val inbox = ApprovalInbox(mac.pinned, EXECUTOR_NODE, device, clock)

    private fun state(id: Int) = inbox.get(approvalId(id))?.state
    private fun sealed(body: Record) = mac.seal(body, SealContext.REQUEST_APPROVAL, START_MS)

    @Test fun `clock follows sealed time and never moves back`() {
        assertNull(clock.now())
        assertTrue(clock.isStale())
        clock.observe(START_MS)
        elapsed = 1_000
        clock.observe(START_MS - 50_000)
        assertEquals(START_MS + 1_000, clock.now())
        elapsed = 60_000
        assertFalse(clock.isStale())
        elapsed = 60_001
        assertTrue(clock.isStale())
        // nonce 로 새것임이 확인된 응답은 앞서간 추정을 바로잡는다.
        clock.synchronize(START_MS + 55_000)
        assertFalse(clock.isStale())
        assertEquals(START_MS + 55_000, clock.now())
    }

    @Test fun `admits a sealed request once`() {
        val request = mac.request(1, device, START_MS)
        assertEquals(Admission.Admitted, inbox.admit(request))
        assertEquals(Admission.Duplicate, inbox.admit(request))
        assertEquals(CardState.Pending, state(1))
    }

    @Test fun `refuses anything not sealed by the linked mac`() {
        val body = mac.requestBody(1, device, START_MS)
        val request = sealed(body)
        assertEquals(Admission.BadSeal, inbox.admit(body))
        assertEquals(Admission.BadSeal, inbox.admit(null))
        assertEquals(Admission.BadSeal, inbox.admit(request + ("target_rect_hash" to "0".repeat(64))))
        assertEquals(Admission.BadSeal, inbox.admit(FakeMac().seal(body, SealContext.REQUEST_APPROVAL, START_MS)))
        assertEquals(Admission.BadSeal, inbox.admit(mac.seal(body, SealContext.TASK_EVENT, START_MS)))
        assertTrue(inbox.list().isEmpty())
    }

    @Test fun `refuses sealed requests that cannot be approved here`() {
        val body = mac.requestBody(1, device, START_MS)
        assertEquals(Admission.BadSchema, inbox.admit(sealed(body + ("extra" to 1L))))
        assertEquals(Admission.NoSigningContext, inbox.admit(sealed(body - "signing_context")))
        assertEquals(Admission.Inconsistent, inbox.admit(sealed(body + ("target_rect_hash" to "0".repeat(64)))))
        assertEquals(Admission.NotForThisPhone, inbox.admit(sealed(body - "approvers")))
        assertEquals(Admission.NotForThisPhone, inbox.admit(mac.request(1, "ck_" + "2".repeat(32), START_MS)))
        assertEquals(Admission.NotForThisPhone, inbox.admit(sealed(body + ("accepted_sig_algs" to listOf("webauthn-es256")))))
        assertEquals(Admission.BadTtl, inbox.admit(sealed(mac.requestBody(1, device, START_MS, ttlMs = 600_001))))
        assertEquals(Admission.Expired, inbox.admit(mac.request(1, device, START_MS - 300_000, sealedMs = START_MS)))
        assertTrue(inbox.list().isEmpty())
    }

    @Test fun `limits open cards`() {
        repeat(16) { assertEquals(Admission.Admitted, inbox.admit(mac.request(it, device, START_MS))) }
        assertEquals(Admission.InboxFull, inbox.admit(mac.request(16, device, START_MS)))
    }

    @Test fun `new request replaces the one it supersedes`() {
        inbox.admit(mac.request(1, device, START_MS))
        inbox.admit(sealed(mac.requestBody(2, device, START_MS) + ("supersedes_approval_id" to approvalId(1))))
        assertEquals(CardState.Superseded, state(1))
        assertEquals(CardState.Pending, state(2))
        // 늦게 도착한 옛 요청은 다시 열리지 않는다.
        inbox.dismiss(approvalId(1))
        assertEquals(Admission.Retired, inbox.admit(mac.request(1, device, START_MS)))
    }

    @Test fun `sealed events drive the outcome in order`() {
        inbox.admit(mac.request(1, device, START_MS))
        inbox.transition(approvalId(1), CardState.Pending, CardState.Signing)
        inbox.transition(approvalId(1), CardState.Signing, CardState.Sent)
        assertTrue(inbox.applyTaskEvent(mac.stateEvent(1, "accepted", 5, START_MS + 1)))
        assertFalse(inbox.applyTaskEvent(mac.stateEvent(1, "execution_failed", 5, START_MS + 2)))
        assertFalse(inbox.applyTaskEvent(mac.stateEvent(1, "executed", 6, START_MS + 2) - "executor_seal"))
        assertEquals(CardState.Accepted, state(1))
        assertTrue(inbox.applyTaskEvent(mac.stateEvent(1, "executed", 6, START_MS + 3)))
        inbox.applyTaskEvent(mac.stateEvent(1, "cancelled", 7, START_MS + 4))
        assertEquals(CardState.Executed, state(1))
    }

    @Test fun `result that arrives before the reply is kept`() {
        inbox.admit(mac.request(1, device, START_MS))
        inbox.transition(approvalId(1), CardState.Pending, CardState.Signing)
        inbox.applyTaskEvent(mac.stateEvent(1, "executed", 1, START_MS + 1))
        assertFalse(inbox.transition(approvalId(1), CardState.Signing, CardState.Sent))
        assertEquals(CardState.Executed, state(1))
    }

    @Test fun `cards expire on the mac clock and silent sends become unconfirmed`() {
        inbox.admit(mac.request(1, device, START_MS))
        inbox.admit(mac.request(2, device, START_MS))
        inbox.transition(approvalId(2), CardState.Pending, CardState.Signing)
        inbox.transition(approvalId(2), CardState.Signing, CardState.Sent)
        elapsed = 30_001
        inbox.tick()
        assertEquals(CardState.Pending, state(1))
        assertEquals(CardState.Unconfirmed, state(2))
        elapsed = 300_000
        inbox.tick()
        assertEquals(CardState.Expired, state(1))
    }

    @Test fun `complete pending list cancels missing cards and reopens unconfirmed ones`() {
        (1..3).forEach { inbox.admit(mac.request(it, device, START_MS)) }
        inbox.transition(approvalId(2), CardState.Pending, CardState.Unconfirmed)
        inbox.reconcile(setOf(approvalId(2)), complete = false)
        assertEquals(listOf(CardState.Pending, CardState.Pending, CardState.Pending), (1..3).map(::state))
        inbox.reconcile(setOf(approvalId(2)), complete = true)
        assertEquals(listOf(CardState.Cancelled, CardState.Pending, CardState.Cancelled), (1..3).map(::state))
    }

    @Test fun `open cards cannot be dismissed and only recent finished cards stay`() {
        (1..8).forEach { inbox.admit(mac.request(it, device, START_MS)) }
        inbox.dismiss(approvalId(1))
        assertEquals(8, inbox.list().size)
        (1..7).forEach { inbox.applyTaskEvent(mac.stateEvent(it, "expired", it.toLong(), START_MS + it)) }
        assertEquals(6, inbox.list().size)
        assertEquals(CardState.Pending, state(8))
    }
}
