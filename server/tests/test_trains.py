"""두 역 사이의 기차 시간표(app/tools/trains.py) 테스트.

고르는 법은 작은 가짜 시각표로, 서버에 든 시각표는 값이 바뀌어도 맞아야 하는 것만 본다.
"""
from __future__ import annotations

import gzip
import importlib.util
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl
import pytest

from app.config import Settings
from app.main import create_app
from app.tools import rail
from app.tools.rail import FEASTS, SUNDAY_HOLIDAYS
from app.tools.registry import ToolError
from app.tools.trains import build_train_tool, find_stations, find_trains

NAMES = ["서울", "수서", "서대구", "동대구", "부산", "강릉", "청량리", "광주송정"]
MONDAY = datetime(2027, 1, 18)


def at(text: str) -> int:
    hour, minute = map(int, text.split(":"))
    return (hour * 60 + minute) * 2


@pytest.fixture
def times(tmp_path, monkeypatch):
    daily = {"days": "1111111", "from": "20261101", "to": "20271101", "add": [], "drop": []}
    data = {
        "dates": {"기차": "2026-11-01"},
        "changed": {},
        "joins": [],
        "missing": [],
        "tracks": [],
        "walks": [],
        "stations": [[name, "기차", 37.5 - place / 10, 127.0] for place, name in enumerate(NAMES)]
        + [["강남", "2호선", 37.49, 127.02]],
        "services": {
            "8": daily,
            # 화요일에는 다니지 않는다.
            "9": {**daily, "days": "1011111"},
        },
        "fares": {
            "dates": {"KTX": "2026-09-01", "무궁화": "2025-09-27"},
            "tables": [[[0, 4, 54400], [0, 3, 39000], [3, 4, 17000]], [[0, 4, 54000]], [[1, 4, 52900]]],
            "of": [[0, 0], [1, 1], [2, 2]],
        },
        "patterns": [
            # 서울 → 동대구(1분 섬) → 부산
            ["KTX", 0, [0, 3, 4], [[[200, 202, 300], [
                [8, at("06:00"), "1"], [8, at("10:00"), "3"], [9, at("20:00"), "5"], [8, at("23:00"), "7"],
            ]], [[180, 182, 276], [[9, at("12:00"), "49"]]]]],
            ["KTX-산천", 0, [0, 2, 4], [[[200, 202, 320], [[8, at("10:10"), "45"], [8, at("10:10"), "9045"]]]]],
            ["KTX", 0, [1, 3, 4], [[[180, 182, 280], [[8, at("10:05"), "333"]]]]],
            ["무궁화", 0, [0, 3, 4], [[[480, 482, 660], [[8, at("09:30"), "1155"]]]]],
            ["KTX-이음", 0, [6, 5], [[[200], [[8, at("10:00"), "801"]]]]],
        ],
    }
    path = tmp_path / "rail.json.gz"
    path.write_bytes(gzip.compress(json.dumps(data, ensure_ascii=False).encode()))
    made = rail.RailTimes(path)
    monkeypatch.setattr(rail, "_times", lambda: made)
    return made


def ask(origin="서울", destination="부산", *, now="09:00", day=MONDAY, **more):
    def moment(text):
        return day + timedelta(minutes=at(text) / 2)

    more = {name: moment(value) if name in ("leave", "before", "by") else value for name, value in more.items()}
    return find_trains(origin, destination, now=moment(now), **more)


def numbers(result) -> list[str]:
    return [train["train"] for train in result["trains"]]


def marks(result) -> dict[str, str]:
    return {train["train"]: train["mark"] for train in result["trains"] if "mark" in train}


