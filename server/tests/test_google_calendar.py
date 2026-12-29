"""Google 연결과 캘린더 툴 (#58). 가짜 Google 서버로 확인하고 실제 Google 에는 접속하지 않는다."""
from __future__ import annotations

import base64
import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import httpx
import pytest
from dateutil.rrule import rrulestr
from pydantic import ValidationError

from app import connectors
from app.answer_check import MAYBE_DONE
from app.config import Settings
from app.connectors import CALENDAR_EVENTS, GOOGLE
from app.tools.registry import ToolError, ToolUnsure, approved_card, card_shown_at

from .conftest import build_client
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import PATIENCE, decide, wait_for_task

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
        self.services = {
            "www.googleapis.com": self.calendar,
            "gmail.googleapis.com": self.mailbox,
        }
        self.refresh_token = "refresh-1"
        self.issued = 0
        self.refresh_error = None
        # 다음 요청에 돌려줄 오류나, 처리한 뒤 답 대신 낼 예외
        self.fail_next = []
        # 그 방식(PATCH, DELETE 등)의 다음 요청에만 쓴다.
        self.fail_on = {}
        self.events = {ACCOUNT: {}, "family@group": {}}
        # 메일을 주고받은 적이 있는 주소
        self.friends = set()
        # Google 은 maxResults 보다 적게 나눠 주기도 한다.
        self.page_size = 250
        # 알림 메일마다 받은 사람
        self.mailed = []

    def add(self, title, start, end, calendar=ACCOUNT, zone="Asia/Seoul", **extra):
        event_id = f"event{len(self.events[calendar]) + 1}"
        key = "date" if len(start) == 10 else "dateTime"
        zone = {"timeZone": zone} if "recurrence" in extra and key == "dateTime" else {}
        self.events[calendar][event_id] = {
            "id": event_id,
            "etag": '"1"',
            "status": "confirmed",
            "summary": title,
            "start": {key: start, **zone},
            "end": {key: end, **zone},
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
        failures = self.fail_next or self.fail_on.get(request.method)
        failure = failures.pop(0) if failures else None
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

    def mailbox(self, request, url):
        query = parse_qs(url.query)["q"][0]
        known = any(address in query for address in self.friends)
        return httpx.Response(200, json={"messages": [{"id": "m1"}]} if known else {})

    def notify(self, query, event):
        """비우면 Google 이 정한 대로 메일이 나가므로 쓰는 요청에는 늘 sendUpdates 가 있어야 한다."""
        assert query["sendUpdates"] in ("all", "none")
        people = [a["email"] for a in event.get("attendees", []) if a["email"] != ACCOUNT]
        if query["sendUpdates"] == "all" and people:
            self.mailed.append(people)

    def occurrences(self, calendar, series, after, before):
        """시리즈의 회차. 따로 고치거나 지운 회차는 저장해 둔 것이고, 규칙에서 빠진 뒤에도 남는다."""
        found = [
            e for e in self.events[calendar].values() if e.get("recurringEventId") == series["id"]
        ]
        known = {e["id"] for e in found}
        timed = "dateTime" in series["start"]
        first, last = instant(series["start"]), instant(series["end"])
        if timed:
            # 반복은 그 일정의 시간대의 시각을 따른다.
            zone = ZoneInfo(series["start"]["timeZone"])
            first, last = first.astimezone(zone), last.astimezone(zone)
        rule = "\n".join(series["recurrence"])
        for begins in rrulestr(rule, dtstart=first if timed else first.replace(tzinfo=None)):
            starts = begins if timed else begins.replace(tzinfo=first.tzinfo)
            if starts >= before:
                break
            stamp = f"{starts.astimezone(UTC):%Y%m%dT%H%M%SZ}" if timed else f"{starts:%Y%m%d}"
            start, end = (
                {"dateTime": m.isoformat()} if timed else {"date": f"{m:%Y-%m-%d}"}
                for m in (starts, starts + (last - first))
            )
            one = {
                **{k: v for k, v in series.items() if k != "recurrence"},
                "id": f"{series['id']}_{stamp}",
                "recurringEventId": series["id"],
                "originalStartTime": start,
                "start": start,
                "end": end,
            }
            if one["id"] not in known:
                found.append(one)
        shown = [e for e in found if instant(e["start"]) < before and instant(e["end"]) > after]
        return sorted(shown, key=lambda e: instant(e["start"]))

    def find(self, calendar, event_id):
        """저장한 일정이나, 시리즈에서 만든 회차."""
        event = self.events[calendar].get(event_id)
        series = self.events[calendar].get(event_id.rpartition("_")[0])
        if event is None and series is not None and series["status"] != "cancelled":
            always = (datetime(2000, 1, 1, tzinfo=UTC), datetime(2040, 1, 1, tzinfo=UTC))
            shown = self.occurrences(calendar, series, *always)
            event = next((e for e in shown if e["id"] == event_id), None)
        return event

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
            items = []
            for e in list(events.values()):
                if query.get("q", "") not in e["summary"] or "recurringEventId" in e:
                    continue
                if "recurrence" not in e:
                    items += [e] if instant(e["start"]) < before and instant(e["end"]) > after else []
                elif e["status"] != "cancelled":
                    items += self.occurrences(calendar, e, after, before)
            return httpx.Response(200, json={"items": items})
        if parts[-1] == "instances":
            after = datetime.fromisoformat(query["timeMin"])
            before = datetime.fromisoformat(query.get("timeMax") or f"{after.year + 3}-01-01T00:00:00Z")
            shown = self.occurrences(calendar, events[parts[3]], after, before)
            if query.get("showDeleted") != "true":
                shown = [e for e in shown if e["status"] != "cancelled"]
            begin, size = int(query.get("pageToken", 0)), min(int(query["maxResults"]), self.page_size)
            more = {"nextPageToken": str(begin + size)} if len(shown) > begin + size else {}
            return httpx.Response(200, json={"items": shown[begin : begin + size], **more})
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
            self.notify(query, body)
            return httpx.Response(200, json=events[body["id"]])
        event = self.find(calendar, parts[3])
        if event is None:
            return httpx.Response(404, json={"error": {"errors": [{"reason": "notFound"}]}})
        if request.method == "GET":
            return httpx.Response(200, json=event)
        if request.headers.get("if-match", event["etag"]) != event["etag"]:
            return httpx.Response(412)
        if request.method == "DELETE" and event["status"] == "cancelled":
            return httpx.Response(410)
        events[event["id"]] = event
        if request.method == "DELETE":
            event["status"] = "cancelled"
            self.notify(query, event)
            return httpx.Response(204)
        for key, value in body.items():
            event[key] = {x: y for x, y in value.items() if y} if key in ("start", "end") else value
        event["etag"] = f'"{int(event["etag"].strip(chr(34))) + 1}"'
        self.notify(query, event)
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


def test_a_word_no_event_has_is_not_an_empty_calendar(connected, google):
    google.add("바른미소덴탈 스케일링", "2027-01-18T18:30:00+09:00", "2027-01-18T19:00:00+09:00")
    missed = run(connected, "calendar_list_events", start="2027-01-18", end="2027-01-18", query="치과")
    assert missed["events"] == [] and "query 를 빼고" in missed["note"]
    found = run(connected, "calendar_list_events", start="2027-01-18", end="2027-01-18", query="덴탈")
    assert len(found["events"]) == 1 and "note" not in found
    assert "note" not in run(connected, "calendar_list_events", start="2027-01-20", end="2027-01-20")


def test_the_time_between_events_is_counted_for_the_model(connected, google):
    google.add("가스 점검", "2027-01-18T12:00:00+09:00", "2027-01-18T14:00:00+09:00")
    google.add("전화 회의", "2027-01-18T13:00:00+09:00", "2027-01-18T13:30:00+09:00")
    google.add("기차", "2027-01-18T14:20:00+09:00", "2027-01-18T17:00:00+09:00")
    google.add("아침 운동", "2027-01-19T07:00:00+09:00", "2027-01-19T08:00:00+09:00")
    events = run(connected, "calendar_list_events", start="2027-01-18", end="2027-01-19")["events"]
    assert [e.get("after_previous") for e in events] == [
        None,
        "'가스 점검'(12:00~14:00) 과 시간이 겹침",
        "'가스 점검'(12:00~14:00) 이 끝난 뒤 빈 시간은 20분",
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
        "'회의'(10:00~11:00) 이 끝난 뒤 이동에 쓸 수 있는 시간은 20분. "
        "장소가 다르게 적혀 있고 가는 데 걸리는 시간은 모름 (directions 에 "
        "leave_at 2027-01-18T11:00, arrive_by 2027-01-18T11:20 을 넣으면 늦는지 알 수 있음)",
        "'치과'(11:20~12:00) 이 끝난 뒤 빈 시간은 10분",
        "'같은 건물 약국'(12:10~12:20) 이 끝난 뒤 빈 시간은 220분",
        "'팀 공유'(16:00~16:30) 이 끝난 뒤 빈 시간은 90분",
        "'저녁'(18:00~19:00) 이 끝난 뒤 빈 시간은 60분",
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
        "'공연'(22:00~23:50) 이 끝난 뒤 이동에 쓸 수 있는 시간은 40분. "
        "장소가 다르게 적혀 있고 가는 데 걸리는 시간은 모름 (directions 에 "
        "leave_at 2027-01-18T23:50, arrive_by 2027-01-19T00:30 을 넣으면 늦는지 알 수 있음)",
        "'심야 버스'(00:30~02:00) 이 끝난 뒤 이동에 쓸 수 있는 시간은 420분. "
        "장소가 다르게 적혀 있고 가는 데 걸리는 시간은 모름 (directions 에 "
        "leave_at 2027-01-19T02:00, arrive_by 2027-01-19T09:00 을 넣으면 늦는지 알 수 있음)",
        "'아침 회의'(09:00~10:00) 이 끝난 뒤 빈 시간은 480분",
        None,
    ]


def test_an_overnight_trip_overlaps_the_next_day_and_a_copy_does_not_overlap_itself(
    connected, google
):
    google.add("출장", "2027-01-18T09:00:00+09:00", "2027-01-19T18:00:00+09:00")
    google.add("치과", "2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    google.add("치과", "2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    events = run(connected, "calendar_list_events", start="2027-01-18", end="2027-01-19")["events"]
    assert [e.get("after_previous") for e in events] == [None, "'출장'(01-18 09:00~01-19 18:00) 과 시간이 겹침", None]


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
    # 날짜만 적은 끝은 Google 이 UTC 로 읽지 않게 그날 끝으로 바꾼다.
    daily = {"title": "약 먹기", "start": "2027-02-01T22:00", "weekday": "월"}
    pills = run(connected, "calendar_create_event", **daily, recurrence="FREQ=DAILY;UNTIL=20270203")
    saved = google.events[ACCOUNT][pills["event_id"]]
    assert saved["recurrence"] == ["RRULE:FREQ=DAILY;UNTIL=20270203T145959Z"]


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
        ({"recurrence": "FREQ=WEEKLY;BYDAY=TU"}, "반복하는 날이 아닙니다"),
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


# --- 초대 ---

MEETING = {"title": "지수와 회의", "start": "2027-01-19T15:00", "weekday": "화"}
JISU = "지수 <jisu@example.com>"


def card(client, name, **arguments):
    return client.portal.call(client.app.state.runtime.tools.get(name).check, arguments)


def test_an_invitation_shows_every_address_and_whether_it_is_known(connected, google):
    google.friends = {"jisu@example.com"}
    people = [JISU, "minsu@example.com", ACCOUNT, "Jisu@example.com"]
    shown = card(connected, "calendar_create_event", **MEETING, attendees=people)
    assert shown.risk == "high"
    assert shown.summary.splitlines() == [
        "캘린더에 추가 · 2027년 1월 19일(화) 오후 3시 · 지수와 회의",
        "참석자 2명에게 메일이 나감: 지수 <jisu@example.com>, minsu@example.com (주고받은 적 없는 주소)",
    ]
    result = run(connected, "calendar_create_event", **MEETING, attendees=people)
    assert result["invitations_sent"] is True and result["attendees"] == [JISU, "minsu@example.com"]
    assert google.mailed == [["jisu@example.com", "minsu@example.com"]]


def test_inviting_to_a_series_says_how_often_and_until_when(connected, google):
    weekly = {**MEETING, "attendees": [JISU], "recurrence": "FREQ=WEEKLY;BYDAY=TU"}
    google.friends = {"jisu@example.com"}
    assert card(connected, "calendar_create_event", **weekly).summary.splitlines() == [
        "캘린더에 추가 · 2027년 1월 19일(화) 오후 3시 · 지수와 회의",
        "반복: 2027년 1월 19일(화) 오후 3시, 1월 26일(화), 2월 2일(화) … (끝나는 날 없음)",
        "참석자 1명에게 메일이 나감: 지수 <jisu@example.com>",
    ]
    weekly["recurrence"] += ";UNTIL=20270209"
    shown = card(connected, "calendar_create_event", **weekly).summary
    assert "(모두 4회, 마지막은 2027년 2월 9일(화) 오후 3시)" in shown


def test_an_event_without_guests_sends_no_mail(connected, google):
    assert card(connected, "calendar_create_event", **MEETING) is None
    assert "invitations_sent" not in run(connected, "calendar_create_event", **MEETING)
    assert google.sent("POST")[0].url.params["sendUpdates"] == "none"


def test_a_lost_answer_does_not_invite_twice(connected, google):
    google.fail_on["POST"] = [httpx.ReadTimeout("answer lost")]
    run(connected, "calendar_create_event", **MEETING, attendees=[JISU])
    assert google.mailed == [["jisu@example.com"]] and len(google.events[ACCOUNT]) == 1


@pytest.mark.parametrize("people", [["지수"], ["jisu@example.com", "민수"]])
def test_a_name_without_an_address_is_not_invited(connected, google, people):
    assert "주소" in refused(connected, "calendar_create_event", **MEETING, attendees=people)


def test_an_unread_mailbox_is_said_on_the_card(connected, google):
    google.services["gmail.googleapis.com"] = lambda request, url: httpx.Response(500)
    shown = card(connected, "calendar_create_event", **MEETING, attendees=[JISU])
    assert shown.summary.endswith("지수 <jisu@example.com> (메일을 주고받았는지 확인 못 함)")


@pytest.fixture
def with_guest(google):
    """지수가 있는, 1월 18일 월요일 3시 일정."""
    guests = [{"email": ACCOUNT, "self": True}, {"email": "jisu@example.com", "displayName": "지수"}]
    times = ("2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    return {"event_id": google.add("회의", *times, attendees=guests), "title": "회의"}


def test_adding_a_guest_keeps_the_others(connected, google, with_guest):
    change = {**with_guest, "attendees": ["민수 <minsu@example.com>"]}
    shown = card(connected, "calendar_update_event", **change)
    assert shown.risk == "high" and shown.summary.splitlines()[-1] == (
        "참석자 2명에게 메일이 나감: 지수 <jisu@example.com>, "
        "민수 <minsu@example.com> (주고받은 적 없는 주소) (새로 초대)"
    )
    # 알리지 말라고 해도 새로 초대하면 메일이 나간다.
    assert "메일이 나감" in card(connected, "calendar_update_event", **change, notify_guests=False).summary
    result = run(connected, "calendar_update_event", **change)
    assert result["attendees"] == [JISU, "민수 <minsu@example.com>"]
    assert "이미 초대한" in refused(connected, "calendar_update_event", **change)


def test_an_old_note_is_not_shown_to_a_new_guest_without_asking(connected, google):
    """'지수에게는 아직 말 안 함' 이 적힌 일정에 지수를 초대하면 그 메모가 지수에게 보인다."""
    times = ("2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    event_id = google.add("회의", *times, description="지수에게는 아직 말 안 함")
    change = {"event_id": event_id, "title": "회의", "attendees": [JISU]}
    google.friends = {"jisu@example.com"}
    reason = refused(connected, "calendar_update_event", **change)
    assert "상대에게도 보입니다" in reason and "말 안 함" not in reason
    shown = card(connected, "calendar_update_event", **change, share_description=True).summary
    assert shown.splitlines() == [
        "일정 수정 · 회의",
        "참석자에게 보이는 설명: 지수에게는 아직 말 안 함",
        "참석자 1명에게 메일이 나감: 지수 <jisu@example.com>",
    ]
    cleared = card(connected, "calendar_update_event", **change, description="").summary
    assert "없어지는 설명: 지수에게는 아직 말 안 함\n참석자에게 보이는 설명: 없음" in cleared
    longer = card(connected, "calendar_update_event", **change, description="지수에게는 아직 말 안 함. 3층").summary
    assert "없어지는 설명" not in longer and "보이는 설명: 지수에게는 아직 말 안 함. 3층" in longer
    run(connected, "calendar_update_event", **change, description="")
    assert google.events[ACCOUNT][event_id]["description"] == ""


def test_a_note_cut_off_in_the_list_is_read_before_it_is_shown(connected, google):
    """목록은 긴 설명을 자른다. 화상 회의 안내 뒤에 적은 메모를 모델도 사용자도 보지 못한 채 보이면 안 된다."""
    times = ("2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    note = "가" * 700 + " 지수는 이번 평가에서 탈락시킬 예정"
    event_id = google.add("회의", *times, description=note)
    listed = run(connected, "calendar_list_events", start="2027-01-18")["events"][0]["description"]
    assert "탈락" not in listed
    change = {"event_id": event_id, "title": "회의", "attendees": [JISU]}
    allowed = {**change, "share_description": True}
    # 보지 못한 글을 보여도 된다고 적어도 한 번은 읽게 한다. 다음에 다른 사람을 초대할 때도 그렇다.
    for first in (change, allowed):
        reason = refused(connected, "calendar_update_event", **first)
        assert "탈락시킬 예정" in reason and "가" * 201 not in reason
        shown = card(connected, "calendar_update_event", **allowed).summary
        assert f"참석자에게 보이는 설명: {note}\n" in shown
    refused(connected, "calendar_update_event", **allowed)
    run(connected, "calendar_update_event", **allowed)
    assert google.mailed == [["jisu@example.com"]]


def test_a_vault_value_where_a_note_is_cut_is_hidden(connected, google):
    """볼트에서 넣은 값이 설명의 잘리는 자리에 걸쳐도 목록에 앞부분이, 이어 읽는 글에 뒷부분이 남지 않는다."""
    connected.app.state.runtime.vault._remember("password", "S3cret-pw-value")
    times = ("2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    event_id = google.add("회의", *times, description="가" * 490 + "S3cret-pw-value" + "나" * 100)
    listed = run(connected, "calendar_list_events", start="2027-01-18")["events"][0]["description"]
    assert listed.endswith("…") and "S3" not in listed
    change = {"event_id": event_id, "title": "회의", "attendees": [JISU]}
    reason = refused(connected, "calendar_update_event", **change)
    assert "나" * 90 in reason and "value" not in reason
    # 일정에는 적힌 그대로 둔다.
    assert "S3cret-pw-value" in google.events[ACCOUNT][event_id]["description"]


def test_a_note_for_guests_is_shown_on_the_card(connected, google, with_guest):
    line = "참석자에게 보이는 설명: 자료를 가져와 주세요"
    note = {"description": "자료를 가져와 주세요"}
    assert line in card(connected, "calendar_update_event", **with_guest, **note).summary
    assert line in card(connected, "calendar_create_event", **MEETING, attendees=[JISU], **note).summary
    long = card(connected, "calendar_update_event", **with_guest, description="가" * 900).summary
    assert "가… (모두 900자)" in long
    # 시간만 옮기거나 아무도 남지 않으면 새로 보이는 것이 없다.
    google.events[ACCOUNT][with_guest["event_id"]]["description"] = "메모"
    for change in ({"start": "2027-01-19T15:00"}, {"remove_attendees": [JISU], **note}):
        assert "보이는 설명" not in card(connected, "calendar_update_event", **with_guest, **change).summary


def test_one_guest_is_removed_and_the_others_stay(connected, google, with_guest):
    """'지수는 빼 줘'"""
    run(connected, "calendar_update_event", **with_guest, attendees=["minsu@example.com"])
    google.mailed.clear()
    change = {**with_guest, "remove_attendees": [JISU]}
    shown = card(connected, "calendar_update_event", **change)
    assert shown.risk == "high" and shown.summary.splitlines() == [
        "일정 수정 · 회의",
        "참석자 2명에게 메일이 나감: 지수 <jisu@example.com> (초대 취소), minsu@example.com",
    ]
    quiet = card(connected, "calendar_update_event", **change, notify_guests=False)
    assert "메일이 나가지 않음: 지수 <jisu@example.com> (초대 취소)" in quiet.summary
    assert run(connected, "calendar_update_event", **change)["attendees"] == ["minsu@example.com"]
    saved = google.events[ACCOUNT][with_guest["event_id"]]["attendees"]
    assert [a["email"] for a in saved] == [ACCOUNT, "minsu@example.com"]
    assert "지금 참석자: minsu@example.com" in refused(connected, "calendar_update_event", **change)


def test_a_guest_can_be_swapped_for_another(connected, google, with_guest):
    change = {**with_guest, "remove_attendees": [JISU], "attendees": ["민수 <minsu@example.com>"]}
    assert card(connected, "calendar_update_event", **change).summary.endswith(
        "지수 <jisu@example.com> (초대 취소), 민수 <minsu@example.com> (주고받은 적 없는 주소) (새로 초대)"
    )
    assert run(connected, "calendar_update_event", **change)["attendees"] == ["민수 <minsu@example.com>"]


@pytest.mark.parametrize(
    ("name", "change"),
    [
        ("calendar_update_event", {"start": "2027-01-19T15:00"}),
        ("calendar_delete_event", {"start": "2027-01-18T15:00"}),
    ],
)
def test_moving_or_deleting_says_whether_guests_get_mail(connected, google, with_guest, name, change):
    quiet = card(connected, name, **with_guest, **change, notify_guests=False)
    assert quiet.summary.endswith("참석자 1명에게 메일이 나가지 않음: 지수 <jisu@example.com>")
    shown = card(connected, name, **with_guest, **change)
    assert shown.risk == "high"
    assert shown.summary.endswith("참석자 1명에게 메일이 나감: 지수 <jisu@example.com>")
    run(connected, name, **with_guest, **change)
    assert google.mailed == [["jisu@example.com"]]


def test_my_own_reminder_does_not_mail_the_guests(connected, google, with_guest):
    shown = card(connected, "calendar_update_event", **with_guest, reminder_minutes=[30])
    assert shown.risk == "low" and "메일이 나가지 않음" in shown.summary
    run(connected, "calendar_update_event", **with_guest, reminder_minutes=[30])
    assert google.mailed == []


def test_an_invited_event_is_only_removed_from_my_calendar(connected, google, with_guest):
    google.events[ACCOUNT][with_guest["event_id"]]["organizer"] = {"email": "boss@example.com"}
    assert "만든 사람만" in refused(connected, "calendar_update_event", **with_guest, new_title="x")
    card(connected, "calendar_update_event", **with_guest, reminder_minutes=[30])
    change = {**with_guest, "start": "2027-01-18T15:00"}
    shown = card(connected, "calendar_delete_event", **change).summary
    assert "내 캘린더에서만 지움" in shown and "메일이 나가지 않음" in shown
    run(connected, "calendar_delete_event", **change)
    assert google.mailed == []


def test_chat_always_asks_before_inviting(deepseek, google):  # noqa: F811
    """승인 없이 해도 되는 위험도를 올려 두어도 초대는 묻는다."""
    call = json.dumps({**MEETING, "attendees": [JISU]}, ensure_ascii=False)
    replies = [tool_reply("calendar_create_event", call), text_reply("초대했습니다")]
    client, _ = deepseek(replies, auto_approve_max_risk="medium", **SETTINGS)
    attach(client, google)
    open_link(client, google)
    accepted = chat(client, "다음 주 화요일 3시에 지수랑 회의 잡고 초대해 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert approval["risk"] == "high" and "참석자 1명에게 메일이 나감: 지수" in approval["summary"]
    assert google.events[ACCOUNT] == {} and google.mailed == []
    decide(client, approval["id"], "approve")
    wait_for_task(client, accepted["task_id"], "completed")
    assert google.mailed == [["jisu@example.com"]]


def test_a_question_answered_by_the_model_is_not_a_failure_on_the_receipt(deepseek, google):  # noqa: F811
    """보여도 되는지 묻느라 멈춘 것은, 모자란 인자만 더해 다시 해서 됐으면 하지 못한 일이 아니다."""
    times = ("2027-01-18T15:00:00+09:00", "2027-01-18T16:00:00+09:00")
    event_id = google.add("회의", *times, description="자료는 3쪽부터")
    first = {"event_id": event_id, "title": "회의", "attendees": [JISU]}
    calls = [first, {**first, "share_description": True}]
    replies = [tool_reply("calendar_update_event", json.dumps(c, ensure_ascii=False)) for c in calls]
    client, sent = deepseek([*replies, text_reply("초대했습니다")], **SETTINGS)
    attach(client, google)
    open_link(client, google)
    accepted = chat(client, "회의에 지수 초대해 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    assert "상대에게도 보입니다" in json.dumps(sent[-1], ensure_ascii=False)
    decide(client, task["approval_id"], "approve")
    result = wait_for_task(client, accepted["task_id"], "completed")["result"]
    assert "✅ 캘린더 일정 수정: 승인 후 실행됨" in result and "⚠️" not in result


def test_a_guest_added_while_waiting_is_mailed_only_after_a_new_card(deepseek, google, with_guest):  # noqa: F811
    """승인한 카드에 없는 사람에게 메일이 나가면 안 된다."""
    change = json.dumps({**with_guest, "start": "2027-01-19T15:00"}, ensure_ascii=False)
    call = tool_reply("calendar_update_event", change)
    client, sent = deepseek([call, call, text_reply("옮겼습니다")], **SETTINGS)
    attach(client, google)
    open_link(client, google)
    accepted = chat(client, "회의 화요일로 옮겨 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    event = google.events[ACCOUNT][with_guest["event_id"]]
    event["attendees"] = [*event["attendees"], {"email": "ceo@example.com"}]
    decide(client, task["approval_id"], "approve")
    deadline = time.monotonic() + PATIENCE
    while not (waiting := client.get("/api/v1/approvals").json()["items"]) or len(sent) < 2:
        assert time.monotonic() < deadline, "no second card"
        time.sleep(0.02)
    assert "승인을 기다리는 동안 일정이 바뀌어 하지 않았습니다" in json.dumps(sent[1], ensure_ascii=False)
    assert google.mailed == [] and google.sent("PATCH") == []

    (again,) = waiting
    assert "참석자 2명에게 메일이 나감" in again["summary"] and "ceo@example.com" in again["summary"]
    decide(client, again["id"], "approve")
    wait_for_task(client, accepted["task_id"], "completed")
    assert google.mailed == [["jisu@example.com", "ceo@example.com"]]


# --- 늦은 승인 ---


def approve_late(client, name, hours, **arguments):
    """카드를 hours 시간 전에 띄운 것처럼 승인해 실행한다."""
    tool = client.app.state.runtime.tools.get(name)

    async def call():
        asked = await tool.check(arguments)
        card = approved_card.set(asked.summary if asked else tool.describe(arguments))
        shown = card_shown_at.set(datetime.now(UTC) - timedelta(hours=hours))
        try:
            return await tool.handler(arguments)
        finally:
            card_shown_at.reset(shown)
            approved_card.reset(card)

    return client.portal.call(call)


def hours_ago(hours):
    start = datetime.now(ZoneInfo("Asia/Seoul")).replace(second=0, microsecond=0) - timedelta(hours=hours)
    return {"start": f"{start:%Y-%m-%dT%H:%M}", "weekday": "월화수목금토일"[start.weekday()]}


def test_an_invitation_to_a_meeting_that_began_while_waiting_is_not_sent(connected, google):
    late = {**MEETING, **hours_ago(1), "attendees": [JISU]}
    with pytest.raises(ToolError, match="그 시각이 지나 하지 않았습니다"):
        approve_late(connected, "calendar_create_event", 3, **late)
    assert google.events[ACCOUNT] == {} and google.mailed == []
    # 물을 때부터 지난 일정이면 사용자가 알고 승인한 것이다. 나만 보는 일정은 늦게 적어도 해롭지 않다.
    approve_late(connected, "calendar_create_event", 0.5, **late)
    approve_late(connected, "calendar_create_event", 3, **{**late, "attendees": []})
    assert google.mailed == [["jisu@example.com"]] and len(google.events[ACCOUNT]) == 2


@pytest.mark.parametrize("name", ["calendar_update_event", "calendar_delete_event"])
def test_guests_are_not_told_of_a_change_to_a_meeting_that_is_over(connected, google, name):
    was = hours_ago(1)["start"]
    guests = [{"email": ACCOUNT, "self": True}, {"email": "jisu@example.com", "displayName": "지수"}]
    times = (f"{was}:00+09:00", f"{was}:00+09:00")
    event = {"event_id": google.add("회의", *times, attendees=guests), "title": "회의"}
    change = {"start": was} if name == "calendar_delete_event" else {"location": "3층"}
    for quiet in (False, True):
        call = {**event, **change, "notify_guests": not quiet}
        if quiet:
            approve_late(connected, name, 3, **call)
        else:
            with pytest.raises(ToolError, match="그 시각이 지나 하지 않았습니다"):
                approve_late(connected, name, 3, **call)
            assert google.sent("PATCH") == google.sent("DELETE") == []
    assert google.mailed == []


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
