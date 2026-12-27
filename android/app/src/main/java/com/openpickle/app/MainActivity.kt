package com.openpickle.app

import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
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
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.data.ScheduleListClient
import com.openpickle.app.data.VaultInputClient
import com.openpickle.app.machub.KeystoreDeviceKeys
import com.openpickle.app.machub.MacHubClient
import com.openpickle.app.machub.MacLinkController
import com.openpickle.app.machub.MacLinkEnvironment
import com.openpickle.app.machub.PreferencesMacLinkStore
import com.openpickle.app.ui.ChatScreen
import com.openpickle.app.ui.ConnectionSettingsDialog
import com.openpickle.app.ui.MacLinkDialog
import com.openpickle.app.ui.VaultInputDialog
import com.openpickle.app.ui.ScheduleListDialog
import com.openpickle.app.ui.theme.OpenPickleTheme

/**
 * Open Pickle Android — 얇은 클라이언트의 단일 화면 진입점.
 *
 * 이 앱은 모델 API 키나 대화 DB 를 갖지 않는다. 모든 추론·툴 실행·기억은
 * 사용자 개인 런타임(FastAPI)에만 있고, 앱은 Bearer 토큰으로 그 런타임에 연결한다.
 */
class MainActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val store = ConnectionSettingsStore(this)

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
                    key(active) {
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
                        )
                    }
                }
            }
        }
    }
}
