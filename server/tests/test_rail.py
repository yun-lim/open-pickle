"""전철·기차 시각표로 길 찾기(app/tools/rail.py) 테스트.

셈하는 법은 작은 가짜 노선도로, 서버에 든 시각표는 값이 바뀌어도 맞아야 하는 것만 본다.
"""
from __future__ import annotations

import gzip
import importlib.util
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.tools import rail

EVERY_DAY = 7
# 가-나-다 는 1호선, 나-라 는 2호선이고 '나'에서 갈아탄다. 기차는 '다'에서 먼 '바다'로 간다.
STATIONS = [
    ["가", "1호선", 37.50, 127.00],
    ["나", "1호선", 37.52, 127.00],
    ["다", "1호선", 37.54, 127.00],
    ["나", "2호선", 37.52, 127.001],
    ["라", "2호선", 37.52, 127.05],
    ["다", "기차", 37.54, 127.001],
    ["바다", "기차", 35.10, 129.00],
]
MONDAY = datetime(2027, 1, 18)


def at(text: str) -> int:
    hour, minute = map(int, text.split(":"))
    return (hour * 60 + minute) * 2


@pytest.fixture
def times(tmp_path, monkeypatch):
    runs = lambda mask, *starts: [[mask, at(start)] for start in starts]  # noqa: E731
    data = {
        "dates": {"1호선": "2026-09-01", "2호선": "2026-06-30", "기차": "2026-11-01"},
        "changed": {},
        "joins": [],
        "missing": [["에버라인", "마", 37.52, 127.051]]
        + [["공항철도 직통열차", name, 36.0, 126.5] for name in ("서울", "인천공항1터미널", "인천공항2터미널")]
        + [["GTX-A", name, lat, 126.0] for name, lat in (
            ("운정중앙", 36.0), ("킨텍스", 36.0), ("대곡", 36.0), ("연신내", 36.0), ("서울", 36.0),
            ("수서", 36.0), ("성남", 36.0), ("구성", 36.0), ("동탄", 36.0),
        )],
        "tracks": [[0, 1, 2200], [1, 2, 2200], [3, 4, 4400]],
        "fares": {"dates": {"KTX": "2026-09-01"}, "tables": [], "of": []},
        "stations": STATIONS,
        "services": {"8": {
            "days": "1111100", "from": "20261101", "to": "20271101", "add": [], "drop": ["20270119"],
        }},
        "walks": [[1, 3, 120]],
        "patterns": [
            # 가 → 나 5분, 나에서 1분 서고 → 다 5분
            ["1호선", 0, [0, 1, 2], [[[10, 12, 22], [
                *runs(1, "09:00", "09:10", "09:20", "23:00", "24:30"), *runs(6, "09:05")
            ]]]],
            # 나 → 라 6분
            ["2호선", 0, [3, 4], [[[12], runs(EVERY_DAY, "09:07", "09:14", "09:24", "23:20")]]],
            ["KTX", 0, [5, 6], [[[300], [[8, at("10:00")]]]]],
        ],
    }
    path = tmp_path / "rail.json.gz"
    path.write_bytes(gzip.compress(json.dumps(data, ensure_ascii=False).encode()))
    made = rail.RailTimes(path)
    monkeypatch.setattr(rail, "_times", lambda: made)
    return made


def ask(start: int, end: int, *, leave: str = "", by: str = "", day: datetime = MONDAY, now=MONDAY):
    def moment(text):
        return day + timedelta(minutes=at(text) / 2) if text else None

    spots = [(STATIONS[index][2], STATIONS[index][3]) for index in (start, end)]
    names = [STATIONS[index][0] for index in (start, end)]
    return rail.plan(
        *spots, *names, origin_station=names[0], destination_station=names[1],
        leave=moment(leave), by=moment(by), now=now,
    )


