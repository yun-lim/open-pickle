package com.openpickle.app.machub

import com.openpickle.app.data.ChatConnectionEvent
import java.io.IOException
import java.security.GeneralSecurityException
import java.security.SecureRandom
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject

private const val FETCH_MAX_ITEMS = 8L
private const val NONCE_BYTES = 16
private const val AUTO_FETCH_INTERVAL_MS = 10_000L

/** 연결 화면에 보일 맥과 키. 지문은 맥의 [폰 추가] 화면과 눈으로 견줄 수 있다. */
internal data class MacIdentity(val executorNodeId: String, val executorKeyId: String, val deviceKeyId: String)

/** 맥 화면과 같은 표기: 접두사를 떼고 네 글자씩 띄운다. */
internal fun fingerprint(keyId: String): String = keyId.substringAfter('_').chunked(4).joinToString(" ")

internal sealed interface MacLink {
    data object None : MacLink
    data object Registering : MacLink
    data class AwaitingMac(val mac: MacIdentity) : MacLink
    data class Linked(val mac: MacIdentity) : MacLink
}

internal data class MacLinkState(
    val link: MacLink = MacLink.None,
    /** 연결 화면에 보일 안내. */
    val linkNotice: String? = null,
    val isDisconnecting: Boolean = false,
    /** 서버와 실시간 연결돼 있는가. 아니면 승인을 보낼 수 없다. */
    val isOnline: Boolean = false,
    val approvals: List<MacApproval> = emptyList(),
    val executorNowMs: Long? = null,
    /** 확인에 실패해 버튼 없이 건수만 알리는 요청. */
    val unverifiedCount: Int = 0,
    val approvalNotice: String? = null,
)

internal class MacLinkEnvironment(
    val deviceModel: String,
    val monotonicMs: () -> Long,
    val wallClockMs: () -> Long = System::currentTimeMillis,
    val worker: CoroutineDispatcher = Dispatchers.Default,
)

