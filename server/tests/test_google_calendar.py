"""Google 연결과 캘린더 툴 (#58). 가짜 Google 서버로 확인하고 실제 Google 에는 접속하지 않는다."""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import ValidationError

from app import connectors
from app.answer_check import MAYBE_DONE
from app.config import Settings
from app.connectors import CALENDAR_EVENTS, GOOGLE
from app.tools.registry import ToolError, ToolUnsure

from .conftest import build_client
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import decide, wait_for_task

ACCOUNT = "owner@example.com"
SETTINGS = {
    "vault_key": "ab" * 32,
    "google_client_id": "client-1.apps.googleusercontent.com",
    "google_client_secret": "client-secret-value",
    "public_base_url": "https://pickle.example.ts.net:8443/",
}
CALLBACK = "https://pickle.example.ts.net:8443/api/v1/connectors/google/callback"
SECRETS = ("client-secret-value", "refresh-1", "refresh-2", "access-")
CLINIC = {
    "title": "연세탄탄정형외과 진료",
    "start": "2027-01-18T10:00",
    "weekday": "월",
    "location": "경기 파주시 책향기로 836",
    "description": "031-939-1004, 점심시간 13:00~14:00",
}


def instant(value):
    if "date" in value:
        return datetime.fromisoformat(f"{value['date']}T00:00:00+09:00")
    return datetime.fromisoformat(value["dateTime"])


class FakeGoogle:
    """필요한 만큼만 흉내 낸 Google 로그인과 캘린더."""

    def __init__(self):
        self.requests = []
        self.challenge = ""
        self.scope = " ".join(("openid", "email", *GOOGLE.scopes))
        self.services = {"www.googleapis.com": self.calendar}
        self.refresh_token = "refresh-1"
        self.issued = 0
        self.refresh_error = None
        # 다음 요청에 돌려줄 오류나, 처리한 뒤 답 대신 낼 예외
        self.fail_next = []
        self.events = {ACCOUNT: {}, "family@group": {}}

    def add(self, title, start, end, calendar=ACCOUNT, **extra):
        event_id = f"event{len(self.events[calendar]) + 1}"
        key = "date" if len(start) == 10 else "dateTime"
        self.events[calendar][event_id] = {
            "id": event_id,
            "etag": '"1"',
            "status": "confirmed",
            "summary": title,
            "start": {key: start},
            "end": {key: end},
            "htmlLink": f"https://www.google.com/calendar/event?eid={event_id}",
            **extra,
        }
        return event_id

    def handle(self, request):
        self.requests.append(request)
        url = urlsplit(str(request.url))
        if url.netloc == "oauth2.googleapis.com":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            return self.token(form) if url.path == "/token" else httpx.Response(200)
        if request.headers["authorization"] != f"Bearer access-{self.issued}":
            return httpx.Response(401)
        failure = self.fail_next.pop(0) if self.fail_next else None
        if isinstance(failure, httpx.Response):
            return failure
        response = self.services[url.netloc](request, url)
        if failure is not None:
            raise failure
        return response

    def token(self, form):
        assert form["client_id"] == SETTINGS["google_client_id"]
        assert form["client_secret"] == SETTINGS["google_client_secret"]
        if form["grant_type"] == "authorization_code":
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == self.challenge
            assert form["redirect_uri"] == CALLBACK
            if form["code"] != "good-code":
                return httpx.Response(400, json={"error": "invalid_grant"})
            claims = base64.urlsafe_b64encode(json.dumps({"email": ACCOUNT}).encode()).decode()
            extra = {
                "refresh_token": self.refresh_token,
                "scope": self.scope,
                "id_token": f"h.{claims.rstrip('=')}.s",
            }
        else:
            if self.refresh_error:
                return httpx.Response(400, json={"error": self.refresh_error})
            assert form["refresh_token"] == self.refresh_token
            extra = {}
        self.issued += 1
        return httpx.Response(
            200, json={"access_token": f"access-{self.issued}", "expires_in": 3600, **extra}
        )

    def calendar(self, request, url):
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        parts = [httpx.URL(f"https://x/{p}").path[1:] for p in url.path.split("/")[3:]]
        if parts[0] == "users":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": "hidden@group", "summary": "숨긴 캘린더"},
                        {"id": "family@group", "summary": "가족", "selected": True},
                        {"id": ACCOUNT, "summary": ACCOUNT, "primary": True, "selected": True},
                    ]
                },
            )
        calendar = ACCOUNT if parts[1] == "primary" else parts[1]
        events = self.events[calendar]
        if len(parts) == 3 and request.method == "GET":
            assert query["singleEvents"] == "true"
            after, before = (datetime.fromisoformat(query[k]) for k in ("timeMin", "timeMax"))
            items = [
                e
                for e in events.values()
                if query.get("q", "") in e["summary"]
                and instant(e["start"]) < before
                and instant(e["end"]) > after
            ]
            return httpx.Response(200, json={"items": items})
        body = json.loads(request.content) if request.content else {}
        if request.method == "POST":
            if body["id"] in events:
                return httpx.Response(409, json={"error": {"errors": [{"reason": "duplicate"}]}})
            events[body["id"]] = {
                "etag": '"1"',
                "status": "confirmed",
                "htmlLink": f"https://www.google.com/calendar/event?eid={body['id']}",
                **body,
                **{k: {x: y for x, y in body[k].items() if y} for k in ("start", "end")},
            }
            return httpx.Response(200, json=events[body["id"]])
        event = events.get(parts[3])
        if event is None:
            return httpx.Response(404, json={"error": {"errors": [{"reason": "notFound"}]}})
        if request.method == "GET":
            return httpx.Response(200, json=event)
        if request.headers["if-match"] != event["etag"]:
            return httpx.Response(412)
        if request.method == "DELETE":
            event["status"] = "cancelled"
            return httpx.Response(204)
        for key, value in body.items():
            event[key] = {x: y for x, y in value.items() if y} if key in ("start", "end") else value
        event["etag"] = '"2"'
        return httpx.Response(200, json=event)

    def sent(self, method):
        return [r for r in self.requests if r.method == method and r.url.host in self.services]