def test_takes_the_next_train_and_waits_for_a_transfer_it_can_make(times):
    # 09:15 에 내려 2분 걷고 1분 뒤인 09:18 부터 탈 수 있으니 09:14 열차는 놓치고 09:24 를 탄다.
    result = ask(0, 4, leave="09:06")
    route = result["routes"][0]
    assert (route["leave"][-5:], route["arrive"][-5:], route["transfers"]) == ("09:10", "09:30", 1)
    assert result["arrival"] == "09:06 뒤 09:10 에 출발하면 09:30 도착"
    assert route["steps"] == [
        "09:10 가역 1호선 나 방면(다행) → 09:15 나역 (1개 역)",
        "나역에서 갈아타기 9분",
        "09:24 나역 2호선 라행 → 09:30 라역 (1개 역)",
    ]
    assert result["timetable_dates"] == "1호선 2026-09-01, 2호선 2026-06-30"
    assert result["not_counted"] == "시각표가 없어 빼고 셈한 노선: 에버라인 마역. 타면 더 빠를 수 있음"


def test_leaves_now_when_no_time_is_given(times):
    result = ask(0, 2, now=MONDAY.replace(hour=9, minute=1))
    assert result["arrival"] == "09:01 뒤 09:10 에 출발하면 09:21 도착"


def test_counts_back_from_the_time_to_arrive(times):
    result = ask(0, 4, by="09:33")
    assert result["arrival"] == "09:33 까지 가려면 09:10 에는 출발. 09:30 도착, 3분 여유"


def test_says_how_late_it_is_and_when_to_leave_instead(times):
    result = ask(0, 2, leave="09:15", by="09:25")
    assert result["arrival"] == (
        "09:15 뒤 09:20 에 출발하면 09:31 도착, 09:25 보다 6분 늦음. 제때 가려면 09:10 에는 출발"
    )


def test_warns_when_the_last_train_is_near_and_says_when_it_is_gone(times):
    near = ask(0, 4, leave="22:40")
    assert near["last_departure"].startswith("막차가 가까움. 20분 뒤인 23:00 출발이 마지막")
    assert "막차가 가까움" not in ask(0, 4, leave="09:00")["last_departure"]
    gone = ask(0, 4, leave="23:05")
    assert gone["arrival"] == "23:05 에는 막차가 끊김. 첫차로 가면 01-19 09:00 출발, 01-19 09:20 도착"
    assert "막차가 가까움" not in gone["last_departure"]


def test_after_midnight_still_belongs_to_the_day_before(times):
    # 월요일 24:30 열차는 화요일 0시 30분에 떠난다.
    result = ask(0, 2, leave="00:20", day=MONDAY + timedelta(days=1))
    assert result["routes"][0]["leave"] == "2027-01-19 00:30"


@pytest.mark.parametrize(
    ("day", "leaves"),
    [("2027-01-18", "09:00"), ("2027-01-23", "09:05"), ("2027-01-24", "09:05"), ("2027-02-09", "09:05")],
)
def test_weekends_and_holidays_use_their_own_timetable(times, day, leaves):
    result = ask(0, 2, leave="08:00", day=datetime.fromisoformat(day))
    assert result["routes"][0]["leave"] == f"{day} {leaves}"


@pytest.mark.parametrize("day", ["2027-02-06", "2027-05-01", "2027-07-17", "2027-10-09", "2027-12-25"])
def test_a_holiday_on_saturday_uses_the_holiday_timetable(day):
    assert date.fromisoformat(day).weekday() == 5 and rail.day_kind(date.fromisoformat(day)) == 4


CLOCK = re.compile(r"\d\d:\d\d")


@pytest.mark.parametrize("why", ["changed", "a year old"])
def test_an_old_timetable_gives_only_the_rough_time_and_the_changes(times, why):
    if why == "changed":
        times.changed["2호선"] = "2026-12-01"
    else:
        times.dates["2호선"] = "2026-01-17"
    result = ask(0, 4, leave="09:06")
    # 타는 5분과 6분, 갈아타며 걷는 3분만 더한다. 옛 시각표에서 기다린 6분은 지금과 다를 수 있다.
    assert result["arrival"] == "09:06 에 나서면 09:20 쯤 도착. 열차를 기다리는 시간은 넣지 못해 그만큼 더 늦음"
    assert "14분쯤(오래된 시각표로 어림, 기다리는 시간은 뺌)" in result["summary"]
    assert "2호선 시각표가 오래돼" in result["estimate"]
    route = result["routes"][0]
    assert result["duration_minutes"] == route["duration_minutes"] == 14
    assert route["steps"] == [
        "가역 1호선 나 방면(다행) → 나역 (1개 역, 5분쯤)", "나역에서 갈아타기", "나역 2호선 라행 → 라역 (1개 역, 6분쯤)",
    ]
    assert "leave" not in route and "arrive" not in route
    assert result["last_departure"] == "막차는 모름. 2호선 시각표가 오래돼 역이나 지도에서 확인"
    # 물은 시각과 거기에 걸리는 시간을 더하고 뺀 것 말고는 시각이 없다.
    assert set(CLOCK.findall(json.dumps(result, ensure_ascii=False))) == {"09:06", "09:20"}
    # 2호선을 타지 않는 길은 그대로 시각을 말한다.
    assert ask(0, 2, leave="09:06")["routes"][0]["leave"] == "2027-01-18 09:10"


