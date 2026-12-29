package com.openpickle.app.data

import android.Manifest
import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.Looper
import android.provider.ContactsContract
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.After
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode

/** 읽는 도중에 [during] 을 부르는 연락처. */
class SlowRows : ContentProvider() {
    var during: () -> Unit = {}
    override fun onCreate() = true
    override fun getType(uri: Uri): String? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri = error("")
    override fun update(uri: Uri, values: ContentValues?, where: String?, args: Array<String>?): Int = error("")
    override fun delete(uri: Uri, where: String?, args: Array<String>?): Int = error("")
    override fun query(uri: Uri, columns: Array<String>?, where: String?, args: Array<String>?, order: String?): Cursor {
        during()
        val row = mapOf<String, Any?>("contact_id" to 1L, "display_name" to "김철수", "mimetype" to "vnd.android.cursor.item/phone_v2", "data1" to "010-1234-5678", "data2" to 2)
        return MatrixCursor(columns!!).also { it.addRow(columns.map(row::get)) }
    }
}

@RunWith(RobolectricTestRunner::class)
@ConscryptMode(ConscryptMode.Mode.OFF)
@Config(sdk = [34])
class ReviewPhoneTest {
    private val app = RuntimeEnvironment.getApplication()
    private val settings = PhoneSettingsStore(app)
    private val sent = mutableListOf<PhoneAnswer>()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private lateinit var rows: SlowRows

    @Before fun set() { rows = Robolectric.setupContentProvider(SlowRows::class.java, ContactsContract.AUTHORITY) }
    @After fun leave() { PhonePermission.show = null; scope.cancel() }

    private fun ask(id: String, kind: String = "contacts", minutes: Long = 2, send: (PhoneAnswer) -> Boolean = { true }) {
        val event = Json.parseToJsonElement("""{"lookup":{"id":"$id","kind":"$kind","names":["김철수"],"limit":10}}""").jsonObject
        PhoneLookups(app, scope).onAsked(event) { _, answer, allowed -> meanwhile(); if (allowed()) { sent += answer; send(answer) } else throw IOException("껐음") }
        shadowOf(Looper.getMainLooper()).idleFor(minutes, TimeUnit.MINUTES)
    }

    private var meanwhile: () -> Unit = {}
    private fun told() = sent.map { "${it.status}(${it.contacts.flatMap { c -> c.phones }.map { p -> p.number }})" }

