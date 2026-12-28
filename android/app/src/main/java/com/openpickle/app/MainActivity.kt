package com.openpickle.app

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.ConnectionSettingsStore
import com.openpickle.app.data.HandoverClient
import com.openpickle.app.data.NotificationSettingsStore
import com.openpickle.app.data.PhoneLookups
import com.openpickle.app.data.PhonePermission
import com.openpickle.app.data.PhoneSettingsStore
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.service.NotificationService
import com.openpickle.app.service.PhoneNotifications
import com.openpickle.app.ui.ChatScreen
import com.openpickle.app.ui.LocalOpenSheet
import com.openpickle.app.ui.NotificationRow
import com.openpickle.app.ui.SettingsPage
import com.openpickle.app.ui.SettingsSheets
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

    /** 알림을 눌러 보려는 답의 태스크. 채팅 화면이 찾아 보여 주면 비운다. */
    private var openedTask by mutableStateOf<String?>(null)

    /** 알림을 눌러 열려는 넘겨받기. 채팅 화면이 열면 비운다. */
    private var openedHandover by mutableStateOf<String?>(null)

    /** 알림을 눌러 열려는 로그인 카드. 채팅 화면이 열면 비운다. */
    private var openedLogin by mutableStateOf<String?>(null)

    /** 알림을 눌러 보려는 승인. 채팅 화면이 카드를 보여 주면 비운다. */
    private var openedApproval by mutableStateOf<String?>(null)

    /** 맡긴 일 목록에서 고른 결과의 글. 채팅 화면이 찾아 보여 주면 비운다. */
    private var openedResult by mutableStateOf<String?>(null)

    /** 볼 것이 있는 알림을 누른 횟수. 바뀌면 열린 설정·목록 창을 닫는다. */
    private var noticesOpened by mutableIntStateOf(0)

    /** 앱을 연 알림. 묶음을 고치면 비운다. */
    private var openedNotice: String? = null
    private var openSettingsIfDenied = false
    private var started = false

    /** 채팅을 사진이나 시트가 덮고 있는지. 화면을 그리기 전에는 몰라 null 이다. */
    private var chatCovered: Boolean? = null

    /** 열어 보고 있는 직접 확인과 로그인 카드의 id. */
    private var openCards = emptySet<String>()

    private val askNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) {
            enableNotifications()
        } else if (openSettingsIfDenied) {
            startActivity(
                Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName),
            )
        }
    }

    /** 연락처나 캘린더를 처음 찾을 때와 설정에서 켤 때 묻는다. */
    private val askPhone = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        PhonePermission.answered(granted, PhoneSettingsStore(this))
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        readNotice(intent)
    }

    private fun readNotice(intent: Intent) {
        // 최근 앱에서 열면 시스템이 처음의 인텐트를 다시 준다. 이미 본 알림이다.
        if (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return
        openedTask = intent.getStringExtra(PhoneNotifications.EXTRA_TASK_ID)
        openedHandover = intent.getStringExtra(PhoneNotifications.EXTRA_HANDOVER_ID)
        openedApproval = intent.getStringExtra(PhoneNotifications.EXTRA_APPROVAL_ID)
        openedLogin = intent.getStringExtra(PhoneNotifications.EXTRA_LOGIN_ID)
        openedNotice = intent.getStringExtra(PhoneNotifications.EXTRA_NOTICE_ID)
        if (listOf(openedTask, openedHandover, openedApproval, openedLogin).any { it != null }) {
            openedResult = null
            noticesOpened++
        }
    }

    override fun onStart() {
        super.onStart()
        started = true
        PhonePermission.show = { askPhone.launch(it) }
        updateChatVisible()
        if (notificationSettings.enabled) NotificationService.update(this)
    }

    override fun onResume() {
        super.onResume()
        refreshNotificationState()
        // 앱을 보다가 알림창에서 눌러도 onNewIntent 다음에 여기로 온다.
        PhoneNotifications(this).renewBundle(openedNotice)
        openedNotice = null
    }

    override fun onStop() {
        started = false
        PhonePermission.show = null
        updateChatVisible()
        super.onStop()
    }

    /** 무엇이 보이는지 알림 서비스에 알리고, 지금 볼 수 있는 것의 알림을 치운다. */
    private fun updateChatVisible() {
        NotificationService.chatVisible = started && chatCovered != true
        NotificationService.openCards = if (started) openCards else emptySet()
        if (!started) return
        val notifications = PhoneNotifications(this)
        if (chatCovered == false) notifications.cancelSeen()
        openCards.forEach(notifications::cancel)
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
        // 대화가 여럿이던 때 이 기기에 적어 둔 대화 제목과 id 를 지운다.
        deleteSharedPreferences("chat_session")
        if (savedInstanceState == null) {
            readNotice(intent)
            if (store.load() != null) offerNotificationsOnce()
        }

        setContent {
            OpenPickleTheme {
                Surface(modifier = Modifier.fillMaxSize()) {
                    var saved by remember { mutableStateOf(store.load()) }
                    // 저장할 곳을 고르거나 화면을 돌리는 사이 다시 만들어져도 보던 설정으로 돌아온다.
                    var page by rememberSaveable { mutableStateOf(if (saved == null) SettingsPage.Server else null) }
                    val active = saved
                        ?: ConnectionSettings(BuildConfig.RUNTIME_URL, BuildConfig.API_TOKEN)
                    val openSheet = LocalOpenSheet.current
                    LaunchedEffect(noticesOpened) {
                        if (noticesOpened == 0 || openSheet.busy) return@LaunchedEffect
                        page = if (saved == null) SettingsPage.Server else null
                    }

                    // 채팅 화면이 스스로 띄운 것이 채팅을 덮고 있는지. 아직 듣지 못했으면 null 이다.
                    var coveredByChat by remember { mutableStateOf<Boolean?>(null) }
                    var openedByChat by remember { mutableStateOf(emptySet<String>()) }
                    LaunchedEffect(coveredByChat, openedByChat, page == null) {
                        chatCovered = if (page != null) true else coveredByChat
                        openCards = if (page != null) emptySet() else openedByChat
                        updateChatVisible()
                    }

                    // 서버가 바뀌면 이전 서버의 대화와 승인 카드를 남기지 않는다.
                    key(active) {
                        val apiClient = remember {
                            RuntimeApiClient(active.runtimeUrl, active.apiToken, PhoneLookups(applicationContext))
                        }
                        ChatScreen(
                            apiClient = apiClient,
                            handoverClient = remember { HandoverClient(active) },
                            onOpenSettings = { page = SettingsPage.Home },
                            modifier = Modifier.safeDrawingPadding(),
                            openTask = openedTask,
                            onTaskOpened = { openedTask = null },
                            openApproval = openedApproval,
                            onApprovalOpened = { openedApproval = null },
                            openHandover = openedHandover,
                            onHandoverOpened = { openedHandover = null },
                            openLogin = openedLogin,
                            onLoginOpened = { openedLogin = null },
                            openMessage = openedResult,
                            onMessageOpened = { openedResult = null },
                            onCovered = { covered, cards ->
                                coveredByChat = covered
                                openedByChat = cards
                            },
                        )
                    }

                    page?.let { open ->
                        SettingsSheets(
                            page = open,
                            saved = saved,
                            onOpen = { page = it },
                            onSave = {
                                store.save(it)
                                saved = it
                                page = null
                                offerNotificationsOnce()
                                NotificationService.update(this@MainActivity)
                            },
                            onConversationDeleted = { PhoneNotifications(this@MainActivity).cancelAnswers() },
                            onOpenResult = {
                                page = null
                                openedResult = it
                            },
                        ) {
                            NotificationRow(
                                enabled = notificationsOn,
                                batteryLimited = batteryLimited,
                                onChange = { if (it) turnOnNotifications(fromSwitch = true) else turnOffNotifications() },
                                onAllowBattery = { allowBattery() },
                            )
                        }
                    }
                }
            }
        }
    }
}
