package com.openpickle.app.service

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.openpickle.app.MainActivity
import com.openpickle.app.R
import com.openpickle.app.data.Notice
import com.openpickle.app.data.NoticeKind
import com.openpickle.app.ui.replyPlainText
import java.time.Duration
import java.time.Instant

/** 서버가 보낸 알림을 폰 알림으로 띄우고 지운다. */
internal class PhoneNotifications(private val context: Context) {
    private val manager = context.getSystemService(NotificationManager::class.java)

    init {
        manager.createNotificationChannels(
            listOf(
                NotificationChannel(APPROVAL, "승인 요청", NotificationManager.IMPORTANCE_HIGH),
                NotificationChannel(HANDOVER, "직접 확인", NotificationManager.IMPORTANCE_HIGH),
                NotificationChannel(REMINDER, "예약 알림", NotificationManager.IMPORTANCE_HIGH),
                NotificationChannel(ANSWER, "답변", NotificationManager.IMPORTANCE_DEFAULT),
                NotificationChannel(CONNECTION, "서버 연결", NotificationManager.IMPORTANCE_MIN),
            ),
        )
    }

    fun show(notice: Notice) {
        val left = notice.expiresAt?.let { Duration.between(Instant.now(), it).toMillis() }
        if (left != null && left <= 0) return
        val channel = when (notice.kind) {
            NoticeKind.Approval -> APPROVAL
            NoticeKind.Handover, NoticeKind.Login -> HANDOVER
            NoticeKind.Reminder -> REMINDER
            NoticeKind.Answer -> ANSWER
        }
        val id = notice.approvalId ?: notice.handoverId ?: notice.loginId ?: notice.id
        // 승인과 직접 확인은 앱만 열려도 카드로 보이므로 묶지 않고 저마다 다른 그룹에 둔다.
        // 그룹이 없는 알림이 둘이 되면 Android 16 이 스스로 묶으면서 둘째부터 소리와 배너를 없앤다.
        val bundled = notice.kind == NoticeKind.Reminder || notice.kind == NoticeKind.Answer
        val text = replyPlainText(notice.text)
        val notification = base(channel, notice.title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setContentIntent(openApp(id, notice.taskId, notice.handoverId, notice.approvalId, notice.loginId))
            .addExtras(Bundle().apply { putString(EXTRA_TASK_ID, notice.taskId) })
            .setAutoCancel(true)
            .setOnlyAlertOnce(true)
            .setCategory(
                if (notice.kind == NoticeKind.Reminder) NotificationCompat.CATEGORY_REMINDER
                else NotificationCompat.CATEGORY_MESSAGE,
            )
            .hideOnLockScreen(channel)
            .setGroup(if (bundled) channel else id)
            .apply { left?.let(::setTimeoutAfter) }
            .build()
        manager.notify(id, NOTICE_ID, notification)
        if (bundled) manager.notify(channel, BUNDLE_ID, bundle(channel, notice.taskId))
    }

    /**
     * 답이 둘 이상일 때 보이는 묶음. 시스템이 묶으면 눌러도 앱만 열리므로 직접 만들어 가장 최근 답을 연다.
     * 소리와 배너는 알림마다 나므로 묶음은 조용히 띄운다.
     */
    private fun bundle(channel: String, newestTaskId: String?): Notification =
        base(channel, context.getString(R.string.app_name))
            .setContentIntent(openApp(channel, newestTaskId))
            .setAutoCancel(true)
            .hideOnLockScreen(channel)
            .setGroup(channel)
            .setGroupSummary(true)
            .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_CHILDREN)
            .build()

    /** [id] 는 처리가 끝난 승인이나 넘겨받기, 로그인 카드의 id 다. */
    fun cancel(id: String) = manager.cancel(id, NOTICE_ID)

    /** 알림이 떠 있는 승인, 직접 확인, 로그인 카드의 id. */
    fun cards(): Set<String> = active(APPROVAL, HANDOVER).mapNotNull { it.tag }.toSet()