def test_lists_the_next_trains_and_marks_the_first_to_arrive_and_the_shortest(times):
    result = ask(kind="KTX")
    # 이어 달리는 9045 는 45 와 한 열차다.
    assert numbers(result) == ["KTX 3", "KTX 333", "KTX-산천 45", "KTX 49", "KTX 5"]
    assert result["trains"][3] == {
        "train": "KTX 49", "leave": "12:00 서울", "arrive": "14:18 부산", "takes": "2시간 18분",
        "fare": "54,400원", "mark": "걸리는 시간이 가장 짧음",
    }
    assert marks(result) == {
        "KTX 333": "가장 먼저 도착", "KTX 49": "걸리는 시간이 가장 짧음", "KTX 3": "서울역에서 가장 먼저 도착",
    }
    assert result["summary"].startswith("09:00 뒤 KTX 6편. 가장 먼저 도착: 10:05 수서 → 12:25 부산 (KTX 333, ")
    assert result["not_shown"] == 1 and result["date"] == "2027-01-18(월)"
    assert result["first_train"].endswith("(이미 떠남)") and "23:00 서울 → 01-19 01:30 부산" in result["last_train"]
    assert "빈자리" in result["not_known"] and "임시열차" in result["not_known"]
    assert result["book_url"].startswith("https://www.korail.com/")
    assert "srt_note" not in result and "arrive_note" not in result


def test_a_marked_train_is_shown_even_past_the_limit(times):
    assert numbers(ask(kind="KTX", limit=1)) == ["KTX 3", "KTX 333", "KTX 49"]


def test_a_station_by_name_is_only_that_station(times):
    assert numbers(ask("서울역", "부산역")) == ["무궁화 1155", "KTX 3", "KTX-산천 45", "KTX 49", "KTX 5"]
    assert numbers(ask("수서", "부산")) == ["KTX 333"]


def test_the_same_two_stations_cost_what_the_way_of_that_train_costs(times):
    fares = {train["train"]: train["fare"] for train in ask()["trains"]}
    assert fares["KTX 3"] == "54,400원" and fares["KTX-산천 45"] == "54,000원"
    # 운임표에 없는 요금은 지어내지 않는다.
    assert fares["무궁화 1155"] == "미확인"
    assert ask("서울", "부산")["fare_note"].endswith("운임표 기준일 KTX 2026-09-01")


def test_arriving_in_time_shows_the_last_ones_that_make_it(times):
    result = ask(by="12:40")
    assert numbers(result) == ["KTX 3", "KTX 333"]
    assert marks(result)["KTX 333"].startswith("가장 늦게 떠나도 됨")
    assert result["summary"].startswith("12:40 까지 도착하는 기차 2편.")
    none = ask(by="11:00")
    assert none["note"] == "11:00 까지 닿는 기차는 없음. 그 뒤에 닿는 기차를 보임"
    assert numbers(none)[0] == "KTX 3" and "가장 늦게 떠나도 됨" not in none["summary"]


def test_leaving_in_the_morning_lists_every_train_that_leaves_before_noon(times):
    # 09:30 무궁화는 15시에, 10:10 KTX-산천은 정오를 넘겨 닿아도 오전에 떠난다. 12:00 에 떠나는 것은 오전이 아니다.
    result = ask(leave="00:00", before="12:00", limit=1)
    assert numbers(result) == ["KTX 1", "무궁화 1155", "KTX 3", "KTX 333", "KTX-산천 45"]
    assert result["summary"].startswith("12:00 전에 떠나는 기차 5편. 가장 먼저 도착: 06:00 서울")
    assert result["date"] == "2027-01-18(월)" and "not_shown" not in result and "note" not in result
    assert marks(result)["KTX 1"].endswith("이미 떠남") and "이미 떠남" not in marks(result).get("KTX 3", "")
    assert numbers(ask(before="12:00", kind="KTX")) == ["KTX 3", "KTX 333", "KTX-산천 45"]
    # 지난 때나 다른 날을 물으면 그날 첫차부터 본다.
    assert numbers(ask(before="12:00", now="15:00")) == numbers(result)
    assert numbers(ask(before="36:00", kind="KTX")) == ["KTX 1", "KTX 3", "KTX 333", "KTX-산천 45"]


def test_leaving_before_and_arriving_by_are_both_kept(times):
    result = ask(before="10:08", by="12:28")
    assert numbers(result) == ["KTX 333"]
    assert result["summary"].startswith("09:00 뒤 10:08 전에 떠나 12:28 까지 도착하는 기차 1편. 가장 늦게 떠나도 됨")


