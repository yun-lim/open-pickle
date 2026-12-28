"""전철과 기차 시각표(app/tools/rail_times.json.gz)를 만든다. 시각표가 바뀌면 다시 돌린다.

    python scripts/build_rail.py <받은 파일이 있는 폴더>

폴더에 둘 파일과 받는 곳(공공데이터포털 자료는 모두 '이용허락범위 제한 없음'):
- seoul.csv       data.go.kr/data/15098251  서울교통공사 1~9호선 열차운행시각표
- transfer.csv    data.go.kr/data/15044419  서울교통공사 환승역거리 소요시간
- distance.csv    data.go.kr/data/15044418  서울교통공사 역간거리 (요금 거리를 맞춰 볼 때만)
- incheon2-*.csv  data.go.kr/data/15051207~15051210  인천 2호선 (이름 끝은 day 나 off)
- metro.xlsx      data.go.kr/data/15013206  전국도시철도운행정보표준데이터
- busan.csv       data.go.kr/data/15082980  부산교통공사 부산도시철도 운행 정보
- express.csv     data.go.kr/data/15122969  국토교통부 수도권 도시철도 급행노선 (정차역을 견줄 때만)
- stations.xlsx   data.go.kr/data/15013205  전국도시철도역사정보표준데이터
- korail.zip      mkuran.pl/gtfs/korail.zip  코레일 시각표 (CC BY 4.0, Mikołaj Kuranowski)
- fare-ktx.xls, fare-itx.xlsx, fare-mugunghwa.xls, fare-cheongchun.xlsx
                  data.go.kr/data/15052168 (KTX 운임표), 15052169 (열차운임 및 시간표). 두 쪽이 가리키는 코레일
                  누리집의 '열차운임/시간표'(korail.com/ticket/reserve/train-timeTable)에서 받는다. xls 를
                  읽으려면 xlrd 가 있어야 한다.

SRT 는 2026-09-01 에 KTX 로 합쳐졌다. 옛 SRT 는 수서를 지나는 KTX 로 들어 있다.
- 국토교통부 2026-08-31  korea.kr/news/policyNewsView.do?newsId=148970889
- 코레일 2026-08-05      info.korail.com/info/selectBbsNttView.do?bbsNo=199&key=911&nttNo=27135

다 만든 뒤 check 가 어긋난 곳을 찾으면 까닭을 적고 파일을 쓰지 않는다. 새 자료에서 걸리면 자료를
열어 까닭을 확인한 뒤 고치거나, 그 노선을 LINES 에서 빼고 NO_TIMES 에 적는다.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import math
import re
import statistics
import sys
import zipfile
from collections import Counter, defaultdict
from itertools import combinations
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
    "부산 도시철도 3호선": "부산 3호선", "부산 경량도시철도 4호선": "부산 4호선",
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
# 자료의 기준일 뒤에 시각표가 바뀐 날(코레일 열차시간표 게시판과 각 운영사의 공지). 이런 노선은 걸리는
# 시간만 어림으로 답한다. 이 날보다 새 자료를 넣으면 제한이 저절로 풀린다. 자료를 다시 만들 때마다 모든
# 노선의 공지를 확인한다(마지막 확인 2026-12-28). 4호선은 2026-12-07 에 불암산역에서 끊기던 평일 8대가
# 오남역까지 늘었을 뿐 다른 시각은 같아 넣지 않았다.
CHANGED = {
    "공항철도": "2026-10-23", "신분당선": "2026-11-06", "9호선": "2026-11-16",
    "경의중앙선": "2026-09-01", "경춘선": "2026-09-01", "서해선": "2026-09-01", "동해선": "2026-09-01",
    "수인분당선": "2026-08-22",
    "부산 1호선": "2026-08-24", "부산 2호선": "2026-08-24", "부산 3호선": "2026-08-24", "부산 4호선": "2026-08-24",
}
# 열차 시각이 공개 자료에 없어 넣지 못한 노선. 가까운 곳에서 물으면 빠졌다고 알린다.
NO_TIMES = ("에버라인", "대경선")
# 역 정보 파일에도 없는 역. 좌표는 OpenStreetMap 에서 찾았고, None 은 다른 노선의 같은 역에서 가져온다.
NO_PLACES = {
    "양산선(2026-12-31 개통)": {
        "노포": (35.28397, 129.09511), "사송": (35.30349, 129.07881), "내송": (35.31543, 129.06579),
        "양산시청": (35.33503, 129.03559), "양산중앙": (35.34388, 129.03284),
        "신기": (35.35333, 129.03807), "북정": (35.36146, 129.04117),
    },
    "동해선 연장(2026-12-31 개통)": {"북울산": (35.61474, 129.37244)},
    "GTX-A": {
        "운정중앙": (37.71615, 126.72829), "킨텍스": (37.66499, 126.74752), "대곡": None, "연신내": None,
        "서울": None, "수서": None, "성남": None, "구성": None, "동탄": None,
    },
    "공항철도 직통열차": {"서울": None, "인천공항1터미널": None, "인천공항2터미널": None},
}
# 코레일이 낸 줄에서는 가운데 역의 도착과 출발이 같으면 서지 않고 지나간다는 뜻이다.
KORAIL_LINES = {"경강선", "경의중앙선", "경춘선", "서해선", "수인분당선", "동해선"}
# 김천구미(KTX)와 김천은 8km 떨어진 다른 역이고, 장항선 판교는 성남 판교와 다른 역이다.
KORAIL_NAMES = {"김천(구미)": "김천구미", "판교": "판교(서천)"}
# 기차 종류마다 읽을 운임표와 그 기준일. 운임표에 없는 구간의 요금은 모른다고 답한다.
FARES = {
    "KTX": ("fare-ktx.xls", "2026-09-01"), "ITX-청춘": ("fare-cheongchun.xlsx", "2025-04-18"),
    "ITX": ("fare-itx.xlsx", "2026-09-01"), "새마을": ("fare-itx.xlsx", "2026-09-01"),
    "무궁화": ("fare-mugunghwa.xls", "2025-09-27"), "누리로": ("fare-mugunghwa.xls", "2025-09-27"),
}
# 코레일 보도자료(2026-08-05, 2025-12-15)에 적힌 KTX 어른 일반실 요금. 표를 잘못 읽었는지 견준다.
PUBLISHED_FARES = {
    ("서울", "부산"): 54_400, ("용산", "광주송정"): 42_000, ("청량리", "부전"): 55_400, ("청량리", "태화강"): 48_800,
}
# 한 열차가 이어 달리는데 자료에서는 번호가 바뀌며 끊긴 역. (앞 역, 다음 역)이 맞을 때만 잇는다.
LOOPS = {
    ("2호선", "성수"): {("뚝섬", "건대입구"), ("건대입구", "뚝섬")},
    ("6호선", "응암"): {("새절", "역촌"), ("구산", "새절")},
}
JOIN_WITHIN = 4  # 2분. 더 벌어지면 다른 열차일 수 있어 갈아타는 것으로 둔다.

# --- 만든 뒤에 견주는 값 ---
# express.csv 에 없거나 몇 역이 빠진 급행의 정차역. 9호선은 서울시메트로9호선 누리집의 열차이용안내에서,
# 나머지는 코레일이 누리집에 낸 노선별 시각표(2026-08-22, 2026-09-01 부터)에서 확인했다.
MORE_EXPRESS = {
    "9호선": "김포공항 마곡나루 가양 염창 당산 여의도 노량진 동작 고속터미널 신논현 선정릉 봉은사 "
             "종합운동장 석촌 올림픽공원 중앙보훈병원",
    "수인선": "인천 인하대 연수 원인재 인천논현 소래포구 오이도",
    "경춘선": "청량리 회기 상봉 신내 갈매 별내 퇴계원 사릉 평내호평 마석 청평 가평 강촌 남춘천 춘천",
    "4호선": "금정 산본 상록수 중앙 초지 안산 정왕 오이도",
    "1호선 청량리~신창": "용산 노량진 대방 신길 영등포 신도림 구로 가산디지털단지 금천구청 안양 금정 의왕 "
                  "성균관대 수원 병점 오산 서정리 평택 성환 두정 천안 봉명 쌍용 아산 탕정 배방 온양온천 신창",
    "1호선 서울역~신창": "서울 영등포 금천구청 안양 군포 의왕 성균관대 수원 병점 오산 서정리 평택 성환 두정 천안 "
                  "봉명 쌍용 아산 탕정 배방 온양온천 신창",
    "1호선 경원선": "동두천 동두천중앙 지행 덕정 덕계 양주 의정부 회룡 도봉산 창동 광운대",
}
# 까닭을 확인한 버린 열차와 그 수. 이보다 많아지면 멈춘다.
KNOWN_DROPS = {
    ("광주 1호선", "차량기지만 오감"): 124,
    # 토·휴일 아침 열차의 도착 칸에 반대 방향 열차의 시각이 적혀 있다.
    ("신림선", "여러 역의 시각이 엉뚱함"): 30,
    ("공항철도", "요금이 따로인 직통열차"): 104,
    ("인천 1호선", "역의 시각이 빔"): 4,
    ("인천 1호선", "똑같은 열차"): 8,
    # 밤 11시 열차의 두 역이 10분씩 늦게 적혀 있다.
    ("대전 1호선", "시각이 거꾸로 감"): 1,
    # 1호선은 도착 칸에 앞 열차의 시각이, 2호선은 전포 뒤의 모든 역에 0시가 적혀 있다.
    ("부산 1호선", "여러 역의 시각이 엉뚱함"): 4,
    ("부산 2호선", "시각이 거꾸로 감"): 1,
    # 두 편성을 이어 붙인 열차가 두 번 적혀 있다.
    ("KTX-산천", "똑같은 열차"): 4,
    ("KTX-청룡", "똑같은 열차"): 2,
}
# 한 역의 줄이 빠진 각역 열차와 그 수. 그 역에서 타고 내리라고만 하지 않으면 된다.
KNOWN_SKIPS = {("5호선", "둔촌동", "천호"): 1}
# 역 정보에는 있지만 그 노선의 열차가 서지 않는 역.
UNSERVED = {
    # 경원선 가운데 경의중앙선 열차만 다니는 구간
    "1호선": {"이촌", "서빙고", "한남", "옥수", "응봉", "왕십리"},
    # 7호선의 이름은 이수
    "7호선": {"총신대입구"},
    # 경춘선 열차가 평일에만 두 번 오간다.
    "경의중앙선": {"광운대"}, "경춘선": {"광운대"},
}
# 역간거리 자료에서 갈라지는 노선이 시작되는 곳. 바로 앞줄의 역과 이웃이 아니다.
BRANCHES = {"용답", "도림천", "둔촌동"}
# 역 정보 파일의 노선 이름. 여기 있는 역에는 모두 열차가 서야 한다.
INFO_LINES = {
    "1호선": ("1호선", "경부선", "경인선", "경원선", "장항선"), "2호선": ("2호선",),
    "3호선": ("3호선", "일산선"), "4호선": ("4호선", "안산과천선", "진접선"), "5호선": ("5호선",),
    "6호선": ("6호선",), "7호선": ("7호선", "도시철도 7호선"),
    "8호선": ("8호선", "수도권 광역철도 8호선"),
    "9호선": ("서울 도시철도 9호선", "수도권  도시철도 9호선"),
    "경의중앙선": ("경의중앙선",), "수인분당선": ("분당선", "수인선"), "경춘선": ("경춘선",),
    "경강선": ("경강선",), "서해선": ("서해선",), "동해선": ("동해선",), "신분당선": ("신분당선",),
    "공항철도": ("인천국제공항선",), "우이신설선": ("우이신설선",),
    "신림선": ("수도권 경량도시철도 신림선",), "김포골드라인": ("김포도시철도",),
    "의정부경전철": ("의정부",), "인천 1호선": ("인천지하철 1호선",), "인천 2호선": ("인천지하철 2호선",),
    "부산 1호선": ("부산 도시철도 1호선",), "부산 2호선": ("부산 도시철도 2호선",),
    "부산 3호선": ("부산 도시철도 3호선",), "부산 4호선": ("부산 경량도시철도 4호선",),
    "부산김해경전철": ("부산김해경전철",), "대구 1호선": ("대구 도시철도 1호선",),
    "대구 2호선": ("대구 도시철도 2호선",), "대구 3호선": ("대구 도시철도 3호선",),
    "대전 1호선": ("대전 도시철도 1호선",), "광주 1호선": ("광주도시철도 1호선",),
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
        # 0시 무렵이 아닌데 도착이나 출발만 0시면 급행은 서지 않고 지나가는 역이고, 각역 열차는 빈칸이다.
        for stop in stops:
            for index, other in ((1, stop[2]), (2, stop[1])):
                if stop[index] == 0 and 60 < (other or 0) < 2820:
                    stop[index] = None
                    stop[0] = None if fast == "1" else stop[0]
        stops = [stop for stop in stops if stop[0] is not None]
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


def neighbors(patterns, stations) -> dict[str, set[tuple[int, int]]]:
    """각역에 서는 열차로 본 노선마다의 이웃한 두 역."""
    found = defaultdict(set)
    for line, fast, ids in patterns:
        if stations[ids[0]][1] != "기차" and not fast:
            found[line].update(
                tuple(sorted((a, b))) for a, b in zip(ids, ids[1:], strict=False)
                if (line, stations[a][0], stations[b][0]) not in KNOWN_SKIPS
            )
    return found


def joins_of(patterns, stations) -> list[list[int]]:
    """같은 열차인데 번호가 바뀌며 끊긴 자리. 뒤에 이어지는 열차와 함께 적는다."""
    ends, starts = defaultdict(list), defaultdict(list)
    number = 0
    for (line, _, ids), shapes in patterns.items():
        for shape, runs in shapes.items():
            for service, start, *_ in runs:
                first, second, before, last = (stations[ids[place]][0] for place in (0, 1, -2, -1))
                if (line, last) in LOOPS:
                    ends[line, last, service].append((start + shape[-1], before, number))
                if (line, first) in LOOPS:
                    starts[line, first, service].append((start, second, number))
                number += 1
    joined, used = [], set()
    for key, arrivals in ends.items():
        for arrives, before, number in sorted(arrivals):
            found = next((
                run for leaves, after, run in sorted(starts[key])
                if 0 <= leaves - arrives <= JOIN_WITHIN and run not in used
                and (before, after) in LOOPS[key[:2]]
            ), None)
            if found is not None:
                used.add(found)
                joined.append([number, found])
    return joined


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
    rows = [
        row for row in sheet_of(folder / "metro.xlsx")
        if row[2] in LINES and not LINES[row[2]].startswith("부산 ")
    ]
    rows += [row for row in rows_of(folder / "busan.csv")[1:] if row[2] in LINES]
    saturday = {row[2] for row in rows if row[6].startswith("토")}
    trains = defaultdict(list)
    for index, row in enumerate(rows):
        code, number, line, start, end, kind, day, places, arrives, leaves = row[:10]
        dates[LINES[line]] = max(dates.get(LINES[line], ""), row[12][:10])
        mask = day_mask(day, line in saturday)
        if not mask:
            continue
        if _PACKED.search(places) and _PACKED.search(leaves):
            names, come, go = packed(places), packed(arrives), packed(leaves)
            # 이름이 빠진 역이 있으면 시각을 적은 순서를 따른다.
            keys = names if names.keys() >= come.keys() | go.keys() else {**go, **come, **names}
            trains[(line, mask, kind, code, index)] = [
                [tidy(names[key]) if key in names else None,
                 half_minutes(come.get(key)), half_minutes(go.get(key))]
                for key in keys
            ]
        else:
            trains[(line, mask, kind, code, number, start, end)].append(
                [tidy(places), half_minutes(arrives), half_minutes(leaves)]
            )
    lines = defaultdict(list)
    for (line, mask, kind, *_), stops in trains.items():
        lines[LINES[line]].append((mask, kind, stops))
    for line, runs in lines.items():
        mend([stops for _, _, stops in runs])
        for mask, kind, stops in runs:
            if line in KORAIL_LINES:
                stops = [stops[0], *(stop for stop in stops[1:-1] if stop[1] != stop[2]), stops[-1]]
            yield line, mask, kind if kind == "직통" else kind != "일반", stops


def mend(trains: list[list[list]]) -> None:
    """번호만 있는 역의 이름과, 비어 있는 끝 역의 시각을 같은 노선의 다른 열차에서 찾아 채운다."""
    whole = {tuple(stop[0] for stop in stops) for stops in trains}
    whole = {names for names in whole if None not in names}
    whole |= {names[::-1] for names in whole}
    took = defaultdict(list)
    for stops in trains:
        names = [stop[0] for stop in stops]
        if None in names:
            fits = [
                one for one in whole if len(one) == len(names)
                and all(name in (None, other) for name, other in zip(names, one, strict=True))
            ]
            if len(fits) == 1:
                for stop, name in zip(stops, fits[0], strict=True):
                    stop[0] = name
        for before, stop in zip(stops, stops[1:], strict=False):
            if before[2] is not None and stop[1] is not None:
                took[before[0], stop[0]].append(stop[1] - before[2])
            elif before[2] is not None and stop[2] is not None:
                took[before[0], stop[0], "출발"].append(stop[2] - before[2])
    for stops in trains:
        if len(stops) < 2:
            continue
        before, last = stops[-2:]
        if last[1] is None and last[2] is None and before[2] is not None:
            pair = (before[0], last[0])
            # 그 역에 닿은 시각이 있으면 그것을, 없으면 반대쪽으로 간 시간을 쓴다.
            known = (
                took.get(pair) or took.get(pair[::-1])
                or took.get((*pair, "출발")) or took.get((*pair[::-1], "출발"))
            )
            if known:
                last[1] = before[2] + round(statistics.median(known))


def clean(stops: list[list], longest: int = 80) -> list[list] | str:
    """한쪽 시각이 없으면 다른 쪽으로 메운다. 쓸 수 없는 열차는 그 까닭을 돌려준다."""
    stops = [stop for stop in stops if stop[0] not in DEPOTS]
    if len(stops) < 2:
        return "차량기지만 오감"
    if any(stop[0] is None for stop in stops):
        return "역 이름이 빔"
    if any(stop[1] is None and stop[2] is None for stop in stops):
        return "역의 시각이 빔"
    # 앞뒤 역은 맞는데 한 역만 엉뚱한 시각이면 앞뒤의 가운데로 고친다.
    fixed = 0
    for before, stop, after in zip(stops, stops[1:], stops[2:], strict=False):
        low, value, high = (
            next(time for time in times if time is not None)
            for times in (before[:0:-1], stop[:0:-1], after[1:])
        )
        if low <= high <= low + longest and not low <= value <= high:
            stop[1] = stop[2] = (low + high) // 2
            fixed += 1
    if fixed > 1:
        return "여러 역의 시각이 엉뚱함"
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
            return "두 역의 시각이 같음"
    for before, after in zip(stops, stops[1:], strict=False):
        if after[1] < before[2]:
            if before[2] - after[1] > 2:
                return "시각이 거꾸로 감"
            after[1] = before[2]
            after[2] = max(after[1], after[2])
        if after[0] == before[0]:
            return "같은 역이 이어짐"
        if after[1] - before[2] > longest:
            return f"역 사이가 {longest // 2}분을 넘음"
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


def published_express(folder: Path) -> list[list[str]]:
    """공개된 급행의 정차역."""
    found = defaultdict(list)
    for name, _, station in rows_of(folder / "express.csv")[1:]:
        found[name].append(tidy(station))
    return [*found.values(), *(text.split() for text in MORE_EXPRESS.values())]


def wrong_stops(names: list[str], routes: list[list[str]], beside: set[tuple[str, str]]) -> list[str]:
    """급행이 서면 안 되는 역. 공개된 구간의 밖에서는 각역에 서야 한다."""
    best = None
    for route in routes:
        inside = [place for place, name in enumerate(names) if name in route]
        if len(inside) < 2:
            continue
        first, last = inside[0], inside[-1]
        wrong = [name for name in names[first:last + 1] if name not in route]
        wrong += [
            f"{a}~{b}" for place, (a, b) in enumerate(zip(names, names[1:], strict=False))
            if not first <= place < last and tuple(sorted((a, b))) not in beside
        ]
        if best is None or len(wrong) < len(best):
            best = wrong
    return ["견줄 급행 없음"] if best is None else best


def check(data: dict, dropped: Counter, places, folder: Path) -> list[str]:
    """만든 시각표가 자료와 어긋나는 곳. 하나라도 있으면 파일을 쓰지 않는다."""
    wrong = [
        f"{line}: 버린 열차가 {count}대 ({reason})"
        for (line, reason), count in dropped.items() if count > KNOWN_DROPS.get((line, reason), 0)
    ]
    stations, patterns = data["stations"], data["patterns"]
    name = [station[0] for station in stations]
    on, off = defaultdict(Counter), defaultdict(Counter)
    for line, _, ids, shapes in patterns:
        if stations[ids[0]][1] == "기차":
            continue
        for service, count in Counter(run[0] for _, runs in shapes for run in runs).items():
            for day in (DAY, SAT, OFF):
                if service & day:
                    on[line, day].update({one: count for one in set(ids[:-1])})
                    off[line, day].update({one: count for one in set(ids[1:])})

    # 역 정보에 있는 역마다 요일마다 타고 내리는 열차가 있는지
    known = defaultdict(set)
    for station, found in places.items():
        for _, line, _ in found:
            known[line].add(station)
    for line, day in sorted(on):
        here = {name[one] for one in range(len(name)) if stations[one][1] == line}
        should = (here | set().union(*(known[info] for info in INFO_LINES[line]))) - UNSERVED.get(line, set())
        for what, count in (("타는", on[line, day]), ("내리는", off[line, day])):
            none = sorted(should - {name[one] for one in count})
            if none:
                wrong.append(f"{line} {day}: {what} 열차가 없는 역 {none}")

    beside = neighbors(((line, fast, ids) for line, fast, ids, _ in patterns), stations)
    ends = Counter(one for pairs in beside.values() for pair in pairs for one in pair)
    for line, day in sorted(on):
        counts = {
            name[one]: (off[line, day][one], on[line, day][one])
            for one in range(len(name)) if stations[one][1] == line and ends[one] == 1
        }
        print("끝 역에 닿는 열차, 떠나는 열차", line, day, counts)
        wrong += [
            f"{line} {day}: {end}역에 닿는 열차 {come}대, 떠나는 열차 {go}대"
            for end, (come, go) in counts.items()
            if not 0.8 <= come / max(go, 1) <= 1.25 and end not in UNSERVED.get(line, ())
        ]

    # 각역 열차가 역을 건너뛰는지, 급행이 공개된 정차역에만 서는지
    routes = published_express(folder)
    middle = defaultdict(set)
    for line, _, ids, _ in patterns:
        for a, b, c in zip(ids, ids[1:], ids[2:], strict=False):
            middle[line, *sorted((a, c))].add(b)
    express = Counter()
    for line, fast, ids, shapes in patterns:
        if stations[ids[0]][1] == "기차":
            continue
        count = sum(len(runs) for _, runs in shapes)
        if fast:
            pairs = {tuple(sorted((name[a], name[b]))) for a, b in beside[line]}
            bad = wrong_stops([name[one] for one in ids], routes, pairs)
            express[line, not bad] += count
            if bad:
                wrong.append(f"{line} 급행 {name[ids[0]]}→{name[ids[-1]]} {count}대: 서면 안 되는 곳 {bad}")
            continue
        for a, c in zip(ids, ids[1:], strict=False):
            skipped = middle.get((line, *sorted((a, c))))
            if skipped and count > KNOWN_SKIPS.get((line, name[a], name[c]), 0):
                wrong.append(
                    f"{line} {count}대: {name[a]}에서 {name[c]}까지 "
                    f"{sorted(name[one] for one in skipped)} 를 건너뜀"
                )
    print("공개된 정차역과 맞는 급행", dict(express))

    # 이웃한 역의 거리: 노선마다의 빠르기와, 서울교통공사가 적은 역간거리
    took = defaultdict(list)
    for line, _, ids, shapes in patterns:
        for shape, _ in shapes:
            for place, pair in enumerate(zip(ids, ids[1:], strict=False)):
                left = shape[2 * place - 1] if place else 0
                took[tuple(sorted(pair))].append(shape[2 * place] - left)
    for line, pairs in beside.items():
        speeds = {}
        for a, b in pairs:
            hours = max(statistics.median(took[a, b]), 1) / 120
            speeds[a, b] = meters(stations[a][2:4], stations[b][2:4]) / 1000 / hours
        wrong += [
            f"{line}: {name[a]}~{name[b]} 의 빠르기가 시속 {speed:.0f}km"
            for (a, b), speed in speeds.items() if not 8 <= speed <= 115
        ]
    tracks = {(a, b): apart for a, b, apart in data["tracks"]}
    node = {(line, station): one for one, (station, line, *_) in enumerate(stations)}
    before = None
    for _, number, station, km, _ in rows_of(folder / "distance.csv")[1:]:
        here = node.get((f"{number}호선", tidy(station)))
        if before and here is not None and before[0] == number and tidy(station) not in BRANCHES:
            ours = tracks.get(tuple(sorted((before[1], here))), 0) / 1000
            if not 0.7 * float(km) <= ours <= 1.2 * float(km):
                wrong.append(f"{number}호선 {name[before[1]]}~{name[here]}: 역간거리 {km}km, 우리 {ours}km")
        before = (number, here) if here is not None else None

    joined = {first for first, _ in data["joins"]}
    left = Counter()
    number = 0
    for line, _, ids, shapes in patterns:
        for _, runs in shapes:
            for _ in runs:
                key = (line, name[ids[-1]])
                if key in LOOPS and any(name[ids[-2]] == before for before, _ in LOOPS[key]):
                    left[(*key, number in joined)] += 1
                number += 1
    print("이어지는 역에서 이은 열차", dict(left))
    wrong += [
        f"{line} {hub}: 이어지는 열차를 {left[line, hub, True]}대만 찾음 (못 찾은 것 {left[line, hub, False]}대)"
        for line, hub in LOOPS if left[line, hub, True] < 4 * left[line, hub, False]
    ]
    return wrong


def korail_name(name: str) -> str:
    """기차역 이름. 괄호를 떼면 다른 역과 같아지는 이름은 따로 적는다."""
    name = re.sub(r"\s+", "", name)
    return KORAIL_NAMES.get(name) or re.sub(r"\(.*?\)", "", name)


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
    names = {stop: korail_name(row["stop_name"]) for stop, row in stops.items()}
    if twice := [name for name, count in Counter(names.values()).items() if count > 1]:
        raise SystemExit(f"서로 다른 기차역의 이름이 같아짐: {twice}")
    trains = []
    for trip, rows in times.items():
        rows.sort(key=lambda row: int(row["stop_sequence"]))
        trains.append((
            kinds[trips[trip]["route_id"]], trips[trip]["service_id"],
            # ITX-청춘은 자료에만 번호 앞에 S 가 붙어 있다.
            trips[trip]["trip_short_name"].removeprefix("S"),
            [[names[row["stop_id"]], half_minutes(row["arrival_time"]),
              half_minutes(row["departure_time"])] for row in rows],
        ))
    spots = {
        names[stop]: (float(row["stop_lat"]), float(row["stop_lon"])) for stop, row in stops.items()
    }
    return trains, spots, services, "{:04}-{:02}-{:02}".format(*made[:3])


def fare_tables(path: Path) -> list[dict[tuple[str, str], int]]:
    """운임표의 장마다 두 역 사이의 어른 일반실 운임. 장은 노선과 거치는 역이 다르다."""
    if path.suffix == ".xls":
        import xlrd  # 이 파일을 읽을 때만 쓴다.

        sheets = [
            [sheet.row_values(row) for row in range(sheet.nrows)] for sheet in xlrd.open_workbook(path).sheets()
        ]
    else:
        book = openpyxl.load_workbook(path, read_only=True)
        sheets = [[list(row) for row in sheet.iter_rows(values_only=True)] for sheet in book.worksheets]
    tables = []
    for rows in sheets:
        # 한 바퀴 도는 노선은 한 장의 왼쪽과 오른쪽에 두 방향이 따로 있다.
        for column in range(5):
            table = {}
            for row in rows:
                cells = row[column : column + 3]
                if len(cells) == 3 and isinstance(cells[2], int | float) and cells[2] > 0 and all(
                    isinstance(cell, str) and cell.strip() for cell in cells[:2]
                ):
                    table[fare_name(cells[0]), fare_name(cells[1])] = int(cells[2])
            if table:
                tables.append(table)
    return tables


def fare_name(name: str) -> str:
    name = re.sub(r"\s+", "", name).replace("EXPO", "엑스포")
    return {"판교(충남)": "판교(서천)", "판교(경기)": "판교"}.get(name, name)


def train_fares(folder: Path, patterns, stations) -> dict:
    """기차가 쓰는 운임표([역, 역, 원])와, 기차 노선(patterns 의 순번)마다 맞는 표."""
    files = {name: fare_tables(folder / name) for name in {name for name, _ in FARES.values()}}
    index = {name: number for number, (name, line, *_) in enumerate(stations) if line == "기차"}
    used: dict[tuple[str, int], int] = {}
    tables, table_of, found = [], [], Counter()
    for number, (kind, _, ids) in enumerate(patterns):
        if stations[ids[0]][1] != "기차":
            continue
        file = next(name for start, (name, _) in FARES.items() if kind.startswith(start))
        pairs = list(combinations([stations[one][0] for one in ids], 2))
        # 서는 역을 가장 많이 담은 장이 그 열차의 길이다. 한 바퀴 도는 열차는 도는 방향까지 맞아야 한다.
        # 여러 장이 같으면 비싼 쪽이다. 서대구, 구포, 서대전으로 도는 싼 길의 열차는 그 역에 서기 때문이다.
        fits = [
            (
                sum(pair in sheet or pair[::-1] in sheet for pair in pairs),
                ids[0] == ids[-1] and sum(pair in sheet for pair in pairs),
                sum(sheet.get(pair) or sheet.get(pair[::-1]) or 0 for pair in pairs),
            )
            for sheet in files[file]
        ]
        best = fits.index(max(fits))
        count = fits[best][0]
        found[kind, "모든 구간" if count == len(pairs) else "일부 구간" if count else "없음"] += 1
        if not count:
            continue
        if (file, best) not in used:
            used[file, best] = len(tables)
            tables.append([
                [index[a], index[b], won] for (a, b), won in files[file][best].items() if {a, b} <= index.keys()
            ])
        table_of.append([number, used[file, best]])
    print("요금을 맞춘 기차 노선", dict(found))
    return {"dates": {kind: day for kind, (_, day) in FARES.items()}, "tables": tables, "of": table_of}


def wrong_fares(data: dict) -> list[str]:
    """KTX 인데 요금이 빈 구간과, 코레일이 보도자료에 적은 값과 다른 요금."""
    stations, table_of = data["stations"], dict(data["fares"]["of"])
    fares, blank = defaultdict(set), Counter()
    for number, (kind, _, ids, _) in enumerate(data["patterns"]):
        if not kind.startswith("KTX"):
            continue
        table = {(a, b): won for a, b, won in data["fares"]["tables"][table_of[number]]} if number in table_of else {}
        for a, b in combinations(ids, 2):
            won = table.get((a, b)) or table.get((b, a))
            blank[kind] += won is None
            fares[frozenset((stations[a][0], stations[b][0]))].add(won)
    return [f"{kind}: 요금이 빈 구간 {count}개" for kind, count in blank.items() if count] + [
        f"{a}~{b}: 발표한 요금 {won:,}원이 없음. 찾은 것 {sorted(fares[frozenset((a, b))], key=str)}"
        for (a, b), won in PUBLISHED_FARES.items() if won not in fares[frozenset((a, b))]
    ]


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

    def add(line: str, service, fast, ids: list[int], stops: list[list], *number: str) -> None:
        start = stops[0][2]
        shape = tuple(value - start for stop in stops for value in stop[1:])[2:-1]
        key = (line, fast, tuple(ids))
        if (key, service, start, shape) in seen:
            dropped[line, "똑같은 열차"] += 1
            return
        seen.add((key, service, start, shape))
        patterns.setdefault(key, {}).setdefault(shape, []).append([service, start, *number])
        kept[line] += 1

    dates = {f"{number}호선": SEOUL_DATE for number in range(1, 10)}
    dates["인천 2호선"] = INCHEON2_DATE
    runs = []
    for source in (
        seoul_trains(folder), incheon2_trains(folder), metro_trains(folder, dates)
    ):
        for line, mask, fast, stops in source:
            stops = "요금이 따로인 직통열차" if fast == "직통" else clean(stops)
            if isinstance(stops, str):
                dropped[line, stops] += 1
                continue
            ids = [node(line, stop[0]) for stop in stops]
            if None in ids:
                dropped[line, "좌표 없음"] += 1
                continue
            runs.append((line, mask, fast, ids, stops))
    # 서울교통공사 파일의 4호선에는 급행 표시가 없어, 역을 건너뛰는 열차를 급행으로 본다.
    whole = max((ids for line, _, _, ids, _ in runs if line == "4호선"), key=len)
    for line, mask, fast, ids, stops in runs:
        if line == "4호선":
            at = [whole.index(one) for one in ids]
            fast = any(abs(b - a) > 1 for a, b in zip(at, at[1:], strict=False))
        add(line, mask, fast, ids, stops)

    trains, spots, services, korail_date = korail_trains(folder)
    # 두 대를 이어 달리는 열차는 번호가 둘(21과 9021)이고, 표에 적는 작은 번호를 남긴다.
    trains.sort(key=lambda train: int(train[2]))
    order = {name: 8 + index for index, name in enumerate(sorted(services, key=int))}
    for kind, service, number, stops in trains:
        stops = clean(stops, 480)
        if isinstance(stops, str):
            dropped[kind, stops] += 1
            continue
        ids = []
        for stop in stops:
            key = ("기차", stop[0])
            if key not in nodes:
                nodes[key] = len(stations)
                spot = spots[stop[0]]
                stations.append([stop[0], "기차", round(spot[0], 5), round(spot[1], 5)])
            ids.append(nodes[key])
        add(kind, order[service], False, ids, stops, number)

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
    for line, found in NO_PLACES.items():
        for name, spot in found.items():
            spot = spot or next(iter(
                [place[2] for place in places.get(name, ()) if place[0] == "수도권"]
            ), None) or spots[name]
            missing.append([line, name, round(spot[0], 5), round(spot[1], 5)])
    dates["기차"] = korail_date

    beside = neighbors(patterns, stations)
    data = {
        "dates": dates,
        "changed": {line: day for line, day in CHANGED.items() if day > dates[line]},
        "missing": missing,
        # 요금은 가장 짧은 길의 거리로 셈한다.
        "tracks": [
            [a, b, round(meters(stations[a][2:4], stations[b][2:4]))]
            for a, b in sorted(set().union(*beside.values()))
        ],
        "stations": stations,
        "services": {str(order[name]): rule for name, rule in services.items()},
        "walks": [[*pair, seconds] for pair, seconds in sorted(walks.items())],
        "joins": joins_of(patterns, stations),
        "fares": train_fares(folder, patterns, stations),
        "patterns": [
            [line, int(fast), list(ids), [[list(shape), runs] for shape, runs in shapes.items()]]
            for (line, fast, ids), shapes in patterns.items()
        ],
    }
    print("역", len(stations), "환승", len(walks), "역 정보", stations_date, "코레일", korail_date)
    print("넣은 열차", sum(kept.values()), dict(kept))
    print("버린 열차", dict(dropped))
    print("좌표를 못 찾은 역", dict(unknown))
    if wrong := check(data, dropped, places, folder) + wrong_fares(data):
        print("\n".join(["", "어긋난 곳이 있어 파일을 쓰지 않음:", *wrong]))
        raise SystemExit(1)
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    OUT.write_bytes(gzip.compress(raw, 9, mtime=0))
    print(OUT, len(raw), OUT.stat().st_size)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