def answer_after_saving(google, answer):
    """일정을 저장한 첫 요청에만 answer 가 준 답을 돌려준다."""
    calendar = google.services["www.googleapis.com"]

    def once(request, url):
        response = calendar(request, url)
        if request.method != "POST":
            return response
        google.services["www.googleapis.com"] = calendar
        return answer()

    google.services["www.googleapis.com"] = once


def attach(client, google):
    connector = client.app.state.runtime.connectors["google"]
    connector.http = httpx.AsyncClient(transport=httpx.MockTransport(google.handle))
    return connector


def open_link(client, google, **answer):
    """앱이 링크를 만들고, 브라우저가 그 링크와 동의 화면을 거쳐 돌아온다."""
    link = client.post("/api/v1/connectors/google/authorize").json()["url"]
    assert link.startswith("https://pickle.example.ts.net:8443/api/v1/connectors/google/start?")
    browser = {"Authorization": ""}
    consent = client.get(link, headers=browser, follow_redirects=False)
    assert consent.status_code == 307
    query = {k: v[0] for k, v in parse_qs(urlsplit(consent.headers["location"]).query).items()}
    google.challenge = query["code_challenge"]
    params = {"state": query["state"], **(answer or {"code": "good-code"})}
    return query, client.get("/api/v1/connectors/google/callback", params=params, headers=browser)


@pytest.fixture
def google():
    return FakeGoogle()


@pytest.fixture
def client(make_client, google):
    client = make_client(**SETTINGS)
    attach(client, google)
    return client


@pytest.fixture
def connected(client, google):
    assert open_link(client, google)[1].status_code == 200
    google.requests.clear()
    return client


def run(client, name, **arguments):
    tool = client.app.state.runtime.tools.get(name)

    async def call():
        if tool.check is not None:
            await tool.check(arguments)
        return await tool.handler(arguments)

    result = client.portal.call(call)
    return json.loads(result) if result.startswith("{") else result


def refused(client, name, **arguments):
    """승인을 묻기 전에 막히는지 확인하고 이유를 돌려준다."""
    tool = client.app.state.runtime.tools.get(name)
    with pytest.raises(connectors.ToolError) as caught:
        client.portal.call(tool.check, arguments)
    return str(caught.value)


# --- 연결 ---


