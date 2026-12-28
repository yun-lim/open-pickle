"""전철과 기차 시각표로 길을 찾는다. directions 의 대중교통(transit)과 train_times 가 쓴다.

- 서버에 든 시각표(rail_times.json.gz)만 읽는다. 밖으로 요청하지 않고 키도 없다.
  전철은 공공데이터포털의 '이용허락범위 제한 없음' 자료이고, 기차는 코레일 시각표를 옮긴
  GTFS(CC BY 4.0, Mikołaj Kuranowski)다. 기차 요금은 코레일 운임표에서 옮겼다. 만드는 법은
  scripts/build_rail.py 에 있다.
- 버스와, 시각표를 구하지 못한 노선(GTX-A, 에버라인, 대경선, 양산선)은 없다. 가까이에 그런 역이 있으면 알린다.
- 기준일이 1년 넘었거나 그 뒤에 시각표가 바뀐 노선이 든 길은 걸리는 시간과 갈아타는 곳만 어림으로 답한다.
  열차마다의 출발 시각과 막차는 틀릴 수 있어 결과에 넣지 않는다.
- 갈아타며 가장 이른 열차를 차례로 타는 방법(Connection Scan)으로 찾는다. 시각은 운행일 0시부터
  센 30초 단위이고, 자정을 넘긴 열차는 24시부터 이어 센다.
- 도착 시각을 정해 물으면 시간을 거꾸로 놓고 같은 방법으로 찾는다. 막차도 이렇게 찾는다.
"""
from __future__ import annotations

import gzip
import heapq
import json
import math
import re
from array import array
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any

DATA = Path(__file__).with_name("rail_times.json.gz")
TRAIN_SOURCE = (
    "기차: 코레일 시각표(Mikołaj Kuranowski 의 GTFS, https://mkuran.pl/gtfs/ , "
    "CC BY 4.0 https://creativecommons.org/licenses/by/4.0/deed.ko , 필요한 것만 골라 형식을 바꿈)와 코레일 운임표"
)
SOURCE = f"전철: 서울교통공사, 인천교통공사, 국가철도공단 시각표(공공데이터포털). {TRAIN_SOURCE}"
# 월력요항의 공휴일(일요일은 뺌). 전철은 이날 일요일·공휴일 시각표로 다닌다.
HOLIDAYS = frozenset(
    "2026-12-25 2027-01-01 2027-02-06 2027-02-08 2027-02-09 2027-03-01 2027-05-01 2027-05-03 "
    "2027-05-05 2027-05-13 2027-07-17 2027-07-19 2027-08-16 2027-09-14 2027-09-15 2027-09-16 "
    "2027-10-04 2027-10-09 2027-10-11 2027-12-25 2027-12-27".split()
)
HOLIDAYS_UNTIL = date(2027, 12, 31)
# HOLIDAYS 는 일요일과 겹친 공휴일을 뺀다. 전철은 어차피 일요일 시각표지만 기차는 다를 수 있다.
SUNDAY_HOLIDAYS = frozenset("2027-02-07 2027-06-06 2027-08-15 2027-10-03".split())
FEASTS = {date(2027, 2, 7): "설", date(2027, 9, 15): "추석"}
AROUND_FEAST = timedelta(days=3)

TRAIN = "기차"
_WEEKDAY, _SATURDAY, _HOLIDAY = 1, 2, 4
_NEVER = 1 << 13
_DAY = 2880  # 하루를 30초로 센 값
_NEW_DAY_HOUR = 3  # 이보다 이르면 전날 운행의 막차로 본다
MAX_RIDES = 5
RIDE_COST = 12  # 한 번 더 갈아타려면 6분은 빨라야 권한다
LATER = 50  # 가장 빠른 길보다 25분 넘게 늦는 길은 보이지 않는다
_CHANGE, _TRAIN_CHANGE = 2, 20
MAX_WALK_M = 1_500
WALK_M_PER_HALF_MINUTE = 27.0  # 직선거리 기준. 길이 굽은 것을 더해 시속 약 4.2km
AT_STATION_M = 400
TRAIN_FROM_M = 50_000
# 시각표가 없는 빠른 노선이 다니는 구간. GTX-A 는 서울~수서가 이어지지 않아 둘로 나뉜다.
_FAST_SECTIONS = {
    "GTX-A": (("운정중앙", "킨텍스", "대곡", "연신내", "서울"), ("수서", "성남", "구성", "동탄")),
    "공항철도 직통열차": (("서울", "인천공항1터미널", "인천공항2터미널"),),
}
_OLD_AFTER = timedelta(days=365)
_SURE_WITHIN = timedelta(minutes=5)
# 급행이 하루 내내 자주 다니는 노선. 시각표가 오래돼도 급행을 타는 것으로 셈한다.
_FAST_ALL_DAY = frozenset({"9호선"})
SOON_MINUTES = 60
# 역 사이 직선거리를 서울교통공사 역간거리와 맞춘 값과, 노선마다 다른 만큼의 폭.
_TRACK, _TRACK_SPREAD = 1.042, 0.02

Spot = tuple[float, float]