def test_when_nothing_leaves_before_then_the_later_ones_are_shown(times):
    result = ask(leave="10:20", before="11:30", limit=1)
    assert result["note"] == "10:20 뒤 11:30 전에 떠나는 기차는 없음. 더 늦게 떠나는 기차를 보임"
    assert numbers(result) == ["KTX 49"] and result["summary"].startswith("더 늦게 떠나는 기차 3편.")
    other = ask(leave="09:10", before="09:50", kind="KTX")
    assert numbers(other) == ["무궁화 1155"]
    assert other["note"].startswith("KTX 기차는 09:50 전에 떠나는 것이 없어(그 뒤 첫 기차: 10:00 서울 → 12:30 부산 (KTX 3, ")


def test_the_trains_just_after_midnight_belong_to_that_morning_too(times):
    # 월요일 23:00 에 서울을 떠난 KTX 7 이 화요일 00:41 에 동대구를 떠난다.
    result = ask("동대구", "부산", leave="24:00", before="36:00")
    assert result["date"] == "2027-01-19(화)" and numbers(result)[0] == "KTX 1"
    assert [one.partition(" (")[0] for one in result["after_midnight"]] == ["00:41 동대구 → 01:30 부산"]
    assert "after_midnight" not in ask("동대구", "부산", before="36:00")


def test_after_the_last_train_it_shows_the_next_day(times):
    # 화요일에 다니지 않는 5와 49는 나오지 않는다.
    result = ask(kind="KTX", now="23:30")
    assert result["note"] == "01-18 23:30 뒤에는 기차가 끝나 다음 날 첫차부터 보임"
    assert result["date"] == "2027-01-19(화)"
    assert numbers(result) == ["KTX 1", "KTX 3", "KTX 333", "KTX-산천 45", "KTX 7"]
    assert ask(kind="KTX", now="22:30")["last_train"].startswith("막차가 가까움. 30분 뒤: 23:00 서울")


def test_the_last_train_is_told_for_the_usual_station_too(times):
    # 수서에서 23:30 에 떠나는 막차만 말하면 서울역 막차를 짐작하게 된다.
    index = next(place for place, (_, _, ids, _) in enumerate(times.patterns) if ids == [1, 3, 4])
    times.trips.append((index, 8, at("23:30"), [180, 182, 280]))
    times._numbers[len(times.trips) - 1] = "399"
    result = ask(limit=1)
    assert result["last_train"] == (
        "23:30 수서 → 01-19 01:50 부산 (KTX 399, 2시간 20분, 52,900원). "
        "서울역에서 부산역까지 가는 막차: 23:00 서울 → 01-19 01:30 부산 (KTX 7, 2시간 30분, 54,400원)"
    )
    late = ask(now="23:10")
    assert late["last_train"].startswith("막차가 가까움. 20분 뒤: 23:30 수서")
    assert late["last_train"].endswith("(이미 떠남)")
    assert ask("수서역", "부산역")["last_train"].count("막차") == 0


def test_a_train_after_midnight_belongs_to_the_day_before(times):
    # 월요일 23:00 에 서울을 떠난 7이 화요일 0시 41분에 동대구를 떠난다.
    result = ask("동대구", "부산", now="00:10", day=MONDAY + timedelta(days=1))
    assert result["trains"][0]["leave"] == "01-19 00:41 동대구" and numbers(result) == ["KTX 7"]
    assert ask("서울", "동대구")["arrive_note"].startswith("끝 역이 아닌 곳의 도착 시각은")


def test_srt_is_answered_with_the_day_it_became_ktx(times):
    result = ask(kind="SRT")
    assert result["srt_note"].startswith("SRT 는 2026년 9월 1일부터 KTX 로 합쳐졌습니다")
    assert numbers(result) == ["KTX 333"] and "09:00 뒤 수서역 KTX 1편" in result["summary"]
    assert ask("SRT 수서역", "부산")["srt_note"] == result["srt_note"]
    # 수서역 KTX 가 가지 않는 구간이면 다른 KTX 를 보이고 그렇게 말한다.
    other = ask("서울역", "부산역", kind="SRT")
    assert "수서역에서 떠나거나 닿는 KTX 기차는" in other["note"] and numbers(other)[0] == "KTX 3"