@pytest.mark.parametrize(
    ("asked", "expected"),
    [
        ({"by": "09:33"}, "09:33 까지 가려면 09:19 쯤보다 일찍 출발. 열차를 기다리는 시간은 더 필요함"),
        (
            {"leave": "09:06", "by": "09:40"},
            "09:06 에 나서면 09:20 쯤 도착. 열차를 기다리는 시간은 넣지 못해 그만큼 더 늦음. "
            "09:40 까지 20분 남지만 기다리는 시간을 빼야 함",
        ),
        (
            {"leave": "09:06", "by": "09:14"},
            "09:06 에 나서면 09:20 쯤 도착. 열차를 기다리는 시간은 넣지 못해 그만큼 더 늦음. "
            "09:14 보다 6분 넘게 늦음. 제때 가려면 09:00 쯤보다 일찍 출발",
        ),
        ({"leave": "03:30"}, "03:30 무렵에는 열차가 뜸하거나 끊겼을 수 있음. 걸리는 시간만 어림한 값"),
        ({"leave": "23:05"}, "23:05 무렵에는 열차가 뜸하거나 끊겼을 수 있음. 걸리는 시간만 어림한 값"),
    ],
)
def test_an_old_timetable_never_tells_when_a_train_leaves(times, asked, expected):
    times.changed["2호선"] = "2026-12-01"
    result = ask(0, 4, **asked)
    assert result["arrival"] == expected
    shown = json.dumps([result["routes"], result["last_departure"]], ensure_ascii=False)
    assert not CLOCK.search(shown)


def test_the_last_train_comes_from_lines_with_a_known_timetable(times):
    # 가 → 라 로 바로 가는 23:40 열차가 있지만 그 노선의 시각표는 오래됐다.
    times.dates["3호선"] = "2020-01-01"
    times.patterns.append(["3호선", 0, [0, 4], []])
    times.trips.append((len(times.patterns) - 1, 1, at("23:40"), [40]))
    assert ask(0, 4, leave="09:06")["last_departure"] == (
        "23:00 출발이 마지막 (가역 1호선 23:00 열차). 3호선을 타는 더 늦은 길은 시각표가 오래돼 모름"
    )


def test_does_not_say_the_last_train_is_gone_when_an_old_line_ran_later(times):
    times.dates["3호선"] = "2020-01-01"
    times.patterns.append(["3호선", 0, [0, 4], []])
    times.trips.append((len(times.patterns) - 1, 1, at("23:40"), [40]))
    result = ask(0, 4, leave="23:45")
    assert result["arrival"] == (
        "23:45 에는 시각표가 맞는 노선의 막차가 끊김. 3호선은 시각표가 오래돼 막차를 모르니 "
        "역이나 지도에서 확인. 첫차로 가면 01-19 09:00 출발, 01-19 09:20 도착"
    )


@pytest.mark.parametrize(
    ("start", "leaves", "minutes", "asked", "sure"),
    [
        # '나'에서 갈아타는 오래된 노선: 환승이 같으니 5분까지 봐준다.
        (3, "09:20", 5, {"leave": "09:06"}, True),
        (3, "09:20", 4, {"leave": "09:06"}, False),
        # '가'에서 바로 가는 오래된 노선: 환승이 한 번 많은 만큼 6분을 더해 견준다.
        (0, "09:10", 21, {"leave": "09:06"}, True),
        (0, "09:10", 20, {"leave": "09:06"}, False),
        (0, "09:08", 4, {"leave": "09:06"}, False),
        (0, "09:09", 17, {"by": "09:31"}, True),
        (0, "09:10", 17, {"by": "09:31"}, False),
        (0, "09:24", 5, {"by": "09:31"}, False),
    ],
)
def test_a_known_timetable_comes_first_when_it_is_about_as_fast(times, start, leaves, minutes, asked, sure):
    # 오래된 노선으로 가는 길과, 09:10 에 떠나 한 번 갈아타고 09:30 에 닿는 길을 견준다.
    times.dates["3호선"] = "2020-01-01"
    times.patterns.append(["3호선", 0, [start, 4], []])
    times.trips.append((len(times.patterns) - 1, 1, at(leaves), [minutes * 2]))
    result = ask(0, 4, **asked)
    assert ("estimate" not in result) is ("estimate" not in result["routes"][0]) is sure
    assert any("estimate" in route for route in result["routes"])


