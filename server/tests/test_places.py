"""생활 정보 툴: 장소 검색(places_search)과 길찾기(directions) 테스트.

실제 외부 네트워크 없이 httpx.MockTransport 로 OpenStreetMap Nominatim·Overpass·OSRM 응답을
흉내 낸다. 정상 파싱, 주변 검색('지역 + 업종'), 한국어 지명 모호성·북한 오탐 제외, OSM에 없는
장소의 0건+지도 링크 안내, 실패·타임아웃·응답 크기 초과, 대중교통을 셈하지 못할 때의 안내, 볼트 비밀값 보호,
레지스트리·런타임 등록을 검증한다.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from urllib.parse import unquote

import httpx
import pytest

from app.config import Settings
from app.schemas import RiskLevel
from app.tools.addresses import KnownAddresses
from app.tools.places import (
    MAX_QUERY_CHARS,
    PlaceError,
    PlacesClient,
    _format_duration,
    _is_personal_place,
    _safe_name_keyword,
    _split_nearby_query,
    build_places_tools,
    normalize_mode,
)
from app.tools.registry import ToolError, build_default_registry
from app.tools.search import safe_public_url

from .conftest import make_client  # noqa: F401
from .test_vault import KEY, PASSWORD, add, inject

# --- 실제 Nominatim 응답을 본뜬 장소 자료 ---

UNJEONG_STATION = {
    "osm_type": "node",
    "osm_id": 4699450803,
    "lat": "37.7253290",
    "lon": "126.7670452",
    "category": "railway",
    "type": "station",
    "importance": 0.4039,
    "name": "운정",
    "display_name": "운정, 368, 운정역길, 운정3동, 파주시, 경기도, 10910, 대한민국",
    "address": {
        "city": "파주시",
        "province": "경기도",
        "city_district": "운정3동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {},
}
SEVERANCE = {
    "osm_type": "way",
    "osm_id": 369559505,
    "lat": "37.5622617",
    "lon": "126.9403921",
    "category": "amenity",
    "type": "hospital",
    "importance": 0.3709,
    "name": "세브란스병원",
    "display_name": "세브란스병원, 50-1, 연세로, 신촌동, 서대문구, 서울특별시, 03722, 대한민국",
    "address": {
        "city": "서울특별시",
        "borough": "서대문구",
        "quarter": "신촌동",
        "suburb": "신촌동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {"website": "http://sev.iseverance.com/"},
}
SEOUL_STATION = {
    "osm_type": "node",
    "osm_id": 7368810705,
    "lat": "37.5538871",
    "lon": "126.9698806",
    "category": "railway",
    "type": "station",
    "importance": 0.5395,
    "name": "서울역",
    "display_name": "서울역, 378, 청파로, 서계동, 남영동, 용산구, 서울특별시, 04301, 대한민국",
    "address": {
        "city": "서울특별시",
        "borough": "용산구",
        "suburb": "남영동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {},
}
# 같은 서울역의 다른 승강장 노드(약 130m 떨어짐) — 하나로 묶여야 한다.
SEOUL_STATION_PLATFORM = {
    **SEOUL_STATION,
    "osm_id": 8574527311,
    "lat": "37.5548238",
    "lon": "126.9722165",
    "display_name": "서울역, 세종대로, 봉래동2가, 회현동, 중구, 서울특별시, 04509, 대한민국",
}
BUSAN_STATION = {
    "osm_type": "node",
    "osm_id": 8693385785,
    "lat": "35.1155532",
    "lon": "129.0425868",
    "category": "railway",
    "type": "station",
    "importance": 0.48,
    "name": "부산",
    "display_name": "부산, 1187-21, 중앙대로214번길, 초량동, 초량3동, 동구, 부산광역시, 48760, 대한민국",
    "address": {
        "city": "부산광역시",
        "borough": "동구",
        "suburb": "초량동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {},
}
BUSAN_STATION_YEOK = {
    "osm_type": "node",
    "osm_id": 1768537544,
    "lat": "35.1150132",
    "lon": "129.0420608",
    "category": "railway",
    "type": "station",
    "importance": 0.322,
    "name": "부산역",
    "display_name": "부산역, 지하200, 중앙대로, 초량2동, 동구, 부산광역시, 48760, 대한민국",
    "address": {
        "city": "부산광역시",
        "borough": "동구",
        "suburb": "초량2동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {"phone": "+82 51-678-6113"},
}
GANGNAM_BUS_STOP = {
    "osm_type": "node",
    "osm_id": 357884649,
    "lat": "37.4984769",
    "lon": "127.0283000",
    "category": "highway",
    "type": "bus_stop",
    "importance": 0.0001,
    "name": "강남역",
    "display_name": "강남역, 강남대로, 역삼1동, 강남구, 서울특별시, 06614, 대한민국",
    "address": {
        "city": "서울특별시",
        "borough": "강남구",
        "suburb": "역삼1동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {},
}
GANGNAM_STATION = {
    "osm_type": "node",
    "osm_id": 8793714495,
    "lat": "37.4970196",
    "lon": "127.0280069",
    "category": "railway",
    "type": "station",
    "importance": 0.4474,
    "name": "강남",
    "display_name": "강남, 강남대로, 서초2동, 서초구, 서울특별시, 06620, 대한민국",
    "address": {
        "city": "서울특별시",
        "borough": "서초구",
        "suburb": "서초2동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {},
}
PANGYO_NORTH_KOREA = {
    "osm_type": "node",
    "osm_id": 900001,
    "lat": "38.4",
    "lon": "126.9",
    "category": "railway",
    "type": "station",
    "importance": 0.24,
    "name": "판교",
    "display_name": "판교, 상두리, 판교군, 강원도, 조선민주주의인민공화국",
    "address": {"country": "조선민주주의인민공화국", "country_code": "kp"},
    "extratags": {},
}
PANGYO_STATION = {
    "osm_type": "node",
    "osm_id": 900002,
    "lat": "37.3947622",
    "lon": "127.1111044",
    "category": "railway",
    "type": "station",
    "importance": 0.425,
    "name": "판교",
    "display_name": "판교, 판교역로146번길, 백현동, 분당구, 성남시, 경기도, 13529, 대한민국",
    "address": {
        "province": "경기도",
        "city": "성남시",
        "borough": "분당구",
        "suburb": "백현동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {},
}
# 같은 이름 '시청역' 이 다른 시·군·구에 있는 후보들 — 시청역 검색은 서울이 먼저 온다.
CITY_HALL_SEOUL = {
    "osm_type": "node",
    "osm_id": 5550001,
    "lat": "37.5647180",
    "lon": "126.9771500",
    "category": "railway",
    "type": "station",
    "importance": 0.45,
    "name": "시청역",
    "display_name": "시청역, 세종대로, 정동, 중구, 서울특별시, 04524, 대한민국",
    "address": {
        "city": "서울특별시",
        "borough": "중구",
        "suburb": "정동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {},
}
CITY_HALL_BUSAN = {
    "osm_type": "node",
    "osm_id": 5550002,
    "lat": "35.1795543",
    "lon": "129.0756416",
    "category": "railway",
    "type": "station",
    "importance": 0.3,
    "name": "시청역",
    "display_name": "시청역, 중앙대로, 연산동, 연제구, 부산광역시, 47545, 대한민국",
    "address": {
        "city": "부산광역시",
        "borough": "연제구",
        "suburb": "연산동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {},
}
CITY_HALL_DAEJEON = {
    "osm_type": "node",
    "osm_id": 5550003,
    "lat": "36.3504119",
    "lon": "127.3845475",
    "category": "railway",
    "type": "station",
    "importance": 0.28,
    "name": "시청역",
    "display_name": "시청역, 대덕대로, 둔산동, 서구, 대전광역시, 35242, 대한민국",
    "address": {
        "city": "대전광역시",
        "borough": "서구",
        "suburb": "둔산동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {},
}
CITY_HALL_INCHEON = {
    "osm_type": "node",
    "osm_id": 5550004,
    "lat": "37.4562557",
    "lon": "126.7052062",
    "category": "railway",
    "type": "station",
    "importance": 0.26,
    "name": "시청역",
    "display_name": "시청역, 인주대로, 구월동, 남동구, 인천광역시, 21554, 대한민국",
    "address": {
        "city": "인천광역시",
        "borough": "남동구",
        "suburb": "구월동",
        "country": "대한민국",
        "country_code": "kr",
    },
    "extratags": {},
}
# '중앙역' 검색이 벨기에 안트베르펜으로 돌아오는 실제 사례 (Capy 리뷰)
ANTWERP_CENTRAL = {
    "osm_type": "node",
    "osm_id": 5550005,
    "lat": "51.2172220",
    "lon": "4.4210820",
    "category": "railway",
    "type": "station",
    "importance": 0.41,
    "name": "중앙역",
    "display_name": "중앙역, 키에르스트라트, 안트베르펜, 플랑드르, 벨기에",
    "address": {
        "city": "안트베르펜",
        "country": "벨기에",
        "country_code": "be",
    },
    "extratags": {},
}

# 걸어갈 만한 거리에 전철역도 기차역도 없는 곳.
DODONG_PORT = {
    **SEVERANCE,
    "osm_id": 1,
    "lat": "37.4811000",
    "lon": "130.9087000",
    "name": "도동항",
    "display_name": "도동항, 울릉읍, 울릉군, 경상북도, 대한민국",
}

DEFAULT_NOMINATIM: dict[str, list[dict]] = {
    "운정": [UNJEONG_STATION],
    "파주 운정": [UNJEONG_STATION],
    "세브란스병원": [SEVERANCE],
    "신촌 세브란스병원": [SEVERANCE],
    "서울역": [SEOUL_STATION, SEOUL_STATION_PLATFORM],
    "부산역": [BUSAN_STATION, BUSAN_STATION_YEOK],
    "강남역": [GANGNAM_BUS_STOP],
    "강남": [GANGNAM_STATION],
    "판교": [PANGYO_NORTH_KOREA, PANGYO_STATION],
    "시청역": [CITY_HALL_SEOUL, CITY_HALL_BUSAN, CITY_HALL_DAEJEON, CITY_HALL_INCHEON],
    "중앙역": [ANTWERP_CENTRAL],
}

# 강남역(강남, 37.4970196, 127.0280069) 주변 약국 — 일부러 가까운 순서가 아니게 둔다.
GANGNAM_PHARMACIES = [
    {
        "type": "node",
        "id": 7558542709,
        "lat": 37.5060,
        "lon": 127.0350,
        "tags": {"amenity": "pharmacy", "name": "먼약국"},
    },
    {
        "type": "node",
        "id": 11889283094,
        "lat": 37.4976,
        "lon": 127.0285,
        "tags": {
            "amenity": "pharmacy",
            "name": "가까운약국",
            "addr:street": "강남대로",
            "addr:housenumber": "10",
            "phone": "02-123-4567",
            "opening_hours": "Mo-Fr 09:00-20:00",
        },
    },
    {
        "type": "node",
        "id": 1,
        "lat": 37.4971,
        "lon": 127.0281,
        "tags": {"amenity": "pharmacy"},  # 이름 없는 약국은 버린다
    },
    {
        "type": "node",
        "id": 2,
        "lat": 37.4977,
        "lon": 127.0286,
        "tags": {"amenity": "pharmacy", "name": "가까운약국"},  # 같은 이름이 가까이 → 하나만
    },
    {
        "type": "way",
        "id": 3,
        "center": {"lat": 37.5020, "lon": 127.0310},
        "tags": {"amenity": "pharmacy", "name": "중간약국"},
    },
]

OSRM_OK = {
    "code": "Ok",
    "routes": [{"distance": 32420.0, "duration": 1902.0, "legs": []}],
    "waypoints": [],
}


class FakeMaps:
    """Nominatim·Overpass·OSRM 세 공개 API 를 흉내 내는 MockTransport 핸들러."""

    def __init__(
        self,
        nominatim: dict[str, list[dict]] | None = None,
        overpass: list[dict] | None = None,
        osrm: dict | None = None,
    ) -> None:
        self.nominatim = dict(DEFAULT_NOMINATIM if nominatim is None else nominatim)
        self.overpass = GANGNAM_PHARMACIES if overpass is None else overpass
        self.osrm = OSRM_OK if osrm is None else osrm
        self.requests: list[httpx.Request] = []
        self.overpass_queries: list[str] = []
        self.osrm_paths: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        if host == "nominatim.openstreetmap.org":
            query = request.url.params.get("q", "")
            value = self.nominatim.get(query, [])
            if isinstance(value, httpx.Response):
                return value
            if isinstance(value, Exception):
                raise value
            return httpx.Response(200, json=value)
        if host == "overpass-api.de":
            self.overpass_queries.append(request.url.params.get("data", ""))
            value = self.overpass
            if isinstance(value, httpx.Response):
                return value
            return httpx.Response(200, json={"version": 0.6, "elements": value})
        if host == "routing.openstreetmap.de":
            self.osrm_paths.append(request.url.path)
            if isinstance(self.osrm, httpx.Response):
                return self.osrm
            return httpx.Response(200, json=self.osrm)
        raise AssertionError(f"unexpected host: {request.url.host}")

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def nominatim_queries(self) -> list[str]:
        return [
            r.url.params.get("q", "")
            for r in self.requests
            if r.url.host == "nominatim.openstreetmap.org"
        ]

    def nominatim_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == "nominatim.openstreetmap.org"]


def make_places(fake: FakeMaps | None = None, **overrides) -> PlacesClient:
    overrides.setdefault("transport", (fake or FakeMaps()).transport())
    # 테스트에서는 Nominatim 요청 간격 대기를 기본으로 끈다(정책 지연은 따로 시험한다).
    overrides.setdefault("nominatim_min_interval", 0.0)
    return PlacesClient(**overrides)


def redact(text: str) -> str:
    return text.replace(PASSWORD, "[볼트 값 숨김]")


# --- 주소와 이름을 붙인 글 ---


def osm(name, kind, latitude, category="highway"):
    return {
        **GANGNAM_BUS_STOP, "osm_type": "way", "osm_id": round(latitude * 10_000), "name": name,
        "category": category, "type": kind, "lat": str(latitude), "lon": "126.6881", "display_name": f"{name}, 파주시, 대한민국",
    }


ROAD = osm("회동길", "unclassified", 37.7119)
REST_AREA = osm("파주출판도시 자유로휴게소", "services", 37.6994)
HOTEL = osm("지지향", "hotel", 37.7095, "tourism")
OFFICE = osm("출판회관", "office", 37.7101, "building")


@pytest.mark.parametrize(
    ("text", "answers", "found"),
    [
        (
            "경기 파주시 회동길 파주출판도시",
            {"경기 파주시 회동길": [ROAD], "경기 파주시 파주출판도시": [REST_AREA]},
            "회동길",
        ),
        (
            "경기 파주시 회동길 지지향",
            {"경기 파주시 회동길": [ROAD], "경기 파주시 지지향": [REST_AREA, HOTEL]},
            "지지향",
        ),
        ("경기 파주시 회동길 145 2층 회의실", {"경기 파주시 회동길 145": [ROAD, OFFICE]}, "출판회관"),
        (
            "경기 파주시 회동길 999 지지향",
            {"경기 파주시 회동길 999": [ROAD], "경기 파주시 지지향": [HOTEL]},
            "지지향",
        ),
        ("회동길 파주출판도시", {"파주출판도시": [REST_AREA]}, "파주출판도시 자유로휴게소"),
    ],
)
async def test_an_address_joined_with_a_name_is_looked_up_in_parts(text, answers, found):
    fake = FakeMaps({"서울역": DEFAULT_NOMINATIM["서울역"], **answers})
    payload = await make_places(fake).directions("서울역", text)
    assert payload["destination"]["name"] == found
    assert ("approximate" in payload["destination"]) is (found == "회동길")
    assert payload["supported"] is True


async def test_a_place_search_says_when_only_a_part_was_found():
    fake = FakeMaps({"경기 파주시 회동길": [ROAD]})
    payload = await make_places(fake).search("경기 파주시 회동길 파주출판도시")
    assert [place["name"] for place in payload["results"]] == ["회동길"]
    assert "나눠 찾은 결과" in payload["message"]
    assert "message" not in await make_places(fake).search("경기 파주시 회동길")


async def test_two_places_known_only_by_the_same_road_have_no_travel_time():
    fake = FakeMaps({
        "경기 파주시 회동길": [ROAD],
        "경기 파주시 회동길 145": [osm("회동길", "residential", 37.7068)],
    })
    with pytest.raises(PlaceError, match="'회동길' 라는 길로만"):
        await make_places(fake).directions(
            "경기 파주시 회동길 145 아시아출판문화정보센터", "경기 파주시 회동길 파주출판도시"
        )
    assert fake.osrm_paths == []


async def test_a_place_that_is_found_or_has_no_address_is_looked_up_once():
    joined = "경기 파주시 회동길 145 지지향"
    fake = FakeMaps({"서울역": DEFAULT_NOMINATIM["서울역"], joined: [HOTEL]})
    await make_places(fake).directions("서울역", joined)
    assert fake.nominatim_queries() == ["서울역", joined]

    fake = FakeMaps({"서울역": DEFAULT_NOMINATIM["서울역"]})
    with pytest.raises(PlaceError, match="찾지 못했습니다"):
        await make_places(fake).directions("서울역", "경기 파주시 파주출판도시")
    assert fake.nominatim_queries() == ["서울역", "경기 파주시 파주출판도시"]


# --- 쿼리 해석 ---


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("강남역 주변 약국", ("강남역", "약국")),
        ("파주 운정 카페", ("파주 운정", "카페")),
        ("운정 편의점", ("운정", "편의점")),
        ("서울역 근처 맛집", ("서울역", "맛집")),
        ("강남역 주변 정형외과", ("강남역", "정형외과")),
        ("강남역의 약국", ("강남역", "약국")),
        ("카페 리몽", None),  # 업종 낱말이 앞에 오는 상호는 일반 검색
        ("약국", None),
        ("연세탄탄정형외과", None),
        ("파주 운정 연세탄탄정형외과", None),
    ],
)
def test_nearby_query_splits_anchor_and_category(query, expected):
    assert _split_nearby_query(query) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("정형외과", "정형외과"),
        ("내과 의원", "내과 의원"),
        ('약국"](around:9999,0,0);--', "약국 around 9999 0 0"),
        ("", ""),
        ("뭐", ""),
        (";;;", ""),
    ],
)
def test_safe_name_keyword_strips_overpass_syntax(text, expected):
    keyword = _safe_name_keyword(text)
    assert keyword == expected
    assert not re.search(r'["()\[\];\\]', keyword)


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (20.0, "1분 미만"),
        (1902.0, "약 32분"),
        (3600.0, "약 1시간"),
        (8820.0, "약 2시간 27분"),
    ],
)
def test_duration_is_formatted_in_korean(seconds, text):
    assert _format_duration(seconds) == text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("drive", "drive"),
        ("car", "drive"),
        ("자가용", "drive"),
        ("walk", "walk"),
        ("도보", "walk"),
        ("bike", "bike"),
        ("bicycle", "bike"),
        ("transit", "transit"),
        ("대중교통", "transit"),
        (None, "drive"),
    ],
)
def test_mode_aliases_normalize(raw, expected):
    assert normalize_mode(raw) == expected


def test_unknown_mode_is_rejected():
    with pytest.raises(PlaceError, match="drive"):
        normalize_mode("teleport")


# --- 장소 검색: 일반 검색 ---


async def test_text_search_returns_candidates_with_sources_and_unknown_fields():
    fake = FakeMaps()
    payload = await make_places(fake).search("세브란스병원")

    request = fake.nominatim_requests()[0]
    assert request.url.params["q"] == "세브란스병원"
    assert request.url.params["format"] == "jsonv2"
    assert request.url.params["addressdetails"] == "1"
    assert request.url.params["extratags"] == "1"
    assert request.url.params["accept-language"] == "ko"
    assert "open-pickle" in request.headers["user-agent"]

    assert payload["source"].startswith("OpenStreetMap")
    assert payload["untrusted"] is True and "지시 아님" in payload["notice"]
    assert payload["mode"] == "text_search"
    assert payload["query"] == "세브란스병원"
    assert payload["count"] == 1
    result = payload["results"][0]
    assert result["name"] == "세브란스병원"
    assert result["category"] == "병원"
    assert result["address"].startswith("세브란스병원, 50-1, 연세로")
    assert result["latitude"] == 37.562262 and result["longitude"] == 126.940392
    # OSM(extratags)에 없는 값은 지어내지 않고 '미확인'
    assert result["phone"] == "미확인"
    assert result["opening_hours"] == "미확인"
    assert result["website"] == "http://sev.iseverance.com/"
    assert result["osm_url"] == "https://www.openstreetmap.org/way/369559505"
    assert result["naver_map_url"].startswith("https://map.naver.com/p/search/")
    assert result["kakao_map_url"].startswith("https://map.kakao.com/link/map/")
    assert " " not in result["naver_map_url"]
    assert "세브란스병원 서울특별시 서대문구 신촌동" in unquote(result["naver_map_url"])
    assert "세브란스병원,37.562262,126.940392" in unquote(result["kakao_map_url"])
    assert "요일별 영업시간" in payload["field_note"] and "naver_map_url" in payload["field_note"]
    # OSM 에 등록된 곳 중에서만 찾은 결과임을 밝힌다 (Capy 리뷰 3번).
    assert "OSM 에 등록된 곳 중에서" in payload["coverage_note"]

    # 돌려준 링크는 모두 공개 http/https 주소이고 KnownAddresses 가 '아는 주소'로 읽는다.
    urls = [link["url"] for link in payload["links"]]
    assert result["osm_url"] in urls and result["naver_map_url"] in urls
    assert result["kakao_map_url"] in urls
    assert all(safe_public_url(url) is not None for url in urls)
    known = KnownAddresses()
    known.add_result(json.dumps(payload, ensure_ascii=False))
    assert all(known.made_up(url) is False for url in urls)


async def test_text_search_fills_phone_and_opening_hours_when_osm_has_them():
    fake = FakeMaps(
        nominatim={
            "부산역": [
                {
                    **BUSAN_STATION_YEOK,
                    "extratags": {
                        "phone": "+82 51-678-6113",
                        "opening_hours": "Mo-Su 05:00-24:00",
                    },
                }
            ]
        }
    )
    payload = await make_places(fake).search("부산역")
    result = payload["results"][0]
    assert result["phone"] == "+82 51-678-6113"
    assert result["opening_hours"] == "Mo-Su 05:00-24:00"
    assert result["address"].startswith("부산역, 지하200, 중앙대로")


async def test_same_station_platforms_are_merged_and_limit_applies():
    fake = FakeMaps()
    payload = await make_places(fake).search("서울역", limit=5)
    # 300m 안의 같은 이름 승강장은 하나로 묶는다.
    assert payload["count"] == 1
    assert payload["results"][0]["name"] == "서울역"

    limited = await make_places(fake).search("부산역", limit=1)
    assert limited["count"] == 1


async def test_english_query_uses_english_accept_language():
    fake = FakeMaps(nominatim={"Seoul Station": [SEOUL_STATION]})
    await make_places(fake).search("Seoul Station")
    assert fake.nominatim_requests()[0].url.params["accept-language"] == "en"


async def test_north_korean_namesake_is_dropped_for_korean_queries():
    fake = FakeMaps()
    payload = await make_places(fake).search("판교")
    names = [result["name"] for result in payload["results"]]
    assert names == ["판교"]
    assert payload["results"][0]["address"].startswith("판교, 판교역로146번길")
    assert "조선민주주의인민공화국" not in json.dumps(payload, ensure_ascii=False)

    only_north = FakeMaps(nominatim={"판교": [PANGYO_NORTH_KOREA]})
    empty = await make_places(only_north).search("판교")
    assert empty["count"] == 0
    assert "찾지 못했습니다" in empty["message"]


async def test_place_missing_from_osm_returns_zero_with_map_links_not_fabrication():
    fake = FakeMaps(nominatim={})
    payload = await make_places(fake).search("파주 운정 연세탄탄정형외과")
    assert payload["count"] == 0
    assert payload["results"] == []
    assert "찾지 못했습니다" in payload["message"] and "지어내지 말고" in payload["message"]
    assert "네이버" in payload["message"] and "카카오" in payload["message"]
    # 검색어는 쿼리 파라미터·경로에 인코딩해 넣는다(공백·한글 그대로 노출되지 않음).
    naver = payload["map_search_links"]["naver"]
    kakao = payload["map_search_links"]["kakao"]
    assert naver.startswith("https://map.naver.com/p/search/") and " " not in naver
    assert "%20" in naver and "%ED%8C%8C%EC%A3%BC" in naver
    assert kakao.startswith("https://map.kakao.com/link/search/")
    urls = [link["url"] for link in payload["links"]]
    assert naver in urls and kakao in urls
    assert all(safe_public_url(url) is not None for url in urls)


# --- 개인·대명사 장소어 (Capy 리뷰 1번 막는 지적) ---


@pytest.mark.parametrize(
    "term",
    ["집", "우리집", "우리 집", "회사", "직장", "여기", "지금 여기", "현재 위치", "Home"],
)
async def test_personal_place_terms_are_not_geocoded(term):
    fake = FakeMaps()
    client = make_places(fake)
    with pytest.raises(PlaceError, match="기억에 저장된 주소") as search_error:
        await client.search(term)
    assert "정확한 장소/주소" in str(search_error.value)
    with pytest.raises(PlaceError, match="개인적"):
        await client.search("약국", near=term)
    with pytest.raises(PlaceError, match="개인적"):
        await client.search(f"{term} 주변 약국")
    with pytest.raises(PlaceError, match="개인적"):
        await client.directions(term, "서울역")
    with pytest.raises(PlaceError, match="개인적"):
        await client.directions(term, "서울역", "transit")
    # 위의 어느 것도 지오코딩·OSRM 요청을 하나도 보내지 않았다.
    assert fake.requests == []

    # 도착지가 개인 장소어면 출발지만 찾고 OSRM 은 부르지 않는다.
    fake_dest = FakeMaps()
    with pytest.raises(PlaceError, match="개인적"):
        await make_places(fake_dest).directions("서울역", term)
    assert fake_dest.nominatim_queries() == ["서울역"]
    assert fake_dest.osrm_paths == []


async def test_personal_place_terms_raise_tool_error_from_handlers():
    fake = FakeMaps()
    places_tool, directions_tool = build_places_tools(client=make_places(fake))
    with pytest.raises(ToolError, match="정확한 장소/주소"):
        await places_tool.handler({"query": "회사"})
    with pytest.raises(ToolError, match="기억에 저장된 주소"):
        await places_tool.handler({"query": "약국", "near": "집"})
    with pytest.raises(ToolError, match="개인적"):
        await directions_tool.handler({"origin": "집", "destination": "회사"})
    assert fake.requests == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("집", True),
        ("우리 집", True),
        ("지금 여기", True),
        ("현재 위치", True),
        ("현재위치", True),
        ("home", True),
        ("파주 운정", False),
        ("집밥식당", False),
        ("회사앞", False),
        ("운정", False),
    ],
)
def test_personal_place_detection_only_matches_whole_terms(text, expected):
    assert _is_personal_place(text) is expected


# --- 장소 검색: 주변 검색 ---


async def test_nearby_search_resolves_station_anchor_and_sorts_by_distance():
    fake = FakeMaps()
    payload = await make_places(fake, redact=None).search("강남역 주변 약국")

    # '강남역' 은 OSM 에 버스정류장만 있어 '강남' 역으로 한 번 더 찾는다.
    assert fake.nominatim_queries() == ["강남역", "강남"]
    assert len(fake.overpass_queries) == 1
    query = fake.overpass_queries[0]
    assert 'nwr["amenity"="pharmacy"](around:1500,37.497020,127.028007);' in query
    assert query.startswith("[out:json][timeout:10];")
    assert query.endswith("out center 100;")

    assert payload["mode"] == "nearby_search"
    assert payload["near"]["name"] == "강남"
    assert payload["near"]["query"] == "강남역"
    assert payload["category"] == "약국"
    assert payload["radius_m"] == 1500
    # distance_m 은 직선거리임을 밝힌다.
    assert "직선거리" in payload["distance_note"]
    results = payload["results"]
    # 이름 없는 약국과 200m 안의 같은 이름 중복은 빠지고, 가까운 순으로 정렬된다.
    assert [r["name"] for r in results] == ["가까운약국", "중간약국", "먼약국"]
    distances = [r["distance_m"] for r in results]
    assert distances == sorted(distances) and all(isinstance(d, int) for d in distances)
    assert distances[0] < 200 and distances[-1] > 1000
    nearest = results[0]
    assert nearest["category"] == "약국"
    assert nearest["osm_tag"] == "amenity=pharmacy"
    assert nearest["phone"] == "02-123-4567"
    assert nearest["opening_hours"] == "Mo-Fr 09:00-20:00"
    assert nearest["address"] == "강남대로 10"
    assert nearest["osm_url"] == "https://www.openstreetmap.org/node/11889283094"
    # 주소 태그가 없으면 지어내지 않고 '미확인'
    assert results[1]["address"] == "미확인" and results[1]["phone"] == "미확인"
    assert results[1]["osm_url"] == "https://www.openstreetmap.org/way/3"


async def test_nearby_search_accepts_explicit_near_argument():
    fake = FakeMaps()
    payload = await make_places(fake).search("약국", near="강남역")
    assert payload["mode"] == "nearby_search"
    assert payload["near"]["query"] == "강남역"
    assert payload["count"] == 3
    assert fake.nominatim_queries() == ["강남역", "강남"]


async def test_nearby_search_with_radius_and_limit():
    fake = FakeMaps()
    payload = await make_places(fake).search("강남역 주변 약국", radius_m=300, limit=1)
    assert "around:300," in fake.overpass_queries[0]
    assert payload["radius_m"] == 300
    assert payload["count"] == 1


async def test_nearby_unknown_category_uses_safe_name_regex():
    fake = FakeMaps(
        overpass=[
            {
                "type": "node",
                "id": 42,
                "lat": 37.4975,
                "lon": 127.0282,
                "tags": {"shop": "photo", "name": "강남사진관"},
            }
        ]
    )
    payload = await make_places(fake).search("강남역 주변 사진관")
    query = fake.overpass_queries[0]
    assert 'nwr["name"~"사진관"](around:1500,37.497020,127.028007);' in query
    assert "amenity" not in query
    assert payload["category"] == "사진관"
    assert payload["count"] == 1
    assert payload["results"][0]["name"] == "강남사진관"
    assert payload["results"][0]["category"] == "shop=photo"


async def test_nearby_category_with_overpass_syntax_cannot_inject_queries():
    fake = FakeMaps(overpass=[])
    category = '약국"](around:9999,0,0);--'
    payload = await make_places(fake).search("약국", near="강남역")
    payload_injected = await make_places(fake).search(category, near="강남역")
    assert payload["count"] == 0
    assert payload_injected["count"] == 0
    query = fake.overpass_queries[-1]
    assert query.count("around:") == 1
    assert '"](around:9999' not in query
    assert 'nwr["name"~"약국 around 9999 0 0"]' in query


async def test_nearby_empty_result_returns_links_and_message():
    fake = FakeMaps(overpass=[])
    payload = await make_places(fake).search("강남역 주변 약국")
    assert payload["count"] == 0 and payload["results"] == []
    assert "찾지 못했습니다" in payload["message"] and "radius_m" in payload["message"]
    assert payload["map_search_links"]["naver"].startswith("https://map.naver.com/p/search/")
    assert len(payload["links"]) == 2


async def test_nearby_falls_back_to_text_search_when_anchor_cannot_be_found():
    fake = FakeMaps(
        nominatim={"카페 리몽": [{"osm_type": "node", "osm_id": 7, "lat": "37.7", "lon": "126.8",
                                  "category": "amenity", "type": "cafe", "name": "카페 리몽",
                                  "display_name": "카페 리몽, 백호길, 운정동, 파주시, 경기도",
                                  "address": {"city": "파주시", "country_code": "kr"}}]}
    )
    # '스타벅스 강남 카페' → anchor '스타벅스 강남' 이 없으면 원래 문장으로 일반 검색
    payload = await make_places(fake).search("스타벅스 강남 카페")
    assert payload["mode"] == "text_search"
    assert fake.nominatim_queries() == ["스타벅스 강남", "스타벅스 강남 카페"]
    assert payload["count"] == 0

    # 업종 낱말이 앞에 온 상호명은 주변 검색으로 보지 않는다.
    fake2 = FakeMaps()
    await make_places(fake2).search("카페 리몽")
    assert fake2.nominatim_queries() == ["카페 리몽"]
    assert fake2.overpass_queries == []


@pytest.mark.parametrize(
    ("word", "expected_tags"),
    [
        ("정형외과", ["clinic", "doctors"]),
        ("내과", ["clinic", "doctors"]),
        ("소아과", ["clinic", "doctors"]),
        ("피부과", ["clinic", "doctors"]),
        ("안과", ["clinic", "doctors"]),
        ("치과", ["dentist"]),
    ],
)
async def test_specialty_words_map_to_osm_health_tags(word, expected_tags):
    fake = FakeMaps(overpass=[])
    # '운정 정형외과' 처럼 '지역 + 진료과' 가 주변 검색으로 간다.
    payload = await make_places(fake).search(f"운정 {word}")
    assert payload["mode"] == "nearby_search"
    assert payload["near"]["name"] == "운정"
    query = fake.overpass_queries[0]
    assert query.count("nwr[") == len(expected_tags)
    for tag in expected_tags:
        assert f'nwr["amenity"="{tag}"](around:1500,37.725329,126.767045);' in query
    assert payload["category"] == word
    if word in ("정형외과", "내과", "소아과", "피부과", "안과"):
        assert "진료과" in payload["category_note"]
    else:
        assert "category_note" not in payload


async def test_text_search_reports_other_same_name_candidates_in_other_districts():
    fake = FakeMaps()
    payload = await make_places(fake).search("시청역", limit=1)
    # limit 1 이라 첫 후보만 결과에 있지만, 다른 시·군·구의 같은 이름 후보를 other_matches 로 알린다.
    assert payload["count"] == 1
    first = payload["results"][0]
    assert first["name"] == "시청역" and first["address"].startswith("시청역, 세종대로")
    others = first["other_matches"]
    assert len(others) == 3  # 최대 3개
    assert all(set(item) == {"name", "address"} for item in others)
    text = " ".join(item["address"] for item in others)
    assert "부산광역시" in text and "대전광역시" in text and "인천광역시" in text
    assert "서울특별시" not in text
    assert all(item["name"] == "시청역" for item in others)


async def test_nearby_anchor_reports_other_same_name_candidates_in_other_districts():
    fake = FakeMaps()
    payload = await make_places(fake).search("약국", near="시청역")
    near = payload["near"]
    assert near["name"] == "시청역" and near["address"].startswith("시청역, 세종대로")
    assert near["latitude"] == 37.564718 and near["longitude"] == 126.97715
    others = near["other_matches"]
    assert len(others) == 3
    text = " ".join(item["address"] for item in others)
    assert "부산광역시" in text and "대전광역시" in text and "인천광역시" in text
    assert "서울특별시" not in text
    # 서울 시청역 좌표로 주변 검색을 했다.
    assert "(around:1500,37.564718,126.977150)" in fake.overpass_queries[0]


# --- 길찾기 ---


async def test_directions_drive_returns_distance_duration_summary_and_links():
    fake = FakeMaps()
    payload = await make_places(fake).directions("파주 운정", "신촌 세브란스병원", "drive")

    assert fake.nominatim_queries() == ["파주 운정", "신촌 세브란스병원"]
    assert len(fake.osrm_paths) == 1
    osrm_request = next(r for r in fake.requests if r.url.host == "routing.openstreetmap.de")
    assert osrm_request.url.path == (
        "/routed-car/route/v1/driving/126.767045,37.725329;126.940392,37.562262"
    )
    assert osrm_request.url.params["overview"] == "false"
    assert osrm_request.url.params["alternatives"] == "false"
    assert osrm_request.url.params["steps"] == "false"

    assert payload["mode"] == "drive" and payload["mode_label"] == "자가용"
    assert payload["supported"] is True
    assert "ambiguous" not in payload and "route_found" not in payload
    assert payload["distance_m"] == 32420
    assert payload["distance_km"] == 32.4
    assert payload["duration_seconds"] == 1902
    assert payload["duration_minutes"] == 31.7
    assert payload["duration_text"] == "약 32분"
    assert payload["summary"] == "운정 → 세브란스병원 자가용 약 32분, 32.4km (OSRM 추정)"
    assert "실시간 교통" in payload["disclaimer"] and "추정" in payload["summary"]
    assert payload["origin"]["name"] == "운정"
    assert payload["origin"]["query"] == "파주 운정"
    assert payload["origin"]["osm_url"] == "https://www.openstreetmap.org/node/4699450803"
    assert payload["origin"]["country_code"] == "kr"
    assert payload["destination"]["name"] == "세브란스병원"
    assert "other_matches" not in payload["origin"]
    assert "other_matches" not in payload["destination"]
    assert payload["destination"]["osm_url"] == "https://www.openstreetmap.org/way/369559505"

    naver = payload["map_links"]["naver_directions"]
    kakao = payload["map_links"]["kakao_directions"]
    assert naver.startswith("https://map.naver.com/p/directions/")
    assert naver.endswith("/-/car")
    assert "126.767045,37.725329" in naver
    assert kakao.startswith("https://map.kakao.com/link/by/car/")
    assert "37.725329,126.767045" in kakao
    urls = [link["url"] for link in payload["links"]]
    assert naver in urls and kakao in urls
    assert all(safe_public_url(url) is not None for url in urls)
    known = KnownAddresses()
    known.add_result(json.dumps(payload, ensure_ascii=False))
    assert all(known.made_up(url) is False for url in urls)


@pytest.mark.parametrize(
    ("mode", "profile", "kakao_mode", "naver_mode"),
    [
        ("walk", "routed-foot", "walk", "walk"),
        ("bike", "routed-bike", "bicycle", "bike"),
    ],
)
async def test_directions_walk_and_bike_use_matching_profiles(mode, profile, kakao_mode, naver_mode):
    fake = FakeMaps()
    payload = await make_places(fake).directions("서울역", "세브란스병원", mode)
    osrm_request = next(r for r in fake.requests if r.url.host == "routing.openstreetmap.de")
    assert osrm_request.url.path.startswith(f"/{profile}/route/v1/driving/")
    assert payload["map_links"]["naver_directions"].endswith(f"/-/{naver_mode}")
    assert f"/link/by/{kakao_mode}/" in payload["map_links"]["kakao_directions"]
    assert payload["supported"] is True


@pytest.mark.parametrize(
    ("times", "expected"),
    [
        (
            {"leave_at": "2027-01-18T11:00", "arrive_by": "2027-01-18T11:20"},
            "길이 막히지 않을 때: 11:00 출발 + 이동 32분 = 11:32 예상 도착, 11:20 보다 12분 늦음. "
            "권하는 출발: 10:20 (막힐 때와 주차, 걷기를 어림해 28분 더함. 출퇴근 시간이나 눈, 비면 더 일찍)",
        ),
        (
            {"leave_at": "2027-01-18(월) 11:00", "arrive_by": "2027-01-18T04:00:00+00:00"},
            "길이 막히지 않을 때: 11:00 출발 + 이동 32분 = 11:32 예상 도착, 13:00 까지 1시간 28분 여유",
        ),
        (
            {"leave_at": "2027-01-18T11:00", "arrive_by": "2027-01-18T11:32"},
            "길이 막히지 않을 때: 11:00 출발 + 이동 32분 = 11:32 예상 도착, 11:32 까지 0분 여유라 빠듯함. "
            "권하는 출발: 10:30 (막힐 때와 주차, 걷기를 어림해 30분 더함. 출퇴근 시간이나 눈, 비면 더 일찍)",
        ),
        (
            {"arrive_by": "2027-01-18T06:30"},
            "권하는 출발: 05:30 (막힐 때와 주차, 걷기를 어림해 28분 더함. 출퇴근 시간이나 눈, 비면 더 일찍). "
            "길이 막히지 않을 때: 이동 32분. 05:58 에 나서면 여유가 0분이니 출발 시각으로 권하지 않는다",
        ),
        (
            {"leave_at": "2027-01-18T23:40"},
            "길이 막히지 않을 때: 23:40 출발 + 이동 32분 = 01-19 00:12 예상 도착",
        ),
        (
            {"leave_at": "2027-01-18T11:00", "arrive_by": "2027-01-18T11:20", "mode": "walk"},
            "추정: 11:00 출발 + 이동 32분 = 11:32 예상 도착, 11:20 보다 12분 늦음. "
            "권하는 출발: 10:35 (헤매거나 기다릴 때를 어림해 13분 더함)",
        ),
        ({}, None),
    ],
)
async def test_directions_counts_the_arrival_for_the_model(times, expected):
    _, tool = build_places_tools(client=make_places())
    result = await tool.handler({"origin": "파주 운정", "destination": "신촌 세브란스병원", **times})
    assert json.loads(result).get("arrival") == expected


async def test_a_long_drive_is_not_advised_hours_too_early():
    far = {**OSRM_OK, "routes": [{"distance": 390_000.0, "duration": 16_200.0, "legs": []}]}
    _, tool = build_places_tools(client=make_places(FakeMaps(osrm=far)))
    asked = {"origin": "파주 운정", "destination": "신촌 세브란스병원", "arrive_by": "2027-01-18T10:00"}
    arrival = json.loads(await tool.handler(asked))["arrival"]
    assert arrival.startswith("권하는 출발: 04:20 (막힐 때와 주차, 걷기를 어림해 1시간 10분 더함.")


async def test_directions_transit_without_a_route_does_not_guess_the_arrival():
    fake = FakeMaps({**DEFAULT_NOMINATIM, "도동항": [DODONG_PORT]})
    _, tool = build_places_tools(client=make_places(fake))
    result = await tool.handler({
        "origin": "도동항", "destination": "신촌 세브란스병원", "mode": "transit",
        "leave_at": "2027-01-18T11:00", "arrive_by": "2027-01-18T11:20",
    })
    expected = "이동 시간을 몰라 제때 도착하는지 계산하지 못함. 어림한 시간도 적지 않는다"
    assert json.loads(result)["arrival"] == expected


async def test_directions_transit_counts_from_the_timetable_and_keeps_the_map_links():
    fake = FakeMaps()
    _, tool = build_places_tools(client=make_places(fake))
    result = json.loads(await tool.handler({
        "origin": "파주 운정", "destination": "신촌 세브란스병원", "mode": "transit",
        "leave_at": "2027-01-18T11:00", "arrive_by": "2027-01-18T11:20",
    }))
    assert result["supported"] is True and 40 <= result["duration_minutes"] <= 90
    assert "늦음" in result["arrival"] and "제때 가려면" in result["arrival"]
    assert "운정역 경의중앙선" in result["routes"][0]["steps"][0]
    assert result["last_departure"] and "경의중앙선 20" in result["timetable_dates"]
    assert "GTX-A(운정중앙~서울)" in result["not_counted"]
    assert "공공데이터포털" in result["source"] and "버스는 넣지 않았고" in result["disclaimer"]
    assert "/-/transit" in result["map_links"]["naver_directions"]
    assert fake.osrm_paths == []


async def test_directions_gives_both_the_car_and_the_trains_when_the_mode_is_not_said():
    fake = FakeMaps()
    _, tool = build_places_tools(client=make_places(fake))
    asked = {
        "origin": "파주 운정", "destination": "신촌 세브란스병원", "leave_at": "2027-01-18T11:00",
    }
    result = json.loads(await tool.handler(asked))
    assert result["mode"] == "drive" and result["duration_minutes"] == 31.7
    transit = result["transit"]
    assert transit["supported"] is True and "대중교통" in transit["summary"] and transit["arrival"]
    assert transit["steps"] and "/-/transit" in transit["naver_directions"]
    assert "공공데이터포털" in transit["source"] and "버스" in transit["notice"]
    assert "transit" not in json.loads(await tool.handler({**asked, "mode": "drive"}))


async def test_directions_says_why_there_is_no_transit_beside_the_car():
    fake = FakeMaps({**DEFAULT_NOMINATIM, "도동항": [DODONG_PORT]})
    _, tool = build_places_tools(client=make_places(fake))
    result = json.loads(await tool.handler({"origin": "도동항", "destination": "신촌 세브란스병원"}))
    assert result["duration_minutes"] == 31.7
    assert result["transit"]["supported"] is False and "1.5km" in result["transit"]["reason"]


@pytest.mark.parametrize("value", ["2027-01-18", "11:00", "오전 11시", 11])
async def test_directions_asks_again_for_a_time_it_cannot_read(value):
    fake = FakeMaps()
    _, tool = build_places_tools(client=make_places(fake))
    with pytest.raises(ToolError, match="leave_at 은 2027-01-18T11:00 형식"):
        await tool.handler({"origin": "서울역", "destination": "세브란스병원", "leave_at": value})
    assert fake.requests == []


async def test_directions_transit_reports_unsupported_without_fake_estimates():
    fake = FakeMaps({**DEFAULT_NOMINATIM, "도동항": [DODONG_PORT]})
    payload = await make_places(fake).directions("도동항", "부산역", "transit")

    assert payload["mode"] == "transit" and payload["mode_label"] == "대중교통"
    assert payload["supported"] is False
    for key in ("distance_m", "distance_km", "duration_seconds", "duration_minutes", "summary"):
        assert key not in payload
    assert "OSRM" in payload["message"] and "대중교통" in payload["message"]
    assert "지어내지 않고" in payload["message"]
    assert "아는 노선이나 어림한 시간을 덧붙이지 말고" in payload["message"]
    assert "/-/transit" in payload["map_links"]["naver_directions"]
    assert "/link/by/traffic/" in payload["map_links"]["kakao_directions"]
    # 대중교통은 OSRM 을 부르지 않는다(추정치를 만들지 않는다).
    assert fake.osrm_paths == []
    assert payload["destination"]["name"] == "부산"


async def test_directions_station_suffix_fallback_for_origin():
    fake = FakeMaps(nominatim={**DEFAULT_NOMINATIM, "서울역": [SEOUL_STATION]})
    payload = await make_places(fake).directions("강남역", "서울역", "drive")
    assert fake.nominatim_queries() == ["강남역", "강남", "서울역"]
    assert payload["origin"]["name"] == "강남"
    assert payload["origin"]["latitude"] == 37.49702
    assert payload["origin"]["longitude"] == 127.028007
    assert payload["destination"]["name"] == "서울역"


async def test_directions_unknown_place_names_the_endpoint():
    fake = FakeMaps(nominatim={"서울역": [SEOUL_STATION]})
    with pytest.raises(PlaceError, match="도착지") as raised:
        await make_places(fake).directions("서울역", "없는장소")
    assert "찾지 못했습니다" in str(raised.value)
    assert fake.osrm_paths == []

    with pytest.raises(PlaceError, match="출발지"):
        await make_places(fake).directions("없는장소", "서울역")


async def test_directions_other_same_name_candidates_are_reported_not_silently_used():
    fake = FakeMaps()
    payload = await make_places(fake).directions("서울역", "시청역", "drive")
    assert payload["origin"]["name"] == "서울역"
    assert "other_matches" not in payload["origin"]
    destination = payload["destination"]
    assert destination["name"] == "시청역"
    assert destination["address"].startswith("시청역, 세종대로")
    others = destination["other_matches"]
    assert len(others) == 3  # 최대 3개
    assert all(set(item) == {"name", "address"} for item in others)
    text = " ".join(item["address"] for item in others)
    assert "부산광역시" in text and "대전광역시" in text and "인천광역시" in text
    assert "서울특별시" not in text
    # 같은 나라 안의 길찾기는 그대로 계산한다.
    assert "ambiguous" not in payload and payload["distance_m"] == 32420


async def test_directions_different_countries_returns_ambiguous_without_route():
    fake = FakeMaps(nominatim={"서울역": [SEOUL_STATION], "중앙역": [ANTWERP_CENTRAL]})
    payload = await make_places(fake).directions("서울역", "중앙역", "drive")

    # 나라가 다르면 OSRM 을 부르지 않고 시간·거리를 내지 않는다.
    assert fake.osrm_paths == []
    assert payload["ambiguous"] is True and payload["supported"] is False
    for key in (
        "distance_m",
        "distance_km",
        "duration_seconds",
        "duration_minutes",
        "duration_text",
        "summary",
    ):
        assert key not in payload
    assert "서로 다른 나라" in payload["message"]
    assert "어느 곳인지" in payload["message"] or "두 곳이 맞는지" in payload["message"]
    # 찾은 두 곳의 이름·주소를 보여 준다.
    assert payload["origin"]["name"] == "서울역"
    assert payload["origin"]["address"].startswith("서울역, 378, 청파로")
    assert payload["origin"]["country_code"] == "kr"
    assert payload["destination"]["name"] == "중앙역"
    assert payload["destination"]["address"].startswith("중앙역, 키에르스트라트")
    assert payload["destination"]["country_code"] == "be"
    assert "서울역" in payload["message"] and "중앙역" in payload["message"]
    assert "벨기에" in payload["message"]
    # 지도 링크는 함께 돌려주고, KnownAddresses 가 아는 주소로 읽는다.
    naver = payload["map_links"]["naver_directions"]
    kakao = payload["map_links"]["kakao_directions"]
    urls = [link["url"] for link in payload["links"]]
    assert naver in urls and kakao in urls
    assert all(safe_public_url(url) is not None for url in urls)
    known = KnownAddresses()
    known.add_result(json.dumps(payload, ensure_ascii=False))
    assert all(known.made_up(url) is False for url in urls)

    # 대중교통 모드여도 나라가 다르면 ambiguous 안내를 먼저 돌려준다.
    transit = await make_places(fake).directions("서울역", "중앙역", "transit")
    assert transit["ambiguous"] is True and "서로 다른 나라" in transit["message"]


async def test_directions_same_country_namesake_is_not_flagged_ambiguous():
    fake = FakeMaps()
    payload = await make_places(fake).directions("서울역", "부산역", "drive")
    assert "ambiguous" not in payload
    assert payload["destination"]["country_code"] == "kr"
    assert payload["distance_m"] == 32420


@pytest.mark.parametrize("code", ["NoRoute", "NoSegment"])
async def test_osrm_no_route_http_400_returns_guidance_and_map_links(code):
    # 실제 OSRM 은 길이 없을 때 HTTP 400 + {"code": "NoRoute"} 를 돌려준다.
    fake = FakeMaps(
        osrm=httpx.Response(
            400, json={"code": code, "message": "Impossible route between points"}
        )
    )
    payload = await make_places(fake).directions("서울역", "세브란스병원", "drive")

    assert payload["route_found"] is False and payload["supported"] is False
    assert "자동 경로를 찾지 못했습니다" in payload["message"]
    assert "지도 링크로 확인해 주세요" in payload["message"]
    assert code in payload["message"]
    for key in (
        "distance_m",
        "distance_km",
        "duration_seconds",
        "duration_minutes",
        "duration_text",
        "summary",
    ):
        assert key not in payload
    # 네이버·카카오 길찾기 링크를 함께 돌려주고, KnownAddresses 가 아는 주소로 읽는다.
    naver = payload["map_links"]["naver_directions"]
    kakao = payload["map_links"]["kakao_directions"]
    links = {link["text"]: link["url"] for link in payload["links"]}
    assert links["네이버 지도 자가용 길찾기"] == naver
    assert links["카카오맵 자가용 길찾기"] == kakao
    urls = list(links.values())
    assert all(safe_public_url(url) is not None for url in urls)
    known = KnownAddresses()
    known.add_result(json.dumps(payload, ensure_ascii=False))
    assert all(known.made_up(url) is False for url in urls)


async def test_osrm_no_route_in_success_body_also_returns_guidance():
    fake = FakeMaps(osrm={"code": "NoRoute", "routes": []})
    payload = await make_places(fake).directions("서울역", "세브란스병원", "drive")
    assert payload["route_found"] is False
    assert "자동 경로를 찾지 못했습니다" in payload["message"]


async def test_osrm_http_400_with_other_code_is_still_an_error():
    fake = FakeMaps(osrm=httpx.Response(400, json={"code": "InvalidQuery", "message": "bad"}))
    with pytest.raises(PlaceError, match="HTTP 400"):
        await make_places(fake).directions("서울역", "세브란스병원", "drive")


async def test_osrm_error_code_and_missing_route_are_reported():
    bad = FakeMaps(osrm={"code": "InvalidQuery", "routes": []})
    with pytest.raises(PlaceError, match="OSRM 길찾기가 실패했습니다"):
        await make_places(bad).directions("서울역", "세브란스병원", "drive")

    empty = FakeMaps(osrm={"code": "Ok", "routes": []})
    with pytest.raises(PlaceError, match="경로가 없습니다"):
        await make_places(empty).directions("서울역", "세브란스병원", "drive")

    broken = FakeMaps(osrm={"code": "Ok", "routes": [{"distance": "x"}]})
    with pytest.raises(PlaceError, match="거리·시간을 해석하지 못했습니다"):
        await make_places(broken).directions("서울역", "세브란스병원", "drive")


# --- 실패·타임아웃·응답 크기 ---


async def test_nominatim_http_error_is_reported_without_retry():
    fake = FakeMaps(nominatim={"서울역": httpx.Response(500, text="internal error")})
    with pytest.raises(PlaceError, match="HTTP 500"):
        await make_places(fake).search("서울역")
    assert len(fake.requests) == 1


async def test_nominatim_rate_limit_is_reported():
    fake = FakeMaps(nominatim={"서울역": httpx.Response(429, text="too many requests")})
    with pytest.raises(PlaceError, match="한도"):
        await make_places(fake).search("서울역")


async def test_connection_error_is_reported_honestly():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    client = PlacesClient(transport=httpx.MockTransport(handler), nominatim_min_interval=0.0)
    with pytest.raises(PlaceError, match="연결하지 못했습니다"):
        await client.search("서울역")


async def test_malformed_json_is_reported_honestly():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="<html>oops</html>"))
    client = PlacesClient(transport=transport, nominatim_min_interval=0.0)
    with pytest.raises(PlaceError, match="해석하지 못했습니다"):
        await client.search("서울역")


async def test_timeout_is_reported_and_not_retried():
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("timed out", request=request)

    client = PlacesClient(
        timeout_seconds=1, transport=httpx.MockTransport(handler), nominatim_min_interval=0.0
    )
    with pytest.raises(PlaceError, match="응답하지 않아"):
        await client.search("서울역")
    assert len(calls) == 1


async def test_slow_response_is_cut_at_the_search_timeout():
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        await asyncio.sleep(5)
        return httpx.Response(200, json=[SEOUL_STATION])

    client = PlacesClient(
        timeout_seconds=0.1, transport=httpx.MockTransport(handler), nominatim_min_interval=0.0
    )
    with pytest.raises(PlaceError, match="초 안에"):
        await client.search("서울역")
    assert len(calls) == 1


async def test_oversized_response_is_rejected():
    big = json.dumps({"results": [SEOUL_STATION], "pad": "가" * 20_000})
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=big))
    client = PlacesClient(
        max_response_bytes=1_000, transport=transport, nominatim_min_interval=0.0
    )
    with pytest.raises(PlaceError, match="너무 커서"):
        await client.search("서울역")


async def test_overpass_runtime_error_remark_is_reported():
    fake = FakeMaps(
        overpass=httpx.Response(
            200, json={"version": 0.6, "remark": "runtime error: Query timed out in line 3"}
        )
    )
    with pytest.raises(PlaceError, match="Overpass"):
        await make_places(fake).search("강남역 주변 약국")


async def test_overpass_malformed_response_is_reported():
    fake = FakeMaps(overpass={})
    with pytest.raises(PlaceError, match="해석하지 못했습니다"):
        await make_places(fake).search("강남역 주변 약국")


async def test_overpass_non_object_json_is_reported_not_attribute_error():
    fake = FakeMaps(overpass=httpx.Response(200, json=[{"name": "약국"}]))
    with pytest.raises(PlaceError, match="해석하지 못했습니다"):
        await make_places(fake).search("강남역 주변 약국")


async def test_osrm_non_object_json_is_reported_not_attribute_error():
    fake = FakeMaps(osrm=[1, 2, 3])
    with pytest.raises(PlaceError, match="해석하지 못했습니다"):
        await make_places(fake).directions("서울역", "세브란스병원", "drive")


# --- 볼트 비밀값 보호 ---


async def test_secret_in_query_is_not_sent_and_result_is_redacted():
    fake = FakeMaps()
    client = make_places(fake, redact=redact)
    with pytest.raises(PlaceError, match="비밀값"):
        await client.search(f"서울역 {PASSWORD}")
    with pytest.raises(PlaceError, match="비밀값"):
        await client.search("약국", near=f"강남역 {PASSWORD}")
    with pytest.raises(PlaceError, match="비밀값"):
        await client.directions("서울역", f"세브란스 {PASSWORD}", "drive")
    assert fake.requests == []


async def test_result_text_is_redacted():
    leaky = {**SEVERANCE, "name": f"세브란스 {PASSWORD}", "display_name": f"세브란스 {PASSWORD}, 서울"}
    fake = FakeMaps(nominatim={"세브란스병원": [leaky]})
    payload = await make_places(fake, redact=redact).search("세브란스병원")
    text = json.dumps(payload, ensure_ascii=False)
    assert PASSWORD not in text
    assert "[볼트 값 숨김]" in payload["results"][0]["name"]
    assert "[볼트 값 숨김]" in payload["results"][0]["address"]


# --- Nominatim 요청 간격 ---


async def test_nominatim_requests_are_spaced_by_the_minimum_interval():
    stamps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        stamps.append(time.monotonic())
        query = request.url.params.get("q", "")
        if request.url.host == "nominatim.openstreetmap.org":
            return httpx.Response(200, json=DEFAULT_NOMINATIM.get(query, []))
        return httpx.Response(200, json=OSRM_OK)

    client = PlacesClient(
        transport=httpx.MockTransport(handler), nominatim_min_interval=0.05
    )
    await client.directions("서울역", "세브란스병원", "drive")
    assert len(stamps) == 3  # Nominatim 2번 + OSRM 1번
    assert stamps[1] - stamps[0] >= 0.04


# --- 레지스트리·핸들러·런타임 ---


def test_registry_registers_places_and_directions_as_low_risk_untrusted_tools():
    registry = build_default_registry(Settings(_env_file=None))
    names = [spec.name for spec in registry.specs]
    assert names.count("places_search") == 1
    assert names.count("directions") == 1

    places = registry.get("places_search")
    assert places is not None and places.risk is RiskLevel.LOW
    assert places.title == "장소 검색"
    assert places.returns_untrusted is True
    assert registry.returns_untrusted("places_search") is True
    assert places.spec.parameters["required"] == ["query"]
    assert set(places.spec.parameters["properties"]) == {"query", "near", "limit", "radius_m"}
    places_description = places.spec.description
    assert "OpenStreetMap" in places_description
    assert "naver_map_url" in places_description and "browser_open_url" in places_description
    assert "지어내지 말고" in places_description and "미확인" in places_description
    assert "등록된 곳 중에서" in places_description and "직선거리" in places_description
    assert "other_matches" in places_description and "개인·대명사" in places_description

    directions = registry.get("directions")
    assert directions is not None and directions.risk is RiskLevel.LOW
    assert directions.title == "길찾기"
    assert directions.returns_untrusted is True
    assert registry.returns_untrusted("directions") is True
    assert directions.spec.parameters["required"] == ["origin", "destination"]
    assert set(directions.spec.parameters["properties"]) == {
        "origin", "destination", "mode", "leave_at", "arrive_by"
    }
    assert directions.spec.parameters["properties"]["mode"]["enum"] == [
        "drive",
        "walk",
        "bike",
        "transit",
    ]
    directions_description = directions.spec.description
    assert "OSRM" in directions_description and "transit" in directions_description
    assert "supported=false" in directions_description and "지어내지" in directions_description
    assert "ambiguous=true" in directions_description and "other_matches" in directions_description
    assert "route_found=false" in directions_description


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"query": ""},
        {"query": "   "},
        {"query": 123},
        {"query": "가" * (MAX_QUERY_CHARS + 1)},
        {"query": "약국", "near": 123},
        {"query": "약국", "limit": 0},
        {"query": "약국", "limit": 11},
        {"query": "약국", "limit": True},
        {"query": "약국", "radius_m": 50},
        {"query": "약국", "radius_m": 6000},
        {"query": "약국", "radius_m": "500"},
    ],
)
async def test_places_search_handler_rejects_bad_arguments_without_any_request(arguments):
    fake = FakeMaps()
    tool = build_places_tools(client=make_places(fake))[0]
    with pytest.raises(ToolError):
        await tool.handler(arguments)
    assert fake.requests == []


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"origin": "", "destination": "서울역"},
        {"origin": "서울역"},
        {"origin": "서울역", "destination": "  "},
        {"origin": 1, "destination": "서울역"},
        {"origin": "서울역", "destination": "세브란스병원", "mode": 5},
        {"origin": "서울역", "destination": "세브란스병원", "mode": "teleport"},
    ],
)
async def test_directions_handler_rejects_bad_arguments_without_any_request(arguments):
    fake = FakeMaps()
    tool = build_places_tools(client=make_places(fake))[1]
    with pytest.raises(ToolError):
        await tool.handler(arguments)
    assert fake.requests == []


async def test_handlers_return_json_payload_and_turn_failure_into_tool_error():
    fake = FakeMaps()
    places_tool, directions_tool = build_places_tools(client=make_places(fake))
    payload = json.loads(await places_tool.handler({"query": "세브란스병원"}))
    assert payload["results"][0]["name"] == "세브란스병원"
    assert payload["untrusted"] is True

    route = json.loads(
        await directions_tool.handler(
            {"origin": "서울역", "destination": "세브란스병원", "mode": "drive"}
        )
    )
    assert route["distance_m"] == 32420

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    broken = make_places(FakeMaps(), transport=httpx.MockTransport(failing))
    places_tool, directions_tool = build_places_tools(client=broken)
    with pytest.raises(ToolError, match="HTTP 503"):
        await places_tool.handler({"query": "세브란스병원"})
    with pytest.raises(ToolError, match="HTTP 503"):
        await directions_tool.handler({"origin": "서울역", "destination": "세브란스병원"})


def test_runtime_registers_places_tools_and_refuses_vault_secret(make_client):  # noqa: F811
    client = make_client(vault_key=KEY)
    runtime = client.app.state.runtime
    for name in ("places_search", "directions"):
        tool = runtime.tools.get(name)
        assert tool is not None
        assert tool.risk is RiskLevel.LOW
        assert tool.returns_untrusted is True

    item = add(client)
    inject(client, item["id"])  # PASSWORD 가 가릴 값으로 등록된다
    tool = runtime.tools.get("places_search")
    with pytest.raises(ToolError, match="비밀값"):
        client.portal.call(tool.handler, {"query": f"서울 {PASSWORD}"})
    directions = runtime.tools.get("directions")
    with pytest.raises(ToolError, match="비밀값"):
        client.portal.call(
            directions.handler, {"origin": "서울역", "destination": f"세브란스 {PASSWORD}"}
        )
