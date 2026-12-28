"""반복 일정의 범위(이 회차, 이번부터, 전체)와 규칙 계산. 실제 Google 에는 접속하지 않는다."""
from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta
from itertools import islice
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.schemas import RiskLevel
from app.tools.calendar_series import (
    OddRule,
    Series,
    exact_until,
    moved_rule,
    moved_start,
    skip_line,
    skipped,
    with_count,
)
from app.tools.registry import ToolError, ToolUnsure, approved_card

from .test_google_calendar import (
    ACCOUNT,
    SETTINGS,
    FakeGoogle,
    attach,
    instant,
    open_link,
    refused,
    run,
)

SEOUL = ZoneInfo("Asia/Seoul")
JISU = {"email": "jisu@example.com", "displayName": "지수"}


@pytest.fixture
def google():
    return FakeGoogle()


@pytest.fixture
def connected(make_client, google):
    client = make_client(**SETTINGS)
    attach(client, google)
    assert open_link(client, google)[1].status_code == 200
    google.requests.clear()
    return client


def at(day, hour=10):
    return datetime.fromisoformat(f"2037-{day}T{hour:02}:00").replace(tzinfo=SEOUL)


def weekly(google, rule="FREQ=WEEKLY;BYDAY=MO", **extra):
    """2037년 1월 5일 월요일 10시부터 매주."""
    recurrence = [f"RRULE:{rule}", *extra.pop("skips", [])]
    begins, ends = "2037-01-05T10:00:00+09:00", "2037-01-05T11:00:00+09:00"
    return google.add("주간 회의", begins, ends, recurrence=recurrence, **extra)


def one(series, day):
    """10시에 시작하는 회차를 가리키는 인자."""
    return {"event_id": f"{series}_2037{day.replace('-', '')}T010000Z", "title": "주간 회의"}


def card(client, name, **arguments):
    return client.portal.call(client.app.state.runtime.tools.get(name).check, arguments)


def approve(client, name, approved=None, **arguments):
    """카드를 띄우고, 그 카드(또는 approved)로 승인받은 뒤 실행한다."""
    tool = client.app.state.runtime.tools.get(name)

    async def call():
        shown = await tool.check(arguments)
        approved_card.set(approved or shown.summary)
        return await tool.handler(arguments)

    result = client.portal.call(call)
    return json.loads(result) if result.startswith("{") else result


def days(google, until="2037-03-01"):
    """캘린더에 보이는 날. 두 벌이면 같은 날이 두 번 나온다."""
    after, before = (datetime.fromisoformat(f"{d}T00:00:00+09:00") for d in ("2037-01-01", until))
    shown = []
    for event in list(google.events[ACCOUNT].values()):
        if "recurrence" in event and event["status"] != "cancelled":
            shown += google.occurrences(ACCOUNT, event, after, before)
    left = [e["start"] for e in shown if e["status"] != "cancelled"]
    return sorted(
        start.get("date", "")[5:] or f"{instant(start).astimezone(SEOUL):%m-%dT%H:%M}" for start in left
    )


# --- 규칙 ---


@pytest.mark.parametrize(
    ("rule", "start", "before", "after", "moved", "first"),
    [
        # 요일을 적지 않은 규칙은 시작하는 날을 따른다.
        ("FREQ=WEEKLY", "01-05", "01-19", "01-20", "FREQ=WEEKLY", ["01-06", "01-13", "01-20"]),
        ("FREQ=WEEKLY;BYDAY=MO", "01-05", "01-19", "01-20", "FREQ=WEEKLY;BYDAY=TU", ["01-06", "01-13"]),
        # 앞 주로 옮기면 시리즈도 앞으로 간다.
        ("FREQ=WEEKLY;BYDAY=MO", "01-05", "01-19", "01-16", "FREQ=WEEKLY;BYDAY=FR", ["01-02", "01-09"]),
        ("FREQ=MONTHLY;BYDAY=3MO", "01-19", "02-16", "02-17", "FREQ=MONTHLY;BYDAY=3TU", ["01-20", "02-17"]),
        ("FREQ=MONTHLY;BYDAY=-1FR", "01-30", "02-27", "02-26", "FREQ=MONTHLY;BYDAY=-1TH", ["01-29", "02-26"]),
        ("FREQ=MONTHLY;BYMONTHDAY=5", "01-05", "02-05", "02-10", "FREQ=MONTHLY;BYMONTHDAY=10", ["01-10", "02-10"]),
        ("FREQ=WEEKLY;BYDAY=MO,WE", "01-05", "01-19", "01-19", "FREQ=WEEKLY;BYDAY=MO,WE", ["01-05", "01-07"]),
        ("FREQ=DAILY;INTERVAL=2", "01-05", "01-07", "01-08", "FREQ=DAILY;INTERVAL=2", ["01-06", "01-08"]),
    ],
)
def test_moving_one_day_moves_the_rule_and_the_first_day(rule, start, before, after, moved, first):
    series = Series(rule, at(start))
    assert moved_rule(rule, at(before).date(), at(after).date()) == moved
    begins = moved_start(series, moved, at(before), at(after, 15))
    found = list(islice(Series(moved, begins), len(first)))
    assert found == [at(day, 15) for day in first]


@pytest.mark.parametrize(
    ("rule", "before", "after"),
    [
        ("FREQ=WEEKLY;BYDAY=MO,WE", "01-19", "01-20"),
        ("FREQ=MONTHLY;BYDAY=4MO", "01-26", "01-30"),
        ("FREQ=MONTHLY;BYDAY=MO;BYSETPOS=1", "01-05", "01-06"),
    ],
)
def test_a_rule_that_cannot_be_moved_by_one_day_is_not_guessed(rule, before, after):
    with pytest.raises(OddRule):
        moved_rule(rule, at(before).date(), at(after).date())


def test_a_series_is_cut_right_before_the_chosen_day():
    timed = Series("FREQ=WEEKLY;BYDAY=MO;COUNT=9", at("01-05"))
    cut = timed.ending_before(at("01-19"))
    assert cut == "FREQ=WEEKLY;BYDAY=MO;UNTIL=20370119T005959Z"
    assert list(Series(cut, timed.start)) == [at("01-05"), at("01-12")]
    all_day = Series("FREQ=WEEKLY", date(2037, 1, 5))
    assert all_day.ending_before(date(2037, 1, 19)) == "FREQ=WEEKLY;UNTIL=20370118"


def test_the_last_day_written_without_a_time_is_included():
    rule = exact_until("FREQ=DAILY;UNTIL=20370107", at("01-05", 22))
    assert rule == "FREQ=DAILY;UNTIL=20370107T145959Z"
    assert len(list(Series(rule, at("01-05", 22)))) == 3
    assert exact_until("FREQ=DAILY;UNTIL=20370107", date(2037, 1, 5)) == "FREQ=DAILY;UNTIL=20370107"


