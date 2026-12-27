"""생활 정보 툴: 날씨(get_weather) 테스트.

실제 외부 네트워크 없이 httpx.MockTransport 로 Open-Meteo 지명 검색·예보 응답을 흉내 낸다.
정상 조회(서울·파주 운정·영어 지명), 특정 날짜, 날짜 검증, 지명 미검색, HTTP 오류·타임아웃·
응답 크기 초과, 볼트 비밀값 보호, 레지스트리·런타임 등록을 검증한다.
"""
from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta

import httpx
import pytest

from app.config import Settings
from app.schemas import RiskLevel
from app.tools.registry import ToolError, build_default_registry
from app.tools.weather import (
    MAX_LOCATION_CHARS,
    WeatherClient,
    WeatherError,
    build_weather_tool,
    describe_weather,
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

# 실제 Open-Meteo 처럼 '서울' 은 비어 있고 '서울특별시' 로만 찾히며, '운정' 은 여러 동네를 돌려준다.
DEFAULT_PLACES: dict[str, list[dict]] = {
    "서울특별시": [SEOUL],
    "파주": [PAJU],
    "운정": [UNJEONG_JEONNAM, UNJEONG_PAJU],
    "Seoul": [SEOUL_EN],
}


def forecast_payload(days: int = 10) -> dict:
    """Open-Meteo Forecast API 응답 구조를 본뜬 10일치 현재·시간별·일별 예보."""
    current = {
        "time": f"{START.isoformat()}T14:00",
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
        daily["sunrise"].append(f"{day.isoformat()}T07:47")
        daily["sunset"].append(f"{day.isoformat()}T17:20")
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
        "utc_offset_seconds": 32400,
        "timezone": "Asia/Seoul",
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
    assert params["timezone"] == "Asia/Seoul"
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
    assert "Open-Meteo" in tool.spec.description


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
