package com.openpickle.app

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import com.openpickle.app.data.ChatSessionStore
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.ConnectionSettingsStore
import com.openpickle.app.data.NotificationSettingsStore
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.ScheduleListClient
import com.openpickle.app.data.VaultInputClient
import com.openpickle.app.data.rememberConversation
import com.openpickle.app.machub.KeystoreDeviceKeys
import com.openpickle.app.machub.MacHubClient
import com.openpickle.app.machub.MacLinkController
import com.openpickle.app.machub.MacLinkEnvironment
import com.openpickle.app.machub.PreferencesMacLinkStore
import com.openpickle.app.service.NotificationService
import com.openpickle.app.service.PhoneNotifications
import com.openpickle.app.ui.ChatScreen
import com.openpickle.app.ui.ConnectionSettingsDialog
import com.openpickle.app.ui.MacLinkDialog
import com.openpickle.app.ui.NotificationRow
import com.openpickle.app.ui.ScheduleListDialog
import com.openpickle.app.ui.VaultInputDialog
import com.openpickle.app.ui.theme.OpenPickleTheme

/**
 * Open Pickle Android — 얇은 클라이언트의 단일 화면 진입점.
 *
 * 이 앱은 모델 API 키나 대화 DB 를 갖지 않는다. 모든 추론·툴 실행·기억은
 * 사용자 개인 런타임(FastAPI)에만 있고, 앱은 Bearer 토큰으로 그 런타임에 연결한다.
 */
class MainActivity : ComponentActivity() {
    private val notificationSettings by lazy { NotificationSettingsStore(this) }
    private var notificationsOn by mutableStateOf(false)
    private var batteryLimited by mutableStateOf(false)

    /** 알림을 눌러 다른 대화를 열 때마다 늘어나 채팅 화면을 새로 만든다. */
    private var openedConversations by mutableStateOf(0)
    private var openSettingsIfDenied = false