def test_connecting_stores_only_an_encrypted_token(client, google):
    before = client.get("/api/v1/connectors").json()["items"]
    assert [(c["name"], c["configured"], c["connected"]) for c in before] == [("google", True, False)]
    query, page = open_link(client, google)
    assert query["redirect_uri"] == CALLBACK and query["access_type"] == "offline"
    assert page.status_code == 200 and ACCOUNT in page.text
    assert page.headers["cache-control"] == "no-store"

    status = client.get("/api/v1/connectors")
    assert status.json()["items"][0]["account"] == ACCOUNT
    store = client.app.state.runtime.store
    record = client.portal.call(store.get_connection, "google")
    audit = client.portal.call(store.list_audit)
    for text in (page.text, status.text, repr(record), str(audit)):
        assert not any(secret in text for secret in SECRETS)


def test_a_link_works_once_and_expires(client, google, monkeypatch):
    query, page = open_link(client, google)
    again = client.get(
        "/api/v1/connectors/google/callback", params={"state": query["state"], "code": "good-code"}
    )
    assert page.status_code == 200 and again.status_code == 400
    unknown = client.get("/api/v1/connectors/google/callback", params={"state": "x", "code": "y"})
    assert unknown.status_code == 400

    monkeypatch.setattr(connectors, "LINK_TTL", timedelta(seconds=-1))
    late = client.post("/api/v1/connectors/google/authorize").json()["url"]
    assert client.get(late, follow_redirects=False).status_code == 400


@pytest.mark.parametrize("answer", [{"error": "access_denied"}, {"code": "bad-code"}])
def test_a_refused_or_failed_consent_connects_nothing(client, google, answer):
    page = open_link(client, google, **answer)[1]
    assert page.status_code == 400
    assert client.get("/api/v1/connectors").json()["items"][0]["connected"] is False


def test_connector_api_requires_the_token(client):
    for method, path in (("get", ""), ("post", "/google/authorize"), ("delete", "/google")):
        response = client.request(
            method, f"/api/v1/connectors{path}", headers={"Authorization": "Bearer wrong"}
        )
        assert response.status_code == 401
    assert client.post("/api/v1/connectors/other/authorize").status_code == 404


def test_without_a_client_id_there_are_no_calendar_tools(make_client):
    client = make_client()
    assert client.get("/api/v1/connectors").json()["items"][0]["configured"] is False
    assert client.post("/api/v1/connectors/google/authorize").status_code == 409
    assert client.app.state.runtime.tools.get("calendar_list_events") is None


@pytest.mark.parametrize("missing", ["google_client_secret", "vault_key"])
def test_google_settings_go_together(missing):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{**SETTINGS, missing: ""})


def test_disconnecting_revokes_and_forgets_the_token(connected, google):
    assert connected.delete("/api/v1/connectors/google").json() == {"revoked": True}
    assert b"token=refresh-1" in google.requests[-1].content
    assert connected.delete("/api/v1/connectors/google").status_code == 404
    assert "connect_google" in refused(connected, "calendar_create_event", **CLINIC)


def test_a_restarted_server_stays_connected(connected, google):
    with build_client(**SETTINGS) as restarted:
        restarted.app.state.runtime.store.connections = {
            "google": connected.portal.call(
                connected.app.state.runtime.store.get_connection, "google"
            )
        }
        attach(restarted, google)
        assert run(restarted, "calendar_list_events")["events"] == []
        assert restarted.get("/api/v1/connectors").json()["items"][0]["account"] == ACCOUNT


def test_an_expired_access_token_is_refreshed(connected, google):
    google.issued += 1  # 서버가 가진 토큰을 Google 이 더는 받지 않는다
    assert run(connected, "calendar_list_events")["events"] == []


def test_a_revoked_connection_asks_to_connect_again(connected, google):
    google.issued += 1
    google.refresh_error = "invalid_grant"
    with pytest.raises(connectors.ToolError, match="connect_google"):
        run(connected, "calendar_list_events")
    assert connected.get("/api/v1/connectors").json()["items"][0]["connected"] is False


def test_an_unchecked_permission_is_explained(client, google):
    google.scope = google.scope.replace(CALENDAR_EVENTS, "")
    page = open_link(client, google)[1]
    assert page.status_code == 400 and "권한이 일부 빠졌습니다" in page.text
    assert client.get("/api/v1/connectors").json()["items"][0]["missing_scopes"] == [CALENDAR_EVENTS]
    assert "필요한 권한이 빠졌습니다" in refused(client, "calendar_create_event", **CLINIC)


# --- 보기 ---


