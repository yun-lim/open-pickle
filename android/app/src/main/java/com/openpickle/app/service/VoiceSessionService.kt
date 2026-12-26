package com.openpickle.app.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import com.openpickle.app.MainActivity
import com.openpickle.app.R
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** 음성 세션 상태 (UI 가 관찰). */
data class VoiceSessionState(
    val listening: Boolean = false,
    val startedAtElapsedRealtime: Long? = null,
)

/**
 * 포그라운드 음성 세션 서비스 (Week 1 스텁).
 *
 * 앱이 백그라운드로 가도 마이크 세션을 유지하기 위한 최소 껍데기다.
 *
 * TODO(Day 5):
 *   1. POST /api/v1/voice/sessions 로 세션 토큰(relay_websocket_url) 발급
 *   2. AudioRecord(16kHz, PCM16) -> WebSocket(relay_websocket_url) 로 업링크
 *   3. WebSocket -> AudioTrack(24kHz) 다운링크 재생
 *   4. 런타임이 Gemini Live 세션과 오디오를 중계 (BYOK 키는 런타임에만 존재)
 *   ※ RECORD_AUDIO 권한이 없으면 세션을 시작하지 않고 바로 중지한다.
 */
class VoiceSessionService : Service() {

    private val _state = MutableStateFlow(VoiceSessionState())
    val state: StateFlow<VoiceSessionState> = _state.asStateFlow()

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        ensureNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> stopSession()
            else -> startSession()
        }
        return START_NOT_STICKY
    }

    private fun startSession() {
        _state.value = VoiceSessionState(
            listening = true,
            startedAtElapsedRealtime = SystemClock.elapsedRealtime(),
        )
        val notification = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE,
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
        // TODO(Day 5): 여기서 런타임 음성 세션을 열고 오디오 브리지를 시작한다.
    }

    private fun stopSession() {
        _state.value = VoiceSessionState()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        _state.value = VoiceSessionState()
        super.onDestroy()
    }

    private fun ensureNotificationChannel() {
        val manager = getSystemService(NotificationManager::class.java) ?: return
        if (manager.getNotificationChannel(CHANNEL_ID) != null) return
        val channel = NotificationChannel(
            CHANNEL_ID,
            getString(R.string.voice_channel_name),
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = getString(R.string.voice_channel_description)
        }
        manager.createNotificationChannel(channel)
    }

    private fun buildNotification(): Notification {
        val openApp = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val stop = PendingIntent.getService(
            this,
            1,
            Intent(this, VoiceSessionService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle(getString(R.string.voice_session_active_title))
            .setContentText(getString(R.string.voice_session_active_text))
            .setContentIntent(openApp)
            .setOngoing(true)
            .addAction(0, getString(R.string.voice_session_stop), stop)
            .build()
    }

    companion object {
        const val ACTION_START = "com.openpickle.app.action.START_VOICE_SESSION"
        const val ACTION_STOP = "com.openpickle.app.action.STOP_VOICE_SESSION"
        private const val CHANNEL_ID = "voice_session"
        private const val NOTIFICATION_ID = 1001

        fun start(context: Context) {
            val intent = Intent(context, VoiceSessionService::class.java).setAction(ACTION_START)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun stop(context: Context) {
            val intent = Intent(context, VoiceSessionService::class.java).setAction(ACTION_STOP)
            context.startService(intent)
        }
    }
}
