"""전철과 기차 시각표(app/tools/rail_times.json.gz)를 만든다. 시각표가 바뀌면 다시 돌린다.

    python scripts/build_rail.py <받은 파일이 있는 폴더>

폴더에 둘 파일과 받는 곳(공공데이터포털 자료는 모두 '이용허락범위 제한 없음'):
- seoul.csv       data.go.kr/data/15098251  서울교통공사 1~9호선 열차운행시각표
- transfer.csv    data.go.kr/data/15044419  서울교통공사 환승역거리 소요시간
- distance.csv    data.go.kr/data/15044418  서울교통공사 역간거리 (요금 거리를 맞춰 볼 때만)
- incheon2-*.csv  data.go.kr/data/15051207~15051210  인천 2호선 (이름 끝은 day 나 off)
- metro.xlsx      data.go.kr/data/15013206  전국도시철도운행정보표준데이터
- stations.xlsx   data.go.kr/data/15013205  전국도시철도역사정보표준데이터
- korail.zip      mkuran.pl/gtfs/korail.zip  코레일 시각표 (CC BY 4.0, Mikołaj Kuranowski)
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import math
import re
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import openpyxl

OUT = Path(__file__).resolve().parents[1] / "app" / "tools" / "rail_times.json.gz"
DAY, SAT, OFF = 1, 2, 4
# 서울교통공사 시각표에 이어진 구간까지 들어 있어 겹치는 노선.
IN_SEOUL_FILE = {"경부선", "경인선", "안산과천선", "일산선", "수도권 도시철도 7호선", "인천지하철 2호선"}
LINES = {
    "경강선": "경강선", "경의중앙선": "경의중앙선", "경춘선": "경춘선", "서해선": "서해선",
    "수인분당선": "수인분당선", "신분당선": "신분당선", "인천국제공항선": "공항철도",
    "수도권 경량도시철도 우이신설선": "우이신설선", "수도권 경량도시철도 신림선": "신림선",
    "김포골드라인": "김포골드라인", "의정부": "의정부경전철", "인천지하철 1호선": "인천 1호선",
    "부산 도시철도 1호선": "부산 1호선", "부산 도시철도 2호선": "부산 2호선",
    "부산 도시철도 3호선": "부산 3호선", "부산 도시철도 4호선": "부산 4호선",
    "부산김해경전철": "부산김해경전철", "동해선": "동해선",
    "대구도시철도 1호선": "대구 1호선", "대구도시철도 2호선": "대구 2호선",
    "대구도시철도 3호선": "대구 3호선", "대전 도시철도 1호선": "대전 1호선",
    "광주1호선": "광주 1호선",
}
# 위도 아래·위, 경도 아래·위
AREAS = {
    "수도권": (36.7, 38.3, 126.3, 127.95),
    "부산": (34.9, 35.7, 128.7, 129.5),
    "대구": (35.7, 36.1, 128.2, 129.0),
    "대전": (36.2, 36.5, 127.2, 127.6),
    "광주": (35.0, 35.3, 126.6, 127.0),
}
# 옛 이름과, 코레일 자료가 세 글자로 줄여 적은 이름.
RENAMED = {
    "당고개": "불암산", "신길온천": "능길", "신길온": "능길", "아시아드": "아시아드경기장",
    "가정중앙": "가정중앙시장", "서부여성": "서부여성회관", "주안국가": "주안국가산단",
    "석바위": "석바위시장", "청라언덕3": "청라언덕", "명덕3": "명덕",
    "신판교": "판교", "신이매": "이매", "경광주": "경기광주", "도예촌": "신둔도예촌",
    "세종릉": "세종대왕릉", "항공대": "한국항공대", "디엠시": "디지털미디어시티",
    "1양원": "양원", "1양정": "양정", "효창공": "효창공원앞", "홍대입": "홍대입구",
    "평내호": "평내호평", "신김포": "김포공항", "부천종": "부천종합운동장", "신소사": "소사",
    "시흥대": "시흥대야", "신신천": "신천", "신신현": "신현", "시흥청": "시흥시청",
    "시흥능": "시흥능곡", "신초지": "초지", "대모산": "대모산입구", "강남구": "강남구청",
    "로데오": "압구정로데오", "매탄권": "매탄권선", "수원시": "수원시청", "신수원": "수원",
    "소래포": "소래포구", "인천논": "인천논현", "남동인": "남동인더스파크", "신인천": "인천",
    "거제해": "거제해맞이", "부교대": "교대", "부산원": "부산원동", "신해운": "신해운대",
    "오시리": "오시리아", "학동증심사": "학동증심사입구", "금남4가": "금남로4가",
    "금남5가": "금남로5가", "양동": "양동시장", "컨벤션": "김대중컨벤션센터",
    "센럴파크": "센트럴파크", "국제금융.부산은행": "국제금융센터.부산은행",
}
DEPOTS = {"옥동기지", "기지사업소"}
# 자료의 기준일. 다른 노선은 파일의 '데이터기준일자'를 쓴다.
SEOUL_DATE, INCHEON2_DATE = "2026-09-01", "2025-06-30"
# 열차 시각이 공개 자료에 없어 넣지 못한 노선. 가까운 곳에서 물으면 빠졌다고 알린다.
NO_TIMES = ("에버라인", "대경선")
# GTX-A 역. 역 정보 파일에 없는 두 곳의 좌표는 OpenStreetMap 에서 찾았다.
GTX_A = {
    "운정중앙": (37.71615, 126.72829), "킨텍스": (37.66499, 126.74752), "대곡": None, "연신내": None, "서울": None,
    "수서": None, "성남": None, "구성": None, "동탄": None,
}


def area_of(line: str) -> str:
    return next((area for area in AREAS if line.startswith(area)), {
        "부산김해경전철": "부산", "동해선": "부산"}.get(line, "수도권"))


def tidy(name: str) -> str:
    name = re.sub(r"\s+", "", str(name))
    name = RENAMED.get(name, name)
    name = re.sub(r"\(.*?\)", "", name).replace("·", ".")
    if name.endswith("역") and len(name) > 2:
        name = name[:-1]
    return RENAMED.get(name, name)


def half_minutes(text: object) -> int | None:
    found = re.fullmatch(r"\s*(\d{1,2}):(\d\d)(?::(\d\d))?\s*", str(text or ""))
    if not found:
        return None
    hour, minute, second = (int(part or 0) for part in found.groups())
    return hour * 120 + minute * 2 + round(second / 30)


def after_midnight(stops: list[list]) -> list[list]:
    """자정을 넘은 시각은 24시부터 이어 센다. 새벽 3시 전에 떠나는 열차는 전날 운행이다."""
    before, shift = None, 0
    for stop in stops:
        for index in (1, 2):
            if stop[index] is None:
                continue
            value = stop[index] + shift
            if before is not None and value < before - 1200:
                shift += 2880
                value += 2880
            stop[index] = value
            before = max(value, before or 0)
    first = next(stop[index] for stop in stops for index in (2, 1) if stop[index] is not None)
    if first < 360:
        for stop in stops:
            stop[1:] = [None if value is None else value + 2880 for value in stop[1:]]
    return stops


def rows_of(path: Path) -> list[list[str]]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp949")
    return list(csv.reader(io.StringIO(text)))


def sheet_of(path: Path):
    book = openpyxl.load_workbook(path, read_only=True)
    rows = book.worksheets[0].iter_rows(values_only=True)
    next(rows)
    for row in rows:
        if any(row):
            yield ["" if value is None else str(value) for value in row]


def seoul_trains(folder: Path):
    trains = defaultdict(list)
    for row in rows_of(folder / "seoul.csv")[1:]:
        _, line, _, name, day, way, fast, code, arrives, leaves, start, end = row[:12]
        trains[(line, day, way, code, fast, start, end)].append(
            [tidy(name), half_minutes(arrives), half_minutes(leaves)]
        )
    days = {"DAY": DAY, "SAT": SAT, "END": OFF}
    for (line, day, _, _, fast, _, _), stops in trains.items():
        # 첫 역의 도착과 끝 역의 출발은 비어 있거나 0시로 적혀 있다.
        for stop in stops:
            if stop[1] == 0 and stop[2] and stop[2] > 60:
                stop[1] = None
            if stop[2] == 0 and stop[1] and stop[1] > 60 and stop[1] < 2820:
                stop[2] = None
        stops.sort(key=lambda stop: stop[2] if stop[2] is not None else stop[1] or 0)
        yield f"{line}호선", days[day], fast == "1", stops


def incheon2_trains(folder: Path):
    for path in sorted(folder.glob("incheon2-*.csv")):
        rows = rows_of(path)
        names = [tidy(name) for name in rows[0][3:]]
        mask = DAY if path.stem.endswith("day") else SAT | OFF
        for row in rows[1:]:
            stops = [
                [name, half_minutes(cell), half_minutes(cell)]
                for name, cell in zip(names, row[3:], strict=False)
                if half_minutes(cell) is not None
            ]
            yield "인천 2호선", mask, False, stops


def tracks_of(patterns, stations) -> list[list[int]]:
    """이웃한 역 사이의 거리. 급행이 건너뛴 구간은 뺀다. 요금은 가장 짧은 길의 거리로 셈한다."""
    next_to = defaultdict(set)
    for line, _, ids in patterns:
        if stations[ids[0]][1] != "기차":
            next_to[line].update(zip(ids, ids[1:], strict=False))
    for line, _, ids in patterns:
        for index in range(len(ids)):
            for later in ids[index + 2:]:
                next_to[line] -= {(ids[index], later), (later, ids[index])}
    pairs = {tuple(sorted(pair)) for found in next_to.values() for pair in found}
    return [
        [a, b, round(meters(stations[a][2:4], stations[b][2:4]))] for a, b in sorted(pairs)
    ]


def day_mask(text: str, has_saturday: bool) -> int:
    if "명절" in text:
        return 0
    mask = DAY if "평일" in text else 0
    if "토" in text or "주말" in text:
        mask |= SAT
    if re.search("휴일|일요일|주말", text):
        mask |= OFF
    if text == "휴일" and not has_saturday:
        mask |= SAT
    return mask


_PACKED = re.compile(r"([A-Z]?\d+)[-+]([^+/,]*)")


def packed(text: str) -> dict[str, str]:
    return dict(_PACKED.findall(text))


def metro_trains(folder: Path, dates: dict[str, str]):
    rows = [row for row in sheet_of(folder / "metro.xlsx") if row[2] in LINES]
    saturday = {row[2] for row in rows if row[6].startswith("토")}
    trains = defaultdict(list)
    for index, row in enumerate(rows):
        code, number, line, start, end, kind, day, places, arrives, leaves = row[:10]
        dates[LINES[line]] = max(dates.get(LINES[line], ""), row[12][:10])
        mask = day_mask(day, line in saturday)
        if not mask:
            continue
        fast = kind != "일반"
        if _PACKED.search(places) and _PACKED.search(leaves):
            names, come, go = packed(places), packed(arrives), packed(leaves)
            trains[(line, mask, fast, code, index)] = [
                [tidy(name), half_minutes(come.get(key)), half_minutes(go.get(key))]
                for key, name in names.items()
            ]
        else:
            trains[(line, mask, fast, code, number, start, end)].append(
                [tidy(places), half_minutes(arrives), half_minutes(leaves)]
            )
    for (line, mask, fast, *_), stops in trains.items():
        yield LINES[line], mask, fast, stops


def clean(stops: list[list], longest: int = 80) -> list[list] | None:
    """한쪽 시각이 없으면 다른 쪽으로 메우고, 순서가 뒤집힌 열차는 버린다."""
    stops = [
        stop for stop in stops
        if (stop[1] is not None or stop[2] is not None) and stop[0] not in DEPOTS
    ]
    if len(stops) < 2:
        return None
    # 앞뒤 역은 맞는데 한 역만 엉뚱한 시각이면 앞뒤의 가운데로 고친다.
    for before, stop, after in zip(stops, stops[1:], stops[2:], strict=False):
        low, value, high = (
            next(time for time in times if time is not None)
            for times in (before[:0:-1], stop[:0:-1], after[1:])
        )
        if low <= high <= low + longest and not low <= value <= high:
            stop[1] = stop[2] = (low + high) // 2
    stops = after_midnight(stops)
    # 8시를 18시로 적은 것처럼 시간 자리만 틀린 곳부터는 그만큼 당긴다.
    late, before = 0, None
    for stop in stops:
        for index in (1, 2):
            if stop[index] is None:
                continue
            if before is not None and stop[index] - late - before > 600:
                late += (stop[index] - late - before) // 120 * 120
            stop[index] -= late
            before = stop[index]
    for stop in stops:
        if stop[1] is None:
            stop[1] = stop[2]
        if stop[2] is None:
            stop[2] = stop[1]
        stop[2] = max(stop[1], stop[2])
    # 도착 칸에 앞 역의 출발을 적은 자료가 있다. 그때는 출발만 믿고, 끝 역은 2분 걸린 것으로 본다.
    hops = [after[1] - before[2] for before, after in zip(stops, stops[1:], strict=False)]
    if sum(hop == 0 for hop in hops) * 2 > len(hops):
        for stop in stops[1:-1]:
            stop[1] = stop[2]
        stops[-1][1] = stops[-1][2] = max(stops[-1][1], stops[-2][2] + 4)
        if any(b[1] == a[2] for a, b in zip(stops, stops[1:], strict=False)):
            return None
    for before, after in zip(stops, stops[1:], strict=False):
        if after[1] < before[2]:
            if before[2] - after[1] > 2:
                return None
            after[1] = before[2]
            after[2] = max(after[1], after[2])
        if after[0] == before[0] or after[1] - before[2] > longest:
            return None
    return stops


def meters(a, b) -> float:
    lat = math.radians((a[0] + b[0]) / 2)
    x = math.radians(b[1] - a[1]) * math.cos(lat)
    return 6_371_000 * math.hypot(math.radians(b[0] - a[0]), x)


def places_of(folder: Path):
    """역 이름마다 (지역, 노선 글, 좌표)."""
    found = defaultdict(list)
    dates = set()
    for row in sheet_of(folder / "stations.xlsx"):
        try:
            spot = (float(row[9]), float(row[10]))
        except ValueError:
            continue
        if spot[0] > 90:
            spot = spot[::-1]
        area = next((
            name for name, (south, north, west, east) in AREAS.items()
            if south <= spot[0] <= north and west <= spot[1] <= east
        ), None)
        if area:
            found[tidy(row[1])].append((area, row[3], spot))
            dates.add(row[14][:10])
    return found, max(dates)


def line_key(text: str) -> str:
    return re.sub(r"\s|도시철도|수도권|광역철도|경량|서울|지하철", "", text)


def korail_trains(folder: Path):
    with zipfile.ZipFile(folder / "korail.zip") as archive:
        def table(name):
            with archive.open(name) as raw:
                return list(csv.DictReader(io.TextIOWrapper(raw, "utf-8-sig")))

        stops = {row["stop_id"]: row for row in table("stops.txt")}
        kinds = {row["route_id"]: row["route_short_name"] for row in table("routes.txt")}
        trips = {row["trip_id"]: row for row in table("trips.txt")}
        week = "monday tuesday wednesday thursday friday saturday sunday".split()
        services = {
            row["service_id"]: {
                "days": "".join(row[day] for day in week),
                "from": row["start_date"], "to": row["end_date"], "add": [], "drop": [],
            }
            for row in table("calendar.txt")
        }
        for row in table("calendar_dates.txt"):
            key = "add" if row["exception_type"] == "1" else "drop"
            services.setdefault(row["service_id"], {
                "days": "0000000", "from": "", "to": "", "add": [], "drop": [],
            })[key].append(row["date"])
        times = defaultdict(list)
        for row in table("stop_times.txt"):
            times[row["trip_id"]].append(row)
        made = max(info.date_time for info in archive.infolist())
    trains = []
    for trip, rows in times.items():
        rows.sort(key=lambda row: int(row["stop_sequence"]))
        # 장항선의 판교(서천)에 성남 판교의 좌표가 적혀 있다.
        if not kinds[trips[trip]["route_id"]].startswith("KTX"):
            rows = [row for row in rows if stops[row["stop_id"]]["stop_name"] != "판교"]
        trains.append((
            kinds[trips[trip]["route_id"]], trips[trip]["service_id"],
            [[tidy(stops[row["stop_id"]]["stop_name"]), half_minutes(row["arrival_time"]),
              half_minutes(row["departure_time"])] for row in rows],
        ))
    spots = {
        tidy(row["stop_name"]): (float(row["stop_lat"]), float(row["stop_lon"]))
        for row in stops.values()
    }
    return trains, spots, services, "{:04}-{:02}-{:02}".format(*made[:3])


def main(folder: Path) -> None:
    places, stations_date = places_of(folder)
    nodes: dict[tuple[str, str], int] = {}
    stations: list[list] = []
    unknown: Counter = Counter()

    def node(line: str, name: str) -> int | None:
        if (line, name) in nodes:
            return nodes[line, name]
        near = [place for place in places.get(name, ()) if place[0] == area_of(line)]
        if not near:
            unknown[line, name] += 1
            return None
        same = [place for place in near if line_key(line) in line_key(place[1])]
        spot = (same or near)[0][2]
        nodes[line, name] = len(stations)
        stations.append([name, line, round(spot[0], 5), round(spot[1], 5)])
        return nodes[line, name]

    dropped: Counter = Counter()
    kept: Counter = Counter()
    patterns: dict[tuple, dict] = {}
    seen = set()

    def add(line: str, service, fast, ids: list[int], stops: list[list]) -> None:
        start = stops[0][2]
        shape = tuple(value - start for stop in stops for value in stop[1:])[2:-1]
        key = (line, fast, tuple(ids))
        if (key, service, start, shape) in seen:
            dropped[line, "겹침"] += 1
            return
        seen.add((key, service, start, shape))
        patterns.setdefault(key, {}).setdefault(shape, []).append([service, start])
        kept[line] += 1

    dates = {f"{number}호선": SEOUL_DATE for number in range(1, 10)}
    dates["인천 2호선"] = INCHEON2_DATE
    for source in (
        seoul_trains(folder), incheon2_trains(folder), metro_trains(folder, dates)
    ):
        for line, mask, fast, stops in source:
            stops = clean(stops)
            if stops is None:
                dropped[line, "시각이 어긋남"] += 1
                continue
            ids = [node(line, stop[0]) for stop in stops]
            if None in ids:
                dropped[line, "좌표 없음"] += 1
                continue
            add(line, mask, fast, ids, stops)

    trains, spots, services, korail_date = korail_trains(folder)
    order = {name: 8 + index for index, name in enumerate(sorted(services, key=int))}
    for kind, service, stops in trains:
        stops = clean(stops, 480)
        if stops is None:
            dropped[kind, "시각이 어긋남"] += 1
            continue
        ids = []
        for stop in stops:
            key = ("기차", stop[0])
            if key not in nodes:
                nodes[key] = len(stations)
                spot = spots[stop[0]]
                stations.append([stop[0], "기차", round(spot[0], 5), round(spot[1], 5)])
            ids.append(nodes[key])
        add(kind, order[service], False, ids, stops)

    walks = {}
    for row in rows_of(folder / "transfer.csv")[1:]:
        line, name, other, took = f"{row[1]}호선", tidy(row[2]), row[4 - 1], row[5]
        minutes, seconds = (int(part) for part in took.split(":"))
        for (other_line, other_name), index in nodes.items():
            if other_name == name and line_key(other_line) == line_key(other) and (line, name) in nodes:
                pair = sorted((nodes[line, name], index))
                walks[tuple(pair)] = max(walks.get(tuple(pair), 0), minutes * 60 + seconds)

    missing = [
        [line, name, round(spot[0], 5), round(spot[1], 5)]
        for name, found in places.items() for _, line, spot in found if line in NO_TIMES
    ]
    for name, spot in GTX_A.items():
        spot = spot or next(iter(
            [place[2] for place in places.get(name, ()) if place[0] == "수도권"]
        ), None) or spots[name]
        missing.append(["GTX-A", name, round(spot[0], 5), round(spot[1], 5)])
    dates["기차"] = korail_date

    data = {
        "dates": dates,
        "missing": missing,
        "tracks": tracks_of(patterns, stations),
        "stations": stations,
        "services": {str(order[name]): rule for name, rule in services.items()},
        "walks": [[*pair, seconds] for pair, seconds in sorted(walks.items())],
        "patterns": [
            [line, int(fast), list(ids), [[list(shape), runs] for shape, runs in shapes.items()]]
            for (line, fast, ids), shapes in patterns.items()
        ],
    }
    print("역", len(stations), "환승", len(walks), "역 정보", stations_date, "코레일", korail_date)
    print("넣은 열차", sum(kept.values()), dict(kept))
    print("버린 열차", dict(dropped))
    print("좌표를 못 찾은 역", dict(unknown))
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    OUT.write_bytes(gzip.compress(raw, 9, mtime=0))
    print(OUT, len(raw), OUT.stat().st_size)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