def test_events_from_every_shown_calendar_are_listed_in_order(connected, google):
    google.add("오후 회의", "2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    google.add("휴가", "2027-01-18", "2027-01-20", calendar="family@group")
    declined = [{"self": True, "responseStatus": "declined"}]
    google.add(
        "거절한 초대", "2027-01-18T09:00:00+09:00", "2027-01-18T10:00:00+09:00", attendees=declined
    )
    result = run(connected, "calendar_list_events", start="2027-01-18", end="2027-01-18")
    assert result["from"] == "2027-01-18(월) 00:00" and result["to"] == "2027-01-19(화) 00:00"
    assert [e["title"] for e in result["events"]] == ["휴가", "오후 회의"]
    vacation, meeting = result["events"]
    assert vacation["calendar"] == "가족" and vacation["end"] == "2027-01-19(화)"
    assert meeting["start"] == "2027-01-18(월) 15:00" and "calendar" not in meeting
    assert "after_previous" not in meeting


def test_the_time_between_events_is_counted_for_the_model(connected, google):
    google.add("가스 점검", "2027-01-18T12:00:00+09:00", "2027-01-18T14:00:00+09:00")
    google.add("전화 회의", "2027-01-18T13:00:00+09:00", "2027-01-18T13:30:00+09:00")
    google.add("기차", "2027-01-18T14:20:00+09:00", "2027-01-18T17:00:00+09:00")
    google.add("아침 운동", "2027-01-19T07:00:00+09:00", "2027-01-19T08:00:00+09:00")
    events = run(connected, "calendar_list_events", start="2027-01-18", end="2027-01-19")["events"]
    assert [e.get("after_previous") for e in events] == [
        None,
        "'가스 점검' 과 시간이 겹침",
        "'가스 점검' 이 끝난 뒤 빈 시간은 20분",
        None,
    ]


def test_only_a_move_to_another_place_says_the_travel_time_is_unknown(connected, google):
    def add(title, start, end, **extra):
        google.add(title, f"2027-01-18T{start}:00+09:00", f"2027-01-18T{end}:00+09:00", **extra)

    add("회의", "10:00", "11:00", location="강남파이낸스센터")
    add("치과", "11:20", "12:00", location="고양시 정발산로 24")
    add("같은 건물 약국", "12:10", "12:20", location="고양시 정발산로 24")
    add("팀 공유", "16:00", "16:30", location="온라인")
    add("저녁", "18:00", "19:00", location="서울역")
    add("장소 없는 일", "20:00", "21:00")
    events = run(connected, "calendar_list_events", start="2027-01-18", end="2027-01-18")["events"]
    assert [e.get("after_previous") for e in events] == [
        None,
        "'회의' 이 끝난 뒤 이동에 쓸 수 있는 시간은 20분. "
        "장소가 다르게 적혀 있고 가는 데 걸리는 시간은 모름 (directions 에 "
        "leave_at 2027-01-18T11:00, arrive_by 2027-01-18T11:20 을 넣으면 늦는지 알 수 있음)",
        "'치과' 이 끝난 뒤 빈 시간은 10분",
        "'같은 건물 약국' 이 끝난 뒤 빈 시간은 220분",
        "'팀 공유' 이 끝난 뒤 빈 시간은 90분",
        "'저녁' 이 끝난 뒤 빈 시간은 60분",
    ]


@pytest.mark.parametrize(
    "place, moves",
    [
        ("줌", False),
        ("Zoom 링크는 메일로", False),
        ("Google Meet", False),
        ("Microsoft Teams", False),
        ("비대면", False),
        ("화상회의", False),
        ("전화", False),
        ("전화 상담", False),
        ("Zoom회의", False),
        ("줌미팅", False),
        ("화상으로", False),
        ("전화(010-0000-0000)", False),
        ("강남파이낸스센터 ", False),
        ("강남 파이낸스센터", False),
        ("강남파이낸스센터 7층 회의실", False),
        ("강남파이낸스센터 지하 1층", False),
        ("강남파이낸스센터 1203호", False),
        ("강남파이낸스센터 2호", True),
        ("전화상담실", True),
        ("베스티안병원 화상센터", True),
        ("본사 화상회의실", True),
        ("아줌마네 식당", True),
        ("생명의전화", True),
        ("서울역 https://naver.me/xK3pQ7ab", True),
        ("서울역 https://place.map.kakao.com/123", True),
        ("서울역 https://maps.app.goo.gl/aB3dE", True),
        ("강남파이낸스센터 https://naver.me/xK3pQ7ab", False),
        ("https://naver.me/xK3pQ7ab", False),
        ("주간 회의 https://meet.google.com/abc-defg-hij", False),
        ("줌 https://naver.me/xK3pQ7ab", False),
        ("고양시 정발산로 24", True),
    ],
)
def test_an_online_meeting_or_the_same_building_needs_no_travel(connected, google, place, moves):
    google.add(
        "회의", "2027-01-18T10:00:00+09:00", "2027-01-18T11:00:00+09:00", location="강남파이낸스센터 12층"
    )
    google.add("다음", "2027-01-18T11:20:00+09:00", "2027-01-18T12:00:00+09:00", location=place)
    events = run(connected, "calendar_list_events", start="2027-01-18", end="2027-01-18")["events"]
    assert ("directions" in events[1]["after_previous"]) is moves


def test_numbered_branches_of_one_shop_are_different_places(connected, google):
    first, second = "컴포즈커피 2796호 방학역점", "컴포즈커피 1429호 고양원당시장점"
    google.add("회의", "2027-01-18T10:00:00+09:00", "2027-01-18T11:00:00+09:00", location=first)
    google.add("다음", "2027-01-18T11:20:00+09:00", "2027-01-18T12:00:00+09:00", location=second)
    events = run(connected, "calendar_list_events", start="2027-01-18", end="2027-01-18")["events"]
    assert "directions" in events[1]["after_previous"]


def test_events_close_together_across_midnight_follow_each_other(connected, google):
    google.add("공연", "2027-01-18T22:00:00+09:00", "2027-01-18T23:50:00+09:00", location="서울역")
    google.add("심야 버스", "2027-01-19T00:30:00+09:00", "2027-01-19T02:00:00+09:00", location="인천공항")
    google.add("아침 회의", "2027-01-19T09:00:00+09:00", "2027-01-19T10:00:00+09:00", location="서울역")
    google.add("저녁", "2027-01-19T18:00:00+09:00", "2027-01-19T21:00:00+09:00", location="서울역")
    google.add("새벽 산책", "2027-01-20T00:01:00+09:00", "2027-01-20T01:00:00+09:00", location="남산")
    events = run(connected, "calendar_list_events", start="2027-01-18", end="2027-01-20")["events"]
    assert [e.get("after_previous") for e in events] == [
        None,
        "'공연' 이 끝난 뒤 이동에 쓸 수 있는 시간은 40분. "
        "장소가 다르게 적혀 있고 가는 데 걸리는 시간은 모름 (directions 에 "
        "leave_at 2027-01-18T23:50, arrive_by 2027-01-19T00:30 을 넣으면 늦는지 알 수 있음)",
        "'심야 버스' 이 끝난 뒤 이동에 쓸 수 있는 시간은 420분. "
        "장소가 다르게 적혀 있고 가는 데 걸리는 시간은 모름 (directions 에 "
        "leave_at 2027-01-19T02:00, arrive_by 2027-01-19T09:00 을 넣으면 늦는지 알 수 있음)",
        "'아침 회의' 이 끝난 뒤 빈 시간은 480분",
        None,
    ]


def test_an_overnight_trip_overlaps_the_next_day_and_a_copy_does_not_overlap_itself(
    connected, google
):
    google.add("출장", "2027-01-18T09:00:00+09:00", "2027-01-19T18:00:00+09:00")
    google.add("치과", "2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    google.add("치과", "2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    events = run(connected, "calendar_list_events", start="2027-01-18", end="2027-01-19")["events"]
    assert [e.get("after_previous") for e in events] == [None, "'출장' 과 시간이 겹침", None]


# --- 등록 ---


def test_a_created_event_is_read_back_and_linked(connected, google):
    google.add("정형외과 옆 약속", "2027-01-18T10:30:00+09:00", "2027-01-18T11:00:00+09:00")
    google.add("끝나고 점심", "2027-01-18T11:00:00+09:00", "2027-01-18T12:00:00+09:00")
    result = run(connected, "calendar_create_event", **CLINIC, reminder_minutes=[1440, 60])
    assert result["confirmed_by_reading_back"] is True
    assert result["start"] == "2027-01-18(월) 10:00" and result["end"] == "2027-01-18(월) 11:00"
    assert result["location"] == CLINIC["location"]
    assert result["overlaps"] == ["정형외과 옆 약속 2027-01-18(월) 10:30~2027-01-18(월) 11:00"]
    saved = google.events[ACCOUNT][result["event_id"]]
    assert saved["reminders"]["overrides"][0] == {"method": "popup", "minutes": 1440}


def test_all_day_and_repeating_events(connected, google):
    trip = run(
        connected,
        "calendar_create_event",
        title="여행",
        start="2027-02-05",
        end="2027-02-07",
        weekday="금요일",
    )
    assert google.events[ACCOUNT][trip["event_id"]]["end"] == {"date": "2027-02-08"}
    assert trip["end"] == "2027-02-07(일)"
    weekly = run(
        connected,
        "calendar_create_event",
        title="주간 회의",
        start="2027-02-01T09:00",
        weekday="월",
        recurrence="FREQ=WEEKLY;BYDAY=MO",
    )
    assert google.events[ACCOUNT][weekly["event_id"]]["recurrence"] == ["RRULE:FREQ=WEEKLY;BYDAY=MO"]


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"weekday": "화"}, "2027-01-18 은 월요일입니다"),
        ({"end": "2027-01-18T09:00"}, "end 는 start 보다 뒤"),
        ({"end": "2027-01-19"}, "둘 다 시각이거나"),
        ({"start": "다음 주"}, "형식으로"),
        ({"title": " "}, "title"),
        ({"timezone": "Seoul"}, "시간대"),
        ({"reminder_minutes": ["60"]}, "reminder_minutes"),
        ({"recurrence": "매주"}, "recurrence"),
    ],
)
def test_a_wrong_event_is_refused_before_asking(connected, google, changes, reason):
    assert reason in refused(connected, "calendar_create_event", **{**CLINIC, **changes})
    assert google.sent("POST") == []


