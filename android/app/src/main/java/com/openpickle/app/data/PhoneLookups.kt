package com.openpickle.app.data

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.core.content.ContextCompat
import java.io.IOException
import java.time.ZoneId
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.decodeFromJsonElement

/** 폰에서 찾아 볼 수 있는 것. [key] 는 서버와 주고받는 이름이다. */
internal enum class PhoneKind(val key: String, val permission: String, val label: String) {
    Contacts("contacts", Manifest.permission.READ_CONTACTS, "연락처"),
    Calendar("calendar", Manifest.permission.READ_CALENDAR, "캘린더"),
}

/** [Ask] 는 처음 찾을 때 권한을 묻고, [Refused] 는 거절해서 다시 묻지 않는다. [key] 는 서버에 알리는 이름이다. */
internal enum class PhoneAccess(val key: String) { On("on"), Ask("ask"), Refused("off"), Off("off") }

internal class PhoneSettingsStore(private val context: Context) {
    private val prefs = context.getSharedPreferences("phone_lookups", Context.MODE_PRIVATE)

    fun access(kind: PhoneKind): PhoneAccess = when {
        prefs.getBoolean("${kind.key}_off", false) -> PhoneAccess.Off
        ContextCompat.checkSelfPermission(context, kind.permission) == PackageManager.PERMISSION_GRANTED -> PhoneAccess.On
        prefs.getBoolean("${kind.key}_refused", false) -> PhoneAccess.Refused
        else -> PhoneAccess.Ask
    }

    /** 서버에 연결할 때 알리는, 볼 수 있는 것과 그 상태. */
    fun header(): String = PhoneKind.entries.joinToString(", ") { "${it.key}=${access(it).key}" }

    fun turnOff(kind: PhoneKind) = prefs.edit().putBoolean("${kind.key}_off", true).apply()

    /** 전에 거절했어도 다시 물을 수 있게 한다. */
    fun turnOn(kind: PhoneKind) = prefs.edit().remove("${kind.key}_off").remove("${kind.key}_refused").apply()

    fun refused(kind: PhoneKind) = prefs.edit().putBoolean("${kind.key}_refused", true).apply()
}

/** 권한 창. 화면에 있는 액티비티만 띄울 수 있고 한 번에 하나만 띄운다. */
internal object PhonePermission {
    /** 화면에 있는 액티비티가 창을 띄우는 법. 앱이 화면에 없으면 null 이다. */
    @Volatile
    var show: ((permission: String) -> Unit)? = null
    private val turn = Mutex()

    @Volatile
    private var asked: Pair<PhoneKind, CompletableDeferred<Boolean>>? = null

    /** 허용했는지. 띄우지 못했거나 사용자가 답하지 않으면 null 이다. */
    suspend fun ask(kind: PhoneKind): Boolean? = turn.withLock {
        val answer = CompletableDeferred<Boolean>()
        asked = kind to answer
        val shown = withContext(Dispatchers.Main) { show?.invoke(kind.permission) }
        if (shown == null) null else withTimeoutOrNull(ANSWER_MILLIS) { answer.await() }
    }

    /** 기다리다 그만둔 뒤에 거절해도 다시 묻지 않게 적는다. */
    fun answered(granted: Boolean, settings: PhoneSettingsStore) {
        val (kind, answer) = asked ?: return
        if (!granted) settings.refused(kind)
        answer.complete(granted)
    }

    private const val ANSWER_MILLIS = 60_000L
}

/** 서버가 폰에서 찾아 달라고 한 것. */
@Serializable
internal data class PhoneLookup(
    val id: String,
    val kind: String,
    /** 이 가운데 하나라도 맞는 사람을 찾는다. */
    val names: List<String> = emptyList(),
    /** 일정을 찾을 기간. [end] 는 들어가지 않는다. */
    val start: String? = null,
    val end: String? = null,
    val query: String = "",
    val limit: Int,
)

@Serializable
private data class PhoneLookupData(val lookup: PhoneLookup)

@Serializable
internal data class PhoneNumber(val number: String, val label: String = "")

@Serializable
internal data class PhoneContact(
    val name: String,
    val nickname: String = "",
    val company: String = "",
    val title: String = "",
    val phones: List<PhoneNumber> = emptyList(),
    val emails: List<String> = emptyList(),
)

@Serializable
internal data class PhoneEvent(
    val title: String,
    /** 2027-01-18T10:00+09:00. 종일 일정은 2027-01-18 이고 [end] 는 마지막 날이다. */
    val start: String,
    val end: String,
    val location: String = "",
    val description: String = "",
    val calendar: String = "",
)