def test_counting_and_skipping_days():
    assert with_count("FREQ=DAILY;UNTIL=20370107T145959Z", 2) == "FREQ=DAILY;COUNT=2"
    assert Series("FREQ=DAILY", at("01-05")).endless
    assert not Series("FREQ=DAILY;COUNT=2", at("01-05")).endless
    for moment in (at("01-12"), date(2037, 1, 12)):
        assert skipped([skip_line(moment)], moment) == {moment}
    assert skipped(["EXDATE:20370112T010000Z"], at("01-05")) == {at("01-12")}
    for rule in ("FREQ=WEEKLY;BYDAY=XX", "FREQ=NEVER", "FREQ=DAILY;UNTIL=x"):
        with pytest.raises(OddRule):
            list(Series(rule, at("01-05")))


# --- 이번부터 ---


def test_a_meeting_moves_from_the_chosen_week_on(connected, google):
    """'매주 월요일 회의를 이제 화요일로 바꿔 줘'"""
    series = weekly(google)
    change = {**one(series, "01-19"), "scope": "following", "start": "2037-01-20T10:00", "weekday": "화"}
    shown = card(connected, "calendar_update_event", **change)
    assert shown.summary.splitlines() == [
        "반복 일정 수정 · 주간 회의",
        "이번부터 모두: 2037년 1월 19일(월) 오전 10시부터 끝나는 날 없이 계속. 그 앞의 2회는 그대로",
        "바뀐 뒤: 2037년 1월 20일(화) 오전 10시, 1월 27일(화), 2월 3일(화) … (끝나는 날 없음)",
    ]
    assert google.sent("POST") == google.sent("PATCH") == []

    result = approve(connected, "calendar_update_event", **change)
    assert result["next"] == ["2037-01-20(화) 10:00", "2037-01-27(화) 10:00", "2037-02-03(화) 10:00"]
    assert "note" not in result and result["saved"] is True
    assert "2037-01-12(월) 10:00 회차가 마지막" in result["before"]
    assert days(google) == [
        f"{day}T10:00" for day in ("01-05", "01-12", "01-20", "01-27", "02-03", "02-10", "02-17", "02-24")
    ]
    assert google.mailed == []


def test_a_class_ends_after_this_month(connected, google):
    """'수영 이번 달까지만 하고 끝내 줘'"""
    series = weekly(google, "FREQ=WEEKLY;BYDAY=MO;COUNT=10")
    change = {**one(series, "02-02"), "scope": "following", "start": "2037-02-02T10:00"}
    assert card(connected, "calendar_delete_event", **change).summary.splitlines() == [
        "반복 일정 삭제 · 주간 회의",
        "이번부터 모두: 2037년 2월 2일(월) 오전 10시부터 6회",
        "지우는 날: 2037년 2월 2일(월) 오전 10시, 2월 9일(월), 2월 16일(월) …",
        "남는 회차: 4회. 마지막은 2037년 1월 26일(월) 오전 10시",
    ]
    assert "2월 2일(월) 오전 10시부터 모두 지웠습니다" in approve(connected, "calendar_delete_event", **change)
    assert days(google) == [f"{day}T10:00" for day in ("01-05", "01-12", "01-19", "01-26")]
    assert google.sent("DELETE") == []


def test_deleted_days_stay_deleted_and_edited_days_follow_the_series(connected, google):
    series = weekly(google, "FREQ=WEEKLY;BYDAY=MO;UNTIL=20370302T145959Z", skips=["EXDATE;TZID=Asia/Seoul:20370126T100000"])
    google.page_size = 2
    run(connected, "calendar_delete_event", **one(series, "02-02"), scope="this", start="2037-02-02T10:00")
    run(connected, "calendar_update_event", **one(series, "02-09"), scope="this", start="2037-02-11T14:00")
    change = {**one(series, "01-19"), "scope": "following", "start": "2037-01-20T09:00"}
    assert card(connected, "calendar_update_event", **change).summary.splitlines()[1:] == [
        "이번부터 모두: 2037년 1월 19일(월) 오전 10시부터 5회. 그 앞의 2회는 그대로",
        "바뀐 뒤: 2037년 1월 20일(화) 오전 9시, 2월 10일(화), 2월 17일(화) … "
        "(모두 5회, 마지막은 2037년 3월 3일(화) 오전 9시)",
        "따로 고친 1회(2037년 2월 9일(월))의 고친 내용은 없어짐",
        "지운 회차는 계속 빼 둠: 2회(2037년 1월 27일(화), 2월 3일(화))",
    ]
    approve(connected, "calendar_update_event", **change)
    # 1월 26일과 2월 2일 자리(1월 27일, 2월 3일)는 비어 있고, 2월 11일로 옮겨 둔 회차도 남지 않는다.
    assert days(google, "2037-04-01") == [
        "01-05T10:00", "01-12T10:00", "01-20T09:00", "02-10T09:00", "02-17T09:00", "02-24T09:00", "03-03T09:00",
    ]


def test_the_first_day_on_changes_the_series_itself(connected, google):
    """앞에 남는 회차가 없으면 나누지 않는다."""
    series = weekly(google, "FREQ=WEEKLY;BYDAY=MO;COUNT=3")
    change = {**one(series, "01-05"), "scope": "following"}
    approve(connected, "calendar_update_event", **change, start="2037-01-06T10:00")
    assert days(google) == ["01-06T10:00", "01-13T10:00", "01-20T10:00"]
    assert google.sent("POST") == [] and len(google.events[ACCOUNT]) == 1


def test_a_series_can_end_or_repeat_differently_from_a_day_on(connected, google):
    series = weekly(google)
    change = {**one(series, "01-19"), "scope": "following"}
    rule = "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO;UNTIL=20370216"
    shown = card(connected, "calendar_update_event", **change, recurrence=rule).summary
    assert "바뀐 뒤: 2037년 1월 19일(월) 오전 10시, 2월 2일(월), 2월 16일(월) (모두 3회, 마지막은 " in shown
    assert "마지막은 2037년 2월 16일(월) 오전 10시)" in shown
    assert "반복하는 날이 아닙니다" in refused(
        connected, "calendar_update_event", **change, recurrence="FREQ=WEEKLY;BYDAY=TU"
    )
    approve(connected, "calendar_update_event", **change, recurrence=rule)
    assert days(google) == [f"{day}T10:00" for day in ("01-05", "01-12", "01-19", "02-02", "02-16")]