    @Test fun offWhileRetrying() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        ask("x1") { if (sent.size == 1) { settings.turnOff(PhoneKind.Contacts); throw IOException("끊김") } else true }
        println("#### 보내다 끊긴 사이 끔: ${told()} 지금 ${settings.access(PhoneKind.Contacts)}")
    }

    @Test fun offWhileConnecting() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        meanwhile = { settings.turnOff(PhoneKind.Contacts) }
        ask("x9")
        println("#### 연결을 기다리는 사이 끔: ${told()} 지금 ${settings.access(PhoneKind.Contacts)}")
    }

    /** 진짜 HTTP 로 보낸다. 서버는 첫 연결을 받자마자 끊고, 그때 설정을 끈다. 받은 글을 모두 적는다. */
    @Test fun offOverRealHttp() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        val got = java.util.concurrent.CopyOnWriteArrayList<String>()
        val server = java.net.ServerSocket(0, 10, java.net.InetAddress.getByName("127.0.0.1"))
        kotlin.concurrent.thread(isDaemon = true) {
            runCatching {
                var n = 0
                while (true) server.accept().use { call ->
                    val input = call.getInputStream()
                    val buffer = ByteArray(65536)
                    var text = ""
                    while ("\r\n\r\n" !in text) { val r = input.read(buffer); if (r < 0) break; text += String(buffer, 0, r) }
                    val length = Regex("(?i)content-length: (\\d+)").find(text)?.groupValues?.get(1)?.toInt() ?: 0
                    if (n == 0) settings.turnOff(PhoneKind.Contacts)
                    while (text.substringAfter("\r\n\r\n").toByteArray().size < length) { val r = input.read(buffer); if (r < 0) break; text += String(buffer, 0, r) }
                    got += text.substringAfter("\r\n\r\n")
                    if (n++ > 0) call.getOutputStream().write("HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n".toByteArray())
                }
            }
        }
        val api = RuntimeApiClient("http://127.0.0.1:${server.localPort}", "fixture-only")
        val send = RuntimeApiClient::class.java.declaredMethods.first { it.name.startsWith("answerLookup") }.apply { isAccessible = true }
        val event = Json.parseToJsonElement("{\"lookup\":{\"id\":\"x10\",\"kind\":\"contacts\",\"names\":[\"김철수\"],\"limit\":10}}").jsonObject
        PhoneLookups(app, CoroutineScope(SupervisorJob() + Dispatchers.IO)).onAsked(event) { id, answer, allowed ->
            kotlin.coroutines.intrinsics.suspendCoroutineUninterceptedOrReturn<Boolean> { c -> try { send.invoke(api, id, answer, allowed, c) } catch (e: java.lang.reflect.InvocationTargetException) { throw e.targetException } }
        }
        Thread.sleep(6_000); server.close()
        println("#### 진짜 HTTP, 첫 요청의 머리를 받은 때 끔: 서버가 받은 글 $got")
    }

    @Test fun offWhileReading() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        rows.during = { settings.turnOff(PhoneKind.Contacts) }
        ask("x2")
        println("#### 읽는 사이 끔: ${told()} 지금 ${settings.access(PhoneKind.Contacts)}")
    }

    @Test fun revokedWhileRetrying() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        ask("x3") { if (sent.size == 1) { shadowOf(app).denyPermissions(Manifest.permission.READ_CONTACTS); throw IOException("끊김") } else true }
        println("#### 보내다 끊긴 사이 권한 거둠: ${told()}")
    }

    @Test fun offThenAskedAgain() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        settings.turnOff(PhoneKind.Contacts)
        ask("x4")
        println("#### 끈 뒤 물음: ${told()} 헤더 ${settings.header()}")
    }

    /** 안드로이드는 권한 창이 떠 있는 동안 또 청하면 묻지 않고 바로 빈 답(거절)을 준다. */
    @Test fun secondDialogWhileFirstIsUp() {
        val up = mutableListOf<String>()
        PhonePermission.show = { if (up.isEmpty()) up += it else PhonePermission.answered(false, settings) }
        ask("x5", "contacts")
        println("#### 연락처 창에 답하지 않음: ${told()} 연락처 ${settings.access(PhoneKind.Contacts)}")
        sent.clear()
        ask("x6", "calendar")
        println("#### 그 창이 뜬 채 캘린더를 물음: ${told()} 캘린더 ${settings.access(PhoneKind.Calendar)} (뜬 창: $up)")
        PhonePermission.answered(false, settings)
        println("#### 이제 연락처 창을 거절: 연락처 ${settings.access(PhoneKind.Contacts)} 캘린더 ${settings.access(PhoneKind.Calendar)}")
    }

    @Test fun whoIsFound() {
        fun one(name: String, company: String = "", title: String = "", nick: String = "", number: String = "010-0000-0000", mail: String = "") =
            PhoneContact(name, nick, company, title, listOf(PhoneNumber(number)), listOf(mail).filter { it.isNotEmpty() })
        val people = listOf(
            one("김철수", "한빛상사", "대리", number = "010-1234-5678", mail = "kim@example.com"),
            one("이영희", "새빛", "과장", number = "010-2222-3333"),
            one("박민수", "한빛상사", "대리", number = "010-3333-4444"),
            one("정하나", number = "010-4444-5555"),
            one("하나은행", number = "1599-1111"),
            one("Lee Minho", number = "+821055556666"),
            one("김 철수 (동창)", number = "010-7777-0000"),
            one("우리 이모", number = "010-8888-0000"), one("이모부", number = "010-8888-1111"),
            one("홍길동 팀장", "새빛", number = "010-9999-1234"),
        )
        for (q in listOf(listOf("kim@example.com"), listOf("kim"), listOf("대리"), listOf("하나"), listOf("이모"), listOf("홍팀장"), listOf("홍길동팀장님"),
            listOf("새빛 이과장"), listOf("010"), listOf("0101"), listOf("이민호"), listOf("민호"), listOf("minho lee"), listOf("철수형"), listOf("철수 형"), listOf("김씨"), listOf("김"), listOf("01055556666"), listOf("한빛상사 대리"), listOf("한빛상사의 김철수"), listOf("이 과장"), listOf("은행")))
            println("#### 찾기 $q -> ${people.matching(q).map { it.name }}")
    }
}