def test_says_so_when_the_asked_kind_does_not_go_there(times):
    result = ask("서울", "강릉", kind="무궁화")
    assert result["note"].startswith("무궁화 기차는 이날 이 두 곳을 한 번에 가지 않아")
    assert numbers(result) == ["KTX-이음 801"]


def test_when_the_asked_kind_is_over_the_other_trains_left_that_day_come_first(times):
    # 수서역 KTX 와 무궁화는 끝났지만 서울역 23:00 KTX 가 남아 있다.
    srt = ask(kind="SRT", now="22:30")
    assert srt["date"] == "2027-01-18(월)" and numbers(srt) == ["KTX 7"]
    assert srt["note"] == (
        "수서역에서 떠나거나 닿는 KTX 기차는 수서역 10:05 막차로 끝났고, 이날 아직 남은 다른 기차를 보임(떠나는 역: 서울역)"
    )
    assert srt["asked_kind_next_day"].startswith("수서역에서 떠나거나 닿는 KTX 첫차: 01-19 10:05 수서 → 01-19 12:25 부산")
    slow = ask(kind="무궁화", now="22:30")
    assert numbers(slow) == ["KTX 7"] and slow["note"].startswith("무궁화 기차는 서울역 09:30 막차로 끝났고")
    # 모든 종류가 끝나야 끝났다고 하고 다음 날의 바란 종류를 보인다.
    over = ask(kind="SRT", now="23:30")
    assert over["note"] == "01-18 23:30 뒤에는 기차가 끝나 다음 날 첫차부터 보임"
    assert numbers(over) == ["KTX 333"] and "asked_kind_next_day" not in over


@pytest.mark.parametrize(
    ("day", "why"),
    [
        ("2027-01-01", "1월 1일은 공휴일"),
        ("2027-02-09", "2월 9일은 설(2월 7일) 연휴 무렵"),  # 대체 공휴일
        ("2027-02-07", "2월 7일은 설 연휴 무렵"),
        ("2027-02-04", "2월 4일은 설(2월 7일) 연휴 무렵"),
        ("2027-09-17", "9월 17일은 추석(9월 15일) 연휴 무렵"),
        ("2027-08-15", "8월 15일은 공휴일"),  # 일요일과 겹친 공휴일
        ("2027-07-19", "7월 19일은 공휴일"),
        ("2026-12-31", ""),
        ("2027-02-03", ""),
        ("2027-08-22", ""),
    ],
)
def test_a_holiday_is_told_on_the_first_line(times, day, why):
    result = ask(day=datetime.fromisoformat(day))
    if why:
        assert list(result)[:2] == ["supported", "holiday_note"]
        assert result["holiday_note"] == f"{why}이라 다니는 기차가 다를 수 있으니 예매에서 확인해야 합니다"
    else:
        assert "holiday_note" not in result


def test_the_holiday_is_of_the_day_the_shown_trains_run(times):
    eve = datetime(2026, 12, 31)
    # 자정을 넘겨 떠나는 기차는 앞날의 것이고, 막차가 끝나 보이는 다음 날 기차는 공휴일의 것이다.
    assert "holiday_note" not in ask("동대구", "부산", now="00:10", day=eve + timedelta(days=1))
    assert ask(now="23:30", day=eve)["holiday_note"].startswith("1월 1일은 공휴일")
    # 바란 종류의 다음 날 첫차도 공휴일의 것이다.
    left = ask(kind="SRT", now="22:30", day=eve)
    assert left["date"].startswith("2026-12-31") and "asked_kind_next_day" in left
    assert left["holiday_note"].startswith("1월 1일은 공휴일")