def test_a_lost_answer_does_not_create_the_event_twice(connected, google):
    google.fail_next = [httpx.ReadTimeout("answer lost")]
    result = run(connected, "calendar_create_event", **CLINIC)
    assert result["confirmed_by_reading_back"] is True
    assert len(google.sent("POST")) == 2 and len(google.events[ACCOUNT]) == 1


def test_an_unconfirmed_event_is_not_called_saved(connected, google):
    google.fail_next = [httpx.ReadTimeout("x"), httpx.ReadTimeout("x"), httpx.ConnectError("x")]
    with pytest.raises(RuntimeError):
        run(connected, "calendar_create_event", **CLINIC)


@pytest.mark.parametrize("status", [429, 403])
@pytest.mark.parametrize("first", [httpx.ReadTimeout("lost"), "503"])
def test_an_event_that_may_be_saved_is_not_created_again(deepseek, google, first, status):  # noqa: F811
    """첫 요청이 저장된 뒤 답을 잃고, 다시 보낸 요청은 거절당한다."""
    add, said = tool_reply("calendar_create_event", json.dumps(CLINIC)), text_reply("일정을 등록했습니다.")
    client, sent = deepseek([add, said, said, add, said], auto_approve_max_risk="medium", **SETTINGS)
    attach(client, google)
    open_link(client, google)
    if first == "503":
        answer_after_saving(google, lambda: httpx.Response(503))
        google.fail_next = [None, httpx.Response(status)]
    else:
        google.fail_next = [first, httpx.Response(status)]
    result = wait_for_task(client, chat(client, "진료 넣어 줘")["task_id"], "completed")["result"]
    assert len(google.events[ACCOUNT]) == 1
    assert result.startswith(MAYBE_DONE)
    assert not any("tool_choice" in request for request in sent)