def test_a_line_changes_only_from_the_day_of_the_change(times):
    times.changed["1호선"] = "2027-01-19"
    assert "estimate" not in ask(0, 2, leave="09:06")
    assert "estimate" in ask(0, 2, leave="09:06", day=MONDAY + timedelta(days=1))


def test_old_express_trains_do_not_shorten_the_rough_time(times):
    # 급행은 '나'를 지나 5분 만에 '다'에 닿는다. 오래된 시각표의 급행은 지금도 있는지 모른다.
    times.patterns.append(["1호선", 1, [0, 2], []])
    times.trips.append((len(times.patterns) - 1, 1, at("09:07"), [10]))
    assert ask(0, 2, leave="09:06")["duration_minutes"] == 5
    times.changed["1호선"] = "2026-12-01"
    times._links.cache_clear()
    assert ask(0, 2, leave="09:06")["duration_minutes"] == 11


def test_a_loop_line_goes_on_without_a_change_where_its_number_changes(times):
    # 가 → 나 → 다 로 온 열차가 30초 뒤 번호만 바꿔 다 → 나 → 가 로 간다.
    times.patterns.append(["1호선", 0, [2, 1, 0], []])
    times.trips.append((len(times.patterns) - 1, 1, at("09:21") + 1, [10, 12, 22]))
    first = next(
        number for number, (index, _, start, _) in enumerate(times.trips)
        if index == 0 and start == at("09:10")
    )
    times._after[first], times._before[len(times.trips) - 1] = len(times.trips) - 1, first
    for moment, arrive in ((at("09:10"), False), (at("09:40"), True)):
        when = MONDAY + timedelta(minutes=moment / 2)
        found = times.search({0: 0}, {0: 0}, when, arrive=arrive, trains=False)
        ride, = next(trip.rides for trip in found if trip.transfers == 0)
        assert (ride.stops, ride.way) == (4, "나 방면")
        # '나'에는 두 번 서므로, 탄 시각으로 자리를 찾아야 방면이 맞는다.
        ride, = times.search({1: 0}, {0: 0}, when, arrive=arrive, trains=False)[0].rides
        assert (ride.stops, ride.way) == (1, "가행")


def test_the_same_station_needs_no_train(times):
    result = ask(1, 3, leave="09:00")
    assert result["supported"] is False and "같은 역이거나" in result["reason"]


def test_says_when_the_train_timetable_has_run_out(times):
    result = ask(0, 6, leave="08:30", day=datetime(2027, 11, 8))
    assert result["supported"] is False and "기차 시각표가 2027-11-01 까지뿐이라" in result["reason"]


def test_far_places_use_trains_that_run_that_day(times):
    route = ask(0, 6, leave="08:30")["routes"][0]
    assert route["steps"][-1] == "10:00 다역 KTX 바다행 → 12:30 바다역 (1개 역)"
    assert route["fare"].startswith("미확인")
    # 화요일에는 이 기차가 쉰다.
    assert ask(0, 6, leave="08:30", day=MONDAY + timedelta(days=1))["routes"][0]["leave"] > "2027-01-20"