def test_an_all_day_series_moves_too(connected, google):
    series = google.add("분리수거", "2037-01-05", "2037-01-06", recurrence=["RRULE:FREQ=WEEKLY;COUNT=4"])
    change = {"event_id": f"{series}_20370119", "title": "분리수거", "scope": "following", "start": "2037-01-21"}
    approve(connected, "calendar_update_event", **change)
    assert days(google) == ["01-05", "01-12", "01-21", "01-28"]


# --- 이 회차, 전체 ---


def test_one_day_moves_alone(connected, google):
    series = weekly(google)
    change = {**one(series, "01-19"), "scope": "this", "start": "2037-01-20T15:00"}
    assert card(connected, "calendar_update_event", **change).summary.splitlines() == [
        "일정 수정 · 주간 회의 → 2037년 1월 20일(화) 오후 3시",
        "이 회차만 바꿈: 2037년 1월 19일(월) 오전 10시",
    ]
    approve(connected, "calendar_update_event", **change)
    assert days(google, "2037-02-01") == ["01-05T10:00", "01-12T10:00", "01-20T15:00", "01-26T10:00"]


def test_one_day_is_deleted_alone(connected, google):
    series = weekly(google)
    change = {**one(series, "01-19"), "scope": "this", "start": "2037-01-19T10:00"}
    assert "이 회차만 지움" in card(connected, "calendar_delete_event", **change).summary
    approve(connected, "calendar_delete_event", **change)
    assert days(google, "2037-02-01") == ["01-05T10:00", "01-12T10:00", "01-26T10:00"]


def test_the_whole_series_moves(connected, google):
    series = weekly(google, "FREQ=WEEKLY;BYDAY=MO;COUNT=4")
    run(connected, "calendar_delete_event", **one(series, "01-12"), scope="this", start="2037-01-12T10:00")
    change = {**one(series, "01-19"), "scope": "all", "start": "2037-01-20T10:00"}
    assert card(connected, "calendar_update_event", **change).summary.splitlines() == [
        "반복 일정 수정 · 주간 회의",
        "전체: 3회",
        "바뀐 뒤: 2037년 1월 6일(화) 오전 10시, 1월 20일(화), 1월 27일(화) "
        "(모두 3회, 마지막은 2037년 1월 27일(화) 오전 10시)",
        "지운 회차는 계속 빼 둠: 1회(2037년 1월 13일(화))",
    ]
    approve(connected, "calendar_update_event", **change)
    assert days(google) == ["01-06T10:00", "01-20T10:00", "01-27T10:00"]


def test_a_new_title_for_the_whole_series_keeps_its_rule(connected, google):
    series = weekly(google)
    result = approve(connected, "calendar_update_event", **one(series, "01-19"), scope="all", new_title="팀 회의")
    assert result["title"] == "팀 회의" and "note" not in result
    (sent,) = google.sent("PATCH")
    assert json.loads(sent.content) == {"summary": "팀 회의"}


def test_the_whole_series_is_deleted(connected, google):
    series = weekly(google)
    # 시리즈의 id 로 불러도 된다.
    change = {"event_id": series, "title": "주간 회의", "start": "2037-01-05T10:00", "scope": "all"}
    assert "전체: 끝나는 날 없이 계속" in card(connected, "calendar_delete_event", **change).summary
    approve(connected, "calendar_delete_event", **change)
    assert days(google) == []


def test_past_days_are_counted_on_the_card(connected, google):
    begins, ends = "2020-01-06T10:00:00+09:00", "2020-01-06T11:00:00+09:00"
    series = google.add("옛 회의", begins, ends, recurrence=["RRULE:FREQ=WEEKLY;COUNT=3"])
    shown = card(connected, "calendar_update_event", event_id=series, title="옛 회의", scope="all", new_title="끝난 회의")
    assert "전체: 3회 (지난 3회 포함)" in shown.summary and "앞으로 남은 회차 없음" in shown.summary


# --- 카드와 실행이 같은지 ---


def shown_time(moment):
    half = "오전" if moment.hour < 12 else "오후"
    minutes = f" {moment.minute}분" if moment.minute else ""
    day = f"{moment.year}년 {moment.month}월 {moment.day}일({'월화수목금토일'[moment.weekday()]})"
    return f"{day} {half} {moment.hour % 12 or 12}시{minutes}"


@pytest.mark.parametrize("scope", ["following", "all"])
@pytest.mark.parametrize("zone", ["Asia/Seoul", "America/New_York", "UTC"])
@pytest.mark.parametrize(
    ("rule", "start", "nth", "days_later", "hour"),
    [
        ("FREQ=WEEKLY;BYDAY=TU;COUNT=60", "2037-01-06T09:00", 2, 0, 10),
        ("FREQ=WEEKLY;COUNT=30", "2037-01-06T09:00", 3, 2, 21),
        ("FREQ=DAILY;INTERVAL=3;UNTIL=20370601T000000Z", "2037-01-06T09:00", 4, -1, 7),
        ("FREQ=MONTHLY;UNTIL=20371231T145959Z", "2037-01-31T09:00", 1, -1, 9),
        ("FREQ=MONTHLY;BYMONTHDAY=31;UNTIL=20371231T145959Z", "2037-01-31T09:00", 1, -1, 9),
        ("FREQ=MONTHLY;BYMONTHDAY=30;COUNT=9", "2037-01-30T09:00", 2, 1, 9),
        ("FREQ=MONTHLY;BYMONTHDAY=5;COUNT=9", "2037-01-05T18:00", 2, 3, 19),
        ("FREQ=MONTHLY;BYDAY=2TH;COUNT=9", "2037-01-08T18:00", 2, 1, 18),
        ("FREQ=MONTHLY;BYDAY=-1FR;COUNT=9", "2037-01-30T18:00", 2, -2, 18),
        ("FREQ=YEARLY;COUNT=3", "2037-02-28T09:00", 1, 1, 9),
    ],
)
def test_the_card_says_what_the_calendar_becomes(connected, google, scope, zone, rule, start, nth, days_later, hour):
    """카드의 첫 날짜, 횟수, 마지막 날이 저장된 일정과 같다. 그럴 수 없으면 묻지도 바꾸지도 않는다."""
    begins = datetime.fromisoformat(start).replace(tzinfo=ZoneInfo(zone))
    ends = begins + timedelta(hours=1)
    series = google.add("모임", begins.isoformat(), ends.isoformat(), zone=zone, recurrence=[f"RRULE:{rule}"])
    always = (datetime(2030, 1, 1, tzinfo=SEOUL), datetime(2045, 1, 1, tzinfo=SEOUL))
    before = google.occurrences(ACCOUNT, google.events[ACCOUNT][series], *always)
    removed = google.find(ACCOUNT, before[nth + 1]["id"])
    google.events[ACCOUNT][removed["id"]] = {**removed, "status": "cancelled"}
    chosen = instant(before[nth]["start"]).astimezone(SEOUL)
    after = (chosen + timedelta(days=days_later)).replace(hour=hour)
    change = {"event_id": before[nth]["id"], "title": "모임", "scope": scope, "start": f"{after:%Y-%m-%dT%H:%M}"}
    try:
        summary = approve_and_read(connected, change)
    except ToolError as refusal:
        assert not isinstance(refusal, ToolUnsure) and "하나씩 맞지 않아" in str(refusal)
        assert "MONTHLY" in rule or "YEARLY" in rule
        assert google.sent("POST") == google.sent("PATCH") == []
        return
    made = [e for e in google.events[ACCOUNT].values() if "recurrence" in e][-1]
    left = [e for e in google.occurrences(ACCOUNT, made, *always) if e["status"] != "cancelled"]
    times = [instant(e["start"]).astimezone(SEOUL) for e in left]
    assert after in times and len(left) == len(before) - 1 - (nth if scope == "following" else 0)
    assert f"바뀐 뒤: {shown_time(times[0])}" in summary
    assert f"(모두 {len(times)}회, 마지막은 {shown_time(times[-1])})" in summary