def meters(a: Spot, b: Spot) -> float:
    across = math.radians(b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    return 6_371_000 * math.hypot(math.radians(b[0] - a[0]), across)


def station_name(text: str) -> str:
    """'서울특별시 중구 서울역' → '서울'. 역을 가리키는 말이 아니면 빈 글자."""
    words = re.sub(r"\d+번 ?출구|\d+호선", " ", re.sub(r"\(.*?\)", "", text)).split()
    return words[-1][:-1] if words and len(words[-1]) > 1 and words[-1].endswith("역") else ""


def day_kind(day: date) -> int:
    if day.weekday() == 6 or day.isoformat() in HOLIDAYS:
        return _HOLIDAY
    return _SATURDAY if day.weekday() == 5 else _WEEKDAY


@dataclass(frozen=True)
class Ride:
    line: str
    fast: bool
    toward: str  # 다음 역
    last: str  # 이 열차의 끝 역. 순환해서 끝이 없으면 빈 글자
    start: str
    end: str
    leaves: datetime
    arrives: datetime
    stops: int
    walk_before: int  # 앞 열차에서 내려 이 열차를 탈 때까지 걷는 분
    fare: int | None = None  # 기차의 어른 일반실 요금

    @property
    def is_train(self) -> bool:
        return self.line not in _times().dates

    @property
    def way(self) -> str:
        if self.is_train or self.toward == self.last:
            return f"{self.last}행"
        return f"{self.toward} 방면" + (f"({self.last}행)" if self.last else "")


@dataclass(frozen=True)
class Trip:
    leaves: datetime
    arrives: datetime
    walk_first: int
    walk_last: int
    rides: tuple[Ride, ...]

    @property
    def minutes(self) -> int:
        """걸리는 시간. 시각표가 오래되면 갈아타며 기다릴 시간도 알 수 없어 타고 걷는 시간만 더한다."""
        if not self.old_lines:
            return round((self.arrives - self.leaves).total_seconds() / 60)
        aboard = sum((ride.arrives - ride.leaves).total_seconds() for ride in self.rides)
        walks = self.walk_first + self.walk_last + sum(ride.walk_before for ride in self.rides)
        return math.ceil(aboard / 60) + walks

    @property
    def transfers(self) -> int:
        return len(self.rides) - 1

    @property
    def old_lines(self) -> list[str]:
        """시각표를 믿을 수 없는 노선. 있으면 이 길의 시각은 답에 넣지 않는다."""
        lines = {TRAIN if ride.is_train else ride.line for ride in self.rides}
        return _times().old_lines(lines, self.leaves.date())


@dataclass(frozen=True)
class Train:
    """두 역을 한 번에 가는 기차 한 대."""

    kind: str
    number: str
    start: str
    end: str
    leaves: datetime
    arrives: datetime
    fare: int | None  # 어른 일반실 요금. 운임표에 없으면 None
    first: str  # 이 기차가 처음 떠나는 역과 마지막에 닿는 역
    last: str

    @property
    def minutes(self) -> int:
        return round((self.arrives - self.leaves).total_seconds() / 60)


@dataclass(frozen=True)
class _Way:
    """링크 순서로 적은 길. 거꾸로 찾은 길도 앞에서부터 적는다."""

    leaves: int
    arrives: int
    # 탄 열차, 내린 열차(순환선에서 이어지면 다름), 탄 역, 내린 역, 출발, 도착, 걷기
    rides: tuple[tuple[int, int, int, int, int, int, int], ...]


class RailTimes:
    def __init__(self, path: Path = DATA) -> None:
        data = json.loads(gzip.decompress(path.read_bytes()))
        self.dates: dict[str, str] = data["dates"]
        self.changed: dict[str, str] = data["changed"]
        self.missing: list[list[Any]] = data["missing"]
        self.stations: list[list[Any]] = data["stations"]
        self.services: dict[str, dict[str, Any]] = data["services"]
        self.patterns: list[list[Any]] = data["patterns"]
        self._tracks: list[list[int]] = data["tracks"]
        # (노선 순번, 운행일 종류, 첫 역 출발, 역별 도착·출발)
        self.trips: list[tuple[int, int, int, list[int]]] = [
            (index, service, start, shape)
            for index, pattern in enumerate(self.patterns)
            for shape, runs in pattern[3]
            for service, start, *_ in runs
        ]
        # 기차의 순번과 열차 번호
        numbers = (run[2:] for pattern in self.patterns for _, runs in pattern[3] for run in runs)
        found = {trip: number[0] for trip, number in enumerate(numbers) if number}
        self._numbers = dict(sorted(found.items(), key=lambda one: int(one[1])))
        # 기차 요금은 길마다 달라 노선마다 맞는 표를 따로 본다.
        self.fare_dates: dict[str, str] = data["fares"]["dates"]
        self._fare_tables = [{(a, b): won for a, b, won in table} for table in data["fares"]["tables"]]
        self._fare_of: dict[int, int] = dict(data["fares"]["of"])
        # 순환선에서 번호만 바뀌어 이어 달리는 다음 열차와 앞 열차
        self._after: dict[int, int] = dict(data["joins"])
        self._before = {after: before for before, after in self._after.items()}
        self.trains_until = max(rule["to"] for rule in self.services.values())
        self._walks = self._make_walks(data["walks"])

    def spot(self, station: int) -> Spot:
        return self.stations[station][2], self.stations[station][3]

    def is_train_stop(self, station: int) -> bool:
        return self.stations[station][1] == TRAIN

    def _make_walks(self, known: list[list[int]]) -> list[dict[int, int]]:
        """역마다 갈아탈 수 있는 역과 걸리는 시간. 기차를 타러 갈 때는 여유를 더 둔다."""
        took = {(a, b): seconds for a, b, seconds in known}
        walks: list[dict[int, int]] = [
            {index: _TRAIN_CHANGE if self.is_train_stop(index) else _CHANGE}
            for index in range(len(self.stations))
        ]
        order = sorted(range(len(self.stations)), key=lambda index: self.spot(index)[0])
        for place, a in enumerate(order):
            for b in order[place + 1:]:
                if self.spot(b)[0] - self.spot(a)[0] > 0.0055:
                    break
                same = self.stations[a][0] == self.stations[b][0]
                apart = meters(self.spot(a), self.spot(b))
                if apart > (600 if same else 300):
                    continue
                seconds = took.get((min(a, b), max(a, b)))
                # 표에 없는 환승은 승강장까지 오르내리는 2분을 더한다.
                half = math.ceil(seconds / 30) if seconds else 4 + round(apart / WALK_M_PER_HALF_MINUTE)
                for start, end in ((a, b), (b, a)):
                    walks[start][end] = half + _CHANGE + (16 if self.is_train_stop(end) else 0)
        return walks

    @cached_property
    def _walks_back(self) -> list[dict[int, int]]:
        back: list[dict[int, int]] = [{} for _ in self._walks]
        for start, ends in enumerate(self._walks):
            for end, half in ends.items():
                back[end][start] = half
        return back

    def old_lines(self, lines: Iterable[str], day: date) -> list[str]:
        """기준일이 1년 넘었거나 그 뒤에 시각표가 바뀐 노선."""
        return sorted(
            line for line in lines
            if self.dates[line] < (day - _OLD_AFTER).isoformat()
            or self.dates[line] < self.changed.get(line, "") <= day.isoformat()
        )

    def _running(self, day: date, trains: bool) -> frozenset[int]:
        """그날 다니는 운행일 종류. 전철은 비트가 겹치면 다닌다."""
        kind = day_kind(day)
        running = {mask for mask in range(1, 8) if mask & kind}
        if trains:
            text = f"{day:%Y%m%d}"
            for key, rule in self.services.items():
                usual = rule["from"] <= text <= rule["to"] and rule["days"][day.weekday()] == "1"
                if text in rule["add"] or (usual and text not in rule["drop"]):
                    running.add(int(key))
        return frozenset(running)

    @lru_cache(maxsize=8)  # noqa: B019 - 하나뿐인 객체다
    def _links(self, running: frozenset[int], old: frozenset[str], back: bool, sure: bool = False) -> array:
        """역에서 다음 역까지 한 칸씩. 먼저 떠나는 순서로 하나의 정수에 담아 메모리를 아낀다.

        sure 면 시각표가 오래된 노선은 모두 뺀다.
        """
        links = []
        for number, (index, service, start, shape) in enumerate(self.trips):
            if service not in running:
                continue
            line, fast, ids, _ = self.patterns[index]
            # 오래된 시각표의 드문 급행은 지금도 그 무렵에 다니는지 몰라 걸리는 시간을 셈할 때 뺀다.
            if line in old and (sure or fast and line not in _FAST_ALL_DAY):
                continue
            leaves = start
            for place in range(len(ids) - 1):
                arrives = start + shape[2 * place]
                a, b, first, last = ids[place], ids[place + 1], leaves, arrives
                if back:
                    a, b, first, last = b, a, _NEVER - arrives, _NEVER - leaves
                links.append(first << 50 | last << 37 | number << 22 | a << 11 | b)
                if 2 * place + 1 < len(shape):
                    leaves = start + shape[2 * place + 1]
        links.sort()
        return array("q", links)

    def _scan(
        self, links: array, starts: dict[int, int], ends: dict[int, int], back: bool, most: int
    ) -> dict[int, _Way]:
        """starts 는 그 역에서 탈 수 있는 시각, ends 는 내려서 걷는 시간. 탄 횟수마다 가장 이른 길."""
        walks = self._walks_back if back else self._walks
        same_train = self._after if back else self._before
        size = len(self.stations)
        ready = [[_NEVER] * size for _ in range(most + 1)]
        # 내린 자리: 탄 링크, 내린 링크. 탈 준비가 된 자리: 어디서 내려 걸어왔는지.
        got_off: list[dict[int, tuple[int, int, int]]] = [{} for _ in range(most + 1)]
        came: list[dict[int, int]] = [{} for _ in range(most + 1)]
        aboard: list[dict[int, int]] = [{} for _ in range(most)]
        best: dict[int, tuple[int, int]] = {}
        limit = _NEVER
        for station, time in starts.items():
            ready[0][station] = time
        for place in range(bisect_left(links, min(starts.values()) << 50), len(links)):
            link = links[place]
            leaves = link >> 50
            if leaves > limit:
                break
            number, a, b = link >> 22 & 0x7FFF, link >> 11 & 0x7FF, link & 0x7FF
            arrives = link >> 37 & 0x1FFF
            for rides in range(most):
                on = aboard[rides].get(number)
                if on is None:
                    on = aboard[rides].get(same_train.get(number, -1))
                    if on is None:
                        if ready[rides][a] > leaves:
                            continue
                        on = place
                    aboard[rides][number] = on
                known = got_off[rides + 1].get(b)
                if known is not None and known[0] <= arrives:
                    continue
                got_off[rides + 1][b] = (arrives, on, place)
                for other, walk in walks[b].items():
                    if arrives + walk < ready[rides + 1][other]:
                        ready[rides + 1][other] = arrives + walk
                        came[rides + 1][other] = b
                if b in ends:
                    done = arrives + ends[b]
                    if rides + 1 not in best or done < best[rides + 1][0]:
                        best[rides + 1] = (done, b)
                        limit = min(limit, done + LATER)
        return {
            rides: self._trace(links, starts, done, end, rides, got_off, came, back)
            for rides, (done, end) in best.items()
        }

    def _trace(self, links, starts, done, end, rides, got_off, came, back) -> _Way:
        found = []
        station = end
        for count in range(rides, 0, -1):
            _, on, off = got_off[count][station]
            first, last = links[on], links[off]
            board = first >> 11 & 0x7FF
            before = came[count - 1].get(board) if count > 1 else None
            found.append((
                first >> 22 & 0x7FFF, last >> 22 & 0x7FFF, board, station,
                first >> 50, last >> 37 & 0x1FFF, before,
            ))
            station = before if before is not None else board
        found.reverse()
        start = starts[found[0][2]]
        if not back:
            rows = [
                (on, off, a, b, leaves, arrives, self._walks[before][a] if before is not None else 0)
                for on, off, a, b, leaves, arrives, before in found
            ]
            return _Way(start, done, tuple(rows))
        rows = []
        for index in range(len(found) - 1, -1, -1):
            off, on, a, b, leaves, arrives, _ = found[index]
            # 거꾸로 찾았으니 앞뒤와 시각을 되돌린다.
            walk = self._walks[found[index + 1][2]][b] if index + 1 < len(found) else 0
            rows.append((on, off, b, a, _NEVER - arrives, _NEVER - leaves, walk))
        return _Way(_NEVER - done, _NEVER - start, tuple(rows))

    def near(self, spot: Spot, name: str, *, trains: bool) -> dict[int, int]:
        """걸어갈 수 있는 역과 걷는 시간. 역 이름을 말했으면 그 역에서만 탄다."""
        found = {
            index: apart
            for index in range(len(self.stations))
            if (trains or not self.is_train_stop(index))
            and (apart := meters(spot, self.spot(index))) <= MAX_WALK_M
        }
        named = {index: apart for index, apart in found.items() if self.stations[index][0] == name}
        if named:
            closest = min(named.values())
            return {
                index: 0 if apart <= max(AT_STATION_M, closest) else round(apart / WALK_M_PER_HALF_MINUTE)
                for index, apart in named.items()
            }
        return {index: round(apart / WALK_M_PER_HALF_MINUTE) for index, apart in found.items()}

    def closest(self, spot: Spot) -> tuple[str, str, int]:
        index = min(range(len(self.stations)), key=lambda one: meters(spot, self.spot(one)))
        return self.stations[index][0], self.stations[index][1], round(meters(spot, self.spot(index)))

    def train_fare(self, pattern: int, start: int, end: int) -> int | None:
        """그 기차의 어른 일반실 요금. 같은 두 역도 도는 길에 따라 다르다."""
        if pattern not in self._fare_of:
            return None
        table = self._fare_tables[self._fare_of[pattern]]
        return table.get((start, end)) or table.get((end, start))

    def train_stops(self, starts: list[int], ends: list[int]) -> dict[int, tuple[int, int]]:
        """두 곳을 한 번에 가는 기차 노선마다 타고 내리는 자리. 여러 역에 서면 앞에 적힌 역을 고른다."""
        found = {}
        for index in {self.trips[trip][0] for trip in self._numbers}:
            ids = self.patterns[index][2]
            place = next((
                (ids.index(a), ids.index(b, ids.index(a) + 1))
                for a in starts if a in ids for b in ends if b in ids[ids.index(a) + 1:]
            ), None)
            if place is not None:
                found[index] = place
        return found

    def trains(self, stops: dict[int, tuple[int, int]], day: date) -> list[Train]:
        """그 운행일에 다니는 기차. stops 는 train_stops 가 찾은 것."""
        midnight = datetime.combine(day, datetime.min.time())
        running = self._running(day, trains=True)
        found: dict[tuple[int, ...], Train] = {}
        for trip, number in self._numbers.items():
            index, service, start, shape = self.trips[trip]
            if index not in stops or service not in running:
                continue
            kind, _, ids, _ = self.patterns[index]
            on, off = stops[index]
            # 표에 적힌 대로 30초는 버린다.
            leaves = (start + (shape[2 * on - 1] if on else 0)) // 2
            arrives = (start + shape[2 * off - 2]) // 2
            name = [self.stations[one][0] for one in (ids[on], ids[off], ids[0], ids[-1])]
            train = Train(
                kind, number, name[0], name[1], midnight + timedelta(minutes=leaves),
                midnight + timedelta(minutes=arrives), self.train_fare(index, ids[on], ids[off]),
                name[2], name[3],
            )
            # 두 대를 이어 달리는 열차는 번호가 둘(45와 9045)이다. 번호 순서로 들어 있어 작은 것이 먼저 나온다.
            found.setdefault((ids[on], ids[off], leaves, arrives), train)
        return sorted(found.values(), key=lambda train: (train.leaves, train.arrives))

    def not_counted(self, origin: Spot, destination: Spot) -> list[str]:
        """시각표가 없어 셈하지 못했지만 이 길에 쓸 만한 노선."""
        found = {
            f"{line} {name}역"
            for line, name, lat, lon in self.missing
            if line not in _FAST_SECTIONS
            and min(meters(spot, (lat, lon)) for spot in (origin, destination)) <= MAX_WALK_M
        }
        spots = {(line, name): (lat, lon) for line, name, lat, lon in self.missing}
        for line, sections in _FAST_SECTIONS.items():
            for section in sections:
                on, off = (
                    min(section, key=lambda name: meters(spot, spots[line, name]))
                    for spot in (origin, destination)
                )
                # 타러 가는 길과 내려서 가는 길이 전체의 반쯤이면 그 노선을 타는 편이 빠를 수 있다.
                rest = meters(origin, spots[line, on]) + meters(spots[line, off], destination)
                if on != off and rest <= 0.55 * meters(origin, destination):
                    found.add(f"{line}({on}~{off})")
        return sorted(found)

    def search(
        self, origin: dict[int, int], target: dict[int, int], moment: datetime, *,
        arrive: bool, trains: bool, most: int = MAX_RIDES, sure: bool = False,
    ) -> list[Trip]:
        """moment 에 떠나거나(arrive=False) 그때까지 닿는(arrive=True) 길. 권하는 길이 먼저다."""
        day = moment.date()
        if moment.hour < _NEW_DAY_HOUR:
            day -= timedelta(days=1)
        midnight = datetime.combine(day, datetime.min.time())
        time = int((moment - midnight).total_seconds() // 30)
        running = self._running(day, trains)
        old = frozenset(self.old_lines(self.dates, day))

        def run(way_time: int, back: bool, rides: int) -> dict[int, _Way]:
            starts, ends = (target, origin) if back else (origin, target)
            begin = _NEVER - way_time if back else way_time
            return self._scan(
                self._links(running, old, back, sure),
                {station: begin + walk for station, walk in starts.items()},
                ends, back, rides,
            )

        found = run(time, arrive, most)
        ways = []
        for rides, way in found.items():
            # 도착이 같으면 늦게 나서고, 출발이 같으면 일찍 닿는 길로 고친다.
            again = run(way.leaves if arrive else way.arrives, not arrive, rides)
            fits = [
                one for one in again.values()
                if (one.arrives <= time if arrive else one.leaves >= time)
            ]
            ways.append(min(
                fits, default=way,
                key=lambda one: one.arrives - one.leaves + RIDE_COST * len(one.rides),
            ))

        def cost(way: _Way) -> int:
            wait = time - way.leaves if arrive else way.arrives - time
            return wait + RIDE_COST * len(way.rides)

        ways.sort(key=cost)
        kept: list[_Way] = []
        for way in ways:
            late = (time - way.leaves) if arrive else way.arrives
            if any(
                len(way.rides) >= len(other.rides)
                and late >= ((time - other.leaves) if arrive else other.arrives)
                for other in kept
            ):
                continue
            kept.append(way)
        return [self._trip(way, midnight, origin, target) for way in kept[:3]]

    def last(
        self, origin: dict[int, int], target: dict[int, int], day: date, *,
        trains: bool, most: int, sure: bool = False,
    ) -> Trip | None:
        """그 운행일에 끝까지 갈 수 있는 마지막 출발. sure 면 시각표가 오래된 노선은 타지 않는다."""
        end = datetime.combine(day, datetime.min.time()) + timedelta(days=1, hours=2, minutes=59)
        found = self.search(origin, target, end, arrive=True, trains=trains, most=most, sure=sure)
        return max(found, key=lambda trip: trip.leaves, default=None)

    def _trip(self, way: _Way, midnight: datetime, origin, target) -> Trip:
        def at(time: int) -> datetime:
            return midnight + timedelta(seconds=30 * time)

        rides = []
        for on, off, a, b, leaves, arrives, walk in way.rides:
            index = self.trips[on][0]
            line, fast, ids, _ = self.patterns[index]
            board, passed = self._passed(on, off, a, b, leaves, arrives)
            rides.append(Ride(
                line, bool(fast), self.stations[ids[board + 1]][0],
                "" if on in self._after else self.stations[ids[-1]][0], self.stations[a][0],
                self.stations[b][0], at(leaves), at(arrives), passed, math.ceil(walk / 2),
                self.train_fare(index, a, b),
            ))
        first, last = way.rides[0], way.rides[-1]
        walk_first, walk_last = origin[first[2]], target[last[3]]
        # 분으로 보이므로 나서는 시각은 내리고 닿는 시각은 올린다.
        return Trip(
            at((first[4] - walk_first) // 2 * 2), at((last[5] + walk_last + 1) // 2 * 2),
            math.ceil(walk_first / 2), math.ceil(walk_last / 2), tuple(rides),
        )

    def _passed(self, on: int, off: int, a: int, b: int, leaves: int, arrives: int) -> tuple[int, int]:
        """탄 자리와 지나는 역의 수. 순환선은 같은 역에 두 번 서므로 시각으로 자리를 찾는다."""
        index, _, start, shape = self.trips[on]
        ids = self.patterns[index][2]
        times = [0, *shape[1::2]]
        board = next(place for place, time in enumerate(times) if ids[place] == a and start + time == leaves)
        passed = -board
        while on != off:
            passed += len(ids) - 1
            on = self._after[on]
            index, _, start, shape = self.trips[on]
            ids = self.patterns[index][2]
        return board, passed + next(
            place for place, time in enumerate(shape[::2], 1)
            if ids[place] == b and start + time == arrives
        )

    @cached_property
    def _next_to(self) -> dict[int, list[tuple[int, int]]]:
        next_to: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for a, b, apart in self._tracks:
            next_to[a].append((b, apart))
            next_to[b].append((a, apart))
        for a, ends in enumerate(self._walks):
            next_to[a] += [(b, 0) for b in ends if b != a]
        return next_to

    def track_km(self, start: str, end: str) -> float | None:
        """두 역 사이의 가장 짧은 선로 거리."""
        todo = [
            (0, index) for index, station in enumerate(self.stations)
            if f"{station[1]} {station[0]}" == start
        ]
        done: set[int] = set()
        while todo:
            apart, station = heapq.heappop(todo)
            if station in done:
                continue
            done.add(station)
            if f"{self.stations[station][1]} {self.stations[station][0]}" == end:
                return apart / 1000 * _TRACK
            for other, more in self._next_to[station]:
                if other not in done and not self.is_train_stop(other):
                    heapq.heappush(todo, (apart + more, other))
        return None


@lru_cache(maxsize=1)
def _times() -> RailTimes:
    return RailTimes()


# 수도권 요금을 다르게 셈하는 구간.
_FAR_SOUTH = frozenset("평택 성환 직산 두정 천안 봉명 쌍용 아산 탕정 배방 온양온천 신창".split())
_FAR_EAST = frozenset("가평 굴봉산 백양리 강촌 김유정 남춘천 춘천".split())
_AIRPORT = frozenset("영종 운서 공항화물청사 인천공항1터미널 인천공항2터미널".split())
_EXTRA_FARE = ("신분당선", "의정부경전철")
_OTHER_CITIES = ("부산", "대구", "대전", "광주", "동해선")


def _capital_fare(km: float) -> int:
    """기본 1,550원(10km), 50km 까지 5km 마다, 그 뒤 8km 마다 100원. 2025-06-28 부터의 어른 교통카드."""
    near = math.ceil(max(0.0, min(km, 50) - 10) / 5)
    far = math.ceil(max(0.0, km - 50) / 8)
    return 1_550 + 100 * (near + far)


def fare_text(rides: Iterable[Ride]) -> str:
    """어른 교통카드 요금과 기차의 일반실 요금. 표나 거리로 셈할 수 없으면 모른다고 적는다."""
    rides = tuple(rides)
    lines = {ride.line for ride in rides}
    places = {place for ride in rides for place in (ride.start, ride.end)}
    unknown = "미확인 (이 길의 요금은 셈하지 못함)"
    if trains := [ride for ride in rides if ride.is_train]:
        if any(ride.fare is None for ride in trains):
            return "미확인 (기차 요금은 코레일에서 확인)"
        text = f"기차 {sum(ride.fare for ride in trains):,}원 (어른 일반실)"
        return text + (" + 전철 별도 요금" if len(trains) < len(rides) else "")
    km = _times().track_km(
        f"{rides[0].line} {rides[0].start}", f"{rides[-1].line} {rides[-1].end}"
    )
    if km is None:
        return unknown
    low, high = km * (1 - _TRACK_SPREAD), km * (1 + _TRACK_SPREAD)
    if any(line.startswith(_OTHER_CITIES) for line in lines):
        cities = {line.split()[0] for line in lines}
        if cities == {"대구"}:
            return "1,500원 (어른 교통카드)"
        table = {"부산": (1_600, 1_800), "대전": (1_550, 1_650)}
        if len(cities) != 1 or (city := cities.pop()) not in table:
            return unknown
        fares = {table[city][length > 10] for length in (low, high)}
    elif places & (_FAR_SOUTH | _FAR_EAST) or ("공항철도" in lines and places & _AIRPORT):
        return unknown
    else:
        fares = {_capital_fare(length) for length in (low, high)}
    text = "~".join(f"{fare:,}" for fare in sorted(fares)) + "원쯤 (어른 교통카드, 역 사이 거리로 셈함)"
    extra = [line for line in _EXTRA_FARE if line in lines]
    return text + (f" + {extra[0]} 별도 요금" if extra else "")


def _span(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    return " ".join(part for part in (f"{hours}시간" * bool(hours), f"{rest}분" * bool(rest)) if part) or "0분"


def _josa(word: str, closed: str, open_: str) -> str:
    """끝 글자에 받침이 있으면 closed 를, 없으면 open_ 을 붙인다."""
    return word + (closed if (ord(word[-1]) - ord("가")) % 28 else open_)


def _steps(trip: Trip, origin: str, destination: str, *, exact: bool) -> list[str]:
    """길을 한 줄씩. exact 가 아니면 열차마다의 시각은 적지 않는다."""
    rides = trip.rides
    steps = [f"{origin}에서 {rides[0].start}역까지 걸어서 {trip.walk_first}분"] if trip.walk_first else []
    for before, ride in zip((None, *rides), rides, strict=False):
        if before is not None:
            wait = round((ride.leaves - before.arrives).total_seconds() / 60)
            there = "" if ride.start == before.end else f" ({ride.start}역으로 걸어감)"
            steps.append(f"{before.end}역에서 갈아타기{f' {wait}분' * exact}{there}")
        train = f"{ride.start}역 {ride.line}{' 급행' * ride.fast} {ride.way}"
        if exact:
            steps.append(
                f"{ride.leaves:%H:%M} {train} → {ride.arrives:%H:%M} {ride.end}역 ({ride.stops}개 역)"
            )
        else:
            took = round((ride.arrives - ride.leaves).total_seconds() / 60)
            steps.append(f"{train} → {ride.end}역 ({ride.stops}개 역, {took}분쯤)")
    if trip.walk_last:
        steps.append(f"{rides[-1].end}역에서 {destination}까지 걸어서 {trip.walk_last}분")
    return steps


def _route(trip: Trip, origin: str, destination: str) -> dict[str, Any]:
    old = trip.old_lines
    times = {
        "leave": f"{trip.leaves:%Y-%m-%d %H:%M}",
        "arrive": f"{trip.arrives:%Y-%m-%d %H:%M}",
    }
    return {
        **({"estimate": f"{', '.join(old)} 시각표가 오래돼 어림한 값"} if old else times),
        "duration_minutes": trip.minutes,
        "transfers": trip.transfers,
        "fare": fare_text(trip.rides),
        "steps": _steps(trip, origin, destination, exact=not old),
    }


def _service_day(moment: datetime) -> date:
    return moment.date() - timedelta(days=moment.hour < _NEW_DAY_HOUR)


def holiday_note(*days: date) -> str:
    """공휴일이나 명절 앞뒤의 날이 있으면 먼저 전할 말. 이런 날 다니는 기차는 시각표마다 다르게 적혀 있다."""
    parts = []
    for day in sorted(set(days)):
        feast = next((middle for middle in FEASTS if abs(day - middle) <= AROUND_FEAST), None)
        if feast is not None:
            # 명절의 날짜를 잘못 알고 다른 날을 물었을 수 있어 그 날짜도 적는다.
            when = f"({feast.month}월 {feast.day}일)" * (day != feast)
            parts.append(f"{day.month}월 {day.day}일은 {FEASTS[feast]}{when} 연휴 무렵")
        elif day.isoformat() in HOLIDAYS | SUNDAY_HOLIDAYS:
            parts.append(f"{day.month}월 {day.day}일은 공휴일")
    return f"{', '.join(parts)}이라 다니는 기차가 다를 수 있으니 예매에서 확인해야 합니다" if parts else ""


def plan(
    origin: Spot, destination: Spot, origin_name: str, destination_name: str, *,
    origin_station: str, destination_station: str,
    leave: datetime | None, by: datetime | None, now: datetime,
) -> dict[str, Any]:
    """전철과 기차로 가는 길. 셈하지 못하면 supported=False 와 이유(reason)."""
    times = _times()
    apart = meters(origin, destination)
    on_foot = round(apart / WALK_M_PER_HALF_MINUTE / 2)
    if on_foot <= 5 or (origin_station and origin_station == destination_station and apart <= MAX_WALK_M):
        return {"supported": False, "reason": (
            f"출발지와 도착지가 같은 역이거나 걸어서 {on_foot}분쯤인 가까운 곳이라 전철로 갈 길이 없습니다."
        )}
    for spot, role in ((origin, "출발지"), (destination, "도착지")):
        name, line, away = times.closest(spot)
        if away > MAX_WALK_M:
            return {"supported": False, "reason": (
                f"{role}에서 걸어갈 만한 거리(1.5km)에 시각표를 가진 역이 없습니다. 가장 가까운 역은 "
                f"{name}역({line})으로 직선거리 {away / 1000:.1f}km 입니다."
            )}
    begin = leave or (None if by else now.replace(second=0, microsecond=0))
    far = apart >= TRAIN_FROM_M
    no_trains = ""
    if far and f"{_service_day(begin or by):%Y%m%d}" > times.trains_until:
        until = datetime.strptime(times.trains_until, "%Y%m%d")
        no_trains = f"기차 시각표가 {until:%Y-%m-%d} 까지뿐이라 기차는 빼고 셈함"

    def find(moment: datetime, arrive: bool, sure: bool = False) -> list[Trip]:
        found: list[Trip] = []
        for trains in (True, False) if far else (False,):
            starts = times.near(origin, origin_station, trains=trains)
            ends = times.near(destination, destination_station, trains=trains)
            if starts and ends:
                trips = times.search(starts, ends, moment, arrive=arrive, trains=trains, sure=sure)
                found += [trip for trip in trips[: 2 if far else 3] if trip not in found]
        return found

    trips = find(begin or by, begin is None)
    missed = False
    if not trips and begin is not None:
        next_day = _service_day(begin) + timedelta(days=1)
        trips = find(datetime.combine(next_day, datetime.min.time().replace(hour=_NEW_DAY_HOUR)), False)
        missed = bool(trips)
    asked_day = _service_day(begin or by)
    if not trips:
        days = [asked_day, *([next_day] if begin is not None else [])]
        note = no_trains or (holiday_note(*days) if far else "")
        return {"supported": False, "reason": (
            "그 시각에 전철과 기차로 이어지는 길을 시각표에서 찾지 못했습니다." + f" {note}." * bool(note)
        )}

    if trips[0].old_lines and not missed:
        # 시각표가 맞는 길이 비슷하게 닿으면 그 길을 먼저 권해 출발 시각과 막차까지 말한다.
        sure = next(iter(find(begin or by, begin is None, sure=True)), None)
        if sure is not None:
            behind = trips[0].leaves - sure.leaves if begin is None else sure.arrives - trips[0].arrives
            behind += timedelta(seconds=30 * RIDE_COST) * (sure.transfers - trips[0].transfers)
            if behind <= _SURE_WITHIN:
                trips = [sure, *(trip for trip in trips if trip != sure)][:3]
    best = trips[0]
    old = best.old_lines
    asked = (begin or by).date()
    ends = (
        times.near(origin, origin_station, trains=far),
        times.near(destination, destination_station, trains=far),
    )

    def clock(moment: datetime) -> str:
        return f"{moment:%H:%M}" if moment.date() == asked else f"{moment:%m-%d %H:%M}"

    if old:
        text = _rough_arrival(best, begin, by, clock)
    elif missed:
        gone = times.last(*ends, _service_day(begin), trains=far, most=MAX_RIDES)
        unsure = gone.old_lines if gone is not None else []
        text = f"{clock(begin)} 에는 막차가 끊김"
        if unsure:
            # 그 노선의 막차가 늦춰졌을 수 있어 끊겼다고 하지 않는다.
            text = (
                f"{clock(begin)} 에는 시각표가 맞는 노선의 막차가 끊김. {_josa(', '.join(unsure), '은', '는')} "
                "시각표가 오래돼 막차를 모르니 역이나 지도에서 확인"
            )
        text += f". 첫차로 가면 {clock(best.leaves)} 출발, {clock(best.arrives)} 도착"
    elif begin is None:
        spare = int((by - best.arrives).total_seconds() // 60)
        text = f"{clock(by)} 까지 가려면 {clock(best.leaves)} 에는 출발. {clock(best.arrives)} 도착, {_span(spare)} 여유"
    else:
        wait = "" if best.leaves == begin else f"{clock(begin)} 뒤 "
        text = f"{wait}{clock(best.leaves)} 에 출발하면 {clock(best.arrives)} 도착"
    if by is not None and begin is not None and not old:
        spare = int((by - best.arrives).total_seconds() // 60)
        if best.arrives <= by:
            text += f", {clock(by)} 까지 {_span(spare)} 여유"
        else:
            text += f", {clock(by)} 보다 {_span(-spare)} 늦음"
            in_time = next(iter(find(by, True)), None)
            if in_time is not None and not in_time.old_lines:
                text += f". 제때 가려면 {clock(in_time.leaves)} 에는 출발"

    lines = {(TRAIN if ride.is_train else ride.line) for trip in trips for ride in trip.rides}
    rough = "쯤(오래된 시각표로 어림, 기다리는 시간은 뺌)" if old else ""
    result: dict[str, Any] = {
        "supported": True,
        "arrival": text,
        "summary": (
            f"{origin_name} → {destination_name} 대중교통 {_span(best.minutes)}{rough}, "
            f"환승 {best.transfers}번, 요금 {fare_text(best.rides)}"
        ),
        "duration_minutes": best.minutes,
        "routes": [_route(trip, origin_name, destination_name) for trip in trips],
        "timetable_dates": ", ".join(
            f"{line} {times.dates[line]}"
            + (f"({times.changed[line]} 에 바뀐 시각표는 없음)" if line in times.changed else "")
            for line in sorted(lines)
        ),
    }
    if old:
        result["estimate"] = (
            f"{', '.join(old)} 시각표가 오래돼 걸리는 시간과 갈아타는 곳만 어림한 값. "
            "열차를 기다리는 시간은 빠져 있고, 열차마다의 출발 시각은 역이나 지도에서 확인"
        )
    day = _service_day(best.leaves)
    most = min(MAX_RIDES, len(best.rides) + 1)
    last = times.last(*ends, day, trains=far, most=most)
    later = ""
    if last is not None and last.old_lines and not old:
        # 권하는 길은 시각표가 맞으니 막차를 모른다고 하지 않고, 확실한 노선만으로 다시 찾는다.
        later = f". {_josa(', '.join(last.old_lines), '을', '를')} 타는 더 늦은 길은 시각표가 오래돼 모름"
        last = times.last(*ends, day, trains=far, most=most, sure=True)
    if last is not None:
        left = int((last.leaves - (begin or best.leaves)).total_seconds() // 60)
        soon = not missed and 0 <= left <= SOON_MINUTES
        if old:
            result["last_departure"] = "막차 무렵일 수 있음. " * soon + (
                f"막차는 모름. {', '.join(old)} 시각표가 오래돼 역이나 지도에서 확인"
            )
        else:
            ride = last.rides[0]
            result["last_departure"] = f"막차가 가까움. {_span(left)} 뒤인 " * soon + (
                f"{clock(last.leaves)} 출발이 마지막 ({ride.start}역 {ride.line} {ride.leaves:%H:%M} 열차){later}"
            )
    if skipped := times.not_counted(origin, destination):
        result["not_counted"] = f"시각표가 없어 빼고 셈한 노선: {', '.join(skipped)}. 타면 더 빠를 수 있음"
    if no_trains:
        result["train_note"] = no_trains
    if on_foot <= best.minutes:
        result["walk_note"] = f"걸어가면 {on_foot}분쯤(직선거리로 어림)이라 더 빠를 수 있음"
    notes = ["이 해의 공휴일은 몰라 요일로만 셈함"] * any(trip.leaves.date() > HOLIDAYS_UNTIL for trip in trips)
    rides = [ride for trip in (*trips, *([last] if last is not None else [])) for ride in trip.rides]
    if far and not no_trains and (missed or any(ride.is_train for ride in rides)):
        # 막차가 끊겼다는 말도 그날이 공휴일이면 틀릴 수 있어, 물은 날과 떠나는 날을 함께 본다.
        notes.insert(0, holiday_note(asked_day, *(_service_day(trip.leaves) for trip in trips)))
    if note := ". ".join(filter(None, notes)):
        return {"supported": True, "holiday_note": note, **result}
    return result


def _rough_arrival(
    trip: Trip, begin: datetime | None, by: datetime | None, clock: Callable[[datetime], str]
) -> str:
    """시각표가 오래된 길의 도착. 걸리는 시간만 더하고 빼며 열차마다의 시각은 쓰지 않는다."""
    travel = timedelta(minutes=trip.minutes)
    asked = begin or by
    wait = trip.leaves - begin if begin else by - trip.arrives
    if wait > timedelta(minutes=30):
        return f"{clock(asked)} 무렵에는 열차가 뜸하거나 끊겼을 수 있음. 걸리는 시간만 어림한 값"
    if begin is None:
        return f"{clock(by)} 까지 가려면 {clock(by - travel)} 쯤보다 일찍 출발. 열차를 기다리는 시간은 더 필요함"
    text = f"{clock(begin)} 에 나서면 {clock(begin + travel)} 쯤 도착. 열차를 기다리는 시간은 넣지 못해 그만큼 더 늦음"
    if by is None:
        return text
    spare = int((by - begin - travel).total_seconds() // 60)
    if spare > 0:
        return f"{text}. {clock(by)} 까지 {_span(spare)} 남지만 기다리는 시간을 빼야 함"
    late = f"{_span(-spare)} 넘게 늦음" if spare else "기다리는 시간만큼 늦음"
    return f"{text}. {clock(by)} 보다 {late}. 제때 가려면 {clock(by - travel)} 쯤보다 일찍 출발"