/** [status] 는 found, asking, denied, off, closed, failed 가운데 하나다 (docs/openapi.yaml 의 PhoneAnswer). */
@Serializable
internal data class PhoneAnswer(
    val status: String,
    val contacts: List<PhoneContact> = emptyList(),
    val events: List<PhoneEvent> = emptyList(),
    /** 상한 때문에 보내지 못한 것까지 센 수. */
    val total: Int = 0,
)

/** 서버가 받는 글 하나의 길이. */
internal const val PHONE_TEXT_MAX = 500

/** 서버가 물은 것을 폰 안에서 찾아 맞는 것만 돌려준다. 읽기만 한다. */
internal class PhoneLookups(
    private val context: Context,
    private val scope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.IO),
) {
    private val settings = PhoneSettingsStore(context)

    fun header(): String = settings.header()

    /**
     * [send] 는 답을 보내고, 서버가 아직 기다리고 있었는지 돌려준다. 보내지 못하면 [IOException] 을 던진다. 연결을 기다리는
     * 사이에도 설정이 바뀔 수 있어, 내보내기 바로 전에 allowed 를 보고 아니면 보내지 않는다.
     */
    fun onAsked(data: JsonObject?, send: suspend (id: String, answer: PhoneAnswer, allowed: () -> Boolean) -> Boolean) {
        val lookup = data?.let { runCatching { RuntimeJson.decodeFromJsonElement<PhoneLookupData>(it).lookup }.getOrNull() }
        val kind = PhoneKind.entries.firstOrNull { it.key == lookup?.kind }
        if (lookup == null || kind == null) return
        synchronized(taken) { if (!taken.add(lookup.id)) return }
        scope.launch {
            try {
                answer(kind, lookup) { answer ->
                    retrying {
                        val now = stillSeen(kind, answer)
                        send(lookup.id, now) { stillSeen(kind, now) == now }
                    }
                }
            } catch (_: IOException) {
                // 다시 연결하면 서버가 또 묻는다.
                synchronized(taken) { taken.remove(lookup.id) }
            }
        }
    }

    private suspend fun answer(kind: PhoneKind, lookup: PhoneLookup, send: suspend (PhoneAnswer) -> Boolean) {
        var access = settings.access(kind)
        if (access == PhoneAccess.Ask && PhonePermission.show != null) {
            // 서버가 더 기다리게 먼저 알린다. 이미 그만뒀으면 묻지 않는다.
            if (!send(PhoneAnswer("asking"))) return
            PhonePermission.ask(kind)
            access = settings.access(kind)
        }
        send(access.unseen() ?: find(kind, lookup))
    }

    /** 볼 수 없으면 그 까닭을 알리는 답 */
    private fun PhoneAccess.unseen(): PhoneAnswer? = when (this) {
        PhoneAccess.On -> null
        PhoneAccess.Ask -> PhoneAnswer("closed")
        PhoneAccess.Refused -> PhoneAnswer("denied")
        PhoneAccess.Off -> PhoneAnswer("off")
    }

    /** 찾거나 다시 보내는 사이에 껐으면 찾은 것 대신 껐다고 답한다. */
    private fun stillSeen(kind: PhoneKind, answer: PhoneAnswer): PhoneAnswer =
        if (answer.status == "found") settings.access(kind).unseen() ?: answer else answer

    private fun find(kind: PhoneKind, lookup: PhoneLookup): PhoneAnswer = runCatching {
        when (kind) {
            PhoneKind.Contacts -> {
                val found = readContacts(context).matching(lookup.names)
                PhoneAnswer("found", contacts = found.take(lookup.limit), total = found.size)
            }
            PhoneKind.Calendar -> {
                val found = readEvents(context, lookup, ZoneId.systemDefault())
                PhoneAnswer("found", events = found.take(lookup.limit), total = found.size)
            }
        }
    }.getOrElse { PhoneAnswer("failed") }

    private suspend fun retrying(send: suspend () -> Boolean): Boolean {
        repeat(TRIES - 1) {
            try {
                return send()
            } catch (_: IOException) {
                delay(RETRY_MILLIS)
            }
        }
        return send()
    }

    private companion object {
        /** 이미 맡은 물음의 id. 채팅 화면과 알림 서비스의 연결이 같은 물음을 따로 받는다. */
        val taken = mutableSetOf<String>()
        const val TRIES = 3
        const val RETRY_MILLIS = 1_000L
    }
}