@pytest.mark.parametrize(
    ("day", "leave", "days"),
    [
        ("2027-01-01", "08:30", "1월 1일은 공휴일"),
        ("2027-02-05", "08:30", "2월 5일은 설(2월 7일) 연휴 무렵"),
        # 기차가 끝나 다음 날 첫차를 권할 때는 물은 날도 본다.
        ("2027-03-02", "08:30", ""),
        ("2027-03-01", "11:00", "3월 1일은 공휴일"),
        ("2027-02-09", "11:00", "2월 9일은 설(2월 7일) 연휴 무렵, 2월 10일은 설(2월 7일) 연휴 무렵"),
        ("2027-02-10", "11:00", "2월 10일은 설(2월 7일) 연휴 무렵"),
        ("2027-01-20", "11:00", ""),
    ],
)
def test_a_way_by_train_tells_of_the_holiday_first(times, day, leave, days):
    result = ask(0, 6, leave=leave, day=datetime.fromisoformat(day))
    assert result.get("holiday_note", "").partition("이라 다니는 기차가 다를 수 있으니")[0] == days
    assert not days or list(result)[:2] == ["supported", "holiday_note"]


def test_no_way_by_train_on_a_holiday_is_told_with_the_holiday(times):
    # 금요일 기차가 끝났고 토요일에는 다니지 않는다.
    result = ask(0, 6, leave="11:00", day=datetime(2027, 1, 1))
    assert result["supported"] is False and "1월 1일은 공휴일이라 다니는 기차가 다를 수 있으니" in result["reason"]
    assert "공휴일" not in ask(0, 6, leave="11:00", day=datetime(2027, 1, 22))["reason"]


def test_the_metro_on_a_holiday_needs_no_notice(times):
    # 전철은 공휴일 시각표가 따로 있다.
    assert "holiday_note" not in ask(0, 2, leave="08:00", day=datetime(2027, 1, 1))


def test_a_trip_by_train_costs_what_the_fare_table_says(times):
    assert ask(5, 6, leave="09:30")["routes"][0]["fare"] == "미확인 (기차 요금은 코레일에서 확인)"
    times._fare_tables.append({(5, 6): 54_400})
    times._fare_of[2] = 0
    assert ask(5, 6, leave="09:30")["routes"][0]["fare"] == "기차 54,400원 (어른 일반실)"
    assert ask(0, 6, leave="09:00")["routes"][0]["fare"] == "기차 54,400원 (어른 일반실) + 전철 별도 요금"


def test_without_a_station_in_walking_distance_there_is_no_time(times):
    result = rail.plan(
        (37.60, 127.00), (37.54, 127.00), "산", "다", origin_station="", destination_station="다",
        leave=MONDAY, by=None, now=MONDAY,
    )
    assert result["supported"] is False and set(result) == {"supported", "reason"}
    assert "가장 가까운 역은 다역" in result["reason"] and "6.7km" in result["reason"]


@pytest.mark.parametrize(
    ("km", "won"), [(1, 1_550), (10, 1_550), (10.1, 1_650), (15, 1_650), (50, 2_350), (58, 2_450), (58.1, 2_550)]
)
def test_capital_fare_follows_the_published_steps(km, won):
    assert rail._capital_fare(km) == won


def test_station_name_reads_only_words_that_name_a_station():
    assert rail.station_name("서울특별시 중구 서울역") == "서울"
    assert rail.station_name("강남역 11번 출구") == "강남"
    assert rail.station_name("총신대입구(이수)역") == "총신대입구"
    assert rail.station_name("세브란스병원") == ""


# --- 서버에 든 시각표 ---


@pytest.fixture(scope="module")
def real():
    return rail._times()


def find(
    real, start: str, end: str, line: str, other: str, leave: datetime = datetime(2027, 1, 19, 9)
) -> dict:
    def spot(name, line):
        return next((s[2], s[3]) for s in real.stations if s[0] == name and s[1] == line)

    return rail.plan(
        spot(start, line), spot(end, other), start, end, origin_station=start,
        destination_station=end, leave=leave, by=None, now=datetime(2027, 1, 19),
    )


