package com.openpickle.app.machub

private const val CLOCK_STALE_MS = 60_000L
private const val MAX_REQUEST_TTL_MS = 600_000L
private const val EXECUTION_CONFIRM_MS = 30_000L
private const val MAX_OPEN_CARDS = 16
private const val MAX_FINISHED_CARDS = 5

/**
 * 맥(실행기) 시계. 검증된 봉인의 시각에 그 뒤 흐른 시간을 더한다. 폰 벽시계는 쓰지 않는다.
 * 옛 봉인을 다시 받아도 뒤로 가지 않는다.
 */
internal class ExecutorClock(private val monotonicMs: () -> Long) {
    private var executorMs: Long? = null
    private var observedAtMs = 0L

    @Synchronized
    fun observe(executorTimeMs: Long) {
        if (executorTimeMs > (now() ?: -1)) synchronize(executorTimeMs)
    }

    /**
     * 방금 만든 nonce 가 든 응답의 시각으로 다시 맞춘다. 재전송일 수 없으므로 폰의 추정이 앞서 있었으면 뒤로도 고친다.
     */
    @Synchronized
    fun synchronize(executorTimeMs: Long) {
        executorMs = executorTimeMs
        observedAtMs = monotonicMs()
    }

    @Synchronized
    fun now(): Long? = executorMs?.let { it + (monotonicMs() - observedAtMs).coerceAtLeast(0) }

    @Synchronized
    fun isStale(): Boolean = executorMs == null || monotonicMs() - observedAtMs > CLOCK_STALE_MS
}

internal enum class CardState(val text: String) {
    Pending(""),
    Signing("맥에 보내는 중…"),
    Sent("승인을 보냈습니다. 맥의 확인을 기다리는 중입니다."),
    Unconfirmed("응답을 보냈지만 맥의 확인을 받지 못했습니다. 맥 화면을 확인하세요."),
    Accepted("맥이 승인을 받았습니다. 실행 결과를 기다리는 중입니다."),
    Denied("거절했습니다."),
    Expired("시간이 지나 취소됐습니다."),
    Invalid("맥이 실행하지 않고 중단했습니다."),
    TargetChanged("화면이 바뀌어 실행하지 않았습니다."),
    Superseded("화면이 바뀌어 새 요청으로 바뀌었습니다."),
    Cancelled("맥이 요청을 거뒀습니다."),
    Executed("실행을 마쳤습니다."),
    ExecutionFailed("실행에 실패했습니다."),
    ;

    /** 사용자가 아직 결정할 수 있거나 결과를 기다리는 상태. */
    val isOpen: Boolean get() = this == Pending || this == Signing || this == Sent
    val awaitsOutcome: Boolean get() = isOpen || this == Unconfirmed || this == Accepted
}

private val WIRE_STATES = mapOf(
    "accepted" to CardState.Accepted,
    "denied" to CardState.Denied,
    "expired" to CardState.Expired,
    "invalid" to CardState.Invalid,
    "toctou_mismatch" to CardState.TargetChanged,
    "superseded" to CardState.Superseded,
    "cancelled" to CardState.Cancelled,
    "executed" to CardState.Executed,
    "execution_failed" to CardState.ExecutionFailed,
)

internal data class MacApproval(
    val prepared: PreparedApproval,
    val card: MacCard,
    val state: CardState = CardState.Pending,
    val cancelReason: String? = null,
    val sentAtMs: Long? = null,
) {
    val id: String get() = prepared.approvalId
    val stateText: String
        get() = state.text + (CANCEL_REASON_TEXT[cancelReason]?.let { " $it." }.orEmpty())
}

internal enum class Admission {
    Admitted, Duplicate, Retired, Expired, NotForThisPhone, InboxFull, BadSeal, BadSchema, NoSigningContext, Inconsistent, BadTtl,
    ;

    /** 확인할 수 없어 버린 요청인가(이미 아는 요청이나 끝난 요청은 아니다). */
    val isUnverified: Boolean get() = this > InboxFull
}

