"""생활 정보 툴: 장소 검색(places_search)과 길찾기(directions) 테스트.

실제 외부 네트워크 없이 httpx.MockTransport 로 OpenStreetMap Nominatim·Overpass·OSRM 응답을
흉내 낸다. 정상 파싱, 주변 검색('지역 + 업종'), 한국어 지명 모호성·북한 오탐 제외, OSM에 없는
장소의 0건+지도 링크 안내, 실패·타임아웃·응답 크기 초과, 대중교통 미지원 안내, 볼트 비밀값 보호,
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
                "tags": {"amenity": "clinic", "name": "강남정형외과의원"},
            }
        ]
    )
    payload = await make_places(fake).search("강남역 주변 정형외과")
    query = fake.overpass_queries[0]
    assert 'nwr["name"~"정형외과"](around:1500,37.497020,127.028007);' in query
    assert "amenity" not in query
    assert payload["category"] == "정형외과"
    assert payload["count"] == 1
    assert payload["results"][0]["name"] == "강남정형외과의원"
    assert payload["results"][0]["category"] == "의원"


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
    assert payload["destination"]["name"] == "세브란스병원"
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


async def test_directions_transit_reports_unsupported_without_fake_estimates():
    fake = FakeMaps()
    payload = await make_places(fake).directions("서울역", "부산역", "transit")

    assert payload["mode"] == "transit" and payload["mode_label"] == "대중교통"
    assert payload["supported"] is False
    for key in ("distance_m", "distance_km", "duration_seconds", "duration_minutes", "summary"):
        assert key not in payload
    assert "OSRM" in payload["message"] and "대중교통" in payload["message"]
    assert "지어내지 않고" in payload["message"]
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


@pytest.mark.parametrize("code", ["NoRoute", "NoSegment"])
async def test_osrm_no_route_is_reported_honestly(code):
    fake = FakeMaps(osrm={"code": code, "routes": []})
    with pytest.raises(PlaceError, match="경로를 찾지 못했습니다"):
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

    directions = registry.get("directions")
    assert directions is not None and directions.risk is RiskLevel.LOW
    assert directions.title == "길찾기"
    assert directions.returns_untrusted is True
    assert registry.returns_untrusted("directions") is True
    assert directions.spec.parameters["required"] == ["origin", "destination"]
    assert set(directions.spec.parameters["properties"]) == {"origin", "destination", "mode"}
    assert directions.spec.parameters["properties"]["mode"]["enum"] == [
        "drive",
        "walk",
        "bike",
        "transit",
    ]
    directions_description = directions.spec.description
    assert "OSRM" in directions_description and "transit" in directions_description
    assert "supported=false" in directions_description and "지어내지" in directions_description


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