    private val askNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) {
            enableNotifications()
        } else if (openSettingsIfDenied) {
            startActivity(
                Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName),
            )
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        openConversation(intent)
    }

    override fun onStart() {
        super.onStart()
        NotificationService.appVisible = true
        PhoneNotifications(this).cancelSeen()
        if (notificationSettings.enabled) NotificationService.update(this)
    }

    override fun onResume() {
        super.onResume()
        refreshNotificationState()
    }

    override fun onStop() {
        NotificationService.appVisible = false
        super.onStop()
    }

    /** 알림이 가리키는 대화를 마지막으로 보던 대화로 저장하고 채팅 화면을 다시 연다. */
    private fun openConversation(intent: Intent) {
        val id = intent.getStringExtra(PhoneNotifications.EXTRA_CONVERSATION_ID) ?: return
        val server = ConnectionSettingsStore(this).load() ?: return
        val sessions = ChatSessionStore(this, server.runtimeUrl)
        val current = sessions.load()
        if (current.conversationId == id) return
        val title = intent.getStringExtra(PhoneNotifications.EXTRA_TITLE).orEmpty()
        sessions.save(id, rememberConversation(current.recent, id, title, System.currentTimeMillis()))
        openedConversations++
    }

    /** 처음 연결했을 때 한 번 묻는다. 그 뒤에는 설정에서 바꾼다. */
    private fun offerNotificationsOnce() {
        if (notificationSettings.asked) return
        notificationSettings.asked = true
        turnOnNotifications(fromSwitch = false)
    }

    private fun turnOnNotifications(fromSwitch: Boolean) {
        openSettingsIfDenied = fromSwitch
        when {
            PhoneNotifications.allowed(this) -> enableNotifications()
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU ->
                askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
            fromSwitch -> startActivity(
                Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName),
            )
        }
    }

    private fun enableNotifications() {
        notificationSettings.enabled = true
        NotificationService.update(this)
        refreshNotificationState()
        if (batteryLimited) allowBattery()
    }

    private fun turnOffNotifications() {
        notificationSettings.enabled = false
        NotificationService.update(this)
        refreshNotificationState()
    }

    @SuppressLint("BatteryLife")
    private fun allowBattery() {
        try {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        } catch (_: ActivityNotFoundException) {
            startActivity(Intent(Settings.ACTION_SETTINGS))
        }
    }

    private fun refreshNotificationState() {
        notificationsOn = notificationSettings.enabled && PhoneNotifications.allowed(this)
        batteryLimited = !getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val store = ConnectionSettingsStore(this)
        if (savedInstanceState == null) {
            openConversation(intent)
            if (store.load() != null) offerNotificationsOnce()
        }

        setContent {
            OpenPickleTheme {
                Surface(modifier = Modifier.fillMaxSize()) {
                    var saved by remember { mutableStateOf(store.load()) }
                    var editing by remember { mutableStateOf(saved == null) }
                    var enteringVault by remember { mutableStateOf(false) }
                    var viewingSchedules by remember { mutableStateOf(false) }
                    var linkingMac by remember { mutableStateOf(false) }
                    val active = saved
                        ?: ConnectionSettings(BuildConfig.RUNTIME_URL, BuildConfig.API_TOKEN)

                    // 서버가 바뀌면 이전 서버의 대화와 승인 카드를 남기지 않는다.
                    key(active, openedConversations) {
                        val apiClient = remember {
                            RuntimeApiClient(baseUrl = active.runtimeUrl, apiToken = active.apiToken)
                        }
                        // 마지막 conversationId 와 최근 대화는 서버 주소별로 이 기기에 저장한다.
                        val sessionStore = remember { ChatSessionStore(applicationContext, active.runtimeUrl) }
                        val macScope = rememberCoroutineScope()
                        val mac = remember {
                            MacLinkController(
                                scope = macScope,
                                api = MacHubClient(active),
                                store = PreferencesMacLinkStore(applicationContext, active.runtimeUrl),
                                keys = KeystoreDeviceKeys(applicationContext),
                                environment = MacLinkEnvironment(Build.MODEL, SystemClock::elapsedRealtime),
                            )
                        }
                        ChatScreen(
                            apiClient = apiClient,
                            sessionStore = sessionStore,
                            mac = mac,
                            onOpenSettings = { editing = true },
                            modifier = Modifier.safeDrawingPadding(),
                        )
                        if (linkingMac) MacLinkDialog(mac) { linkingMac = false }
                    }

                    if (enteringVault) {
                        val vaultClient = remember(active) { VaultInputClient(active.runtimeUrl, active.apiToken) }
                        VaultInputDialog(vaultClient) { enteringVault = false }
                    } else if (viewingSchedules) {
                        val schedules = remember(active) { ScheduleListClient(active) }
                        ScheduleListDialog(schedules) { viewingSchedules = false }
                    } else if (editing) {
                        ConnectionSettingsDialog(
                            current = saved,
                            onSave = {
                                store.save(it)
                                saved = it
                                editing = false
                                offerNotificationsOnce()
                                NotificationService.update(this@MainActivity)
                            },
                            onDismiss = { editing = false },
                            onOpenSchedules = if (saved == null) null else ({
                                editing = false
                                viewingSchedules = true
                            }),
                            onOpenMac = if (saved == null) null else ({
                                editing = false
                                linkingMac = true
                            }),
                            onOpenVault = {
                                editing = false
                                enteringVault = true
                            },
                            notificationRow = if (saved == null) null else ({
                                NotificationRow(
                                    enabled = notificationsOn,
                                    batteryLimited = batteryLimited,
                                    onChange = { if (it) turnOnNotifications(fromSwitch = true) else turnOffNotifications() },
                                    onAllowBattery = { allowBattery() },
                                )
                            }),
                        )
                    }
                }
            }
        }
    }
}
