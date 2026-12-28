"""반복 일정의 범위(이 회차, 이번부터, 전체)와 규칙 계산. 실제 Google 에는 접속하지 않는다."""
from __future__ import annotations

import asyncio
import json
from datetime import date, datetime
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
    starts = [e["start"].get("dateTime") or e["start"]["date"] for e in shown if e["status"] != "cancelled"]
    return sorted(start[5:16] for start in starts)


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
        "바뀐 뒤: 2037년 1월 20일(화) 오전 10시, 1월 27일(화), 2월 3일(화) …",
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
        "바뀐 뒤: 2037년 1월 20일(화) 오전 9시, 2월 10일(화), 2월 17일(화) …",
        "따로 고친 1회(2월 9일(월))도 시리즈와 같아짐",
        "지운 2회(1월 26일(월), 2월 2일(월))는 계속 빼 둠",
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
    assert "바뀐 뒤: 2037년 1월 19일(월) 오전 10시, 2월 2일(월), 2월 16일(월)\n" in shown + "\n"
    assert "마지막: 2037년 2월 16일(월) 오전 10시" in shown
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
        "바뀐 뒤: 2037년 1월 6일(화) 오전 10시, 1월 20일(화), 1월 27일(화)",
        "지운 1회(1월 12일(월))는 계속 빼 둠",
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


def test_a_guest_of_one_day_can_be_invited_to_the_whole_series(connected, google):
    series = weekly(google)
    people = {"attendees": ["minsu@example.com"]}
    run(connected, "calendar_update_event", **one(series, "01-19"), scope="this", **people)
    change = {**one(series, "01-12"), "scope": "all", **people}
    assert "참석자 1명에게 메일이 나감: minsu" in card(connected, "calendar_update_event", **change).summary
    approve(connected, "calendar_update_event", **change)
    assert google.events[ACCOUNT][series]["attendees"] == [{"email": "minsu@example.com"}]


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
