package com.openpickle.app.service

import android.app.Notification
import android.app.NotificationManager
import android.content.Intent
import android.os.Looper
import android.service.notification.StatusBarNotification
import com.openpickle.app.MainActivity
import com.openpickle.app.data.Notice
import com.openpickle.app.data.NoticeKind
import java.time.Duration
import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.shadows.ShadowSystemClock

/** 알림이나 묶음을 눌렀을 때 어느 답이 열리는지. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@Config(sdk = [34])
class PhoneNotificationsTest {
    private val app = RuntimeEnvironment.getApplication()
    private val manager = app.getSystemService(NotificationManager::class.java)
    private val phone = PhoneNotifications(app)

    private fun reminder(n: Int) = Notice("r$n", NoticeKind.Reminder, "약 먹기 $n", "약 먹을 시간", taskId = "task-r$n")
    private fun answer(n: Int) = Notice("a$n", NoticeKind.Answer, "답변이 왔어요", "다 했습니다", taskId = "task-a$n")

    private fun posted(channel: String) = manager.activeNotifications.filter { it.notification.channelId == channel }
    private val StatusBarNotification.isBundle get() = notification.flags and Notification.FLAG_GROUP_SUMMARY != 0
    private val StatusBarNotification.opens
        get() = shadowOf(notification.contentIntent).savedIntent.getStringExtra(PhoneNotifications.EXTRA_TASK_ID)

    @Test
    fun `묶음을 누르면 가장 최근 답이 열린다`() {
        (1..3).forEach { phone.show(reminder(it)) }
        val (bundles, notices) = posted("reminder").partition { it.isBundle }
        assertEquals("task-r3", bundles.single().opens)
        assertEquals(setOf("task-r1", "task-r2", "task-r3"), notices.map { it.opens }.toSet())
        assertEquals(1, posted("reminder").map { it.notification.group }.toSet().size)
    }

    @Test
    fun `대화를 지우면 답이 적힌 알림만 치운다`() {
        phone.show(reminder(1))
        phone.show(answer(1))
        phone.show(Notice("n1", NoticeKind.Approval, "승인이 필요해요", "메일 보내기", approvalId = "apr"))
        phone.cancelAnswers()
        assertEquals(listOf("approval"), manager.activeNotifications.map { it.notification.channelId })
    }

    @Test
    fun `알림을 눌러 앱을 열면 묶음은 남은 답 가운데 가장 최근 것을 연다`() {
        (1..3).forEach { phone.show(reminder(it)); ShadowSystemClock.advanceBy(Duration.ofSeconds(1)) }
        phone.renewBundle(opened = "r3")
        val bundle = posted("reminder").single { it.isBundle }
        assertEquals("task-r2", bundle.opens)
        assertEquals(Notification.GROUP_ALERT_CHILDREN, bundle.notification.groupAlertBehavior)

        manager.cancel("r3", posted("reminder").first { !it.isBundle }.id)
        phone.renewBundle(opened = "r2")
        assertEquals("task-r1", posted("reminder").single { it.isBundle }.opens)
    }

    @Test
    fun `남은 알림이 없거나 묶음을 눌렀으면 묶음을 남기지 않는다`() {
        phone.renewBundle(opened = null)
        assertTrue(posted("reminder").isEmpty())
        phone.show(reminder(1))
        phone.renewBundle(opened = "r1")
        assertTrue(posted("reminder").none { it.isBundle })
        phone.show(reminder(2))
        phone.renewBundle(opened = "reminder")
        assertTrue(posted("reminder").none { it.isBundle })
    }

    @Test
    fun `알림으로 연 앱을 최근 앱에서 다시 열어도 그사이 온 알림이 남는다`() {
        phone.show(reminder(1))
        val tapped = shadowOf(posted("reminder").single { it.isBundle }.notification.contentIntent).savedIntent
        manager.cancelAll()
        (2..3).forEach { phone.show(reminder(it)); ShadowSystemClock.advanceBy(Duration.ofSeconds(1)) }
        val again = Intent(tapped).addFlags(Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY)
        val reopened = Robolectric.buildActivity(MainActivity::class.java, again).create().start().resume()
        assertEquals("task-r3", posted("reminder").single { it.isBundle }.opens)
        assertEquals(2, posted("reminder").count { !it.isBundle })
        // 화면을 치우지 않고 끝내면 같은 프로세스에서 이어 도는 화면 시험이 멈출 수 있다.
        reopened.close()
        shadowOf(Looper.getMainLooper()).idle()
    }

    @Test
    fun `묶음은 소리나 배너를 따로 내지 않는다`() {
        phone.show(reminder(1))
        val (bundles, notices) = posted("reminder").partition { it.isBundle }
        assertEquals(Notification.GROUP_ALERT_CHILDREN, bundles.single().notification.groupAlertBehavior)
        assertEquals(Notification.GROUP_ALERT_ALL, notices.single().notification.groupAlertBehavior)
    }

    @Test
    fun `앱을 열면 답변은 묶음까지 치우고 예약 알림은 남긴다`() {
        (1..2).forEach { phone.show(answer(it)) }
        (1..2).forEach { phone.show(reminder(it)) }
        phone.cancelSeen()
        assertTrue(posted("answer").isEmpty())
        assertEquals("task-r2", posted("reminder").single { it.isBundle }.opens)
        assertEquals(2, posted("reminder").count { !it.isBundle })
    }

    @Test
    fun `승인 알림을 누르면 그 승인을 연다`() {
        phone.show(Notice("n1", NoticeKind.Approval, "승인이 필요해요", "메일", approvalId = "ap1", expiresAt = Instant.now().plusSeconds(600)))
        val intent = shadowOf(manager.activeNotifications.single().notification.contentIntent).savedIntent
        assertEquals("ap1", intent.getStringExtra(PhoneNotifications.EXTRA_APPROVAL_ID))
    }

    @Test
    fun `승인과 직접 확인은 묶지 않고, 시스템이 묶어 조용하게 만들지 않도록 저마다 그룹을 둔다`() {
        val soon = Instant.now().plusSeconds(600)
        phone.show(Notice("n1", NoticeKind.Approval, "승인이 필요해요", "메일", approvalId = "ap1", expiresAt = soon))
        phone.show(Notice("n2", NoticeKind.Approval, "승인이 필요해요", "일정", approvalId = "ap2", expiresAt = soon))
        phone.show(Notice("n3", NoticeKind.Handover, "직접 확인해 주세요", "로그인", handoverId = "h1", expiresAt = soon))
        assertTrue(manager.activeNotifications.none { it.isBundle })
        assertEquals(setOf("ap1", "ap2", "h1"), manager.activeNotifications.map { it.notification.group }.toSet())
    }
}