@pytest.mark.parametrize(
    ("start", "line", "end", "other", "shortest", "longest", "fare"),
    [
        ("강남", "2호선", "서울", "4호선", 24, 40, "1,650원"),
        ("수원", "1호선", "시청", "1호선", 50, 75, "2,"),
        ("해운대", "부산 2호선", "부산", "부산 1호선", 38, 60, "1,800원"),
        ("서울", "4호선", "부산", "부산 1호선", 130, 200, "기차 5"),
        # 9호선은 시각표가 오래돼도 하루 내내 다니는 급행으로 셈한다. 각역 열차로는 한 시간쯤이다.
        ("김포공항", "9호선", "종합운동장", "9호선", 36, 46, "1,"),
        # 순환하는 노선의 요금은 순환 구간까지 넣은 가장 짧은 거리로 셈한다.
        ("성수", "2호선", "건대입구", "2호선", 1, 4, "1,550원"),
        ("잠실", "2호선", "을지로입구", "2호선", 22, 32, "1,650원"),
        ("구산", "6호선", "합정", "6호선", 12, 20, "1,550원"),
    ],
)
def test_known_routes_take_a_likely_time(real, start, line, end, other, shortest, longest, fare):
    result = find(real, start, end, line, other)
    best = result["routes"][0]
    assert shortest <= best["duration_minutes"] <= longest and best["transfers"] <= 2
    assert best["fare"].startswith(fare)


@pytest.mark.parametrize(
    ("start", "line", "end", "other", "leave", "unsure"),
    [
        ("동작", "9호선", "독바위", "6호선", datetime(2026, 12, 29, 0, 9), "9호선은"),
        ("건대입구", "7호선", "방화", "5호선", datetime(2026, 12, 28, 23, 53), "9호선은"),
        ("양재", "3호선", "성수", "2호선", datetime(2026, 12, 29, 0, 42), "신분당선은"),
    ],
)
def test_late_at_night_an_old_line_is_not_said_to_be_over(real, start, line, end, other, leave, unsure):
    arrival = find(real, start, end, line, other, leave)["arrival"]
    assert arrival.startswith(f"{leave:%H:%M} 에는 시각표가 맞는 노선의 막차가 끊김. {unsure} 시각표가 오래돼")


def test_two_stations_with_nearly_the_same_name_stay_apart(real):
    # KTX 는 김천구미역, 무궁화는 8km 떨어진 김천역에 선다. 한 역으로 합치면 없는 환승이 생긴다.
    at_stop = defaultdict(set)
    for line, _, ids, _ in real.patterns:
        for station in ids:
            if real.is_train_stop(station):
                at_stop[real.stations[station][0]].add(line)
    assert at_stop["김천구미"] and all(kind.startswith("KTX") for kind in at_stop["김천구미"])
    assert "무궁화" in at_stop["김천"] and not any(kind.startswith("KTX") for kind in at_stop["김천"])
    assert all(kind.startswith("KTX") for kind in at_stop["판교"]) and "양동" in at_stop
    assert len({(name, line) for name, line, *_ in real.stations}) == len(real.stations)


def test_every_train_in_the_file_moves_forward_in_time(real):
    for index, _, start, shape in real.trips:
        ids = real.patterns[index][2]
        assert len(shape) == 2 * len(ids) - 3
        assert shape == sorted(shape) and shape[-1] > 0 <= start and start + shape[-1] < rail._NEVER
    assert len(real.trips) < 1 << 15 and len(real.stations) < 1 << 11
    assert rail.day_kind(date(2027, 2, 9)) == 4


@pytest.mark.parametrize(
    ("start", "end", "line", "first", "stops", "longest"),
    [
        # 부개는 급행이 서지 않고, 부산 1호선과 의정부경전철은 자료에 끝 역의 시각이 비어 있다.
        ("용산", "부개", "1호선", "노량진 방면(인천행)", 16, 45),
        ("서면", "노포", "부산 1호선", "부전 방면(노포행)", 15, 35),
        ("회룡", "탑석", "의정부경전철", "범골 방면(탑석행)", 13, 25),
        # 자료에 역 이름 여섯 개가 빠져 있던 방향
        ("명덕", "칠곡운암", "대구 3호선", "남산 방면(칠곡경대병원행)", 15, 30),
        # 번호가 바뀌며 끊긴 역을 그대로 타고 지난다.
        ("강변", "왕십리", "2호선", "구의 방면", 6, 16),
        ("새절", "구산", "6호선", "응암 방면", 6, 16),
        ("응암", "합정", "6호선", "새절 방면", 7, 17),
    ],
)
def test_goes_straight_where_the_source_is_broken(real, start, end, line, first, stops, longest):
    best = find(real, start, end, line, line)["routes"][0]
    assert best["transfers"] == 0 and best["duration_minutes"] <= longest
    step = best["steps"][0]
    assert f"{start}역 {line} {first}" in step and f"{end}역 ({stops}개 역" in step