def approve_and_read(client, change):
    summary = card(client, "calendar_update_event", **change).summary
    assert "note" not in approve(client, "calendar_update_event", summary, **change)
    return summary


def test_a_series_from_another_time_zone_moves_to_the_time_on_the_card(connected, google):
    """목록에 화요일 9시로 보이는 뉴욕의 월요일 저녁 7시 일정을 10시로."""
    begins, ends = "2037-01-05T19:00:00-05:00", "2037-01-05T20:00:00-05:00"
    rule = ["RRULE:FREQ=WEEKLY;BYDAY=MO"]
    series = google.add("뉴욕 통화", begins, ends, zone="America/New_York", recurrence=rule)
    change = {"event_id": f"{series}_20370113T000000Z", "title": "뉴욕 통화", "scope": "following"}
    moved = {**change, "start": "2037-01-13T10:00", "weekday": "화"}
    assert card(connected, "calendar_update_event", **moved).summary.splitlines() == [
        "반복 일정 수정 · 뉴욕 통화",
        "이번부터 모두: 2037년 1월 13일(화) 오전 9시부터 끝나는 날 없이 계속. 그 앞의 1회는 그대로",
        "바뀐 뒤: 2037년 1월 13일(화) 오전 10시, 1월 20일(화), 1월 27일(화) … (끝나는 날 없음)",
        "반복은 America/New_York 시각을 따름: 2037년 1월 12일(월) 오후 8시 (America/New_York 시각)",
    ]
    result = approve(connected, "calendar_update_event", **moved)
    assert result["next"][0] == "2037-01-13(화) 10:00"
    assert days(google, "2037-01-25") == ["01-06T09:00", "01-13T10:00", "01-20T10:00"]
    gone = {"event_id": f"{series}_20370106T000000Z", "title": "뉴욕 통화", "start": "2037-01-06T09:00"}
    assert "전체: 1회" in card(connected, "calendar_delete_event", **gone, scope="all").summary


def test_a_new_rule_follows_the_weekdays_where_the_user_is(connected, google):
    begins, ends = "2037-01-05T19:00:00-05:00", "2037-01-05T20:00:00-05:00"
    rule = ["RRULE:FREQ=WEEKLY;BYDAY=MO"]
    series = google.add("뉴욕 통화", begins, ends, zone="America/New_York", recurrence=rule)
    change = {"event_id": f"{series}_20370113T000000Z", "title": "뉴욕 통화", "scope": "following"}
    summary = approve_and_read(connected, {**change, "recurrence": "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU;COUNT=3"})
    assert "(모두 3회, 마지막은 2037년 2월 10일(화) 오전 9시)" in summary
    assert days(google) == ["01-06T09:00", "01-13T09:00", "01-27T09:00", "02-10T09:00"]


@pytest.mark.parametrize(
    ("rule", "start", "chosen", "moved", "found"),
    [
        # 윤년이 끼어도 부탁한 날로 간다.
        ("FREQ=YEARLY", "2036-02-05", "2037-02-05", "2037-03-05", ["2036-03-05", "2037-03-05", "2038-03-05"]),
        ("FREQ=MONTHLY;BYMONTHDAY=25", "2037-01-25", "2037-02-25", "2037-03-02", ["2037-02-02", "2037-03-02"]),
    ],
)
def test_moving_into_another_month_lands_on_the_day_asked_for(connected, google, rule, start, chosen, moved, found):
    series = google.add("정산", start, f"{date.fromisoformat(start) + timedelta(days=1)}", recurrence=[f"RRULE:{rule}"])
    change = {"event_id": f"{series}_{chosen.replace('-', '')}", "title": "정산", "scope": "all", "start": moved}
    approve_and_read(connected, change)
    always = (datetime(2030, 1, 1, tzinfo=SEOUL), datetime(2045, 1, 1, tzinfo=SEOUL))
    left = google.occurrences(ACCOUNT, google.events[ACCOUNT][series], *always)
    assert [e["start"]["date"] for e in left][: len(found)] == found


def test_a_day_that_drifts_where_the_user_is_is_not_moved(connected, google):
    """UTC 로 매월 1일인 일정을 한국의 1일 새벽으로 옮기면 UTC 로는 30일이라, 한국에서 31일이 되는 달이 있다."""
    rule = ["RRULE:FREQ=MONTHLY;COUNT=12"]
    series = google.add("정산", "2037-02-01T08:00:00+00:00", "2037-02-01T09:00:00+00:00", zone="UTC", recurrence=rule)
    change = {"event_id": f"{series}_20370501T080000Z", "title": "정산", "scope": "following", "start": "2037-05-01T05:00"}
    assert "하나씩 맞지 않아" in refused(connected, "calendar_update_event", **change)
    summary = approve_and_read(connected, {**change, "recurrence": "FREQ=MONTHLY;BYMONTHDAY=1;COUNT=9"})
    assert "(모두 9회, 마지막은 2038년 1월 1일(금) 오전 5시)" in summary
    assert days(google, "2037-08-02")[-3:] == ["06-01T05:00", "07-01T05:00", "08-01T05:00"]


def test_a_new_end_is_on_the_card(connected, google):
    series = weekly(google)
    change = {**one(series, "01-19"), "scope": "following", "end": "2037-01-19T18:00"}
    assert "끝: 2037년 1월 19일(월) 오후 6시" in approve_and_read(connected, change)


