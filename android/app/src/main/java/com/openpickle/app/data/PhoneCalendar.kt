package com.openpickle.app.data

import android.content.ContentUris
import android.content.Context
import android.provider.CalendarContract.Instances
import java.io.IOException
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.temporal.ChronoUnit

private const val MAX_DESCRIPTION = 200

/** 폰의 캘린더 앱에 보이는 일정 가운데 [lookup] 의 기간에 걸친 것을 시작하는 때 순으로 읽는다. 반복 일정은 회차마다 하나다. */
internal fun readEvents(context: Context, lookup: PhoneLookup, zone: ZoneId): List<PhoneEvent> {
    val from = OffsetDateTime.parse(lookup.start)
    val until = OffsetDateTime.parse(lookup.end)
    // 종일 일정은 UTC 의 날짜로 저장돼 있어 하루씩 넓게 읽고 여기서 다시 거른다.
    val uri = Instances.CONTENT_URI.buildUpon().also {
        ContentUris.appendId(it, from.minusDays(1).toInstant().toEpochMilli())
        ContentUris.appendId(it, until.plusDays(1).toInstant().toEpochMilli())
    }.build()
    val cursor = context.contentResolver.query(
        uri,
        arrayOf(
            Instances.TITLE, Instances.BEGIN, Instances.END, Instances.ALL_DAY,
            Instances.EVENT_LOCATION, Instances.DESCRIPTION, Instances.CALENDAR_DISPLAY_NAME,
        ),
        "${Instances.VISIBLE} = 1 AND (${Instances.STATUS} IS NULL OR ${Instances.STATUS} != ${Instances.STATUS_CANCELED})",
        null,
        "${Instances.BEGIN} ASC",
    ) ?: throw IOException("캘린더를 읽지 못했습니다")
    val wanted = words(lookup.query)
    val found = mutableListOf<Pair<Instant, PhoneEvent>>()
    cursor.use {
        while (it.moveToNext()) {
            fun text(column: Int) = it.getString(column).orEmpty().trim()
            val begin = Instant.ofEpochMilli(it.getLong(1))
            val end = Instant.ofEpochMilli(it.getLong(2))
            val allDay = it.getInt(3) == 1
            val start: String
            val last: String
            val order: Instant
            if (allDay) {
                val firstDay = begin.atOffset(ZoneOffset.UTC).toLocalDate()
                val lastDay = maxOf(firstDay, end.atOffset(ZoneOffset.UTC).toLocalDate().minusDays(1))
                if (firstDay > until.minusNanos(1).toLocalDate() || lastDay < from.toLocalDate()) continue
                start = firstDay.toString()
                last = lastDay.toString()
                order = firstDay.atStartOfDay(zone).toInstant()
            } else {
                // 끝나는 때가 없는 일정은 시작하는 때만 본다.
                if (begin >= until.toInstant() || maxOf(end, begin.plusMillis(1)) <= from.toInstant()) continue
                start = minute(begin, zone)
                last = minute(end, zone)
                order = begin
            }
            val all = plain(text(0) + " " + text(4) + " " + text(5))
            if (wanted.any { word -> word !in all }) continue
            found += order to PhoneEvent(
                title = text(0).take(PHONE_TEXT_MAX),
                start = start,
                end = last,
                location = text(4).take(PHONE_TEXT_MAX),
                description = text(5).take(MAX_DESCRIPTION),
                calendar = text(6).take(PHONE_TEXT_MAX),
            )
        }
    }
    return found.sortedBy { it.first }.map { it.second }
}

private fun minute(at: Instant, zone: ZoneId): String =
    at.atZone(zone).toOffsetDateTime().truncatedTo(ChronoUnit.MINUTES).toString()
