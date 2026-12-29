package com.openpickle.app.service

import android.Manifest
import android.app.NotificationManager
import android.os.Looper
import android.provider.ContactsContract
import com.openpickle.app.data.ConnectionSettings
import com.openpickle.app.data.ConnectionSettingsStore
import com.openpickle.app.data.Notice
import com.openpickle.app.data.NoticeKind
import com.openpickle.app.data.NotificationSettingsStore
import com.openpickle.app.data.PhoneRows
import com.openpickle.app.data.person
import com.openpickle.app.ui.ChatServer
import java.util.concurrent.TimeUnit
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import org.junit.After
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

/** 서버에 연결한 알림 서비스가 떠 있는 알림을 어떻게 치우는지. */
@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@Config(sdk = [34])
class NotificationServiceTest {
    private val app = RuntimeEnvironment.getApplication()
    private val phone = PhoneNotifications(app)
    private val server = ChatServer()
    private val service = Robolectric.buildService(NotificationService::class.java)

    private fun posted() = app.getSystemService(NotificationManager::class.java).activeNotifications.mapNotNull { it.tag }.toSet()

    private fun waitFor(what: String, met: () -> Boolean) {
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        while (!met()) {
            assertTrue("$what: ${posted()} ${server.log}", System.nanoTime() < until)
            shadowOf(Looper.getMainLooper()).idleFor(50, TimeUnit.MILLISECONDS)
            Thread.sleep(5)
        }
    }

    @After
    fun stop() {
        service.destroy()
        server.close()
    }

    @Test
    fun `연결이 끊긴 사이 다른 기기에서 끝낸 카드의 알림은 다시 연결되면 치운다`() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        ConnectionSettingsStore(app).save(ConnectionSettings(server.url, "fixture-only"))
        NotificationSettingsStore(app).enabled = true
        for (name in listOf("메일", "일정")) server.ask(name)
        for (id in listOf("h1", "h2")) server.handOver(id = id)
        val cards = setOf("apr-메일", "apr-일정", "h1", "h2")
        for (id in cards) {
            val approval = id.startsWith("apr")
            val kind = if (approval) NoticeKind.Approval else NoticeKind.Handover
            phone.show(Notice("n-$id", kind, "기다리는 일", id, approvalId = id.takeIf { approval }, handoverId = id.takeIf { !approval }))
        }
        phone.show(Notice("r1", NoticeKind.Reminder, "약 먹기", "약 먹을 시간", taskId = "t"))
        val rest = posted() - cards
        service.create().startCommand(0, 1)
        waitFor("연결") { server.connections == 1 && server.log.any { it.endsWith("/notifications/outbox") } }
        frames()
        assertEquals("기다리는 것은 남는다", cards + rest, posted())
        server.loseEvents()
        server.reject("메일")
        server.endHandover("h1")
        frames()
        assertEquals("끝났다는 이벤트를 받지 못했다", cards + rest, posted())
        server.disconnect()
        waitFor("끝난 것을 치움") { posted() == setOf("apr-일정", "h2") + rest }
    }

    @Test
    fun `앱을 닫아 두어도 허용한 연락처는 찾아 맞는 사람만 보낸다`() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS, Manifest.permission.READ_CONTACTS)
        Robolectric.setupContentProvider(PhoneRows::class.java, ContactsContract.AUTHORITY).run {
            person(1, "김철수", "phone_v2" to listOf("010-1234-5678", 2, null))
            person(2, "박지훈", "phone_v2" to listOf("010-0000-0000", 2, null))
        }
        ConnectionSettingsStore(app).save(ConnectionSettings(server.url, "fixture-only"))
        NotificationSettingsStore(app).enabled = true
        service.create().startCommand(0, 1)
        waitFor("연결") { server.connections == 1 }
        assertEquals("contacts=on, calendar=ask", server.appPhone)
        server.askPhone("phl_service", "철수")
        waitFor("답") { server.phoneAnswers.isNotEmpty() }
        assertTrue("POST /phone/lookups/phl_service/answer" in server.log)
        val answer = Json.parseToJsonElement(server.phoneAnswers.single()).jsonObject
        assertEquals(setOf("status", "contacts", "total"), answer.keys)
        assertEquals(listOf("\"김철수\""), answer.getValue("contacts").jsonArray.map { it.jsonObject.getValue("name").toString() })
    }

    private fun frames() = repeat(40) {
        shadowOf(Looper.getMainLooper()).idleFor(5, TimeUnit.MILLISECONDS)
        Thread.sleep(5)
    }
}