def test_a_series_too_long_to_count_is_refused_quickly(connected, google):
    begins = {"title": "약", "start": "2037-01-05T10:00", "weekday": "월"}
    reason = refused(connected, "calendar_create_event", **begins, recurrence="FREQ=DAILY;COUNT=900000")
    assert "1만 회 안" in reason
    series = weekly(google, "FREQ=DAILY;UNTIL=99991231T000000Z")
    change = {**one(series, "01-19"), "scope": "following", "start": "2037-01-19T10:00"}
    assert "이 회차만 바꿀 수 있습니다" in refused(connected, "calendar_delete_event", **change)


def test_the_31st_moves_only_with_a_whole_rule(connected, google):
    begins, ends = "2037-01-31T10:00:00+09:00", "2037-01-31T11:00:00+09:00"
    rule = ["RRULE:FREQ=MONTHLY;BYMONTHDAY=31;UNTIL=20371231T145959Z"]
    series = google.add("정산", begins, ends, recurrence=rule)
    change = {"event_id": f"{series}_20370331T010000Z", "title": "정산", "start": "2037-03-30T10:00"}
    for scope in ("following", "all"):
        reason = refused(connected, "calendar_update_event", **change, scope=scope)
        assert "하나씩 맞지 않아" in reason and "BYMONTHDAY=31" in reason
    summary = approve_and_read(
        connected, {**change, "scope": "following", "recurrence": "FREQ=MONTHLY;BYMONTHDAY=30;UNTIL=20371231"}
    )
    assert "(모두 10회, 마지막은 2037년 12월 30일(수) 오전 10시)" in summary
    assert days(google, "2038-01-01")[-1] == "12-30T10:00" and len(days(google, "2038-01-01")) == 11


def test_the_same_rule_written_again_keeps_the_deleted_days(connected, google):
    """모델은 요일을 옮기면서 옮긴 뒤의 규칙을 함께 적기도 한다."""
    series = weekly(google)
    run(connected, "calendar_delete_event", **one(series, "01-26"), scope="this", start="2037-01-26T10:00")
    change = {**one(series, "01-19"), **MOVE, "recurrence": "FREQ=WEEKLY;BYDAY=TU"}
    assert "지운 회차는 계속 빼 둠: 1회(2037년 1월 27일(화))" in approve_and_read(connected, change)
    assert days(google, "2037-02-04") == ["01-05T10:00", "01-12T10:00", "01-20T10:00", "02-03T10:00"]


def test_a_different_rule_says_which_deleted_days_it_cannot_keep(connected, google):
    series = weekly(google)
    for day in ("01-26", "02-02"):
        run(connected, "calendar_delete_event", **one(series, day), scope="this", start=f"2037-{day}T10:00")
    change = {**one(series, "01-19"), "scope": "following", "recurrence": "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO;COUNT=4"}
    summary = approve_and_read(connected, change)
    assert "지운 회차는 계속 빼 둠: 1회(2037년 2월 2일(월))" in summary
    assert "지웠던 1회(2037년 1월 26일(월))는 새 규칙과 날이 달라 반영하지 않음" in summary
    assert days(google, "2037-03-10") == ["01-05T10:00", "01-12T10:00", "01-19T10:00", "02-16T10:00", "03-02T10:00"]


def test_an_edited_day_that_would_mix_with_the_moved_series_is_not_guessed(connected, google):
    series = weekly(google, "FREQ=DAILY;COUNT=10")
    run(connected, "calendar_update_event", **one(series, "01-08"), scope="this", start="2037-01-08T15:00")
    change = {**one(series, "01-06"), "scope": "all", "start": "2037-01-07T10:00"}
    assert "따로 고친 1회(2037년 1월 8일(목)) 때문에" in refused(connected, "calendar_update_event", **change)


def test_a_deleted_day_does_not_block_the_series_after_its_time_moved(connected, google):
    """지운 회차는 시리즈를 옮긴 뒤에도 옛 시각으로 남아 있을 수 있다."""
    series = weekly(google)
    run(connected, "calendar_delete_event", **one(series, "01-12"), scope="this", start="2037-01-12T10:00")
    approve(connected, "calendar_update_event", **one(series, "01-19"), scope="all", start="2037-01-19T11:00")
    later = {"event_id": f"{series}_20370202T020000Z", "title": "주간 회의", "start": "2037-02-02T11:00"}
    assert "전체: 끝나는 날 없이" in card(connected, "calendar_delete_event", **later, scope="all").summary
    approve(connected, "calendar_delete_event", **later, scope="following")
    assert days(google) == ["01-05T11:00", "01-19T11:00", "01-26T11:00"]


@pytest.mark.parametrize("back", [False, True])
def test_a_deleted_day_that_would_hide_a_moved_day_is_not_guessed(connected, google, back):
    series = weekly(google)
    run(connected, "calendar_delete_event", **one(series, "01-26"), scope="this", start="2037-01-26T10:00")
    chosen = one(series, "01-19")
    if back:
        # 11시로 옮겼다가 10시로 되돌리면 옛 시각의 지운 회차가 다시 겹치지만, 그날은 어차피 빼 둔 날이다.
        approve(connected, "calendar_update_event", **chosen, scope="all", start="2037-01-19T11:00")
        chosen["event_id"] = f"{series}_20370119T020000Z"
        approve(connected, "calendar_update_event", **chosen, scope="all", start="2037-01-19T10:00")
        assert days(google, "2037-02-03") == ["01-05T10:00", "01-12T10:00", "01-19T10:00", "02-02T10:00"]
        return
    reason = refused(connected, "calendar_update_event", **chosen, scope="all", start="2037-01-26T10:00")
    assert "따로 지운 1회(2037년 1월 26일(월)) 때문에" in reason
    approve(connected, "calendar_update_event", **chosen, scope="following", start="2037-01-26T10:00")
    assert days(google, "2037-02-10") == ["01-05T10:00", "01-12T10:00", "01-26T10:00", "02-09T10:00"]


@pytest.mark.parametrize("name", ["calendar_update_event", "calendar_delete_event"])
def test_days_deleted_before_the_cut_do_not_come_back(connected, google, name):
    """규칙을 바꾸면 Google 이 하나씩 지운 회차를 잊을 수 있다."""
    series = weekly(google, skips=["EXDATE;TZID=Asia/Seoul:20370119T100000"])
    run(connected, "calendar_delete_event", **one(series, "01-12"), scope="this", start="2037-01-12T10:00")
    approve(connected, name, **one(series, "02-02"), scope="following", start="2037-02-02T10:00", **(
        {"new_title": "팀 회의"} if name == "calendar_update_event" else {}
    ))
    old = google.events[ACCOUNT][series]
    assert old["recurrence"][1:] == [
        "EXDATE;TZID=Asia/Seoul:20370119T100000", "EXDATE;TZID=Asia/Seoul:20370112T100000",
    ]
    for event in list(google.events[ACCOUNT].values()):
        if event["status"] == "cancelled":
            del google.events[ACCOUNT][event["id"]]
    assert days(google, "2037-02-01") == ["01-05T10:00", "01-26T10:00"]


