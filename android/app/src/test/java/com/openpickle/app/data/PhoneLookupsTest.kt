package com.openpickle.app.data

import android.Manifest
import android.provider.ContactsContract
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class PhoneLookupsTest {
    private val app = RuntimeEnvironment.getApplication()
    private val settings = PhoneSettingsStore(app)
    private val sent = mutableListOf<PhoneAnswer>()
    private val shown = mutableListOf<String>()

    /** 서버가 아직 기다리는지. null 이면 보내지 못한다. */
    private var waits: Boolean? = true

    @Before
    fun contacts() {
        Robolectric.setupContentProvider(PhoneRows::class.java, ContactsContract.AUTHORITY).run {
            for (id in 1L..12L) person(id, "김철수", "phone_v2" to listOf("010-0000-${1000 + id}", 2, null))
        }
    }

    @After
    fun leave() {
        PhonePermission.show = null
        Dispatchers.resetMain()
    }

    private fun test(body: suspend TestScope.() -> Unit) = runTest {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
        body()
    }

    /** 화면에 있는 앱의 권한 창에서 사용자가 고른다. */
    private fun onScreen(granted: Boolean?) {
        PhonePermission.show = {
            shown += it
            if (granted == true) shadowOf(app).grantPermissions(it)
            if (granted != null) PhonePermission.answered(granted, settings)
        }
    }

    private fun TestScope.ask(id: String, kind: String = "contacts") {
        val event = Json.parseToJsonElement("""{"lookup":{"id":"$id","kind":"$kind","names":["김철수"],"limit":10,"new":1}}""").jsonObject
        PhoneLookups(app, this).onAsked(event) { _, answer ->
            sent += answer
            waits ?: throw IOException("fixture")
        }
        advanceUntilIdle()
    }

    private fun statuses() = sent.map { it.status }

    @Test
    fun `찾은 것은 상한까지만 보내고 모두 몇인지 알린다`() = test {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        ask("a1")
        assertEquals(listOf("found"), statuses())
        assertEquals(10 to 12, sent.single().contacts.size to sent.single().total)
        ask("a1")
        assertEquals("다른 연결로 또 온 같은 물음에는 답하지 않는다", 1, sent.size)
    }

    @Test
    fun `처음 찾을 때 권한을 묻고 거절하면 다시 묻지 않는다`() = test {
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
    fun `권한이 있어도 설정에서 껐으면 찾지 않는다`() = test {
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
    fun `앱이 화면에 없거나 서버가 그만뒀으면 권한을 묻지 않는다`() = test {
        ask("d1")
        assertEquals(listOf("closed"), statuses())
        onScreen(granted = true)
        waits = false
        ask("d2")
        assertEquals(listOf("closed", "asking"), statuses())
        assertEquals(emptyList<String>(), shown)
    }

    @Test
    fun `권한 창을 두고 늦게 거절해도 다시 묻지 않는다`() = test {
        onScreen(granted = null)
        ask("e1")
        assertEquals(listOf("asking", "closed"), statuses())
        assertEquals(PhoneAccess.Ask, settings.access(PhoneKind.Contacts))
        PhonePermission.answered(false, settings)
        assertEquals(PhoneAccess.Refused, settings.access(PhoneKind.Contacts))
    }

    @Test
    fun `답을 보내지 못했으면 다시 연결해 온 같은 물음에 답한다`() = test {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CONTACTS)
        waits = null
        ask("f1")
        assertEquals("잠깐 끊긴 것이면 다시 보낸다", 3, sent.size)
        waits = true
        ask("f1")
        assertEquals(4, sent.size)
    }

    @Test
    fun `읽지 못한 것은 없다고 하지 않고 모르는 물음에는 답하지 않는다`() = test {
        shadowOf(app).grantPermissions(Manifest.permission.READ_CALENDAR)
        ask("g1", kind = "calendar")
        assertEquals("기간이 없는 물음", listOf("failed"), statuses())
        ask("g2", kind = "photos")
        PhoneLookups(app, this).onAsked(null) { _, _ -> error("답하지 않는다") }
        assertEquals(1, sent.size)
    }
}