def test_an_event_is_unsure_when_the_login_ends_before_the_second_try(connected, google):
    def lose_the_answer_and_the_login():
        google.issued += 1
        google.refresh_error = "server_error"
        raise httpx.ReadTimeout("lost")

    answer_after_saving(google, lose_the_answer_and_the_login)
    with pytest.raises(ToolUnsure, match="calendar_list_events 로 확인"):
        run(connected, "calendar_create_event", **CLINIC)
    assert len(google.events[ACCOUNT]) == 1


def test_an_event_refused_at_once_was_not_saved(connected, google):
    google.fail_next = [httpx.Response(429)]
    with pytest.raises(ToolError) as refusal:
        run(connected, "calendar_create_event", **CLINIC)
    assert not isinstance(refusal.value, ToolUnsure) and google.events[ACCOUNT] == {}


def test_a_disabled_api_says_where_to_turn_it_on(connected, google):
    error = {"error": {"errors": [{"reason": "accessNotConfigured"}]}}
    google.fail_next = [httpx.Response(403, json=error)]
    with pytest.raises(connectors.ToolError, match="calendar-json.googleapis.com"):
        run(connected, "calendar_create_event", **CLINIC)


# --- 수정, 삭제 ---


def test_moving_an_event_keeps_its_length_and_other_details(connected, google):
    event_id = google.add(
        "치과", "2027-01-18T15:00:00+09:00", "2027-01-18T15:30:00+09:00", location="강남"
    )
    result = run(
        connected, "calendar_update_event", event_id=event_id, title="치과", start="2027-01-19T10:00"
    )
    assert (result["start"], result["end"]) == ("2027-01-19(화) 10:00", "2027-01-19(화) 10:30")
    assert result["location"] == "강남"