def test_what_is_left_before_the_cut_is_told(connected, google):
    """'이제 화요일로' 를 다음 주부터 옮기면, 오늘 저녁 회의는 아직 하지 않았고 그대로 한다."""
    now = datetime.now(SEOUL).replace(second=0, microsecond=0)
    first = now - timedelta(days=7) + timedelta(hours=1)
    series = google.add("주간 회의", first.isoformat(), (first + timedelta(hours=1)).isoformat(), recurrence=["RRULE:FREQ=WEEKLY"])
    shown = google.occurrences(ACCOUNT, google.events[ACCOUNT][series], now, now + timedelta(days=20))
    coming, chosen = (instant(e["start"]).astimezone(SEOUL) for e in shown[:2])
    change = {"event_id": shown[1]["id"], "title": "주간 회의", "scope": "following"}
    moved = approve(connected, "calendar_update_event", **change, start=f"{chosen + timedelta(days=1):%Y-%m-%dT%H:%M}")
    assert f"{coming:%H:%M}는 아직 하지 않았으며 그대로 한다" in moved["before"]
    assert f"{coming:%Y-%m-%d}" in moved["before"] and "지금은" in moved["before"]


def test_days_google_counts_differently_are_not_touched(connected, google):
    series = weekly(google)
    handle = google.services["www.googleapis.com"]

    def one_more_day(request, url):
        response = handle(request, url)
        if not url.path.endswith("/instances"):
            return response
        page = response.json()
        planned = {"dateTime": "2037-01-07T10:00:00+09:00"}
        page["items"].append({**page["items"][0], "id": "odd", "originalStartTime": planned})
        return httpx.Response(200, json=page)

    google.services["www.googleapis.com"] = one_more_day
    change = {**one(series, "01-19"), "scope": "following", "start": "2037-01-19T10:00"}
    assert "이 회차만 바꿀 수 있습니다" in refused(connected, "calendar_delete_event", **change)


def test_a_day_moved_far_away_is_not_taken_for_a_deleted_one(connected, google):
    """5월로 옮겨 둔 보강을 지운 회차로 보면, 그 회차를 빼 달라고 보내고 거기 적힌 메모도 묻지 않는다."""
    series = weekly(google, "FREQ=WEEKLY;BYDAY=MO;COUNT=5")
    moved, later = one(series, "01-12"), one(series, "01-26")
    far = {"start": "2037-05-20T10:00", "description": "지수 평가 이야기"}
    run(connected, "calendar_update_event", **moved, scope="this", **far)
    google.requests.clear()
    for change in (
        {"scope": "following", "start": "2037-01-27T10:00"},
        {"scope": "all", "attendees": ["jisu@example.com"], "share_description": True},
    ):
        reason = refused(connected, "calendar_update_event", **later, **change)
        assert "있어야 할 1회(2037년 1월 12일(월))를 찾지 못해" in reason
    gone = {**later, "start": "2037-01-26T10:00"}
    assert "찾지 못해" in refused(connected, "calendar_delete_event", **gone, scope="following")
    # 옮겨 둔 그 회차를 고르면 어디 있는지 안다.
    shown = card(connected, "calendar_update_event", **moved, scope="all", new_title="수업").summary
    assert "따로 고친 1회(2037년 1월 12일(월))는" in shown
    # 모두 지울 때는 몰라도 된다.
    shown = card(connected, "calendar_delete_event", **gone, scope="all").summary
    assert "전체: 5회" in shown and "찾지 못한 1회(2037년 1월 12일(월))도 지움" in shown
    assert google.sent("PATCH") == google.sent("POST") == []
    approve(connected, "calendar_delete_event", **gone, scope="all")
    assert days(google, "2037-06-01") == []


# --- 카드를 띄우지 않는 것 ---


def test_a_repeating_event_needs_a_scope(connected, google):
    series = weekly(google)
    for name in ("calendar_update_event", "calendar_delete_event"):
        asked = {**one(series, "01-19"), "start": "2037-01-19T10:00"}
        assert "먼저 짧게 물어보세요" in refused(connected, name, **asked)
        whole = {"event_id": series, "title": "주간 회의", "start": "2037-01-05T10:00", "scope": "this"}
        # 등록할 때 돌려준 id 는 시리즈 전체의 것이다. 이 회차만 지우려다 전체를 지우면 안 된다.
        assert "그 회차의 event_id 를 찾으세요" in refused(connected, name, **whole)
        assert "scope 는" in refused(connected, name, **{**asked, "scope": "모두"})


def test_which_of_several_days_is_not_guessed(connected, google):
    series = weekly(google, "FREQ=WEEKLY;BYDAY=MO,WE")
    change = {**one(series, "01-19"), "scope": "following", "start": "2037-01-20T10:00"}
    assert "FREQ=WEEKLY;BYDAY=MO,WE" in refused(connected, "calendar_update_event", **change)
    # 시각만 옮기는 것은 요일이 여럿이어도 된다.
    approve(connected, "calendar_update_event", **{**change, "start": "2037-01-19T09:00"})
    assert days(google, "2037-01-24") == [
        "01-05T10:00", "01-07T10:00", "01-12T10:00", "01-14T10:00", "01-19T09:00", "01-21T09:00",
    ]


def test_a_series_that_cannot_be_counted_is_left_alone(connected, google):
    series = weekly(google, skips=["RDATE:20370107T010000Z"])
    change = {**one(series, "01-19"), "scope": "following", "start": "2037-01-20T10:00"}
    assert "이 회차만 바꿀 수 있습니다" in refused(connected, "calendar_update_event", **change)


# --- 중간에 실패할 때 ---

MOVE = {"scope": "following", "start": "2037-01-20T10:00"}
BEFORE = [f"{day}T10:00" for day in ("01-05", "01-12", "01-19", "01-26")]
AFTER = [f"{day}T10:00" for day in ("01-05", "01-12", "01-20", "01-27")]


@pytest.mark.parametrize("answers", [[httpx.Response(403)] * 2, [httpx.Response(503)] * 2])
def test_the_new_series_is_removed_when_the_old_one_does_not_end(connected, google, answers):
    series = weekly(google)
    google.fail_on["PATCH"] = list(answers)
    with pytest.raises(ToolError, match="원래대로 두었습니다") as failed:
        approve(connected, "calendar_update_event", **one(series, "01-19"), **MOVE)
    assert not isinstance(failed.value, ToolUnsure)
    assert days(google, "2037-02-01") == BEFORE


