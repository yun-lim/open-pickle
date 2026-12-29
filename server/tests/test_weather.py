"""생활 정보 툴: 날씨(get_weather) 테스트.

실제 외부 네트워크 없이 httpx.MockTransport 로 Open-Meteo 지명 검색·예보 응답을 흉내 낸다.
정상 조회(서울·파주 운정·영어 지명), 특정 날짜, 날짜 검증, 지명 미검색, HTTP 오류·타임아웃·
응답 크기 초과, 볼트 비밀값 보호, 레지스트리·런타임 등록을 검증한다.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.approvals import receipt
from app.config import Settings
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools.registry import Tool, ToolError, ToolOutcome, ToolRegistry, build_default_registry
from app.tools.weather import (
    MAX_LOCATION_CHARS,
    WeatherClient,
    WeatherError,
    build_weather_tool,
    describe_weather,
    found_elsewhere,
)

from .conftest import make_client  # noqa: F401
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import wait_for_task
from .test_vault import KEY, PASSWORD, add, inject

START = date(2026, 12, 27)  # 일요일

SEOUL = {
    "id": 1835848,
    "name": "서울특별시",
    "latitude": 37.566,
    "longitude": 126.978,
    "admin1": "서울특별시",
    "country": "대한민국",
    "country_code": "KR",
    "timezone": "Asia/Seoul",
    "population": 10349312,
}
SEOUL_EN = {
    "name": "Seoul",
    "latitude": 37.566,
    "longitude": 126.978,
    "admin1": "Seoul",
    "country": "South Korea",
    "country_code": "KR",
    "timezone": "Asia/Seoul",
    "population": 10349312,
}
PAJU = {
    "name": "파주",
    "latitude": 37.83278,
    "longitude": 126.81694,
    "admin1": "경기도",
    "admin2": "파주시",
    "admin3": "파주읍",
    "country": "대한민국",
    "country_code": "KR",
    "timezone": "Asia/Seoul",
}
UNJEONG_JEONNAM = {
    "name": "운정",
    "latitude": 34.64889,
    "longitude": 126.97417,
    "admin1": "전라남도",
    "admin2": "장흥군",
    "admin3": "안양면",
    "country": "대한민국",
    "country_code": "KR",
    "timezone": "Asia/Seoul",
}
UNJEONG_PAJU = {
    "name": "운정",
    "latitude": 37.72806,
    "longitude": 126.76889,
    "admin1": "경기도",
    "admin2": "파주시",
    "country": "대한민국",
    "country_code": "KR",
    "timezone": "Asia/Seoul",
}
# 실제 Open-Meteo 처럼 '일산' 은 강원도 화천군의 작은 동네 하나만 돌려준다(인구 정보 없음).
ILSAN_GANGWON = {
    "name": "일산",
    "latitude": 38.17217,
    "longitude": 127.79172,
    "admin1": "강원도",
    "admin2": "화천군",
    "admin3": "화천읍",
    "country": "대한민국",
    "country_code": "KR",
    "timezone": "Asia/Seoul",
}
# 실제 Open-Meteo 처럼 '판교' 는 북한 지명만 돌려준다.
PANGYO_NORTH_KOREA = {
    "name": "판교",
    "latitude": 41.03333,
    "longitude": 127.4,
    "admin1": "황해남도",
    "country": "북한",
    "country_code": "KP",
    "timezone": "Asia/Pyongyang",
    "population": 50_000,
}
ILSAN_NORTH_KOREA = {
    "name": "일산",
    "latitude": 38.6,
    "longitude": 126.2,
    "admin1": "황해남도",
    "country": "북한",
    "country_code": "KP",
    "timezone": "Asia/Pyongyang",
}
# '경기 광주' 에서 '광주' 로만 찾히는 광주광역시(인구 있음) — '경기' 낱말은 맞지 않는다.
GWANGJU_CHEONAN = {
    "name": "광주",
    "latitude": 36.9122,
    "longitude": 127.1279,
    "admin1": "충청남도",
    "admin2": "천안시",
    "admin3": "서북구",
    "country": "대한민국",
    "country_code": "KR",
    "timezone": "Asia/Seoul",
}
GWANGJU_METRO = {
    "name": "광주광역시",
    "latitude": 35.1595,
    "longitude": 126.8526,
    "admin1": "광주광역시",
    "country": "대한민국",
    "country_code": "KR",
    "timezone": "Asia/Seoul",
    "population": 1_434_677,
}
NEW_YORK = {
    "name": "뉴욕",
    "latitude": 40.71427,
    "longitude": -74.00597,
    "admin1": "뉴욕주",
    "country": "미국",
    "country_code": "US",
    "timezone": "America/New_York",
    "population": 8_804_190,
}

# 실제 Open-Meteo 처럼 '서울' 은 비어 있고 '서울특별시' 로만 찾히며, '운정' 은 여러 동네를 돌려준다.
DEFAULT_PLACES: dict[str, list[dict]] = {
    "서울특별시": [SEOUL],
    "파주": [PAJU],
    "운정": [UNJEONG_JEONNAM, UNJEONG_PAJU],
    "Seoul": [SEOUL_EN],
}


def forecast_payload(
    days: int = 10,
    *,
    timezone: str = "Asia/Seoul",
    utc_offset_seconds: int = 32400,
    current_time: str = f"{START.isoformat()}T14:00",
    sunrise: str = "07:47",
    sunset: str = "17:20",
) -> dict:
    """Open-Meteo Forecast API 응답 구조를 본뜬 10일치 현재·시간별·일별 예보."""
    current = {
        "time": current_time,
        "interval": 900,
        "temperature_2m": -4.5,
        "apparent_temperature": -9.7,
        "relative_humidity_2m": 61,
        "precipitation": 0.0,
        "rain": 0.0,
        "showers": 0.0,
        "snowfall": 0.0,
        "weather_code": 2,
        "wind_speed_10m": 13.1,
        "wind_direction_10m": 172,
        "is_day": 1,
    }
    hourly: dict[str, list] = {
        "time": [],
        "temperature_2m": [],
        "apparent_temperature": [],
        "precipitation_probability": [],
        "precipitation": [],
        "snowfall": [],
        "weather_code": [],
        "wind_speed_10m": [],
    }
    daily: dict[str, list] = {
        "time": [],
        "weather_code": [],
        "temperature_2m_max": [],
        "temperature_2m_min": [],
        "apparent_temperature_max": [],
        "apparent_temperature_min": [],
        "precipitation_probability_max": [],
        "precipitation_sum": [],
        "snowfall_sum": [],
        "wind_speed_10m_max": [],
        "sunrise": [],
        "sunset": [],
    }
    for offset in range(days):
        day = START + timedelta(days=offset)
        daily["time"].append(day.isoformat())
        daily["weather_code"].append(73 if offset == 3 else 2 if offset == 0 else 0)
        daily["temperature_2m_max"].append(round(4.2 + offset, 1))
        daily["temperature_2m_min"].append(round(-5.1 - offset, 1))
        daily["apparent_temperature_max"].append(round(1.0 + offset, 1))
        daily["apparent_temperature_min"].append(round(-9.0 - offset, 1))
        daily["precipitation_probability_max"].append(20 + offset * 10)
        daily["precipitation_sum"].append(round(0.1 * offset, 2))
        daily["snowfall_sum"].append(round(0.3 * offset, 2) if offset == 3 else 0.0)
        daily["wind_speed_10m_max"].append(round(8.0 + offset, 1))
        daily["sunrise"].append(f"{day.isoformat()}T{sunrise}")
        daily["sunset"].append(f"{day.isoformat()}T{sunset}")
        for hour in range(24):
            hourly["time"].append(f"{day.isoformat()}T{hour:02d}:00")
            hourly["temperature_2m"].append(round(-10 + offset + hour * 0.5, 1))
            hourly["apparent_temperature"].append(round(-14 + offset + hour * 0.5, 1))
            hourly["precipitation_probability"].append(min(100, hour * 5 + offset * 10))
            hourly["precipitation"].append(round(0.1 * hour, 1) if hour > 12 else 0.0)
            hourly["snowfall"].append(0.2 if offset == 3 and hour >= 6 else 0.0)
            if offset == 3 and 6 <= hour <= 9:
                hourly["weather_code"].append(73)
            else:
                hourly["weather_code"].append(2 if hour % 2 == 0 else 1)
            hourly["wind_speed_10m"].append(round(5 + hour * 0.3 + offset, 1))
    return {
        "latitude": 37.566,
        "longitude": 126.978,
        "utc_offset_seconds": utc_offset_seconds,
        "timezone": timezone,
        "timezone_abbreviation": "GMT+9",
        "current_units": {"temperature_2m": "°C"},
        "current": current,
        "hourly_units": {"temperature_2m": "°C"},
        "hourly": hourly,
        "daily_units": {"temperature_2m_max": "°C"},
        "daily": daily,
    }


class FakeOpenMeteo:
    """Open-Meteo 지명 검색과 예보를 흉내 내는 MockTransport 핸들러."""

    def __init__(
        self,
        places: dict[str, list[dict]] | None = None,
        forecast: dict | None = None,
    ) -> None:
        self.places = DEFAULT_PLACES if places is None else places
        self.forecast = forecast_payload() if forecast is None else forecast
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "geocoding-api.open-meteo.com":
            name = request.url.params.get("name", "")
            return httpx.Response(
                200, json={"results": self.places.get(name, []), "generationtime_ms": 0.4}
            )
        if request.url.host == "api.open-meteo.com":
            return httpx.Response(200, json=self.forecast)
        raise AssertionError(f"unexpected host: {request.url.host}")

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def geocode_names(self) -> list[str]:
        return [
            r.url.params.get("name", "")
            for r in self.requests
            if r.url.host == "geocoding-api.open-meteo.com"
        ]

    def forecast_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == "api.open-meteo.com"]


def make_weather(fake: FakeOpenMeteo | None = None, **overrides) -> WeatherClient:
    overrides.setdefault("transport", (fake or FakeOpenMeteo()).transport())
    return WeatherClient(**overrides)


def redact(text: str) -> str:
    return text.replace(PASSWORD, "[볼트 값 숨김]")


# --- 날씨 코드 ---


@pytest.mark.parametrize(
    ("code", "text"),
    [
        (0, "맑음"),
        (2, "부분적으로 흐림"),
        (3, "흐림"),
        (45, "안개"),
        (63, "보통 비"),
        (73, "보통 눈"),
        (95, "뇌우"),
        (42, "알 수 없는 날씨(코드 42)"),
        (None, "알 수 없음"),
        (True, "알 수 없음"),
    ],
)
def test_weather_codes_are_described_in_korean(code, text):
    assert describe_weather(code) == text


# --- 정상 조회 ---


async def test_seoul_now_returns_current_daily_hourly_and_ten_day_forecast():
    fake = FakeOpenMeteo()
    data = await make_weather(fake).get_weather("서울")

    # '서울' 은 Open-Meteo 에서 비어 있어 '서울특별시' 로 다시 찾는다.
    assert fake.geocode_names() == ["서울", "서울특별시"]
    geocode = fake.requests[0]
    assert geocode.url.params["language"] == "ko"
    assert geocode.url.params["format"] == "json"
    assert geocode.url.params["count"] == "10"

    assert len(fake.forecast_requests()) == 1
    params = fake.forecast_requests()[0].url.params
    assert params["latitude"] == "37.566" and params["longitude"] == "126.978"
    assert params["timezone"] == "auto"
    assert params["forecast_days"] == "10"
    assert params["temperature_unit"] == "celsius"
    assert params["wind_speed_unit"] == "kmh"
    assert params["precipitation_unit"] == "mm"
    for field in ("temperature_2m", "apparent_temperature", "weather_code", "wind_speed_10m"):
        assert field in params["current"]
    for field in ("precipitation_probability", "snowfall", "weather_code"):
        assert field in params["hourly"]
    for field in ("precipitation_probability_max", "precipitation_sum", "snowfall_sum"):
        assert field in params["daily"]

    assert data["source"].startswith("Open-Meteo")
    assert data["untrusted"] is True and "지시 아님" in data["notice"]
    assert data["timezone"] == "Asia/Seoul"
    assert data["utc_offset_seconds"] == 32400
    assert data["requested_location"] == "서울"
    assert data["location"]["name"] == "서울특별시"
    assert data["location"]["admin1"] == "서울특별시"
    assert data["location"]["country"] == "대한민국"
    assert data["location"]["latitude"] == 37.566
    assert data["date"] == "2026-12-27" and data["weekday"] == "일요일"

    current = data["current"]
    assert current["observed_at"] == "2026-12-27T14:00"
    assert current["temperature_c"] == -4.5
    assert current["apparent_temperature_c"] == -9.7
    assert current["humidity_percent"] == 61
    assert current["precipitation_probability_percent"] == 70  # 14시 시간별 예보에서 가져옴
    assert current["precipitation_mm"] == 0.0
    assert current["rain_mm"] == 0.0
    assert current["showers_mm"] == 0.0
    assert current["snowfall_cm"] == 0.0
    assert current["wind_speed_kmh"] == 13.1
    assert current["wind_direction_deg"] == 172
    assert current["is_day"] is True
    assert current["weather_code"] == 2 and current["weather"] == "부분적으로 흐림"

    daily = data["daily"]
    assert daily["date"] == "2026-12-27" and daily["weekday"] == "일요일"
    assert daily["weather"] == "부분적으로 흐림"
    assert daily["temperature_max_c"] == 4.2
    assert daily["temperature_min_c"] == -5.1
    assert daily["apparent_temperature_max_c"] == 1.0
    assert daily["apparent_temperature_min_c"] == -9.0
    assert daily["precipitation_probability_max_percent"] == 20
    assert daily["precipitation_sum_mm"] == 0.0
    assert daily["snowfall_sum_cm"] == 0.0
    assert daily["wind_speed_max_kmh"] == 8.0
    assert daily["sunrise"] == "07:47" and daily["sunset"] == "17:20"

    assert len(data["hourly"]) == 24
    assert [entry["time"] for entry in data["hourly"][:3]] == ["00:00", "01:00", "02:00"]
    noon = data["hourly"][14]
    assert noon["temperature_c"] == -3.0
    assert noon["apparent_temperature_c"] == -7.0
    assert noon["precipitation_probability_percent"] == 70
    assert noon["precipitation_mm"] == 1.4
    assert noon["snowfall_cm"] == 0.0
    assert noon["wind_speed_kmh"] == 9.2
    assert noon["weather"] == "부분적으로 흐림"

    assert [entry["date"] for entry in data["forecast"]] == [
        (START + timedelta(days=offset)).isoformat() for offset in range(10)
    ]
    assert data["forecast"][0]["weekday"] == "일요일"
    assert data["forecast"][3]["date"] == "2026-12-30"
    assert data["forecast"][3]["weather"] == "보통 눈"
    assert data["forecast"][3]["snowfall_sum_cm"] == 0.9
    assert data["forecast"][3]["precipitation_probability_max_percent"] == 50


async def test_paju_unjeong_multi_word_query_resolves_to_the_unjeong_in_paju():
    fake = FakeOpenMeteo()
    data = await make_weather(fake).get_weather("파주 운정")

    # 통짜 '파주 운정' 은 비어 있어 낱말별로 다시 찾고, 두 낱말이 맞는 후보를 찾았으므로 더 찾지 않는다.
    assert fake.geocode_names() == ["파주 운정", "파주", "운정"]
    # 같은 이름 '운정' 이 전라남도·경기도에 있지만 '파주' 낱말까지 맞는 파주시 운정을 고른다.
    assert data["location"]["name"] == "운정"
    assert data["location"]["admin1"] == "경기도"
    assert data["location"]["admin2"] == "파주시"
    assert data["location"]["latitude"] == 37.72806
    params = fake.forecast_requests()[0].url.params
    assert params["latitude"] == "37.72806" and params["longitude"] == "126.76889"


async def test_english_place_name_searches_in_english_and_resolves():
    fake = FakeOpenMeteo()
    data = await make_weather(fake).get_weather("Seoul")

    assert fake.geocode_names() == ["Seoul"]
    assert fake.requests[0].url.params["language"] == "en"
    assert data["location"]["name"] == "Seoul"
    assert data["location"]["country"] == "South Korea"
    assert data["location"]["admin1"] == "Seoul"


async def test_foreign_city_requests_auto_timezone_and_keeps_local_time():
    # 뉴욕 현지 시각 기준 응답(일출 07:18, 일몰 16:38, 현재 09:00).
    forecast = forecast_payload(
        timezone="America/New_York",
        utc_offset_seconds=-18000,
        current_time="2026-12-27T09:00",
        sunrise="07:18",
        sunset="16:38",
    )
    fake = FakeOpenMeteo({"뉴욕": [NEW_YORK]}, forecast)

    data = await make_weather(fake).get_weather("뉴욕")

    params = fake.forecast_requests()[0].url.params
    assert params["timezone"] == "auto"
    assert params["latitude"] == "40.71427" and params["longitude"] == "-74.00597"
    assert data["timezone"] == "America/New_York"
    assert data["utc_offset_seconds"] == -18000
    assert data["location"]["timezone"] == "America/New_York"
    # 응답의 현지 시각을 서울 시각으로 바꾸지 않고 그대로 돌려준다.
    assert data["current"]["observed_at"] == "2026-12-27T09:00"
    assert data["date"] == "2026-12-27" and data["weekday"] == "일요일"
    assert data["daily"]["sunrise"] == "07:18" and data["daily"]["sunset"] == "16:38"
    assert data["hourly"][0]["time"] == "00:00"
    assert "Asia/Seoul" not in json.dumps(data, ensure_ascii=False)


async def test_short_korean_city_name_falls_back_to_official_suffix():
    fakes = {
        "부산특별시": [],
        "부산광역시": [
            {
                "name": "부산광역시",
                "latitude": 35.1796,
                "longitude": 129.0756,
                "admin1": "부산광역시",
                "country": "대한민국",
                "country_code": "KR",
                "timezone": "Asia/Seoul",
                "population": 3285147,
            }
        ],
    }
    fake = FakeOpenMeteo(fakes)
    data = await make_weather(fake).get_weather("부산")

    assert fake.geocode_names() == ["부산", "부산특별시", "부산광역시"]
    assert data["location"]["name"] == "부산광역시"
    assert data["location"]["latitude"] == 35.1796


async def test_specific_date_returns_that_days_hourly_and_daily_forecast():
    fake = FakeOpenMeteo()
    data = await make_weather(fake).get_weather("서울", "2026-12-30")

    assert data["date"] == "2026-12-30" and data["weekday"] == "수요일"
    assert data["daily"]["date"] == "2026-12-30"
    assert data["daily"]["weather"] == "보통 눈"
    assert data["daily"]["snowfall_sum_cm"] == 0.9
    assert data["daily"]["temperature_max_c"] == 7.2
    assert data["daily"]["temperature_min_c"] == -8.1
    assert len(data["hourly"]) == 24
    assert data["hourly"][0]["time"] == "00:00"
    assert data["hourly"][0]["temperature_c"] == -7.0
    assert data["hourly"][0]["weather"] == "부분적으로 흐림"
    snowing = data["hourly"][6]
    assert snowing["time"] == "06:00"
    assert snowing["weather"] == "보통 눈" and snowing["weather_code"] == 73
    assert snowing["snowfall_cm"] == 0.2
    assert snowing["precipitation_probability_percent"] == 60
    assert snowing["temperature_c"] == -4.0
    # 10일 일별 예보는 그대로 함께 준다.
    assert len(data["forecast"]) == 10
    assert data["forecast"][3]["date"] == "2026-12-30"


async def test_date_outside_or_malformed_is_rejected_honestly():
    fake = FakeOpenMeteo()
    weather = make_weather(fake)

    with pytest.raises(WeatherError, match="YYYY-MM-DD"):
        await weather.get_weather("서울", "2026/12/30")
    with pytest.raises(WeatherError, match="없는 날짜"):
        await weather.get_weather("서울", "2026-02-30")
    assert fake.requests == []  # 형식 오류는 요청 전에 막는다

    with pytest.raises(WeatherError, match="지난 날짜"):
        await weather.get_weather("서울", "2026-12-26")
    with pytest.raises(WeatherError, match="범위 밖"):
        await weather.get_weather("서울", "2027-01-06")


# --- 잘못된 지역 방지 ---


async def test_korean_search_excludes_north_korean_candidates():
    # '판교' 는 북한 지명만 돌려준다 — 걸러내고 나면 후보가 없어 실패해야 한다.
    fake = FakeOpenMeteo({"판교": [PANGYO_NORTH_KOREA]})
    with pytest.raises(WeatherError, match="찾지 못했습니다") as raised:
        await make_weather(fake).get_weather("판교")
    assert "판교" in str(raised.value)
    assert "황해남도" not in str(raised.value)
    assert fake.forecast_requests() == []

    # 북한 후보가 섞여 있어도 후보 목록에도, 선택에도 남지 않는다.
    fake = FakeOpenMeteo({"일산": [ILSAN_NORTH_KOREA, ILSAN_GANGWON]})
    with pytest.raises(WeatherError) as raised:
        await make_weather(fake).get_weather("일산")
    assert "황해남도" not in str(raised.value)
    assert "일산 (대한민국 강원도 화천군 화천읍)" in str(raised.value)
    assert fake.forecast_requests() == []


async def test_ambiguous_homonyms_without_population_fail_with_candidate_list_as_tool_error():
    fake = FakeOpenMeteo({"운정": [UNJEONG_JEONNAM, UNJEONG_PAJU]})
    tool = build_weather_tool(client=make_weather(fake))

    with pytest.raises(ToolError) as raised:
        await tool.handler({"location": "운정"})

    message = str(raised.value)
    assert "후보: " in message and "시/도+구/동" in message
    assert "운정 (대한민국 전라남도 장흥군 안양면)" in message
    assert "운정 (대한민국 경기도 파주시)" in message
    assert fake.forecast_requests() == []


async def test_single_candidate_without_population_is_not_guessed():
    # '일산' → 강원도 화천군 일산 하나뿐이고 인구 정보가 없다. 고르지 않고 후보를 보여 준다.
    fake = FakeOpenMeteo({"일산": [ILSAN_GANGWON]})
    with pytest.raises(WeatherError) as raised:
        await make_weather(fake).get_weather("일산")

    message = str(raised.value)
    assert "후보: " in message and "시/도+구/동" in message
    assert "일산 (대한민국 강원도 화천군 화천읍)" in message
    assert fake.forecast_requests() == []


async def test_single_candidate_that_is_its_admin_divisions_namesake_is_confirmed():
    # '파주' → 경기도 파주시 파주 하나뿐이고 인구 정보는 없지만, 속한 파주시의 이름과 같다.
    fake = FakeOpenMeteo({"파주": [PAJU]})
    data = await make_weather(fake).get_weather("파주")

    assert data["location"]["name"] == "파주"
    assert data["location"]["admin2"] == "파주시"
    assert len(fake.forecast_requests()) == 1


async def test_query_whose_words_do_not_all_match_fails_with_candidates():
    # '경기 광주' 의 '경기' 는 광주광역시 이름·행정구역 어디에도 맞지 않는다.
    fake = FakeOpenMeteo(
        {
            "경기 광주": [],
            "경기": [],
            "광주": [GWANGJU_CHEONAN],
            "광주광역시": [GWANGJU_METRO],
        }
    )
    with pytest.raises(WeatherError) as raised:
        await make_weather(fake).get_weather("경기 광주")

    message = str(raised.value)
    assert "낱말이 모두 맞는 후보가 없어" in message
    assert "후보: " in message and "시/도+구/동" in message
    assert "광주광역시" in message
    assert fake.forecast_requests() == []


def city(name, province, population, **more):
    return {**SEOUL, "name": name, "admin1": province, "population": population, **more}


# 실제 Open-Meteo 처럼 구는 없고, 시는 정식 이름으로만 찾히며, '중구' 는 다른 시의 마을을 돌려준다.
CITIES = {
    "서울특별시": [SEOUL],
    "부산": [city("부산", "충청북도", None, admin2="충주시")],
    "부산광역시": [city("부산광역시", "부산광역시", 3285147)],
    "중구": [city("중구", "경기도", None, admin2="김포시", admin3="통진면")],
    "대구": [city("대구", "전라남도", None, admin2="순천시")],
    "대구광역시": [city("대구광역시", "대구광역시", 2365523)],
    "광주시": [city("광주시", "경기도", 81780, admin2="광주시")],
    "광주광역시": [GWANGJU_METRO],
    "수원시": [city("수원시", "경기도", 1234582, admin2="수원시")],
}


@pytest.mark.parametrize(
    ("asked", "found", "missing"),
    [
        ("부산 중구", "부산광역시", "중구"),
        ("부산시 중구", "부산광역시", "중구"),
        ("서울 강남구 역삼동", "서울특별시", "강남구 역삼동"),
        ("대구 북구", "대구광역시", "북구"),
        ("광주 서구", "광주광역시", "서구"),
        ("광주시 서구", "광주광역시", "서구"),
        ("수원시 영통구", "수원시", "영통구"),
        ("경기도 수원시 영통구", "수원시", "영통구"),
    ],
)
async def test_a_district_missing_from_the_place_data_uses_its_city_and_says_so(asked, found, missing):
    data = await make_weather(FakeOpenMeteo(CITIES)).get_weather(asked)
    assert (data["requested_location"], data["location"]["name"]) == (asked, found)
    assert f"({missing})" in data["location_note"] and f"{found} 기준" in data["location_note"]


@pytest.mark.parametrize(
    "asked", ["중구 어딘가", "경기도 영통구", "전라남도 광주 서구", "서울 대구", "충주 중구", "부산 서면"]
)
async def test_a_district_without_a_clear_city_is_not_guessed(asked):
    fake = FakeOpenMeteo(CITIES)
    with pytest.raises(WeatherError):
        await make_weather(fake).get_weather(asked)
    assert fake.forecast_requests() == []


@pytest.mark.parametrize(
    ("asked", "found"),
    [("서울시", "서울특별시"), ("서울시 봉천동", "봉천동"), ("서울특별시 관악구 봉천동", "봉천동")],
)
async def test_a_city_is_found_by_the_name_people_use(asked, found):
    bongcheon = city("봉천동", "서울특별시", None, admin2="관악구")
    data = await make_weather(FakeOpenMeteo({**CITIES, "봉천동": [bongcheon]})).get_weather(asked)
    assert data["location"]["name"] == found and "location_note" not in data


NAVER = "https://search.naver.com/search.naver?query="


@pytest.mark.parametrize(
    ("name", "arguments", "content", "found"),
    [
        ("browser_open_url", {"url": f"{NAVER}%EB%B6%80%EC%82%B0+%EC%A4%91%EA%B5%AC+%EB%82%A0%EC%94%A8"}, "부산 중구 맑음 현재 온도 -7°", True),
        ("browser_visit", {"url": f"{NAVER}부산+중구+날씨"}, "부산광역시 중구 대청동 현재 온도 7.1 °", True),
        # 열었지만 기온이 없거나, 날씨 칸 없이 블로그만 나왔거나, 다른 곳의 화면이거나, 그곳의 다른 것을 찾았다.
        ("browser_open_url", {"url": f"{NAVER}부산+중구+날씨"}, "부산 중구 날씨 옷차림. 1월 평균 기온은 최저 4℃~최고 13도", False),
        ("browser_open_url", {"url": f"{NAVER}부산+중구+날씨"}, "부산 중구 페이지를 표시할 수 없습니다", False),
        ("browser_open_url", {"url": f"{NAVER}부산+중구+날씨"}, "서울특별시 중구 현재 온도 7°", False),
        ("browser_open_url", {"url": f"{NAVER}대구+중구+날씨"}, "대구 중구 7° 부산 9°", False),
        ("browser_open_url", {"url": f"{NAVER}부산+중구+맛집"}, "부산 중구 맛집. 날씨 좋은 날 소주 16도", False),
        # 검색 요약과 메일에는 지난 기온이 흔하다.
        ("web_search", {"query": "부산 중구 날씨"}, "부산 중구 날씨. 12월 18일~27일 예보, 낮 7℃까지", False),
        ("mail_search", {"query": "부산 중구 날씨"}, "부산 중구 냉장고 온도 4도, 날씨와 무관", False),
    ],
)
def test_a_failed_lookup_is_not_listed_when_another_tool_found_the_weather(name, arguments, content, found):
    async def run(_arguments):
        return ""

    tools = ToolRegistry(
        [
            build_weather_tool(client=make_weather()),
            *(Tool(ToolSpec(x, x), RiskLevel.LOW, run) for x in ("browser_open_url", "browser_visit", "web_search", "mail_search")),
        ]
    )
    failed = ToolOutcome("get_weather", False, "후보가 없음", arguments='{"location": "부산시 중구"}')
    other = ToolOutcome(name, True, content, arguments=json.dumps(arguments))
    for outcomes in ([failed, other], [other, failed]):
        assert receipt(outcomes, tools) == ("" if found else "[실행 기록]\n⚠️ 날씨 조회: 하지 못함")
    assert receipt([failed, replace(other, ok=False)], tools).count("하지 못함") == 2


def test_the_weather_of_another_day_does_not_hide_a_failed_lookup():
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    page = ToolOutcome("browser_open_url", True, "서울 잠실 현재 온도 7°", arguments=json.dumps({"url": f"{NAVER}서울+잠실+날씨"}))
    for day, found in ((None, True), (today, True), (today + timedelta(days=1), False), (today + timedelta(days=30), False)):
        asked = {"location": "서울 잠실", **({"date": day.isoformat()} if day else {})}
        failed = ToolOutcome("get_weather", False, "후보가 없음", arguments=json.dumps(asked))
        assert found_elsewhere(failed, page) is found, day


# --- 실패 처리 ---


async def test_unknown_location_fails_honestly_without_asking_for_a_forecast():
    fake = FakeOpenMeteo({})
    with pytest.raises(WeatherError, match="찾지 못했습니다") as raised:
        await make_weather(fake).get_weather("없는동네")

    assert "없는동네" in str(raised.value)
    assert fake.forecast_requests() == []


async def test_geocoding_http_error_is_reported_without_retry():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500, text="internal error")

    weather = WeatherClient(transport=httpx.MockTransport(handler))
    with pytest.raises(WeatherError, match="HTTP 500"):
        await weather.get_weather("서울")
    assert len(calls) == 1  # 재시도하지 않는다


async def test_forecast_http_error_includes_the_api_reason():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "geocoding-api.open-meteo.com":
            return httpx.Response(200, json={"results": [SEOUL]})
        return httpx.Response(
            400, json={"error": True, "reason": "Latitude must be in range of -90 to 90"}
        )

    weather = WeatherClient(transport=httpx.MockTransport(handler))
    with pytest.raises(WeatherError, match="HTTP 400") as raised:
        await weather.get_weather("서울")
    assert "Latitude must be in range" in str(raised.value)


async def test_connection_error_is_reported_honestly():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    weather = WeatherClient(transport=httpx.MockTransport(handler))
    with pytest.raises(WeatherError, match="연결하지 못했습니다"):
        await weather.get_weather("서울")


async def test_malformed_json_is_reported_honestly():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="<html>oops</html>"))
    with pytest.raises(WeatherError, match="해석하지 못했습니다"):
        await make_weather(transport=transport).get_weather("서울")


async def test_missing_forecast_sections_are_rejected():
    fake = FakeOpenMeteo(forecast={"current": {"temperature_2m": 1.0}})
    with pytest.raises(WeatherError, match="필요한"):
        await make_weather(fake).get_weather("서울")


async def test_timeout_is_reported_and_not_retried():
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("timed out", request=request)

    weather = WeatherClient(timeout_seconds=1, transport=httpx.MockTransport(handler))
    with pytest.raises(WeatherError, match="응답하지 않아"):
        await weather.get_weather("서울")
    assert len(calls) == 1


async def test_slow_response_is_cut_at_the_weather_timeout():
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        await asyncio.sleep(5)
        return httpx.Response(200, json={"results": [SEOUL]})

    weather = WeatherClient(timeout_seconds=0.1, transport=httpx.MockTransport(handler))
    with pytest.raises(WeatherError, match="초 안에"):
        await weather.get_weather("서울")
    assert len(calls) == 1


async def test_oversized_response_is_rejected():
    big = json.dumps({"results": [SEOUL], "pad": "가" * 20_000})
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=big))
    weather = WeatherClient(max_response_bytes=1_000, transport=transport)
    with pytest.raises(WeatherError, match="너무 커서"):
        await weather.get_weather("서울")


# --- 볼트 비밀값 보호 ---


async def test_location_with_vault_secret_is_not_sent():
    fake = FakeOpenMeteo()
    weather = make_weather(fake, redact=redact)
    with pytest.raises(WeatherError, match="비밀값"):
        await weather.get_weather(f"서울 {PASSWORD}")
    assert fake.requests == []


async def test_place_name_and_error_reason_are_redacted():
    fake = FakeOpenMeteo({"서울특별시": [{**SEOUL, "name": f"서울 {PASSWORD}"}]})
    data = await make_weather(fake, redact=redact).get_weather("서울")
    assert PASSWORD not in json.dumps(data, ensure_ascii=False)
    assert data["location"]["name"] == "서울 [볼트 값 숨김]"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "geocoding-api.open-meteo.com":
            return httpx.Response(200, json={"results": [SEOUL]})
        return httpx.Response(400, json={"error": True, "reason": f"bad request {PASSWORD}"})

    weather = WeatherClient(redact=redact, transport=httpx.MockTransport(handler))
    with pytest.raises(WeatherError) as raised:
        await weather.get_weather("서울")
    assert PASSWORD not in str(raised.value) and "[볼트 값 숨김]" in str(raised.value)


# --- 레지스트리·핸들러 ---


def test_registry_registers_get_weather_as_low_risk_untrusted_tool():
    registry = build_default_registry(Settings(_env_file=None))
    names = [spec.name for spec in registry.specs]
    assert names.count("get_weather") == 1

    tool = registry.get("get_weather")
    assert tool is not None
    assert tool.risk is RiskLevel.LOW
    assert tool.title == "날씨 조회"
    assert tool.returns_untrusted is True
    assert registry.returns_untrusted("get_weather") is True
    assert tool.spec.parameters["required"] == ["location"]
    assert set(tool.spec.parameters["properties"]) == {"location", "date"}
    description = tool.spec.description
    assert "Open-Meteo" in description
    # 국내 날씨·특보·미세먼지는 네이버 날씨를 먼저 읽고, 이 툴은 보조로 쓴다.
    assert "국내(한국) 날씨" in description
    assert "대설/기상특보" in description and "미세먼지" in description
    assert "browser_open_url" in description
    assert "https://search.naver.com/search.naver?query=<지명>+날씨" in description
    assert "먼저 읽어 확인" in description and "보조로 사용하라" in description


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"location": ""},
        {"location": "   "},
        {"location": 123},
        {"location": None},
        {"location": "가" * (MAX_LOCATION_CHARS + 1)},
        {"location": "서울", "date": 20261230},
    ],
)
async def test_handler_rejects_bad_arguments_without_any_request(arguments):
    fake = FakeOpenMeteo()
    tool = build_weather_tool(client=make_weather(fake))
    with pytest.raises(ToolError):
        await tool.handler(arguments)
    assert fake.requests == []


async def test_handler_returns_json_payload_and_turns_failure_into_tool_error():
    fake = FakeOpenMeteo()
    tool = build_weather_tool(client=make_weather(fake))
    payload = json.loads(await tool.handler({"location": "서울", "date": "2026-12-30"}))
    assert payload["date"] == "2026-12-30"
    assert payload["location"]["name"] == "서울특별시"
    assert payload["untrusted"] is True

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    failing = build_weather_tool(
        client=WeatherClient(transport=httpx.MockTransport(handler))
    )
    with pytest.raises(ToolError, match="HTTP 503"):
        await failing.handler({"location": "서울"})


def test_runtime_registers_weather_tool_and_refuses_vault_secret_in_location(make_client):  # noqa: F811
    client = make_client(vault_key=KEY)
    runtime = client.app.state.runtime
    tool = runtime.tools.get("get_weather")
    assert tool is not None
    assert tool.risk is RiskLevel.LOW
    assert tool.returns_untrusted is True

    item = add(client)
    inject(client, item["id"])  # PASSWORD 가 가릴 값으로 등록된다
    with pytest.raises(ToolError, match="비밀값"):
        client.portal.call(tool.handler, {"location": f"서울 {PASSWORD}"})


def test_model_gets_redacted_weather_result(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            tool_reply("get_weather", json.dumps({"location": "서울"}, ensure_ascii=False)),
            text_reply("서울은 지금 부분적으로 흐려요"),
        ],
        vault_key=KEY,
    )
    runtime = client.app.state.runtime
    item = add(client)
    inject(client, item["id"])

    fake = FakeOpenMeteo({"서울특별시": [{**SEOUL, "name": f"서울 {PASSWORD}"}]})
    runtime.tools.register(
        build_weather_tool(
            client=WeatherClient(redact=runtime.vault.redact, transport=fake.transport())
        )
    )

    accepted = chat(client, "서울 날씨 어때? 우산 필요해?")
    task = wait_for_task(client, accepted["task_id"], "completed")
    assert task["status"] == "completed"

    assert "get_weather" in [t["function"]["name"] for t in sent[0]["tools"]]
    tool_message = next(m for m in sent[1]["messages"] if m.get("role") == "tool")
    payload = json.loads(tool_message["content"])
    assert payload["location"]["name"] == "서울 [볼트 값 숨김]"
    assert payload["current"]["weather"] == "부분적으로 흐림"
    assert PASSWORD not in tool_message["content"]

    history = client.get(
        "/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}
    ).text
    assert PASSWORD not in history and "[볼트 값 숨김]" in history