@pytest.mark.parametrize(
    "day, shown, days",
    [
        ("2027-01-01", "2027-01-02(토)", "1월 1일은 공휴일"),
        ("2027-02-09", "2027-02-10(수)", "2월 9일은 설(2월 7일) 연휴 무렵, 2월 10일은 설(2월 7일) 연휴 무렵"),
        ("2027-02-10", "2027-02-11(목)", "2월 10일은 설(2월 7일) 연휴 무렵"),
        ("2027-01-18", "2027-01-19(화)", ""),
    ],
)
def test_the_holiday_asked_about_is_told_when_its_trains_are_over(times, day, shown, days):
    result = ask(now="23:30", day=datetime.fromisoformat(day))
    assert result["date"] == shown and "기차가 끝나" in result["note"]
    assert result.get("holiday_note", "").partition("이라 다니는 기차가 다를 수 있으니")[0] == days


def test_another_kind_is_shown_when_the_asked_one_cannot_make_it(times):
    result = ask(kind="무궁화", by="13:00")
    assert result["note"] == "무궁화 기차로는 13:00 까지 닿지 못해 다른 기차를 보임(떠나는 역: 서울역, 수서역)"
    assert numbers(result) == ["KTX 3", "KTX 333", "KTX-산천 45"] and "asked_kind_next_day" not in result
    # 어느 종류로도 닿지 못하면 바란 종류를 보인다.
    late = ask(kind="무궁화", by="11:00")
    assert numbers(late) == ["무궁화 1155"] and late["note"].startswith("11:00 까지 닿는 기차는 없음")


def test_a_station_of_another_city_is_offered_not_answered(times):
    for said in ("부산 송정", "송정역"):
        reason = ask(said, "서울")["reason"]
        assert "이름이 비슷한 기차역: 광주송정역(광주)" in reason and "되물으세요" in reason
    assert "비슷한" not in ask("강남", "부산")["reason"]
    # 같은 도시의 역이면 답하되 무엇으로 봤는지 적는다.
    assert "'광주광역시 송정역' 은(는) 광주송정역으로 봄" in ask("광주광역시 송정역", "서울")["reason"]
    assert "note" not in ask("서울역", "부산역")


@pytest.mark.parametrize(
    ("origin", "destination", "more", "reason"),
    [
        ("강남", "부산", {}, "'강남' 은(는) 기차가 서는 역이나 도시로 찾지 못했습니다"),
        ("서울", "경기도 광주", {}, "'경기도 광주' 은(는)"),
        ("강릉", "부산", {}, "한 번에 가는 기차가 시각표에 없습니다"),
        ("부산", "부산역", {}, "한 번에 가는 기차가 시각표에 없습니다"),
        ("서울", "부산", {"day": datetime(2027, 11, 20)}, "2027-11-01 까지뿐"),
    ],
)
def test_gives_the_reason_instead_of_a_made_up_train(times, origin, destination, more, reason):
    result = ask(origin, destination, **more)
    assert result["supported"] is False and reason in result["reason"]
    assert "trains" not in result and result["book_url"]


@pytest.mark.parametrize(
    ("said", "found"),
    [
        ("서울", ["서울", "수서", "청량리"]),
        ("서울특별시", ["서울", "수서", "청량리"]),
        ("서울특별시 중구 서울역", ["서울"]),
        ("대구", ["동대구", "서대구"]),
        ("전라도 광주", ["광주송정"]),
        ("광주 송정역", ["광주송정"]),
        ("광주광역시 송정역", ["광주송정"]),
        # 이름만 비슷한 역은 다른 도시의 것일 수 있어 고르지 않는다.
        ("송정", []),
        ("부산 송정", []),
        ("부산 청량리역", []),
        ("강남역", []),
        ("", []),
    ],
)
def test_finds_the_stations_people_mean(times, said, found):
    assert [NAMES[index] for index in find_stations(said)] == found


