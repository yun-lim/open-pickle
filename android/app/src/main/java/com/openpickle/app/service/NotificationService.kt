package com.openpickle.app.service

import android.app.AlarmManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.openpickle.app.data.ChatConnectionEvent
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.ConnectionSettingsStore
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.LoginClient
import com.openpickle.app.data.Notice
import com.openpickle.app.data.NoticeKind
import com.openpickle.app.data.NotificationInbox
import com.openpickle.app.data.NotificationSettingsStore
import com.openpickle.app.data.PhoneLookups
import com.openpickle.app.data.RuntimeApiClient
import java.io.IOException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * 앱을 닫아도 서버 연결을 유지하며 예약 알림, 승인 요청, 직접 확인, 답변을 폰 알림으로 띄운다.
 *
 * 구글 푸시 같은 외부 서비스를 거치지 않는다. 폰이 잠든 동안에는 서버가 보낸 데이터가 폰을 깨우고,
 * 연결이 조용히 끊겼을 때를 위해 [CHECK_MILLIS] 마다 한 번씩 직접 확인한다.
 */
class NotificationService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val newNotice = Channel<Unit>(Channel.CONFLATED)
    private lateinit var notifications: PhoneNotifications
    private lateinit var wakeLock: PowerManager.WakeLock
    private var server: ConnectionSettings? = null
    private var listening: Job? = null
    private var listenedAt = 0L
    private var connected = false

    private val networkCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            // 방금 연결을 시작했으면 그대로 둔다. 등록하자마자 한 번 불리기도 한다.
            scope.launch(Dispatchers.Main) {
                if (!connected && SystemClock.elapsedRealtime() - listenedAt > 3_000) listen()
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        notifications = PhoneNotifications(this)
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "openpickle:notifications")
            .apply { setReferenceCounted(false) }
        getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(networkCallback)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val saved = ConnectionSettingsStore(this).load()
        val wanted = saved != null && NotificationSettingsStore(this).enabled && PhoneNotifications.allowed(this)
        if (!enterForeground() || !wanted) {
            alarm().cancel(checkIntent())
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        wakeLock.acquire(WORK_MILLIS)
        alarm().setAndAllowWhileIdle(
            AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + CHECK_MILLIS, checkIntent(),
        )
        if (saved != server || !connected) {
            server = saved
            listen()
        } else {
            newNotice.trySend(Unit)
        }
        return START_STICKY
    }

    override fun onDestroy() {
        getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(networkCallback)
        scope.cancel()
        if (wakeLock.isHeld) wakeLock.release()
        super.onDestroy()
    }

    private fun enterForeground(): Boolean = try {
        val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
        } else {
            0
        }
        val text = if (connected) CONNECTED else CONNECTING
        ServiceCompat.startForeground(this, PhoneNotifications.CONNECTION_ID, notifications.connection(text), type)
        true
    } catch (_: IllegalStateException) {
        // 배터리 최적화를 끄지 않은 앱은 백그라운드에서 다시 시작하지 못할 수 있다.
        false
    }

    /** 지금 저장된 서버에 새로 연결한다. 이전 연결은 끊는다. */
    private fun listen() {
        val target = server ?: return
        listening?.cancel()
        listenedAt = SystemClock.elapsedRealtime()
        connected = false
        listening = scope.launch {
            val api = RuntimeApiClient(target.runtimeUrl, target.apiToken, PhoneLookups(applicationContext))
            val store = NotificationSettingsStore(this@NotificationService)
            val state = store.inbox(target.runtimeUrl)
            val handovers = HandoverClient(target)
            val logins = LoginClient(target)
            val inbox = NotificationInbox(
                state,
                fetch = { sinceId, limit -> api.fetchOutbox(store.deviceId, sinceId, limit) },
                pendingApprovals = { api.listPendingApprovals().items },
                waitingHandovers = { handovers.waiting() },
                waitingLogins = { logins.waiting() },
            )
            launch {
                for (unused in newNotice) {
                    wakeLock.acquire(WORK_MILLIS)
                    for (attempt in 1..3) {
                        try {
                            if (!state.registered) {
                                api.registerDevice(store.deviceId, Build.MODEL)
                                state.registered = true
                            }
                            inbox.sync { if (!onScreen(it)) notifications.show(it) }
                            inbox.ended(notifications.cards()).forEach(notifications::cancel)
                            break
                        } catch (_: IOException) {
                            delay(attempt * 3_000L)
                        } catch (_: IllegalArgumentException) {
                            break
                        }
                    }
                    if (wakeLock.isHeld) wakeLock.release()
                }
            }
            newNotice.trySend(Unit)
            api.chatConnection().collect { event ->
                when (event) {
                    is ChatConnectionEvent.Message -> onEvent(event.event)
                    is ChatConnectionEvent.Retrying -> setConnected(false, CONNECTING)
                    ChatConnectionEvent.Unavailable -> setConnected(false, UNAVAILABLE)
                    ChatConnectionEvent.Connecting -> Unit
                }
            }
        }
    }

    private fun onEvent(event: RuntimeApiClient.WsEvent) {
        when (event.type) {
            "session.ready" -> {
                setConnected(true, CONNECTED)
                newNotice.trySend(Unit)
            }
            "notification.created" -> {
                wakeLock.acquire(WORK_MILLIS)
                newNotice.trySend(Unit)
            }
            "approval.resolved" -> {
                val approval = event.data?.get("approval") as? JsonObject
                (approval?.get("id") as? JsonPrimitive)?.let { notifications.cancel(it.content) }
            }
            "conversation.deleted" -> notifications.cancelAnswers()
            "browser.handover.updated" -> cancelEnded(event.data?.get("handover") as? JsonObject)
            "vault.login.updated" -> cancelEnded(event.data?.get("login") as? JsonObject)
        }
    }

    private fun cancelEnded(card: JsonObject?) {
        if ((card?.get("status") as? JsonPrimitive)?.content == "waiting") return
        (card?.get("id") as? JsonPrimitive)?.let { notifications.cancel(it.content) }
    }

    private fun setConnected(value: Boolean, text: String) {
        connected = value
        notifications.updateConnection(text)
    }

    private fun alarm() = getSystemService(AlarmManager::class.java)

    private fun checkIntent(): PendingIntent = PendingIntent.getForegroundService(
        this, 0, Intent(this, NotificationService::class.java),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )

    companion object {
        private const val CHECK_MILLIS = 15 * 60_000L
        private const val WORK_MILLIS = 30_000L
        private const val CONNECTED = "알림을 기다리고 있습니다"
        private const val CONNECTING = "서버에 다시 연결하는 중입니다"
        private const val UNAVAILABLE = "서버에 연결할 수 없습니다. 앱에서 주소와 토큰을 확인하세요"

        /** 채팅이 지금 보이는지. 앱이 열려 있어도 사진이나 시트가 덮고 있으면 거짓이다. [com.openpickle.app.MainActivity] 가 바꾼다. */
        @Volatile
        var chatVisible = false

        /** 지금 열어 보고 있는 직접 확인과 로그인 카드의 id. 채팅을 덮고 있어도 그 카드의 알림은 띄우지 않는다. */
        @Volatile
        var openCards = emptySet<String>()

        /** 앱에서 이미 보고 있는 내용이면 알림을 띄우지 않는다. 예약 알림은 늘 띄운다. */
        internal fun onScreen(notice: Notice): Boolean = when (notice.kind) {
            NoticeKind.Reminder -> false
            NoticeKind.Handover, NoticeKind.Login -> chatVisible || (notice.handoverId ?: notice.loginId) in openCards
            NoticeKind.Approval, NoticeKind.Answer -> chatVisible
        }

        /** 설정이 켜져 있으면 시작하고, 꺼져 있으면 실행 중인 서비스를 멈춘다. */
        fun update(context: Context) {
            val intent = Intent(context, NotificationService::class.java)
            if (!NotificationSettingsStore(context).enabled) {
                context.stopService(intent)
                return
            }
            try {
                ContextCompat.startForegroundService(context, intent)
            } catch (_: IllegalStateException) {
                // 백그라운드에서 시작이 막혔다. 앱을 열면 다시 시작한다.
            }
        }
    }
}

/** 폰을 다시 켜거나 앱을 업데이트한 뒤에도 알림을 계속 받는다. */
class NotificationRestartReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED || intent.action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            NotificationService.update(context)
        }
    }
}
