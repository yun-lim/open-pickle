package com.openpickle.app.data

import android.Manifest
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
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class PhoneLookupsTest {
    private val app = RuntimeEnvironment.getApplication()
    private val settings = PhoneSettingsStore(app)
    private val sent = mutableListOf<PhoneAnswer>()
    private val shown = mutableListOf<String>()

    /** 기다리는 시간은 시험의 시계로 흐른다. */
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    /** 서버가 아직 기다리는지. null 이면 보내지 못한다. */
    private var waits: Boolean? = true

    /** 보내는 사이에 일어나는 일 */
    private var whileSending: () -> Unit = {}
    private lateinit var rows: PhoneRows

    @Before
    fun contacts() {
        rows = Robolectric.setupContentProvider(PhoneRows::class.java, ContactsContract.AUTHORITY).apply {
            for (id in 1L..12L) person(id, "김철수", "phone_v2" to listOf("010-0000-${1000 + id}", 2, null))
        }
    }

    @After
    fun leave() {
        PhonePermission.show = null
        scope.cancel()
    }

    /** 화면에 있는 앱의 권한 창에서 사용자가 고른다. */
    private fun onScreen(granted: Boolean?) {
        PhonePermission.show = {
            shown += it
            if (granted == true) shadowOf(app).grantPermissions(it)
            if (granted != null) PhonePermission.answered(granted, settings)
        }
    }

    private fun ask(id: String, kind: String = "contacts") {
        val event = Json.parseToJsonElement("""{"lookup":{"id":"$id","kind":"$kind","names":["김철수"],"limit":10,"new":1}}""").jsonObject
        PhoneLookups(app, scope).onAsked(event) { _, answer, allowed ->
            whileSending()
            if (allowed()) sent += answer
            waits ?: throw IOException("fixture")
        }
        shadowOf(Looper.getMainLooper()).idleFor(2, TimeUnit.MINUTES)
    }

    private fun statuses() = sent.map { it.status }

    @Test
    fun `찾은 것은 상한까지만 보내고 모두 몇인지 알린다`() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        ask("a1")
        assertEquals(listOf("found"), statuses())
        assertEquals(10 to 12, sent.single().contacts.size to sent.single().total)
        ask("a1")
        assertEquals("다른 연결로 또 온 같은 물음에는 답하지 않는다", 1, sent.size)
    }

    @Test
    fun `처음 찾을 때 권한을 묻고 거절하면 다시 묻지 않는다`() {
        assertEquals("contacts=ask, calendar=ask", settings.header())
        onScreen(granted = false)
        ask("b1")
        assertEquals(listOf("asking", "denied"), statuses())
        ask("b2")
        assertEquals(listOf("asking", "denied", "denied"), statuses())
        assertEquals(listOf(Manifest.permission.READ_CONTACTS), shown)
        assertEquals("contacts=off, calendar=ask", settings.header())

        settings.turnOn(PhoneKind.Contacts)
        onScreen(granted = true)
        ask("b3")
        assertEquals(listOf("asking", "found"), statuses().takeLast(2))
        assertEquals("contacts=on, calendar=ask", settings.header())
    }

    @Test
    fun `권한이 있어도 설정에서 껐으면 찾지 않는다`() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        settings.turnOff(PhoneKind.Contacts)
        onScreen(granted = true)
        ask("c1")
        assertEquals(listOf("off"), statuses())
        assertEquals(emptyList<String>(), shown)
        settings.turnOn(PhoneKind.Contacts)
        ask("c2")
        assertEquals("found", statuses().last())
    }

    @Test
    fun `읽는 도중에 끄면 찾은 것을 보내지 않는다`() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        rows.meanwhile = { settings.turnOff(PhoneKind.Contacts) }
        ask("h1")
        assertEquals(listOf(PhoneAnswer("off")), sent)
    }

    @Test
    fun `보내다 끊긴 사이에 끄면 다시 보낼 때 껐다고만 알린다`() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        whileSending = { settings.turnOff(PhoneKind.Contacts) }
        waits = null
        ask("i1")
        assertEquals("연결을 기다리던 첫 번째는 내보내지 않는다", listOf(PhoneAnswer("off"), PhoneAnswer("off")), sent)

        var on = true
        val body = postIfStill("찾은 것") { on }
        assertEquals("찾은 것", Buffer().also(body::writeTo).readUtf8())
        on = false
        val out = Buffer()
        assertThrows(IOException::class.java) { body.writeTo(out) }
        assertEquals(0, out.size)
    }

    @Test
    fun `앱이 화면에 없거나 서버가 그만뒀으면 권한을 묻지 않는다`() {
        ask("d1")
        assertEquals(listOf("closed"), statuses())
        onScreen(granted = true)
        waits = false
        ask("d2")
        assertEquals(listOf("closed", "asking"), statuses())
        assertEquals(emptyList<String>(), shown)
    }

    @Test
    fun `권한 창을 두고 늦게 거절해도 다시 묻지 않는다`() {
        onScreen(granted = null)
        ask("e1")
        assertEquals(listOf("asking", "closed"), statuses())
        assertEquals(PhoneAccess.Ask, settings.access(PhoneKind.Contacts))
        PhonePermission.answered(false, settings)
        assertEquals(PhoneAccess.Refused, settings.access(PhoneKind.Contacts))
    }

    @Test
    fun `답을 보내지 못했으면 다시 연결해 온 같은 물음에 답한다`() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        waits = null
        ask("f1")
        assertEquals("잠깐 끊긴 것이면 다시 보낸다", 3, sent.size)
        waits = true
        ask("f1")
        assertEquals(4, sent.size)
    }

    @Test
    fun `읽지 못한 것은 없다고 하지 않고 모르는 물음에는 답하지 않는다`() {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CALENDAR)
        ask("g1", kind = "calendar")
        assertEquals("기간이 없는 물음", listOf("failed"), statuses())
        ask("g2", kind = "photos")
        PhoneLookups(app, scope).onAsked(null) { _, _, _ -> error("답하지 않는다") }
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(1, sent.size)
    }
}
