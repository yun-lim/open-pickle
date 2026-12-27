"""Google 캘린더 툴: 일정 보기, 등록, 수정, 삭제.

- 쓰기는 모두 승인을 받는다. 수정과 삭제는 승인을 묻기 전에 일정을 다시 읽어, 모델이 적은 제목이 실제
  일정과 같은지 확인한다. 승인 카드의 제목이 다른 일정을 가리키지 않게 하기 위해서다.
- 등록은 서버가 정한 id 로 요청한다. 응답을 받지 못해도 같은 id 로 다시 요청하고 읽어 보면 두 번
  등록하지 않고 결과를 알 수 있다.
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, time, timedelta
from typing import Any
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from .. import schemas as s
from ..connectors import CALENDAR_EVENTS, CALENDAR_LIST, Connector
from ..router import ToolSpec
from .google_api import error_text
from .registry import Tool, ToolError, ToolUnsure

API = "https://www.googleapis.com/calendar/v3"
LIBRARY = "calendar-json.googleapis.com"
UNSURE = (
    "Google 이 답하지 않아 일정이 등록됐는지 알 수 없습니다. calendar_list_events 로 확인한 뒤 없을 때만 다시 하세요"
)
DEFAULT_ZONE = "Asia/Seoul"
WEEKDAYS = "월화수목금토일"
DEFAULT_DURATION = timedelta(hours=1)
LIST_DAYS = 7
LIST_MAX_DAYS = 366
LIST_LIMIT = 50
MAX_CALENDARS = 10
DESCRIPTION_CLIP = 500
MAX_REMINDERS = 5
MAX_REMINDER_MINUTES = 40_320  # 4주. Google 의 상한
RECURRENCE = re.compile(r"FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)(;[A-Z]+=[0-9A-Z,+-]+)*")
ONLINE = re.compile(
    r"온라인|비대면|화상 ?(?:회의|통화|미팅|면접|상담|수업|강의)(?!실)|"
    r"^(?:화상|유선|전화)(?:\s|$|으로|로|[(:]|(?:회의|통화|미팅|면접|상담)(?!실))|"
    r"(?<![가-힣])(?:줌|구글 ?미트|팀즈|웨벡스|웹엑스)(?:$|[^가-힣]|회의|미팅|으로|로)|"
    r"(?<![a-z])(?:zoom|google meet|teams|webex|skype)(?![a-z])|https?://",
    re.IGNORECASE,
)
# 장소에 붙인 지도 링크. 온라인 회의의 링크와 달리 가야 하는 곳이다.
MAP_LINK = re.compile(
    r"https?://(?:naver\.me|kko\.to|kko\.kakao\.com|tmap\.life|maps\.app\.goo\.gl|goo\.gl/maps|maps\.google\.|"
    r"(?:www\.)?google\.[a-z.]+/maps|(?:[\w-]+\.)*(?:map|place)\.(?:naver|kakao)\.com)\S*",
    re.IGNORECASE,
)
# "강남파이낸스센터 12층" 과 "강남파이낸스센터 7층 회의실" 은 같은 건물이고, "2호점" 과 "3호점" 은 다른 곳이다.
_ROOM = re.compile(r"\s+(?:지하\s?|B)?\d+\s?층(?:\s.*)?$|\s+\d{3,4}\s?호$|\s+", re.IGNORECASE)

# 자정을 사이에 두어도 이만큼 안에 시작하면 이어지는 일정으로 본다.
OVERNIGHT = timedelta(hours=3)

Moment = date | datetime


def _zone(arguments: dict[str, Any]) -> ZoneInfo:
    try:
        return ZoneInfo(arguments.get("timezone") or DEFAULT_ZONE)
    except (ZoneInfoNotFoundError, ValueError, TypeError, OSError):
        raise ToolError("알 수 없는 시간대입니다. Asia/Seoul 같은 IANA 이름을 쓰세요") from None


def text_argument(arguments: dict[str, Any], name: str) -> str | None:
    value = arguments.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolError(f"{name} 은 글자로 적으세요")
    return value.strip()


def _moment(arguments: dict[str, Any], name: str, zone: ZoneInfo) -> Moment | None:
    """날짜만 있으면 종일 일정이다. 시간대가 없는 시각은 zone 의 시각으로 읽는다."""
    value = text_argument(arguments, name)
    if not value:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ToolError(
            f"{name} 은 2027-01-18T10:00 이나 2027-01-18(하루 종일) 형식으로 적으세요"
        ) from None
    return parsed.replace(tzinfo=zone) if parsed.tzinfo is None else parsed.astimezone(zone)


def _all_day(moment: Moment) -> bool:
    return not isinstance(moment, datetime)


def _span(start: Moment, end: Moment | None, length: timedelta | None = None) -> tuple[Moment, Moment]:
    """시작과 끝을 맞춘다. 종일 일정의 끝은 마지막 날이다."""
    if end is None:
        if length is None:
            length = timedelta(0) if _all_day(start) else DEFAULT_DURATION
        end = start + length
    if _all_day(start) != _all_day(end):
        raise ToolError("start 와 end 는 둘 다 시각이거나 둘 다 날짜여야 합니다")
    if end < start or (end == start and not _all_day(start)):
        raise ToolError("end 는 start 보다 뒤여야 합니다")
    return start, end


def check_weekday(arguments: dict[str, Any], start: Moment) -> None:
    """모델은 '3주 뒤 월요일' 같은 날짜를 자주 틀리게 계산하므로 요일을 따로 받아 맞춰 본다."""
    weekday = text_argument(arguments, "weekday")
    if weekday and weekday[0] != WEEKDAYS[start.weekday()]:
        raise ToolError(
            f"{start:%Y-%m-%d} 은 {WEEKDAYS[start.weekday()]}요일입니다. "
            f"{weekday[0]}요일이 맞는지 날짜를 다시 계산하세요"
        )


def _api_time(moment: Moment, zone: ZoneInfo, *, last_day: bool = False) -> dict[str, Any]:
    if isinstance(moment, datetime):
        return {"dateTime": moment.isoformat(), "timeZone": zone.key, "date": None}
    # Google 은 종일 일정의 끝을 마지막 날의 다음 날로 적는다.
    day = moment + timedelta(days=1) if last_day else moment
    return {"date": day.isoformat(), "dateTime": None, "timeZone": None}


def _event_times(event: dict[str, Any], zone: ZoneInfo) -> tuple[Moment, Moment]:
    start, end = event["start"], event["end"]
    if "date" in start:
        return (
            date.fromisoformat(start["date"]),
            date.fromisoformat(end["date"]) - timedelta(days=1),
        )
    return tuple(datetime.fromisoformat(x["dateTime"]).astimezone(zone) for x in (start, end))


def _show(moment: Moment) -> str:
    clock = f" {moment:%H:%M}" if isinstance(moment, datetime) else ""
    return f"{moment:%Y-%m-%d}({WEEKDAYS[moment.weekday()]}){clock}"


def _must_travel(here: str, there: str) -> bool:
    here, there = (MAP_LINK.sub("", place).strip() for place in (here, there))
    if not here or not there or ONLINE.search(here) or ONLINE.search(there):
        return False
    return _ROOM.sub("", here) != _ROOM.sub("", there)


def _add_gaps(items: list[tuple[datetime, Moment, dict[str, Any]]]) -> None:
    """앞 일정과 얼마나 떨어졌거나 겹치는지 적는다. 모델은 이 시간을 자주 틀리게 센다.

    장소가 다르면 이동 시간은 여기서 모르므로, 늦는지 세어 주는 directions 에 넣을 시각을 함께 적는다.
    """
    before: tuple[datetime, str, str] | None = None
    seen: set[tuple[datetime, datetime, str]] = set()
    for begins, ends, shown in items:
        if not isinstance(ends, datetime) or (begins, ends, shown["title"]) in seen:
            continue
        # 두 캘린더에 함께 있는 같은 일정은 한 번만 센다.
        seen.add((begins, ends, shown["title"]))
        place = shown.get("location", "")
        if before is not None and (
            begins - before[0] <= OVERNIGHT or before[0].date() == begins.date()
        ):
            minutes = round((begins - before[0]).total_seconds() / 60)
            shown["after_previous"] = (
                f"'{before[1]}' 이 끝난 뒤 빈 시간은 {minutes}분"
                if minutes >= 0
                else f"'{before[1]}' 과 시간이 겹침"
            )
            if minutes >= 0 and _must_travel(before[2], place):
                shown["after_previous"] = (
                    f"'{before[1]}' 이 끝난 뒤 이동에 쓸 수 있는 시간은 {minutes}분. "
                    "장소가 다르게 적혀 있고 가는 데 걸리는 시간은 모름 (directions 에 "
                    f"leave_at {before[0]:%Y-%m-%dT%H:%M}, arrive_by {begins:%Y-%m-%dT%H:%M} 을 "
                    "넣으면 늦는지 알 수 있음)"
                )
        if before is None or ends > before[0]:
            before = (ends, shown["title"], place)


def _card_time(moment: Moment) -> str:
    day = f"{moment.year}년 {moment.month}월 {moment.day}일({WEEKDAYS[moment.weekday()]})"
    if not isinstance(moment, datetime):
        return day
    half = "오전" if moment.hour < 12 else "오후"
    minutes = f" {moment.minute}분" if moment.minute else ""
    return f"{day} {half} {moment.hour % 12 or 12}시{minutes}"


def _optional_fields(arguments: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for name in ("location", "description"):
        value = text_argument(arguments, name)
        if value is not None:
            fields[name] = value
    minutes = arguments.get("reminder_minutes")
    if minutes is not None:
        if (
            not isinstance(minutes, list)
            or len(minutes) > MAX_REMINDERS
            or not all(type(m) is int and 0 <= m <= MAX_REMINDER_MINUTES for m in minutes)
        ):
            raise ToolError("reminder_minutes 는 시작 몇 분 전인지 적은 정수 목록입니다 (최대 5개)")
        fields["reminders"] = {
            "useDefault": False,
            "overrides": [{"method": "popup", "minutes": m} for m in minutes],
        }
    recurrence = text_argument(arguments, "recurrence")
    if recurrence:
        rule = recurrence.removeprefix("RRULE:")
        if not RECURRENCE.fullmatch(rule):
            raise ToolError("recurrence 는 FREQ=WEEKLY;BYDAY=MO 같은 RRULE 로 적으세요")
        fields["recurrence"] = [f"RRULE:{rule}"]
    return fields


def _new_event(arguments: dict[str, Any]) -> tuple[dict[str, Any], Moment, Moment]:
    zone = _zone(arguments)
    title = text_argument(arguments, "title")
    if not title:
        raise ToolError("title 이 필요합니다")
    start = _moment(arguments, "start", zone)
    if start is None:
        raise ToolError("start 가 필요합니다. 시각을 모르면 사용자에게 물어보세요")
    start, end = _span(start, _moment(arguments, "end", zone))
    check_weekday(arguments, start)
    body = {
        "summary": title,
        "start": _api_time(start, zone),
        "end": _api_time(end, zone, last_day=True),
        **_optional_fields(arguments),
    }
    return body, start, end


def _changes(arguments: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    zone = _zone(arguments)
    changes = _optional_fields(arguments)
    title = text_argument(arguments, "new_title")
    if title:
        changes["summary"] = title
    start, end = _moment(arguments, "start", zone), _moment(arguments, "end", zone)
    if start is not None or end is not None:
        old_start, old_end = _event_times(event, zone)
        if start is None:
            start = old_start
        # 시작만 옮기면 길이를 그대로 둔다.
        same_kind = _all_day(start) == _all_day(old_start)
        start, end = _span(start, end, old_end - old_start if same_kind else None)
        changes["start"] = _api_time(start, zone)
        changes["end"] = _api_time(end, zone, last_day=True)
        check_weekday(arguments, start)
    if not changes:
        raise ToolError("바꿀 내용이 없습니다")
    return changes


def _error(response: httpx.Response) -> str:
    if response.status_code in (404, 410):
        return "없는 일정입니다. calendar_list_events 로 다시 확인하세요"
    if response.status_code == 412:
        return "그 사이 일정이 바뀌었습니다. 다시 확인하고 요청하세요"
    return error_text(response, "Google Calendar", LIBRARY)


class GoogleCalendar:
    def __init__(self, google: Connector) -> None:
        self._google = google

    @staticmethod
    def _events(calendar_id: str, event_id: str = "") -> str:
        path = f"{API}/calendars/{quote(calendar_id, safe='')}/events"
        return f"{path}/{quote(event_id, safe='')}" if event_id else path

    async def _read(self, url: str, params: Any = None, scope: str = CALENDAR_EVENTS) -> Any:
        try:
            response = await self._google.request(scope, "GET", url, params=params)
        except httpx.HTTPError:
            raise ToolError("Google 캘린더에 연결하지 못했습니다. 잠시 뒤 다시 시도하세요") from None
        if response.status_code != 200:
            raise ToolError(_error(response))
        return response.json()

    # --- 보기 ---

    async def _calendars(self) -> list[dict[str, Any]]:
        data = await self._read(
            f"{API}/users/me/calendarList", {"minAccessRole": "reader"}, CALENDAR_LIST
        )
        shown = [c for c in data.get("items", []) if c.get("primary") or c.get("selected")]
        return sorted(shown, key=lambda c: not c.get("primary"))[:MAX_CALENDARS]

    async def _between(
        self, start: datetime, end: datetime, zone: ZoneInfo, query: str | None = None
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """보이는 캘린더의 일정과, 읽지 못했거나 다 읽지 못한 캘린더의 이름."""
        params = {
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "timeZone": zone.key,
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": str(LIST_LIMIT),
            **({"q": query} if query else {}),
        }
        calendars = await self._calendars()
        pages = await asyncio.gather(
            *(self._read(self._events(c["id"]), params) for c in calendars), return_exceptions=True
        )
        items: list[tuple[datetime, Moment, dict[str, Any]]] = []
        incomplete: list[str] = []
        for calendar, page in zip(calendars, pages, strict=True):
            name = calendar.get("summaryOverride") or calendar.get("summary") or calendar["id"]
            if isinstance(page, ToolError) and not calendar.get("primary"):
                incomplete.append(name)
                continue
            if isinstance(page, BaseException):
                raise page
            if page.get("nextPageToken"):
                incomplete.append(name)
            for event in page.get("items", []):
                me = next((a for a in event.get("attendees", []) if a.get("self")), {})
                if event.get("status") == "cancelled" or me.get("responseStatus") == "declined":
                    continue
                shown = self._show_event(event, zone)
                if not calendar.get("primary"):
                    shown |= {"calendar": name, "calendar_id": calendar["id"]}
                begins, ends = _event_times(event, zone)
                if not isinstance(begins, datetime):
                    begins = datetime.combine(begins, time(), zone)
                items.append((begins, ends, shown))
        items.sort(key=lambda item: item[0])
        if not query:
            _add_gaps(items)
        return [shown for _, _, shown in items], incomplete

    @staticmethod
    def _show_event(event: dict[str, Any], zone: ZoneInfo) -> dict[str, Any]:
        start, end = _event_times(event, zone)
        description = event.get("description") or ""
        if len(description) > DESCRIPTION_CLIP:
            description = description[:DESCRIPTION_CLIP] + "…"
        shown = {
            "event_id": event["id"],
            "title": event.get("summary") or "(제목 없음)",
            "start": _show(start),
            "end": _show(end),
            "all_day": _all_day(start),
            "location": event.get("location"),
            "description": description,
            "repeats": bool(event.get("recurringEventId") or event.get("recurrence")),
            "link": event.get("htmlLink"),
        }
        return {k: v for k, v in shown.items() if v}

    async def list_events(self, arguments: dict[str, Any]) -> str:
        zone = _zone(arguments)
        start = _moment(arguments, "start", zone) or datetime.now(zone).date()
        end = _moment(arguments, "end", zone)
        if end is None:
            end = start + timedelta(days=LIST_DAYS)
        begins = start if isinstance(start, datetime) else datetime.combine(start, time(), zone)
        ends = (
            end
            if isinstance(end, datetime)
            else datetime.combine(end + timedelta(days=1), time(), zone)
        )
        if ends <= begins or ends - begins > timedelta(days=LIST_MAX_DAYS + 1):
            raise ToolError("end 는 start 보다 뒤이고 1년 안이어야 합니다")
        events, incomplete = await self._between(begins, ends, zone, text_argument(arguments, "query"))
        result: dict[str, Any] = {
            "from": _show(begins),
            "to": _show(ends),
            "events": events[:LIST_LIMIT],
        }
        if len(events) > LIST_LIMIT:
            result["more"] = "일정이 더 있습니다. 기간을 좁혀 다시 찾으세요"
        if incomplete:
            result["incomplete_calendars"] = incomplete
        return json.dumps(result, ensure_ascii=False)

    # --- 등록 ---

    async def check_new(self, arguments: dict[str, Any]) -> None:
        _new_event(arguments)
        await self._google.require(CALENDAR_EVENTS)

    async def create_event(self, arguments: dict[str, Any]) -> str:
        zone = _zone(arguments)
        body, start, end = _new_event(arguments)
        event_id = uuid4().hex
        url = self._events("primary")
        response = None
        # 앞의 요청이 등록하고도 답을 주지 못했을 수 있다.
        maybe_saved = False
        for _ in range(2):
            try:
                response = await self._google.request(
                    CALENDAR_EVENTS, "POST", url, json={"id": event_id, **body}
                )
            except httpx.HTTPError:
                maybe_saved = True
                continue
            except ToolError:
                if maybe_saved:
                    raise ToolUnsure(UNSURE) from None
                raise
            if response.status_code < 500:
                break
            maybe_saved = True
        # 409 는 답을 받지 못한 앞의 요청이 이미 등록했다는 뜻이다.
        if response is not None and response.status_code < 500 and response.status_code not in (200, 409):
            raise ToolUnsure(UNSURE) if maybe_saved else ToolError(_error(response))
        confirmed = True
        try:
            event = await self._read(self._events("primary", event_id))
        except ToolError:
            if response is None or response.status_code != 200:
                raise RuntimeError("calendar event could not be confirmed") from None
            event, confirmed = response.json(), False
        result = {
            "saved": True,
            "confirmed_by_reading_back": confirmed,
            **self._show_event(event, zone),
        }
        others = await self._overlapping(event_id, start, end, zone)
        if others:
            result["overlaps"] = others
        return json.dumps(result, ensure_ascii=False)

    async def _overlapping(
        self, event_id: str, start: Moment, end: Moment, zone: ZoneInfo
    ) -> list[str]:
        if not isinstance(start, datetime) or not isinstance(end, datetime):
            return []
        try:
            events, _ = await self._between(start, end, zone)
        except ToolError:
            return []
        return [
            f"{e['title']} {e['start']}~{e['end']}"
            for e in events
            if e["event_id"] != event_id and not e.get("all_day")
        ]

    # --- 수정, 삭제 ---

    async def _target(self, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """바꿀 일정을 읽고, 승인 카드에 보일 제목이 그 일정의 것인지 확인한다."""
        event_id, title = text_argument(arguments, "event_id"), text_argument(arguments, "title")
        if not event_id or not title:
            raise ToolError("event_id 와 title 이 필요합니다. calendar_list_events 로 확인하세요")
        url = self._events(text_argument(arguments, "calendar_id") or "primary", event_id)
        event = await self._read(url)
        if event.get("status") == "cancelled":
            raise ToolError("이미 지운 일정입니다")
        actual = (event.get("summary") or "(제목 없음)").strip()
        if actual != title:
            raise ToolError(f"이 event_id 의 일정은 '{actual}' 입니다. 어떤 일정인지 다시 확인하세요")
        return url, event

    async def _write(self, method: str, url: str, event: dict[str, Any], **kwargs: Any) -> Any:
        response = await self._google.request(
            CALENDAR_EVENTS, method, url, headers={"If-Match": event["etag"]}, **kwargs
        )
        if response.status_code >= 500:
            raise RuntimeError(f"calendar {method} returned {response.status_code}")
        if response.status_code not in (200, 204):
            raise ToolError(_error(response))
        return response

    async def check_update(self, arguments: dict[str, Any]) -> None:
        _, event = await self._target(arguments)
        _changes(arguments, event)

    async def update_event(self, arguments: dict[str, Any]) -> str:
        url, event = await self._target(arguments)
        response = await self._write("PATCH", url, event, json=_changes(arguments, event))
        return json.dumps(
            {"saved": True, **self._show_event(response.json(), _zone(arguments))},
            ensure_ascii=False,
        )

    async def check_delete(self, arguments: dict[str, Any]) -> None:
        zone = _zone(arguments)
        _, event = await self._target(arguments)
        start, given = _event_times(event, zone)[0], _moment(arguments, "start", zone)
        if given != start:
            raise ToolError(f"이 일정의 시작은 {_show(start)} 입니다. 어떤 일정인지 다시 확인하세요")

    async def delete_event(self, arguments: dict[str, Any]) -> str:
        await self.check_delete(arguments)
        url, event = await self._target(arguments)
        await self._write("DELETE", url, event)
        return f"캘린더에서 '{arguments['title']}' 일정을 지웠습니다"


def _describe_new(arguments: dict[str, Any]) -> str:
    _, start, _ = _new_event(arguments)
    return f"캘린더에 추가 · {_card_time(start)} · {text_argument(arguments, 'title')}"


def _describe_update(arguments: dict[str, Any]) -> str:
    start = _moment(arguments, "start", _zone(arguments))
    moved = f" → {_card_time(start)}" if start else ""
    return f"일정 수정 · {text_argument(arguments, 'title')}{moved}"


def _describe_delete(arguments: dict[str, Any]) -> str:
    start = _moment(arguments, "start", _zone(arguments))
    return f"일정 삭제 · {_card_time(start)} · {text_argument(arguments, 'title')}"


_WHEN = "2027-01-18T10:00 형식. 하루 종일이면 날짜만"
_FIELDS = {
    "end": {"type": "string", "description": f"{_WHEN}. 비우면 1시간, 종일 일정은 하루"},
    "weekday": {
        "type": "string",
        "description": "start 의 요일 (예: 월). 날짜 계산이 맞는지 확인하는 데 쓴다",
    },
    "location": {"type": "string", "description": "장소 이름과 주소"},
    "description": {
        "type": "string",
        "description": "전화번호, 영업·점심시간, 주차, 준비물, 근거 링크처럼 그날 필요한 정보. 캘린더에 남는 "
        "메모이므로 확인한 사실만 적고 사용자에게 하는 말이나 질문은 답에 쓴다",
    },
    "reminder_minutes": {
        "type": "array",
        "items": {"type": "integer"},
        "description": "시작 몇 분 전에 폰 캘린더가 알릴지 (예: [1440, 60]). 비우면 기본 알림",
    },
    "recurrence": {"type": "string", "description": "반복 규칙 RRULE (예: FREQ=WEEKLY;BYDAY=MO)"},
    "timezone": {"type": "string", "description": f"IANA 시간대. 기본값 {DEFAULT_ZONE}"},
}
_TARGET = {
    "event_id": {"type": "string", "description": "calendar_list_events 의 event_id"},
    "calendar_id": {"type": "string", "description": "목록에 calendar_id 가 있으면 그대로 넣는다"},
    "title": {"type": "string", "description": "그 일정의 지금 제목 그대로"},
}


def build_calendar_tools(google: Connector) -> list[Tool]:
    calendar = GoogleCalendar(google)

    async def connect(_: dict[str, Any]) -> str:
        link = google.start()
        return json.dumps(
            {
                "link": link.url,
                "note": "링크를 답에 그대로 적는다. 10분 안에, 이 서버에 접속할 수 있는 기기(앱을 쓰는 폰)의 "
                "브라우저에서 눌러야 한다. 동의 화면에서 모든 항목에 체크해야 한다.",
            },
            ensure_ascii=False,
        )

    def tool(
        name: str, title: str, description: str, properties: dict[str, Any], required: list[str], **kw: Any
    ) -> Tool:
        schema = {"type": "object", "properties": properties, "required": required}
        return Tool(ToolSpec(name, description, schema), title=title, **kw)

    return [
        tool(
            "connect_google",
            "Google 연결 링크 만들기",
            "사용자의 Google 계정(캘린더, Gmail, 할 일)을 연결할 링크를 만든다. 사용자가 연결해 달라고 하거나 툴이 "
            "연결되지 않았거나 권한이 빠졌다고 하면 이 툴을 부르고 link 를 사용자에게 보여 준다.",
            {},
            [],
            risk=s.RiskLevel.LOW,
            handler=connect,
        ),
        tool(
            "calendar_list_events",
            "캘린더 일정 보기",
            "사용자의 Google 캘린더 일정을 시간순으로 읽는다. 일정을 물을 때, 그리고 일정을 등록하거나 옮기기 "
            "전에 그날 겹치거나 이동이 빠듯한 일정이 있는지 볼 때 쓴다. 비우면 오늘부터 7일이다.",
            {
                "start": {"type": "string", "description": "2027-01-18 또는 2027-01-18T10:00"},
                "end": {"type": "string", "description": "날짜만 적으면 그날 끝까지"},
                "query": {"type": "string", "description": "제목, 장소, 설명에서 찾을 낱말"},
                "timezone": _FIELDS["timezone"],
            },
            [],
            risk=s.RiskLevel.LOW,
            handler=calendar.list_events,
            # 초대받은 일정의 제목과 설명은 다른 사람이 쓴 글이다.
            returns_untrusted=True,
        ),
        tool(
            "calendar_create_event",
            "캘린더에 일정 추가",
            "사용자의 Google 캘린더에 일정을 등록하고 다시 읽어 확인한다. 캘린더나 일정에 넣어 달라는 부탁은 "
            "create_schedule 이 아니라 이 툴로 한다. 병원, 식당처럼 어딘가에 가는 일정이면 주소, 전화번호, 그 "
            "요일의 영업·점심시간, 주차를 먼저 찾아 location 과 description 에 넣는다. 결과의 link 를 답에 "
            "적고, overlaps 가 있으면 알린다.",
            {"title": {"type": "string"}, "start": {"type": "string", "description": _WHEN}, **_FIELDS},
            ["title", "start", "weekday"],
            risk=s.RiskLevel.MEDIUM,
            handler=calendar.create_event,
            check=calendar.check_new,
            describe=_describe_new,
        ),
        tool(
            "calendar_update_event",
            "캘린더 일정 수정",
            "일정의 시간, 제목, 장소, 설명, 알림을 바꾼다. 적은 항목만 바뀐다. start 만 적으면 길이는 그대로 "
            "옮긴다. 반복 일정은 그 회차만 바뀐다.",
            {
                **_TARGET,
                "new_title": {"type": "string", "description": "제목을 바꿀 때만"},
                "start": {"type": "string", "description": _WHEN},
                **{k: v for k, v in _FIELDS.items() if k != "recurrence"},
            },
            ["event_id", "title"],
            risk=s.RiskLevel.MEDIUM,
            handler=calendar.update_event,
            check=calendar.check_update,
            describe=_describe_update,
        ),
        tool(
            "calendar_delete_event",
            "캘린더 일정 삭제",
            "일정을 지운다. 반복 일정은 그 회차만 지운다.",
            {
                **_TARGET,
                "start": {"type": "string", "description": f"그 일정의 지금 시작. {_WHEN}"},
                "timezone": _FIELDS["timezone"],
            },
            ["event_id", "title", "start"],
            risk=s.RiskLevel.HIGH,
            handler=calendar.delete_event,
            check=calendar.check_delete,
            describe=_describe_delete,
        ),
    ]