    /** 채팅이 보이면 화면에서 볼 수 있는 승인 요청, 직접 확인, 답변 알림을 치운다. */
    fun cancelSeen() = cancelAll(APPROVAL, HANDOVER, ANSWER)

    /** 대화를 지웠다. 지운 답이 적힌 알림을 치운다. */
    fun cancelAnswers() = cancelAll(REMINDER, ANSWER)

    private fun cancelAll(vararg channels: String) = active(*channels).forEach { manager.cancel(it.tag, it.id) }

    private fun active(vararg channels: String) = manager.activeNotifications.filter { it.notification.channelId in channels }

    /**
     * 앱이 열렸다. 예약 알림의 묶음이 이미 본 답을 다시 열지 않게, 남은 알림 가운데 가장 최근 답으로 바꾼다.
     * [opened] 는 앱을 연 알림이나 묶음의 id 다. 시스템이 아직 치우지 않았을 수 있어 남은 것으로 세지 않는다.
     */
    fun renewBundle(opened: String?) {
        val newest = manager.activeNotifications
            .filter { it.id == NOTICE_ID && it.notification.channelId == REMINDER && it.tag != opened }
            .maxByOrNull { it.postTime }
        if (newest == null || opened == REMINDER) {
            manager.cancel(REMINDER, BUNDLE_ID)
        } else {
            manager.notify(REMINDER, BUNDLE_ID, bundle(REMINDER, newest.notification.extras.getString(EXTRA_TASK_ID)))
        }
    }

    /** 묶음을 따로 둔다. 답변 알림과 저절로 묶이면 묶음을 눌러도 그 답이 아니라 앱만 열린다. */
    fun connection(text: String): Notification =
        base(CONNECTION, text).setContentIntent(openApp("connection")).setOngoing(true).setGroup(CONNECTION).build()

    fun updateConnection(text: String) = manager.notify(CONNECTION_ID, connection(text))

    private fun base(channel: String, title: String) = NotificationCompat.Builder(context, channel)
        .setSmallIcon(R.drawable.ic_bell)
        .setContentTitle(title)

    private fun NotificationCompat.Builder.hideOnLockScreen(channel: String) =
        setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setPublicVersion(base(channel, "새 알림이 있습니다").build())

    private fun openApp(
        id: String,
        taskId: String? = null,
        handoverId: String? = null,
        approvalId: String? = null,
        loginId: String? = null,
    ): PendingIntent = PendingIntent.getActivity(
        context,
        0,
        // action 이 달라야 알림마다 따로 열린다.
        Intent(context, MainActivity::class.java)
            .setAction("com.openpickle.app.OPEN.$id")
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            .putExtra(EXTRA_NOTICE_ID, id)
            .putExtra(EXTRA_TASK_ID, taskId)
            .putExtra(EXTRA_HANDOVER_ID, handoverId)
            .putExtra(EXTRA_APPROVAL_ID, approvalId)
            .putExtra(EXTRA_LOGIN_ID, loginId),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )

    companion object {
        const val EXTRA_NOTICE_ID = "notice_id"
        const val EXTRA_TASK_ID = "task_id"
        const val EXTRA_HANDOVER_ID = "handover_id"
        const val EXTRA_APPROVAL_ID = "approval_id"
        const val EXTRA_LOGIN_ID = "login_id"
        const val CONNECTION_ID = 2001
        private const val NOTICE_ID = 2002
        private const val BUNDLE_ID = 2003
        private const val APPROVAL = "approval"
        private const val HANDOVER = "handover"
        private const val REMINDER = "reminder"
        private const val ANSWER = "answer"
        private const val CONNECTION = "connection"

        fun allowed(context: Context): Boolean =
            NotificationManagerCompat.from(context).areNotificationsEnabled() &&
                (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU || ContextCompat.checkSelfPermission(
                    context, Manifest.permission.POST_NOTIFICATIONS,
                ) == PackageManager.PERMISSION_GRANTED)
    }
}