def test_two_copies_are_told_when_the_new_series_cannot_be_removed(connected, google):
    series = weekly(google)
    google.fail_on = {"PATCH": [httpx.Response(403)] * 2, "DELETE": [httpx.Response(503)] * 2}
    with pytest.raises(ToolUnsure, match="'주간 회의' .* 두 벌 있을 수 있으니"):
        approve(connected, "calendar_update_event", **one(series, "01-19"), **MOVE)
    assert days(google, "2037-02-01") == sorted(BEFORE + AFTER[2:])

    # 같은 부탁을 다시 하면 남아 있던 새 시리즈를 그대로 쓴다.
    approve(connected, "calendar_update_event", **one(series, "01-19"), **MOVE)
    assert days(google, "2037-02-01") == AFTER


@pytest.mark.parametrize("answers", [[httpx.ReadTimeout("x")], [httpx.Response(503)]])
def test_a_lost_answer_still_ends_with_one_series(connected, google, answers):
    series = weekly(google)
    google.fail_on = {"PATCH": list(answers), "POST": list(answers)}
    approve(connected, "calendar_update_event", **one(series, "01-19"), **MOVE)
    assert days(google, "2037-02-01") == AFTER


def test_nothing_changes_when_the_new_series_is_not_made(connected, google):
    series = weekly(google)
    google.fail_on["POST"] = [httpx.Response(503)] * 2
    with pytest.raises(ToolError, match="원래대로 두었습니다"):
        approve(connected, "calendar_update_event", **one(series, "01-19"), **MOVE)
    assert days(google, "2037-02-01") == BEFORE and google.sent("PATCH") == []

    # 되돌리며 지운 id 는 다시 쓸 수 없어 새 id 로 만든다.
    approve(connected, "calendar_update_event", **one(series, "01-19"), **MOVE)
    assert days(google, "2037-02-01") == AFTER


def test_the_new_series_stays_when_it_is_unknown_whether_the_old_one_ended(connected, google):
    """원래 것이 끝났는데 새것까지 지우면 일정이 사라진다."""
    series = weekly(google)
    handle = google.services["www.googleapis.com"]

    def lose_the_login(request, url):
        if request.method == "PATCH":
            handle(request, url)
            google.issued += 1
            google.refresh_error = "server_error"
            raise httpx.ReadTimeout("lost")
        return handle(request, url)

    google.services["www.googleapis.com"] = lose_the_login
    with pytest.raises(ToolUnsure, match="두 벌 있을 수"):
        approve(connected, "calendar_update_event", **one(series, "01-19"), **MOVE)
    assert days(google, "2037-02-01") == AFTER


def lose_the_answer(google, rewrite=None, apply=True):
    """원래 반복을 끝내는 요청의 답을 잃는다. 그 뒤로 Google 은 규칙을 rewrite 로 고쳐 적어 돌려준다."""
    handle = google.services["www.googleapis.com"]
    lost = []

    def service(request, url):
        if request.method == "PATCH":
            lost.append(request)
            if apply:
                handle(request, url)
            raise httpx.ReadTimeout("lost")
        response = handle(request, url)
        if rewrite is None or not lost or "recurrence" not in response.text or "UNTIL" not in response.text:
            return response
        event = response.json()
        return httpx.Response(200, json={**event, "recurrence": [rewrite(event["recurrence"][0])]})

    google.services["www.googleapis.com"] = service


def test_a_rule_written_differently_by_google_is_still_the_same_end(connected, google):
    """끝난 것을 알아보지 못해 새 시리즈까지 지우면 하나도 남지 않는다."""
    series = weekly(google)
    lose_the_answer(google, lambda rule: "RRULE:" + ";".join([*reversed(rule[6:].split(";")), "WKST=MO"]))
    approve(connected, "calendar_update_event", **one(series, "01-19"), **MOVE)
    assert days(google, "2037-02-01") == AFTER


@pytest.mark.parametrize(
    ("rewrite", "apply"),
    [
        (lambda rule: "RRULE:FREQ=WEEKLY;BYDAY=ZZ;UNTIL=1", True),
        (lambda rule: "RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20370126T005959Z", True),
        # 답이 없던 요청은 늦게라도 처리될 수 있다.
        (None, False),
    ],
)
def test_nothing_is_removed_when_it_is_unclear_whether_the_old_series_ended(connected, google, rewrite, apply):
    series = weekly(google)
    lose_the_answer(google, rewrite, apply)
    with pytest.raises(ToolUnsure, match="두 벌 있을 수"):
        approve(connected, "calendar_update_event", **one(series, "01-19"), **MOVE)
    assert google.sent("DELETE") == [] and set(AFTER) <= set(days(google, "2037-02-01"))


def test_a_time_limit_in_the_middle_does_not_leave_two_series(connected, google):
    series = weekly(google)
    tool = connected.app.state.runtime.tools.get("calendar_update_event")

    async def call():
        reached, goes_on = asyncio.Event(), asyncio.Event()

        async def slow(request):
            if request.method == "PATCH":
                reached.set()
                await goes_on.wait()
            return google.handle(request)

        connector = connected.app.state.runtime.connectors["google"]
        connector.http = httpx.AsyncClient(transport=httpx.MockTransport(slow))
        work = asyncio.create_task(tool.handler({**one(series, "01-19"), **MOVE}))
        await asyncio.wait_for(reached.wait(), 5)
        work.cancel()
        with pytest.raises(asyncio.CancelledError):
            await work
        assert days(google, "2037-02-01") == sorted(BEFORE + AFTER[2:])
        goes_on.set()
        for _ in range(500):
            if days(google, "2037-02-01") == AFTER:
                return
            await asyncio.sleep(0.01)

    connected.portal.call(call)
    assert days(google, "2037-02-01") == AFTER


# --- 참석자 ---


def test_moving_a_series_with_guests_says_who_gets_mail(connected, google):
    minsu = {"email": "minsu@example.com"}
    series = weekly(google, attendees=[{"email": ACCOUNT, "self": True}, {**JISU, "responseStatus": "accepted"}])
    run(connected, "calendar_update_event", **one(series, "02-02"), scope="this", attendees=["minsu@example.com"])
    google.mailed.clear()
    change = {**one(series, "01-19"), **MOVE}
    shown = card(connected, "calendar_update_event", **change)
    assert shown.risk is RiskLevel.HIGH
    assert shown.summary.endswith(
        "참석자 2명에게 메일이 나감: 지수 <jisu@example.com>, minsu@example.com"
    )
    approve(connected, "calendar_update_event", **change)
    assert set(sum(google.mailed, [])) == {JISU["email"], minsu["email"]}
    (made,) = (json.loads(r.content) for r in google.sent("POST"))
    # 앞 시리즈의 대답을 새 시리즈에 그대로 두면 지수가 화요일에도 온다고 한 것이 된다.
    assert made["attendees"] == [{"email": ACCOUNT}, JISU]


