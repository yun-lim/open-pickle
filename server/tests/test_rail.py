"""전철·기차 시각표로 길 찾기(app/tools/rail.py) 테스트.

셈하는 법은 작은 가짜 노선도로, 서버에 든 시각표는 값이 바뀌어도 맞아야 하는 것만 본다.
"""
from __future__ import annotations

import gzip
import json
from datetime import date, datetime, timedelta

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
        "missing": [["에버라인", "마", 37.52, 127.051]]
        + [["GTX-A", name, lat, 126.0] for name, lat in (
            ("운정중앙", 36.0), ("킨텍스", 36.0), ("대곡", 36.0), ("연신내", 36.0), ("서울", 36.0),
            ("수서", 36.0), ("성남", 36.0), ("구성", 36.0), ("동탄", 36.0),
        )],
        "tracks": [[0, 1, 2200], [1, 2, 2200], [3, 4, 4400]],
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
        "09:10 가역 1호선 나 방면 → 09:15 나역 (1개 역)",
        "나역에서 갈아타기 9분",
        "09:24 나역 2호선 라 방면 → 09:30 라역 (1개 역)",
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


def test_far_places_use_trains_that_run_that_day(times):
    route = ask(0, 6, leave="08:30")["routes"][0]
    assert route["steps"][-1] == "10:00 다역 KTX 바다행 → 12:30 바다역 (1개 역)"
    assert route["fare"].startswith("미확인")
    # 화요일에는 이 기차가 쉰다.
    assert ask(0, 6, leave="08:30", day=MONDAY + timedelta(days=1))["routes"][0]["leave"] > "2027-01-20"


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


def find(real, start: str, end: str, line: str, other: str) -> dict:
    def spot(name, line):
        return next((s[2], s[3]) for s in real.stations if s[0] == name and s[1] == line)

    return rail.plan(
        spot(start, line), spot(end, other), start, end, origin_station=start,
        destination_station=end, leave=datetime(2027, 1, 19, 9), by=None, now=datetime(2027, 1, 19),
    )


@pytest.mark.parametrize(
    ("start", "line", "end", "other", "shortest", "longest", "fare"),
    [
        ("강남", "2호선", "서울", "4호선", 24, 40, "1,650원"),
        ("수원", "1호선", "시청", "1호선", 50, 75, "2,"),
        ("해운대", "부산 2호선", "부산", "부산 1호선", 38, 60, "1,800원"),
        ("서울", "4호선", "부산", "부산 1호선", 130, 200, "미확인"),
    ],
)
def test_known_routes_take_a_likely_time(real, start, line, end, other, shortest, longest, fare):
    result = find(real, start, end, line, other)
    best = result["routes"][0]
    assert shortest <= best["duration_minutes"] <= longest and best["transfers"] <= 2
    assert best["fare"].startswith(fare)


def test_every_train_in_the_file_moves_forward_in_time(real):
    for index, _, start, shape in real.trips:
        ids = real.patterns[index][2]
        assert len(shape) == 2 * len(ids) - 3
        assert shape == sorted(shape) and shape[-1] > 0 <= start and start + shape[-1] < rail._NEVER
    assert len(real.trips) < 1 << 15 and len(real.stations) < 1 << 11
    assert rail.day_kind(date(2027, 2, 9)) == 4