def test_changes_must_name_the_event_they_touch(connected, google):
    event_id = google.add("결혼식", "2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    target = {"event_id": event_id, "title": "스팸"}
    assert "'결혼식'" in refused(connected, "calendar_delete_event", **target, start="2027-01-18T15:00")
    assert "'결혼식'" in refused(connected, "calendar_update_event", **target, new_title="x")
    target["title"] = "결혼식"
    assert "15:00" in refused(connected, "calendar_delete_event", **target, start="2027-01-18T10:00")
    assert "바꿀 내용" in refused(connected, "calendar_update_event", **target)
    assert google.sent("DELETE") == google.sent("PATCH") == []

    assert "지웠습니다" in run(connected, "calendar_delete_event", **target, start="2027-01-18T15:00")
    assert google.events[ACCOUNT][event_id]["status"] == "cancelled"


def test_an_event_changed_meanwhile_is_left_alone(connected, google):
    event_id = google.add("치과", "2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    google.fail_next = [None, None, httpx.Response(412)]
    with pytest.raises(connectors.ToolError, match="바뀌었습니다"):
        run(connected, "calendar_update_event", event_id=event_id, title="치과", new_title="안과")


# --- 대화 ---


def test_chat_creates_the_event_only_after_approval(deepseek, google):  # noqa: F811
    client, sent = deepseek(
        [
            tool_reply("calendar_create_event", json.dumps(CLINIC, ensure_ascii=False)),
            text_reply("등록했습니다"),
        ],
        **SETTINGS,
    )
    attach(client, google)
    open_link(client, google)
    accepted = chat(client, "3주 뒤 월요일 병원 일정 넣어 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    assert google.events[ACCOUNT] == {}
    approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert approval["risk"] == "medium"
    assert approval["summary"] == (
        "캘린더에 추가 · 2027년 1월 18일(월) 오전 10시 · 연세탄탄정형외과 진료"
    )
    decide(client, approval["id"], "approve")
    result = wait_for_task(client, accepted["task_id"], "completed")["result"]
    (event,) = google.events[ACCOUNT].values()
    assert f"승인 후 실행됨 · {event['htmlLink']}" in result
    assert not any(secret in json.dumps(sent, ensure_ascii=False) for secret in SECRETS)


def test_an_event_refused_before_approval_is_not_hidden_by_another_day(deepseek, google):  # noqa: F811
    monday = {"title": "헬스", "start": "2027-01-18T07:00", "weekday": "화"}
    wednesday = {"title": "헬스", "start": "2027-01-20T07:00", "weekday": "수"}
    calls = [
        tool_reply("calendar_create_event", json.dumps(event, ensure_ascii=False))
        for event in (monday, wednesday)
    ]
    client, _ = deepseek([*calls, text_reply("월요일과 수요일에 헬스를 넣었습니다")], **SETTINGS)
    attach(client, google)
    open_link(client, google)
    accepted = chat(client, "월, 수 아침 7시에 헬스 넣어 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    result = wait_for_task(client, accepted["task_id"], "completed")["result"]
    (event,) = google.events[ACCOUNT].values()
    assert event["start"]["dateTime"].startswith("2027-01-20T07:00")
    assert "✅ 캘린더에 일정 추가: 승인 후 실행됨" in result
    assert result.endswith("⚠️ 캘린더에 일정 추가: 일부는 하지 못함")