/** 맥 연결과 승인 요청의 상태를 맡는다. 서버는 전달만 하므로 받은 값은 모두 맥의 봉인으로 다시 확인한다. */
internal class MacLinkController(
    private val scope: CoroutineScope,
    private val api: MacHubApi,
    private val store: MacLinkStore,
    private val keys: DeviceKeyStore,
    private val environment: MacLinkEnvironment,
) {
    /** 연결된 맥 하나에 묶인 값들. 연결이 바뀌면 통째로 버린다. */
    private class Session(val record: MacLinkRecord, val signer: DeviceSigner, val inbox: ApprovalInbox, val pinned: PinnedExecutorKey)

    private val mutableState = MutableStateFlow(MacLinkState())
    val state: StateFlow<MacLinkState> = mutableState

    private var record: MacLinkRecord? = store.load()
    private var clock = ExecutorClock(environment.monotonicMs)
    private var session: Session? = null
    private val admission = Mutex()
    private val fetching = Mutex()
    private val unverified = mutableSetOf<String>()
    private var lastAutoFetchMs: Long? = null

    init {
        adopt(record)
    }

    // ---------------------------------------------------------------- 연결

    /** 저장된 기록으로 화면 상태와 승인 세션을 다시 만든다. */
    private fun adopt(next: MacLinkRecord?, notice: String? = null) {
        record = next
        unverified.clear()
        clock = ExecutorClock(environment.monotonicMs)
        val pinned = next?.pinnedKey()
        val signer = next?.let { runCatching { keys.load(it.keyAlias) }.getOrNull() }
        session = if (next != null && next.isLinked && pinned != null && signer?.keyId == next.deviceKeyId) {
            Session(next, signer, ApprovalInbox(pinned, next.executorNodeId, next.deviceKeyId, clock), pinned)
        } else {
            null
        }
        val keyLost = next != null && next.isLinked && session == null
        mutableState.update {
            MacLinkState(
                link = when {
                    next == null -> MacLink.None
                    next.isLinked -> MacLink.Linked(next.identity())
                    else -> MacLink.AwaitingMac(next.identity())
                },
                linkNotice = if (keyLost) "이 폰의 승인 키를 찾을 수 없습니다. 연결을 끊고 다시 등록하세요." else notice,
                isOnline = it.isOnline,
            )
        }
    }

    private fun MacLinkRecord.identity() = MacIdentity(executorNodeId, executorKeyId, deviceKeyId)

    private fun forget(notice: String?) {
        record?.let { old -> runCatching { keys.delete(old.keyAlias) } }
        store.save(null)
        adopt(null, notice)
    }

    /** 스캔하거나 붙여넣은 등록 주소로 연결을 시작한다. 비밀은 bind_tag 를 만든 뒤 지운다. */
    fun register(linkText: String) {
        if (record != null || state.value.link == MacLink.Registering) return
        val ticket = try {
            parseEnrollLink(linkText)
        } catch (error: LinkException) {
            showLinkNotice(error.error.text)
            return
        }
        mutableState.update { it.copy(link = MacLink.Registering, linkNotice = null) }
        scope.launch {
            try {
                enroll(ticket)
            } finally {
                ticket.wipe()
            }
        }
    }

    private suspend fun enroll(ticket: EnrollTicket) {
        val prepared = try {
            api.prepareEnroll(ticket)
        } catch (error: IOException) {
            return adopt(null, enrollFailureText(error))
        }
        val executorKey = publicKeyOf(prepared["executor_key"], EXECUTOR_KEY_PREFIX)
        val agentKey = publicKeyOf(prepared["agent_key"], DEVICE_KEY_PREFIX)
        if (executorKey == null || PinnedExecutorKey.of(ticket.executorKeyId, executorKey) == null) {
            return adopt(null, "서버가 알려 준 맥의 키가 QR과 다릅니다. 연결하지 않았습니다.")
        }
        if (agentKey == null) return adopt(null, "서버의 키를 확인하지 못했습니다. 연결하지 않았습니다.")

        val alias = "machub-${ticket.enrollId}"
        val pending: MacLinkRecord
        val statement: String
        val tag: ByteArray
        val signature: ByteArray
        try {
            val signer = withContext(environment.worker) { keys.create(alias) }
            check(signer.keyId != keyId(DEVICE_KEY_PREFIX, agentKey))
            statement = buildStatement(
                ticket, deviceLabel(environment.deviceModel), signer.publicX963, agentKey, environment.wallClockMs(),
            )
            tag = bindTag(ticket.secret, statement)
            ticket.wipe()
            signature = withContext(environment.worker) { signer.sign(enrollPreimage(statement)) }
            pending = MacLinkRecord(
                isLinked = false,
                enrollId = ticket.enrollId,
                executorNodeId = ticket.executorNodeId,
                executorKeyId = ticket.executorKeyId,
                executorPublicKey = b64uEncode(executorKey),
                commanderNodeId = ticket.commanderNodeId,
                deviceKeyId = signer.keyId,
                agentKeyId = keyId(DEVICE_KEY_PREFIX, agentKey),
                keyAlias = alias,
            )
        } catch (error: Exception) {
            if (error !is GeneralSecurityException && error !is IllegalStateException && error !is IllegalArgumentException) throw error
            runCatching { keys.delete(alias) }
            return adopt(null, "이 폰에서 승인 키를 만들지 못했습니다. 다시 시도하세요.")
        }
        store.save(pending)
        record = pending
        try {
            val response = api.submitEnroll(statement, tag, signature)
            if (response["status"] == "pending_local_confirmation") adopt(pending) else {
                forget(rejectText(response["reject_reason"] as? String))
            }
        } catch (error: IOException) {
            if (error is MacHubRefused && !error.isUncertain) return forget(enrollFailureText(error))
            // 맥에 전달됐을 수 있다. 버리지 않고 맥의 결과를 기다린다.
            adopt(pending, "서버의 답을 받지 못했습니다. 맥에 확인 창이 떴으면 [등록]을 누르세요.")
        }
    }

    /** 공개키에서 직접 계산한 지문이 함께 온 key_id 와 같을 때만 돌려준다. */
    private fun publicKeyOf(value: Any?, prefix: String): ByteArray? {
        val key = asObject(value) ?: return null
        val x963 = runCatching {
            b64uDecode(key["public_key_x963_b64u"] as String).also(::publicKeyFromX963)
        }.getOrNull() ?: return null
        return x963.takeIf { key["key_id"] == keyId(prefix, it) }
    }

    private fun rejectText(reason: String?): String = ENROLL_REJECT_TEXT[reason] ?: "맥이 등록을 받지 않았습니다. 맥에서 새 QR을 띄우세요."

    private fun enrollFailureText(error: IOException): String = when {
        error !is MacHubRefused -> "서버에 연결하지 못했습니다. 연결을 확인하고 맥에서 새 QR을 띄우세요."
        error.status == 401 -> "서버에 로그인하지 못했습니다. 서버 연결의 주소와 토큰을 확인하세요."
        error.status == 404 -> "이 서버는 아직 맥 연결을 지원하지 않습니다. 서버를 업데이트하세요."
        else -> error.detail ?: "서버가 등록을 처리하지 못했습니다. 맥에서 새 QR을 띄워 다시 시도하세요."
    }

    fun showLinkNotice(text: String) = mutableState.update { it.copy(linkNotice = text) }

    private fun applyEnrollResult(raw: Any?) {
        val waiting = record?.takeIf { !it.isLinked } ?: return
        val pinned = waiting.pinnedKey() ?: return
        when (val outcome = checkEnrollResult(raw, waiting, pinned)) {
            null -> Unit
            is EnrollOutcome.Rejected -> forget(rejectText(outcome.reason))
            EnrollOutcome.Enrolled -> {
                val linked = waiting.copy(isLinked = true)
                store.save(linked)
                adopt(linked)
                fetchPending()
            }
        }
    }

    /** 서버에 남은 등록 결과를 읽는다. 등록 이벤트를 놓쳤거나 앱을 다시 켰을 때 쓴다. */
    suspend fun refreshLink() {
        val current = record ?: return
        if (state.value.link == MacLink.Registering) return
        val status = try {
            api.status()
        } catch (_: IOException) {
            return
        }
        if (record != current) return
        if (!current.isLinked) {
            applyEnrollResult(status["enroll_result"])
            // 서버가 이 등록을 더는 기다리지 않는다(시간 초과이거나 앞서 맺은 다른 연결로 돌아갔다).
            val isAbandoned = status["status"] == "not_linked" ||
                (status["status"] == "linked" && status["device_key_id"] != current.deviceKeyId)
            if (record == current && isAbandoned) {
                forget("등록이 끝나지 않았습니다. 맥에서 새 QR을 띄워 다시 시도하세요.")
            }
            return
        }
        if (session == null) return
        val notice = when {
            status["status"] == "not_linked" -> "서버에 이 연결이 없습니다. 연결을 끊고 다시 등록하세요."
            status["device_key_id"] != current.deviceKeyId -> "서버가 다른 폰과 연결돼 있습니다. 연결을 끊고 다시 등록하세요."
            status["connected"] == false -> "서버와 맥의 연결이 끊겨 있습니다. 맥이 켜져 있는지 확인하세요."
            else -> null
        }
        mutableState.update { it.copy(linkNotice = notice) }
    }

    fun disconnect() {
        if (record == null || state.value.isDisconnecting || state.value.link == MacLink.Registering) return
        mutableState.update { it.copy(isDisconnecting = true, linkNotice = null) }
        scope.launch {
            val failure = try {
                api.disconnect()
                null
            } catch (error: IOException) {
                error.takeIf { (it as? MacHubRefused)?.status != 404 }
            }
            if (failure == null) {
                forget("연결을 끊었습니다. 맥의 기기 목록에서도 이 폰을 해제하세요.")
            } else {
                mutableState.update {
                    it.copy(isDisconnecting = false, linkNotice = "서버에 알리지 못해 연결을 끊지 못했습니다. 다시 시도하세요.")
                }
            }
        }
    }

    // ---------------------------------------------------------------- 서버 이벤트

    fun onConnection(update: ChatConnectionEvent) {
        val event = (update as? ChatConnectionEvent.Message)?.event
        if (event == null) {
            mutableState.update { it.copy(isOnline = false) }
            return
        }
        when (event.type) {
            "session.ready" -> {
                mutableState.update { it.copy(isOnline = true) }
                scope.launch { refreshLink() }
                fetchPending()
            }
            "machub.enroll_result" -> applyEnrollResult(payloadOf(event.data))
            "machub.approval_requested" -> onApprovalRequested(payloadOf(event.data))
            "machub.task_event" -> onTaskEvent(payloadOf(event.data))
        }
    }

    /** 이벤트의 payload 를 엄격 파서로 다시 읽는다. 읽을 수 없으면 null 이고, 봉인 검사에서 걸린다. */
    private fun payloadOf(data: JsonObject?): Any? =
        runCatching { data?.get("payload")?.let { parseStrict(it.toString()) } }.getOrNull()

    private fun onApprovalRequested(payload: Any?) {
        val live = session ?: return
        scope.launch {
            admit(live, payload)
            publish(live)
        }
    }

    private fun onTaskEvent(payload: Any?) {
        val live = session ?: return
        scope.launch {
            admission.withLock { withContext(environment.worker) { live.inbox.applyTaskEvent(payload) } }
            publish(live)
        }
    }

    private suspend fun admit(live: Session, payload: Any?) = admission.withLock {
        val result = withContext(environment.worker) { live.inbox.admit(payload) }
        if (session === live && result.isUnverified) {
            unverified += (asObject(payload)?.get("approval_id") as? String).orEmpty()
        }
    }

    private fun publish(live: Session, notice: String? = state.value.approvalNotice) {
        if (session !== live) return
        mutableState.update {
            it.copy(
                approvals = live.inbox.list(),
                executorNowMs = clock.now(),
                unverifiedCount = unverified.size,
                approvalNotice = notice,
            )
        }
    }

    // ---------------------------------------------------------------- 승인

    /** 맥에 대기 중인 요청을 다시 받는다. 앱을 열 때·다시 연결될 때·맥 시각이 낡았을 때 부른다. */
    fun fetchPending() {
        val live = session ?: return
        scope.launch { fetchPending(live) }
    }

    private suspend fun fetchPending(live: Session) = fetching.withLock {
        val nonce = b64uEncode(ByteArray(NONCE_BYTES).also(SecureRandom()::nextBytes))
        val body = mapOf("executor_node_id" to live.record.executorNodeId, "nonce" to nonce, "max_items" to FETCH_MAX_ITEMS)
        try {
            val result = withContext(environment.worker) {
                val signedAt = clock.now() ?: environment.wallClockMs()
                val raw = api.relay(
                    SealContext.FETCH_PENDING,
                    signDeviceRequest(body, SealContext.FETCH_PENDING, live.signer, signedAt),
                )
                pendingResult(raw, live, nonce)
            }
            if (session !== live) return@withLock
            if (result == null) return@withLock publish(live, "맥의 응답을 확인하지 못했습니다. 승인 요청은 맥에서 직접 확인하세요.")
            unverified.clear()
            val requests = result["requests"] as List<*>
            requests.forEach { admit(live, it) }
            live.inbox.reconcile(
                pendingIds = requests.mapNotNull { asObject(it)?.get("approval_id") as String? }.toSet(),
                complete = result["omitted_count"] == 0L,
            )
            publish(live, null)
        } catch (_: IOException) {
            publish(live, "맥의 승인 요청을 불러오지 못했습니다.")
        } catch (_: GeneralSecurityException) {
            publish(live, KEY_FAILURE)
        }
    }

    private fun pendingResult(raw: Map<String, Any?>, live: Session, nonce: String): Map<String, Any?>? {
        val seal = verifyExecutorSeal(raw, SealContext.FETCH_PENDING, live.pinned) as? SealCheck.Valid ?: return null
        val result = Schema.validated("SafetyFetchPendingResult", raw) ?: return null
        if (result["nonce"] != nonce || result["executor_node_id"] != live.record.executorNodeId) return null
        clock.synchronize(seal.executorTimeMs)
        return result
    }

    /** 승인 카드가 떠 있는 동안 1초마다 부른다. */
    fun tick() {
        val live = session ?: return
        live.inbox.tick()
        publish(live)
        val now = environment.monotonicMs()
        val due = lastAutoFetchMs.let { it == null || now - it >= AUTO_FETCH_INTERVAL_MS }
        val needsClock = live.inbox.list().any { it.state == CardState.Pending } && clock.isStale()
        if (state.value.isOnline && needsClock && due) {
            lastAutoFetchMs = now
            fetchPending()
        }
    }

    /** [승인] 한 번. 이 요청의 검사된 바이트에 기기 키로 서명해 보낸다. */
    fun approve(approvalId: String) {
        val live = session ?: return
        if (!state.value.isOnline) return
        live.inbox.tick()
        if (!live.inbox.transition(approvalId, CardState.Pending, CardState.Signing)) return publish(live)
        publish(live, null)
        scope.launch {
            if (clock.isStale()) fetchPending(live)
            live.inbox.tick()
            val signedAt = clock.now()
            val approval = live.inbox.get(approvalId)?.takeIf { it.state == CardState.Signing }
            if (session !== live || approval == null) return@launch publish(live)
            if (signedAt == null || clock.isStale()) {
                live.inbox.transition(approvalId, CardState.Signing, CardState.Pending)
                return@launch publish(live, "맥의 시각을 확인하지 못해 승인을 보내지 않았습니다. 다시 시도하세요.")
            }
            val payload = try {
                withContext(environment.worker) { signApproval(approval.prepared, live.signer, signedAt) }
            } catch (_: GeneralSecurityException) {
                live.inbox.transition(approvalId, CardState.Signing, CardState.Pending)
                return@launch publish(live, KEY_FAILURE)
            }
            resolve(live, approvalId, payload, CardState.Signing, CardState.Sent, "accepted")
        }
    }

    fun deny(approvalId: String) {
        val live = session ?: return
        if (!state.value.isOnline) return
        if (!live.inbox.transition(approvalId, CardState.Pending, CardState.Signing)) return
        publish(live, null)
        scope.launch {
            val payload = mapOf("approval_id" to approvalId, "decision" to "deny")
            resolve(live, approvalId, payload, CardState.Signing, CardState.Denied, "denied_recorded")
        }
    }

    private suspend fun resolve(
        live: Session,
        approvalId: String,
        payload: Map<String, Any?>,
        from: CardState,
        to: CardState,
        expectedStatus: String,
    ) {
        try {
            val result = api.relay("safety.resolve_approval", payload)
            val confirmed = Schema.matches("SafetyResolveApprovalResult", result) &&
                result["approval_id"] == approvalId && result["status"] == expectedStatus
            if (!confirmed) throw MacHubUnreachable()
            live.inbox.transition(approvalId, from, to)
            publish(live)
        } catch (error: IOException) {
            val isRefused = error is MacHubRefused && !error.isUncertain
            // 전달됐을 수 있으면 맥의 대기 목록에 아직 있을 때만 다시 결정할 수 있게 한다.
            live.inbox.transition(approvalId, from, if (isRefused) CardState.Pending else CardState.Unconfirmed)
            publish(live)
            fetchPending(live)
            if (isRefused) publish(live, "맥이 응답을 처리하지 않았습니다. 요청이 남아 있으면 다시 눌러 주세요.")
        }
    }

    fun dismiss(approvalId: String) {
        val live = session ?: return
        live.inbox.dismiss(approvalId)
        publish(live)
    }

    private companion object {
        const val KEY_FAILURE = "이 폰의 승인 키를 쓰지 못했습니다. Mac 연결을 끊고 다시 등록하세요."
    }
}