def test_guests_change_from_a_day_on(connected, google):
    """앞의 회차에는 그대로 있고, 새 시리즈의 참석자는 모두 다시 답한다."""
    come = {"responseStatus": "accepted"}
    series = weekly(google, attendees=[{**JISU, **come}, {"email": "minsu@example.com", **come}])
    change = {**one(series, "01-19"), "scope": "following", "remove_attendees": ["jisu@example.com"]}
    change["attendees"] = ["hana@example.com"]
    assert "지수 <jisu@example.com> (초대 취소)" in card(connected, "calendar_update_event", **change).summary
    approve(connected, "calendar_update_event", **change)
    (made,) = (json.loads(r.content) for r in google.sent("POST"))
    assert made["attendees"] == [{"email": "minsu@example.com"}, {"email": "hana@example.com"}]
    assert google.events[ACCOUNT][series]["attendees"][0]["email"] == JISU["email"]
    assert days(google, "2037-02-01") == BEFORE


def test_a_new_guest_does_not_carry_the_old_replies_along(connected, google):
    series = weekly(google, attendees=[{**JISU, "responseStatus": "accepted"}])
    change = {**one(series, "01-19"), "scope": "following", "attendees": ["hana@example.com"]}
    approve(connected, "calendar_update_event", **change)
    (made,) = (json.loads(r.content) for r in google.sent("POST"))
    assert made["attendees"] == [JISU, {"email": "hana@example.com"}]


def test_a_guest_of_one_day_can_be_invited_to_the_whole_series(connected, google):
    series = weekly(google)
    people = {"attendees": ["minsu@example.com"]}
    run(connected, "calendar_update_event", **one(series, "01-19"), scope="this", **people)
    change = {**one(series, "01-12"), "scope": "all", **people}
    assert "참석자 1명에게 메일이 나감: minsu" in card(connected, "calendar_update_event", **change).summary
    approve(connected, "calendar_update_event", **change)
    assert google.events[ACCOUNT][series]["attendees"] == [{"email": "minsu@example.com"}]


def test_mail_sent_before_going_back_is_told(connected, google):
    series = weekly(google, attendees=[JISU])
    google.fail_on["PATCH"] = [httpx.Response(403)] * 2
    with pytest.raises(ToolError, match="원래대로 두었습니다.* 새 초대 메일과 취소 메일이 나갔을 수 있으니"):
        approve(connected, "calendar_update_event", **one(series, "01-19"), **MOVE)
    assert google.mailed == [[JISU["email"]]] * 2 and days(google, "2037-02-01") == BEFORE


def test_a_note_on_one_edited_day_is_asked_about_before_inviting_to_the_series(connected, google):
    """전체에 초대하면 한 회차에만 적은 메모도 상대에게 보일 수 있다."""
    series = weekly(google)
    day = one(series, "01-12")
    run(connected, "calendar_update_event", **day, scope="this", description="지수 평가 이야기")
    change = {**one(series, "01-19"), "attendees": ["지수 <jisu@example.com>"]}
    reason = refused(connected, "calendar_update_event", **change, scope="all")
    assert "따로 고친 회차에 적힌 설명도 상대에게 보일 수 있습니다: 지수 평가 이야기" in reason
    shown = card(connected, "calendar_update_event", **change, scope="all", share_description=True)
    assert "따로 고친 회차의 설명도 보일 수 있음: 지수 평가 이야기" in shown.summary
    # 이번부터면 앞의 회차에는 초대하지 않고, 초대하지 않으면 새로 보이는 것이 없다.
    alone = {**one(series, "01-19"), "new_title": "팀 회의", "scope": "all"}
    for quiet in ({**change, "scope": "following"}, alone):
        assert "보일 수 있" not in card(connected, "calendar_update_event", **quiet).summary
    run(connected, "calendar_update_event", **day, scope="this", description="")
    assert "보일 수 있" not in card(connected, "calendar_update_event", **change, scope="all").summary


def test_what_an_edited_day_shows_or_keeps_is_on_the_card(connected, google):
    """전체를 바꿔도 따로 고친 회차는 그대로일 수 있다."""
    series = weekly(google, attendees=[JISU])
    edited = {"new_title": "지수 몰래 평가", "location": "3층"}
    run(connected, "calendar_update_event", **one(series, "01-12"), scope="this", **edited)
    change = {**one(series, "01-19"), "scope": "all"}
    lines = card(connected, "calendar_update_event", **change, attendees=["hana@example.com"]).summary.splitlines()
    assert "따로 고친 회차의 제목도 보일 수 있음: 지수 몰래 평가" in lines
    assert "따로 고친 회차의 장소도 보일 수 있음: 3층" in lines
    removing = {**change, "remove_attendees": ["jisu@example.com"]}
    lines = card(connected, "calendar_update_event", **removing).summary.splitlines()
    assert "따로 고친 1회(2037년 1월 12일(월))에는 초대가 남을 수 있음: 지수 <jisu@example.com>" in lines
    assert not any("도 보일 수 있음" in line for line in lines)
    assert "초대가 남을" not in card(connected, "calendar_update_event", **change, new_title="팀 회의").summary


def test_guests_are_not_mailed_when_the_user_says_so(connected, google):
    series = weekly(google, attendees=[JISU])
    change = {**one(series, "01-19"), **MOVE, "notify_guests": False}
    shown = card(connected, "calendar_update_event", **change)
    assert shown.risk is RiskLevel.LOW
    assert shown.summary.splitlines()[-2:] == [
        "메일을 보내지 않으면 다른 캘린더를 쓰는 참석자에게는 새 반복 일정이 보이지 않을 수 있음",
        "참석자 1명에게 메일이 나가지 않음: 지수 <jisu@example.com>",
    ]
    approve(connected, "calendar_update_event", **change)
    assert google.mailed == [] and days(google, "2037-02-01") == AFTER


def test_a_series_changed_while_waiting_for_approval_is_left_alone(connected, google):
    series = weekly(google)
    change = {**one(series, "01-19"), **MOVE}
    before = card(connected, "calendar_update_event", **change).summary
    google.events[ACCOUNT][series]["attendees"] = [JISU]
    with pytest.raises(ToolError, match="승인을 기다리는 동안"):
        approve(connected, "calendar_update_event", before, **change)
    assert google.mailed == [] and google.sent("POST") == google.sent("PATCH") == []