async def test_the_tool_checks_its_arguments_and_reads_the_clock(times):
    tool = build_train_tool(now=lambda: MONDAY.replace(hour=9))
    said = json.loads(await tool.handler({"origin": "서울", "destination": "부산", "arrive_by": "2027-01-18T12:40"}))
    assert said["supported"] and len(said["trains"]) == 2
    for wrong in (
        {"origin": "서울"}, {"origin": " ", "destination": "부산"},
        {"origin": "서울", "destination": "부산", "kind": "비행기"},
        {"origin": "서울", "destination": "부산", "limit": 50},
        {"origin": "서울", "destination": "부산", "leave_at": "내일"},
        {"origin": "서울", "destination": "부산", "leave_at": "2027-01-18T12:00", "leave_before": "2027-01-18T12:00"},
        {"origin": "서울", "destination": "부산", "leave_at": "2027-01-18T12:00", "leave_before": "2027-01-20T12:00"},
    ):
        with pytest.raises(ToolError):
            await tool.handler(wrong)


def test_the_server_offers_the_tool():
    app = create_app(Settings(_env_file=None, api_token="t" * 40, store="memory", event_bus="memory"))
    assert "train_times" in {tool.spec.name for tool in app.state.runtime.tools.tools}


# --- 서버에 든 시각표 ---


def test_every_holiday_of_the_timetable_is_told():
    until = datetime.strptime(rail._times().trains_until, "%Y%m%d").date()
    assert until <= rail.HOLIDAYS_UNTIL and all(date.fromisoformat(day).weekday() == 6 for day in SUNDAY_HOLIDAYS)
    for middle in FEASTS:
        assert {(middle + timedelta(days=step)).isoformat() for step in (-1, 0, 1)} <= rail.HOLIDAYS | SUNDAY_HOLIDAYS
    for day in filter(lambda day: date.fromisoformat(day) <= until, rail.HOLIDAYS | SUNDAY_HOLIDAYS):
        result = find_trains("서울", "부산", now=datetime.fromisoformat(f"{day}T09:00"))
        assert "예매에서 확인" in result["holiday_note"], day


@pytest.mark.parametrize(
    "origin, destination, asked, day",
    [
        ("천안아산", "포항", "2027-01-01T21:50", "1월 1일"),
        ("진주", "수서", "2027-03-01T20:00", "3월 1일"),
        ("마산", "수서", "2027-02-09T20:30", "2월 9일"),
    ],
)
def test_no_more_trains_on_a_holiday_evening_is_told_with_the_notice(origin, destination, asked, day):
    result = find_trains(origin, destination, now=datetime.fromisoformat(asked))
    assert "예매에서 확인" in result["holiday_note"] and day in result["holiday_note"]


def test_the_file_has_a_number_for_every_train_and_a_fare_for_every_ktx():
    times = rail._times()
    is_train = [times.stations[times.patterns[index][2][0]][1] == rail.TRAIN for index, *_ in times.trips]
    assert len(times._numbers) == sum(is_train) and all(is_train[trip] for trip in times._numbers)
    for trip in times._numbers:
        index = times.trips[trip][0]
        kind, _, ids, _ = times.patterns[index]
        if kind.startswith("KTX"):
            assert all(times.train_fare(index, ids[0], end) for end in ids[1:])
    # 서대구에 서거나 구포로 도는 길은 요금이 다르다.
    stops = times.train_stops(find_stations("서울역"), find_stations("부산역"))
    fares = {train.fare for train in times.trains(stops, MONDAY.date()) if train.kind.startswith("KTX")}
    assert {54_400, 54_000, 49_300} <= fares


def test_every_station_is_found_by_its_own_name_and_no_other_city_answers():
    stations = [(index, name) for index, (name, line, *_) in enumerate(rail._times().stations) if line == rail.TRAIN]
    assert all(find_stations(f"{name}역") == [index] for index, name in stations)
    for said in ("중앙역", "안산 중앙역", "부산 송정역", "서울 양평역", "대구 대곡역", "전라남도 장흥"):
        assert find_stations(said) == [], said


def test_both_ways_between_big_cities_have_trains_all_day():
    for one, other in (("서울", "부산"), ("서울", "광주"), ("수서", "대구"), ("서울", "강릉"), ("용산", "여수")):
        for origin, destination in ((one, other), (other, one)):
            result = find_trains(origin, destination, now=MONDAY.replace(hour=4), limit=20)
            assert result["supported"] and len(result["trains"]) >= 5, (origin, destination)
            assert all(train["fare"].endswith("원") for train in result["trains"])