def test_every_station_can_be_left_and_reached_by_any_train(real):
    ends = Counter(), Counter()
    for _, _, ids, _ in real.patterns:
        ends[0].update(set(ids[:-1]))
        ends[1].update(set(ids[1:]))
    none = [
        station[:2] for one, station in enumerate(real.stations)
        if station[1] != rail.TRAIN and not (ends[0][one] and ends[1][one])
    ]
    assert none == []


# --- 시각표 파일을 만들 때의 검사 ---


@pytest.fixture(scope="module")
def build():
    path = Path(__file__).parents[1] / "scripts" / "build_rail.py"
    spec = importlib.util.spec_from_file_location("build_rail", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("broken", "found"),
    [
        (None, None),
        ("no train back from the end", "닿는 열차 20대, 떠나는 열차 0대"),
        ("a station without trains", "내리는 열차가 없는 역 ['미금']"),
        ("a local train that skips", "강남에서 정자까지 ['양재'] 를 건너뜀"),
        ("an express that stops anywhere", "서면 안 되는 곳 ['양재']"),
        ("a station in the wrong place", "양재~정자 의 빠르기"),
        ("a dropped train", "버린 열차가 1대 (역의 시각이 빔)"),
    ],
)
def test_the_build_stops_when_something_does_not_fit(build, tmp_path, broken, found):
    (tmp_path / "express.csv").write_text("급행명,순서,역명\n급행,1,강남\n급행,2,정자\n급행,3,광교\n")
    (tmp_path / "distance.csv").write_text("연번,호선,역명,역간거리(km),누계\n")
    names = ["강남", "양재", "정자", "광교"]
    stations = [[name, "신분당선", 37.5 - 0.03 * place, 127.0] for place, name in enumerate(names)]
    local, runs = [6, 7, 13, 14, 20], [[7, start] for start in range(600, 620)]
    patterns = [["신분당선", 0, [0, 1, 2, 3], [[local, runs]]], ["신분당선", 0, [3, 2, 1, 0], [[local, runs]]]]
    places = {name: [("수도권", "신분당선", (37.5, 127.0))] for name in names}
    dropped = Counter()
    if broken == "no train back from the end":
        patterns[1] = ["신분당선", 0, [2, 1, 0], [[[6, 7, 13], runs]]]
    elif broken == "a station without trains":
        places["미금"] = places["정자"]
    elif broken == "a local train that skips":
        patterns.append(["신분당선", 0, [0, 2, 3], [[[13, 14, 20], [[7, 700]]]]])
    elif broken == "an express that stops anywhere":
        patterns.append(["신분당선", 1, [0, 1, 3], [[[6, 7, 18], [[7, 700]]]]])
    elif broken == "a station in the wrong place":
        stations[2][2] = 36.9
    elif broken == "a dropped train":
        dropped["신분당선", "역의 시각이 빔"] = 1
    data = {"stations": stations, "patterns": patterns, "tracks": [], "joins": []}
    wrong = build.check(data, dropped, places, tmp_path)
    assert wrong == [] if found is None else found in "\n".join(wrong)


def test_the_build_reads_passing_trains_blank_ends_and_blank_names(build):
    # 끝 역의 시각은 같은 두 역 사이를 다닌 열차에서, 이름은 반대 방향 열차에서 찾는다.
    trains = [
        [["가", None, 10], ["나", 14, 15], ["다", 20, None]],
        [["다", None, 30], [None, 34, 35], ["가", None, None]],
    ]
    build.mend(trains)
    assert trains[1] == [["다", None, 30], ["나", 34, 35], ["가", 39, None]]
    assert build.clean([["가", None, 600], ["나", None, None], ["다", 610, None]]) == "역의 시각이 빔"
    assert build.clean([["가", None, 600], [None, 605, 605], ["다", 610, None]]) == "역 이름이 빔"
    # 한 역만 엉뚱하면 앞뒤의 가운데로 고치고, 여러 역이면 버린다.
    odd = [["가", None, 600], ["나", 90, 90], ["다", 612, 612], ["라", 620, None]]
    assert build.clean(odd)[1] == ["나", 606, 606]
    odd = [["가", None, 600], ["나", 90, 90], ["다", 612, 612], ["라", 90, 90], ["마", 624, None]]
    assert build.clean(odd) == "여러 역의 시각이 엉뚱함"
