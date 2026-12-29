package com.openpickle.app.data

import android.provider.CalendarContract
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class PhoneCalendarTest {
    private val seoul = ZoneId.of("Asia/Seoul")
    private lateinit var phone: PhoneRows

    @Before
    fun calendar() {
        phone = Robolectric.setupContentProvider(PhoneRows::class.java, CalendarContract.AUTHORITY)
    }

    private fun event(title: String, from: String, until: String, allDay: Boolean = false, place: String? = null, about: String? = null) {
        val zone = if (allDay) ZoneOffset.UTC else seoul
        fun at(text: String) = LocalDateTime.parse(text).atZone(zone).toInstant().toEpochMilli()
        phone.rows += mapOf(
            "title" to title, "begin" to at(from), "end" to at(until), "allDay" to if (allDay) 1 else 0,
            "eventLocation" to place, "description" to about, "calendar_displayName" to "내 캘린더",
        )
    }

    private fun found(query: String = "", start: String = "2027-01-18T00:00:00+09:00", end: String = "2027-01-19T00:00:00+09:00") =
        readEvents(RuntimeEnvironment.getApplication(), PhoneLookup("phl_1", "calendar", start = start, end = end, query = query, limit = 50), seoul)

    @Test
    fun `기간에 걸친 일정만 시작하는 때 순으로 준다`() {
        event("저녁", "2027-01-18T19:00", "2027-01-18T21:00", place = "강남역")
        event("어젯밤부터", "2027-01-17T23:00", "2027-01-18T01:00")
        event("어제 끝남", "2027-01-17T22:00", "2027-01-18T00:00")
        event("내일 시작", "2027-01-19T00:00", "2027-01-19T01:00")
        event("끝나는 때 없음", "2027-01-18T00:00", "2027-01-18T00:00")
        val events = found()
        assertEquals(listOf("어젯밤부터", "끝나는 때 없음", "저녁"), events.map { it.title })
        assertEquals(PhoneEvent("저녁", "2027-01-18T19:00+09:00", "2027-01-18T21:00+09:00", "강남역", calendar = "내 캘린더"), events.last())
    }

    @Test
    fun `종일 일정은 시간대와 상관없이 그 날짜다`() {
        event("어제 종일", "2027-01-17T00:00", "2027-01-18T00:00", allDay = true)
        event("오늘 종일", "2027-01-18T00:00", "2027-01-19T00:00", allDay = true)
        event("내일 종일", "2027-01-19T00:00", "2027-01-20T00:00", allDay = true)
        event("여행", "2027-01-16T00:00", "2027-01-21T00:00", allDay = true)
        assertEquals(
            listOf(Triple("여행", "2027-01-16", "2027-01-20"), Triple("오늘 종일", "2027-01-18", "2027-01-18")),
            found().map { Triple(it.title, it.start, it.end) },
        )
    }

    @Test
    fun `낱말은 제목과 장소와 설명에서 찾는다`() {
        event("검진", "2027-01-18T10:00", "2027-01-18T11:00", place = "서울 치과", about = "보험 카드 " + "가".repeat(500))
        event("회의", "2027-01-18T10:00", "2027-01-18T11:00")
        for (query in listOf("치과", "검진 보험", "서울치과")) assertEquals(query, listOf("검진"), found(query).map { it.title })
        assertEquals(emptyList<PhoneEvent>(), found("치과 회의"))
        assertEquals(200, found("치과").single().description.length)
    }

    @Test
    fun `캘린더 앱에 보이는 것만 하루씩 넓게 묻는다`() {
        found()
        val (from, until) = phone.asked!!.pathSegments.takeLast(2).map { Instant.ofEpochMilli(it.toLong()).toString() }
        assertEquals("2027-01-16T15:00:00Z" to "2027-01-19T15:00:00Z", from to until)
        assertEquals(true, "visible = 1" in phone.where!!)
    }
}