/** 승인 요청함. 모든 검사를 통과한 요청만 들어오고, 화면은 여기 있는 것만 그린다. */
internal class ApprovalInbox(
    private val pinned: PinnedExecutorKey,
    private val executorNodeId: String,
    private val deviceKeyId: String,
    private val clock: ExecutorClock,
) {
    private var approvals: List<MacApproval> = emptyList()
    private val retired = mutableSetOf<String>()
    private val lastSequence = mutableMapOf<String, Long>()

    @Synchronized
    fun list(): List<MacApproval> = approvals

    @Synchronized
    fun get(approvalId: String): MacApproval? = approvals.firstOrNull { it.id == approvalId }

    /** 엄격 파서로 읽은 요청 하나를 검사해 넣는다. 봉인을 가장 먼저 본다. */
    @Synchronized
    fun admit(raw: Any?): Admission {
        val seal = verifyExecutorSeal(raw, SealContext.REQUEST_APPROVAL, pinned)
        if (seal !is SealCheck.Valid) return Admission.BadSeal
        clock.observe(seal.executorTimeMs)
        val payload = Schema.validated("SafetyRequestApprovalPayload", raw) ?: return Admission.BadSchema
        val context = asObject(payload["signing_context"]) ?: return Admission.NoSigningContext
        val approvalId = payload["approval_id"] as String
        if (get(approvalId) != null) return Admission.Duplicate
        if (approvalId in retired) return Admission.Retired
        val approval = try {
            val prepared = prepareApproval(
                payload, context["lease_id"] as String, context["epoch_id"] as Long, executorNodeId,
            )
            MacApproval(prepared, buildMacCard(prepared))
        } catch (_: ApprovalRejected) {
            return Admission.Inconsistent
        }
        if (!isApprover(payload)) return Admission.NotForThisPhone
        val expiresAt = approval.prepared.expiresAtMs
        if (expiresAt - seal.executorTimeMs > MAX_REQUEST_TTL_MS) return Admission.BadTtl
        if (expiresAt <= checkNotNull(clock.now())) return Admission.Expired
        if (approvals.count { it.state.isOpen } >= MAX_OPEN_CARDS) return Admission.InboxFull
        (payload["supersedes_approval_id"] as String?)?.let { old ->
            retired += old
            update(old) { if (it.state.isOpen) it.copy(state = CardState.Superseded) else it }
        }
        approvals = (approvals + approval).sortedBy { it.prepared.expiresAtMs }
        return Admission.Admitted
    }

    private fun isApprover(payload: Map<String, Any?>): Boolean =
        DEVICE_SIG_ALG in (payload["accepted_sig_algs"] as List<*>) &&
            (payload["approvers"] as List<*>?).orEmpty().map(::asObject).any {
                it?.get("key_id") == deviceKeyId && it["sig_alg"] == DEVICE_SIG_ALG
            }

    /** 봉인된 `task.event` 의 승인 상태를 반영한다. 봉인이 없거나 틀리면 아무것도 바꾸지 않는다. */
    @Synchronized
    fun applyTaskEvent(raw: Any?): Boolean {
        val seal = verifyExecutorSeal(raw, SealContext.TASK_EVENT, pinned)
        if (seal !is SealCheck.Valid) return false
        val event = Schema.validated("TaskEventApprovalState", raw) ?: return false
        clock.observe(seal.executorTimeMs)
        val taskId = event["task_id"] as String
        val sequence = event["seq"] as Long
        if (sequence <= (lastSequence[taskId] ?: -1)) return false
        lastSequence[taskId] = sequence
        val body = checkNotNull(asObject(event["body"]))
        val state = WIRE_STATES[body["state"]] ?: return false
        update(body["approval_id"] as String) {
            if (it.state.awaitsOutcome) it.copy(state = state, cancelReason = body["cancel_reason"] as String?) else it
        }
        return true
    }

    /** [from] 상태일 때만 [to] 로 바꾼다. 그 사이 맥의 결과가 먼저 왔으면 그대로 둔다. */
    @Synchronized
    fun transition(approvalId: String, from: CardState, to: CardState): Boolean {
        if (get(approvalId)?.state != from) return false
        update(approvalId) { it.copy(state = to, sentAtMs = if (to == CardState.Sent) clock.now() else it.sentAtMs) }
        return true
    }

    @Synchronized
    fun tick() {
        val now = clock.now() ?: return
        approvals = approvals.map {
            val sentAt = it.sentAtMs
            when {
                (it.state == CardState.Pending || it.state == CardState.Signing) && it.prepared.expiresAtMs <= now ->
                    it.copy(state = CardState.Expired)
                it.state == CardState.Sent && sentAt != null && now - sentAt > EXECUTION_CONFIRM_MS ->
                    it.copy(state = CardState.Unconfirmed)
                else -> it
            }
        }
    }

    /** 맥의 전체 대기 목록과 맞춘다. 전송이 불확실했던 승인이 아직 대기 중이면 다시 결정할 수 있게 한다. */
    @Synchronized
    fun reconcile(pendingIds: Set<String>, complete: Boolean) {
        approvals = approvals.map {
            when {
                it.state == CardState.Unconfirmed && it.id in pendingIds -> it.copy(state = CardState.Pending)
                complete && it.state == CardState.Pending && it.id !in pendingIds -> it.copy(state = CardState.Cancelled)
                else -> it
            }
        }
        tick()
    }

    @Synchronized
    fun dismiss(approvalId: String) {
        if (get(approvalId)?.state?.isOpen != false) return
        retired += approvalId
        approvals = approvals.filter { it.id != approvalId }
    }

    private fun update(approvalId: String, change: (MacApproval) -> MacApproval) {
        approvals = approvals.map { if (it.id == approvalId) change(it) else it }
        val finished = approvals.filter { !it.state.awaitsOutcome }
        val dropped = finished.take((finished.size - MAX_FINISHED_CARDS).coerceAtLeast(0)).map { it.id }
        retired += dropped
        approvals = approvals.filter { it.id !in dropped }
    }
}
