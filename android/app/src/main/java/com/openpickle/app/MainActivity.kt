package com.openpickle.app

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import com.openpickle.app.data.RuntimeApiClient
import com.openpickle.app.service.VoiceSessionService
import com.openpickle.app.ui.ChatScreen

/**
 * Open Pickle Android — 얇은 클라이언트의 단일 화면 진입점.
 *
 * 이 앱은 모델 API 키나 대화 DB 를 갖지 않는다. 모든 추론·툴 실행·기억은
 * 사용자 개인 런타임(FastAPI)에만 있고, 앱은 Bearer 토큰으로 그 런타임에 연결한다.
 */
class MainActivity : ComponentActivity() {

    private val requestPermissions =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { /* 결과는 다음 음성 세션 시작 시 반영 */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        requestRuntimePermissions()

        setContent {
            MaterialTheme {
                Surface(modifier = Modifier.fillMaxSize()) {
                    val apiClient = remember {
                        RuntimeApiClient(
                            baseUrl = BuildConfig.RUNTIME_URL,
                            apiToken = BuildConfig.API_TOKEN,
                        )
                    }
                    ChatScreen(
                        apiClient = apiClient,
                        onStartVoiceSession = { VoiceSessionService.start(this) },
                        onStopVoiceSession = { VoiceSessionService.stop(this) },
                    )
                }
            }
        }
    }

    private fun requestRuntimePermissions() {
        val wanted = buildList {
            add(Manifest.permission.RECORD_AUDIO)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                add(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
        val missing = wanted.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isNotEmpty()) {
            requestPermissions.launch(missing.toTypedArray())
        }
    }
}