# --- 운임표 읽기 ---


def test_a_morning_between_big_cities_is_shown_whole_and_a_whole_day_says_where_it_stopped():
    day = MONDAY + timedelta(days=1)
    morning = find_trains("서울", "대전", leave=day, before=day.replace(hour=12), now=MONDAY)
    assert "not_shown" not in morning and len(morning["trains"]) > 40
    assert all(train["leave"] < "12:00" for train in morning["trains"])
    # 하루를 다 물으면 어디서 끊겼는지 적어, 그 말대로 이어 부르면 빠지는 기차가 없다.
    seen, part = set(), {"see_rest": f"{day.isoformat()} "}
    while "see_rest" in part:
        begin = datetime.fromisoformat(re.search(r"2027-\S+", part["see_rest"])[0])
        part = find_trains("서울", "대전", leave=begin, before=day + timedelta(days=1), now=MONDAY)
        seen |= {(train["train"], train["leave"]) for train in part["trains"]}
    assert len(seen) == int(re.search(r"기차 (\d+)편", find_trains(
        "서울", "대전", leave=day, before=day + timedelta(days=1), now=MONDAY
    )["summary"])[1])


def test_the_build_picks_the_fare_sheet_of_the_way_a_train_takes(tmp_path, monkeypatch):
    path = Path(__file__).parents[1] / "scripts" / "build_rail.py"
    spec = importlib.util.spec_from_file_location("build_rail", path)
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)

    book = openpyxl.Workbook()
    for rows in (
        [("서울", "서대전", 20_000), ("서울", "광주", 37_500), ("서대전", "광주", 18_000)],
        [("서울", "공주", 22_000), ("서울", "광주", 42_000), ("공주", "광주", 21_000)],
    ):
        sheet = book.create_sheet()
        sheet.append((None, "출발역", "도착역", "운임"))
        for row in rows:
            sheet.append((None, *row))
    # 한 바퀴 도는 노선은 한 장에 두 방향이 나란히 있다.
    sheet = book.create_sheet()
    sheet.append((None, "홍성", "합덕", 4_800, "홍성", "삽교", 4_900))
    sheet.append((None, "홍성", "삽교", 12_700, "홍성", "합덕", 11_500))
    sheet.append((None, "합덕", "삽교", 10_300, "삽교", "합덕", 10_300))
    book.save(tmp_path / "fare.xlsx")
    monkeypatch.setattr(build, "FARES", {"KTX": ("fare.xlsx", "2026-09-01")})
    names = ["서울", "서대전", "공주", "광주", "홍성", "합덕", "삽교"]
    stations = [[name, "기차", 37.0, 127.0] for name in names]
    patterns = [("KTX", False, ids) for ids in ([0, 3], [0, 1, 3], [4, 5, 6, 4], [4, 6, 5, 4], [1, 2])]
    fares = build.train_fares(tmp_path, patterns, stations)

    def won(pattern, a, b):
        table = dict(fares["of"]).get(pattern)
        found = {(x, y): cost for x, y, cost in fares["tables"][table]} if table is not None else {}
        return found.get((names.index(a), names.index(b)))

    # 서대전에 서지 않는 열차는 고속선으로 바로 간다.
    assert won(0, "서울", "광주") == 42_000 and won(1, "서울", "광주") == 37_500
    assert won(2, "홍성", "합덕") == 4_800 and won(3, "홍성", "합덕") == 11_500
    assert won(4, "서대전", "공주") is None
    data = {"stations": stations, "patterns": [[*pattern, []] for pattern in patterns], "fares": fares}
    monkeypatch.setattr(build, "PUBLISHED_FARES", {("서울", "광주"): 42_000, ("서울", "공주"): 1})
    wrong = Counter(line.split(":")[0] for line in build.wrong_fares(data))
    assert wrong["KTX"] == 1 and wrong["서울~공주"] == 1 and "서울~광주" not in wrong
