"""Google 캘린더 툴: 일정 보기, 등록, 수정, 삭제.

- 쓰기는 모두 승인을 받는다. 수정과 삭제는 승인을 묻기 전에 일정을 다시 읽어, 모델이 적은 제목이 실제
  일정과 같은지 확인하고 바뀌는 회차와 메일을 받을 사람을 카드에 적는다. 실행하기 직전에 카드를 다시 만들어
  승인받은 것과 다르면 하지 않는다.
- 등록은 서버가 정한 id 로 요청한다. 응답을 받지 못해도 같은 id 로 다시 요청하고 읽어 보면 두 번
  등록하지 않고 결과를 알 수 있다.
- 반복 일정을 "이번부터" 바꿀 때는 새 시리즈를 만든 뒤 원래 시리즈를 끝낸다. 끝내지 못하면 새것을 지운다. 그래서 중간에
  실패해도 일정이 사라지지 않는다.
- 참석자에게 메일이 나갈지는 요청마다 sendUpdates 로 정한다. 비우면 Google 이 정한 대로 나가기 때문이다.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Callable, Collection, Coroutine, Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from itertools import dropwhile, islice, takewhile
from typing import Any
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from .. import schemas as s
from ..connectors import CALENDAR_EVENTS, CALENDAR_LIST, Connector
from ..router import ToolSpec
from .calendar_series import (
    PAIRS,
    Moment,
    OddRule,
    Series,
    exact_until,
    keeps_step,
    moved_rule,
    moved_start,
    same_rule,
    skip_line,
    skipped,
    with_count,
)
from .google_api import error_text
from .google_mail import MAX_RECIPIENTS, STRANGER, has_mailed, recipients
from .registry import (
    Card,
    Line,
    Plain,
    Tool,
    ToolError,
    ToolUnsure,
    approved_card,
    as_shown,
    card_shown_at,
    one_line,
)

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
LIST_GUESTS = 10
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

SCOPES = {"this": "이 회차만", "following": "이번부터 모두", "all": "지난 회차까지 전체"}
THIS, FOLLOWING, ALL = SCOPES
ASK_SCOPE = (
    "반복 일정입니다. scope 에 this(이 회차만), following(이번부터 모두), all(지난 회차까지 전체) 가운데 하나를 적으세요. "
    "사용자의 말에서 분명하지 않으면 툴을 부르지 말고 어디까지인지 먼저 짧게 물어보세요"
)
ODD_RULE = "반복 규칙이 복잡해 여기서는 이 회차만 바꿀 수 있습니다. 나머지는 Google 캘린더 앱에서 바꿔야 합니다"
WHICH_DAY = (
    "반복하는 요일이나 날짜가 여럿이라 어느 것을 옮기는지 알 수 없습니다. 옮긴 뒤의 규칙 전체를 recurrence 에 적으세요. "
    "지금 규칙: {}"
)
NOT_IN_STEP = (
    "옮긴 뒤의 회차가 지금 회차와 하나씩 맞지 않아 옮기지 않았습니다. 31일처럼 없는 달이 있는 날을 옮길 때 그렇습니다. 옮긴 뒤의 "
    "규칙 전체를 recurrence 에 끝나는 날까지 적거나, 이 회차만 옮기세요. 지금 규칙: {}"
)
NOT_FOUND = (
    "반복 규칙대로면 있어야 할 {}를 찾지 못해 하지 않았습니다. 멀리 옮겨 둔 회차일 수 있습니다. 사용자에게 알리고, 이번부터나 전체를 "
    "바꾸는 것은 Google 캘린더 앱에서 하게 하세요. 여기서는 한 회차만 바꾸거나 전체를 지울 수 있습니다"
)
EDITED_INSIDE = (
    "따로 {} {} 때문에 전체를 옮기지 않았습니다. 옮긴 뒤의 날짜와 겹쳐 그 회차가 어떻게 될지 알 수 없습니다. scope=this 로 "
    "하나씩 옮기거나 Google 캘린더 앱에서 옮겨야 합니다"
)
GUESTS_WILL_SEE = (
    "이 일정에는 설명이 적혀 있고, 초대하면 상대에게도 보입니다. calendar_list_events 의 description 이 상대가 보아도 되는 안내면 "
    "share_description=true 를 적어 다시 부르세요. 사용자의 메모거나 상대가 보면 곤란할 수 있으면 지금 초대하지 말고, 그대로 보일지 "
    "지울지 사용자에게 물은 뒤 답을 기다리세요. 남겨 둔 채 상대에게만 숨길 수는 없습니다. 사용자가 시키지 않았는데 지우지 마세요"
)
CLIPPED = "목록에서 잘려 보이지 않은 뒷부분도 상대에게 보이니 함께 읽고 정하세요: {}"
GUESTS_MAY_SEE = (
    "따로 고친 회차에 적힌 설명도 상대에게 보일 수 있습니다: {}. 그대로 보여도 되는지 사용자에게 먼저 물어보세요. 보여도 되면 "
    "share_description=true, 아니면 그 회차의 설명부터 scope=this 로 지우세요"
)
NOT_YOURS = (
    "다른 사람이 초대한 일정이라 만든 사람만 바꿀 수 있습니다. 여기서는 내 알림(reminder_minutes)만 바꾸거나, 이 회차나 전체를 내 "
    "캘린더에서 지울 수 있습니다"
)
ERASED = "지움"
SEEN_BY_GUESTS = "참석자에게 보이는 설명"
CHANGED_MEANWHILE = "승인을 기다리는 동안 일정이 바뀌어 하지 않았습니다. 일정을 다시 확인하고 요청하세요"
TOO_LATE = (
    "승인을 기다리는 사이 그 시각이 지나 하지 않았습니다. 참석자에게 메일이 가는 일이라 새 시각을 정해 다시 요청해야 합니다"
)
PASSED_SINCE = "그사이 그 시각이 지나 다시 할지 묻지 않았습니다. 아직 필요하면 새 시각을 정해 말해 주세요"
CHANGED_SINCE = (
    "승인한 뒤에 그 일정이 바뀌어 다시 할지 묻지 않았습니다. 지금은 {} 입니다. 아직 필요하면 어떻게 바꿀지 다시 말해 주세요"
)
SHOWN_PLACE_CHARS = 60
MAYBE_ENDED = (
    "Google 이 답하지 않아 반복 일정이 바뀌었는지 알 수 없습니다. calendar_list_events 로 확인한 뒤 안 됐을 때만 다시 하세요"
)
MAYBE_TWICE = (
    "새 반복 일정을 만들었지만 원래 반복 일정이 {} 앞에서 끝났는지 확인하지 못했습니다. 캘린더에 '{}' 이(가) 두 벌 있을 수 "
    "있으니, 겹쳐 보이면 하나를 지워 주세요"
)
# Google 문서: sendUpdates 가 none 이면 "events not syncing to external calendars or events being lost altogether for some users"
NOT_SYNCED = "메일을 보내지 않으면 다른 캘린더를 쓰는 참석자에게는 새 반복 일정이 보이지 않을 수 있음"
MAILED_ANYWAY = "그사이 참석자에게 새 초대 메일과 취소 메일이 나갔을 수 있으니 사용자에게 알리세요"
UNCHECKED = " (메일을 주고받았는지 확인 못 함)"
# 승인 카드에 적을 날짜의 수
CARD_DATES = 3
# 끝나지 않는 반복이면, 따로 고치거나 지운 회차를 앞으로 이만큼까지 찾는다.
LOOK_AHEAD = timedelta(days=3 * 366)
# 반복의 처음과 끝에서 이만큼 벗어나게 옮긴 회차까지 찾는다.
ASIDE = timedelta(days=62)
INSTANCE_FIELDS = "nextPageToken,items(id,status,summary,location,description,start,end,originalStartTime,attendees)"
# 이번부터 바꿀 때 새 시리즈로 옮기는 것
COPIED = (
    "summary",
    "description",
    "location",
    "colorId",
    "reminders",
    "transparency",
    "visibility",
    "guestsCanInviteOthers",
    "guestsCanModify",
    "guestsCanSeeOtherGuests",
    "conferenceData",
    "attachments",
)


def _zone(arguments: dict[str, Any], default: str = DEFAULT_ZONE) -> ZoneInfo:
    try:
        return ZoneInfo(arguments.get("timezone") or default)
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


def read_span(arguments: dict[str, Any]) -> tuple[datetime, datetime]:
    """일정을 볼 기간. 비우면 오늘부터 7일이고, 날짜만 적은 end 는 그날 끝까지다."""
    zone = _zone(arguments)
    start = _moment(arguments, "start", zone) or datetime.now(zone).date()
    end = _moment(arguments, "end", zone)
    if end is None:
        end = start + timedelta(days=LIST_DAYS)
    begins = start if isinstance(start, datetime) else datetime.combine(start, time(), zone)
    ends = end if isinstance(end, datetime) else datetime.combine(end + timedelta(days=1), time(), zone)
    if ends <= begins or ends - begins > timedelta(days=LIST_MAX_DAYS + 1):
        raise ToolError("end 는 start 보다 뒤이고 1년 안이어야 합니다")
    return begins, ends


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


def _day(moment: Moment) -> date:
    return moment.date() if isinstance(moment, datetime) else moment


def _original(event: dict[str, Any], zone: ZoneInfo) -> Moment:
    """옮기지 않았다면 그 회차가 시작했을 때."""
    planned = event["originalStartTime"]
    if "date" in planned:
        return date.fromisoformat(planned["date"])
    return datetime.fromisoformat(planned["dateTime"]).astimezone(zone)


def _event_times(event: dict[str, Any], zone: ZoneInfo) -> tuple[Moment, Moment]:
    start, end = event["start"], event["end"]
    if start.get("date"):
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
                f"{before[1]} 이 끝난 뒤 빈 시간은 {minutes}분"
                if minutes >= 0
                else f"{before[1]} 과 시간이 겹침"
            )
            if minutes >= 0 and _must_travel(before[2], place):
                shown["after_previous"] = (
                    f"{before[1]} 이 끝난 뒤 이동에 쓸 수 있는 시간은 {minutes}분. "
                    "장소가 다르게 적혀 있고 가는 데 걸리는 시간은 모름 (directions 에 "
                    f"leave_at {before[0]:%Y-%m-%dT%H:%M}, arrive_by {begins:%Y-%m-%dT%H:%M} 을 "
                    "넣으면 늦는지 알 수 있음)"
                )
        if before is None or ends > before[0]:
            # 시작과 끝을 함께 적는다. 끝나는 때만 주면 그때 시작하는 일정으로 옮겨 적는다.
            form = "%H:%M" if begins.date() == ends.date() else "%m-%d %H:%M"
            span = f"{begins:{form}}~{ends:{form}}"
            before = (ends, f"'{shown['title']}'({span})", place)


def _card_time(moment: Moment) -> str:
    day = f"{moment.year}년 {moment.month}월 {moment.day}일({WEEKDAYS[moment.weekday()]})"
    if not isinstance(moment, datetime):
        return day
    here = moment.astimezone(ZoneInfo(DEFAULT_ZONE)).utcoffset() == moment.utcoffset()
    zone = "" if here else f" ({moment.tzinfo} 시각)"
    return f"{day} {_clock(moment)}{zone}"


def _clock(moment: datetime) -> str:
    half = "오전" if moment.hour < 12 else "오후"
    minutes = f" {moment.minute}분" if moment.minute else ""
    return f"{half} {moment.hour % 12 or 12}시{minutes}"


def _card_span(start: Moment, end: Moment) -> str:
    if start == end:
        return f"{_card_time(start)} 하루 종일"
    if isinstance(end, datetime) and end.date() == start.date():
        return f"{_card_time(start)} ~ {_clock(end)}"
    return f"{_card_time(start)} ~ {_card_time(end)}"


def _card_dates(moments: Iterable[Moment]) -> str:
    """앞의 몇 번만 짧게. 시각은 첫 번째에만 적는다."""
    first, *others = islice(moments, CARD_DATES + 1)
    shown = [_card_time(first), *_short(others[: CARD_DATES - 1], first.year)]
    return ", ".join(shown) + (" …" if len(others) >= CARD_DATES else "")


def _card_series(series: Series) -> str:
    return f"{_card_dates(series)} ({_card_end(series, series.endless)})"


def _short(moments: Iterable[Moment], year: int = 0) -> list[str]:
    """날짜만 짧게. 해는 앞에 적은 날과 다를 때만 적는다."""
    shown = []
    for moment in moments:
        day = f"{moment.month}월 {moment.day}일({WEEKDAYS[moment.weekday()]})"
        shown.append(day if moment.year == year else f"{moment.year}년 {day}")
        year = moment.year
    return shown


def _card_end(days: Iterable[Moment], endless: bool) -> str:
    """모두 몇 번이고 언제 끝나는지."""
    if endless:
        return "끝나는 날 없음"
    found = list(days)
    return f"모두 {len(found)}회, 마지막은 {_card_time(found[-1])}"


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


@dataclass(frozen=True)
class Guest:
    name: str
    email: str
    # 이번에 초대하는 사람
    new: bool = False
    # 이번에 초대를 취소하는 사람
    gone: bool = False


def _guests(events: Iterable[dict[str, Any]]) -> list[Guest]:
    """나와 회의실을 뺀 참석자."""
    found: dict[str, Guest] = {}
    for event in events:
        for person in event.get("attendees") or []:
            email = str(person.get("email") or "")
            if email and not person.get("self") and not person.get("resource"):
                found.setdefault(email.lower(), Guest(person.get("displayName") or "", email))
    return list(found.values())


def _has_room(events: Iterable[dict[str, Any]]) -> bool:
    return any(person.get("resource") for event in events for person in event.get("attendees") or [])


def _invited(
    arguments: dict[str, Any], already: Collection[Guest] = (), me: str = ""
) -> list[Guest]:
    people = [pair for pair in recipients(arguments, "attendees") if pair[1].lower() != me]
    if len(people) > MAX_RECIPIENTS:
        raise ToolError(f"한 번에 {MAX_RECIPIENTS}명까지 초대할 수 있습니다")
    known = {guest.email.lower() for guest in already}
    found: dict[str, Guest] = {}
    for name, email in people:
        found.setdefault(email.lower(), Guest(name, email, True))
    if people and not found.keys() - known:
        raise ToolError("이미 초대한 사람입니다")
    return [guest for email, guest in found.items() if email not in known]


def _emails(event: dict[str, Any]) -> set[str]:
    return {guest.email.lower() for guest in _guests([event])}


def _names(guests: list[Guest]) -> list[str]:
    shown = [f"{g.name} <{g.email}>" if g.name else g.email for g in guests[:LIST_GUESTS]]
    return [*shown, f"외 {len(guests) - LIST_GUESTS}명"] if len(guests) > LIST_GUESTS else shown


def _as_attendees(guests: Iterable[Guest]) -> list[dict[str, Any]]:
    return [{"email": g.email, **({"displayName": g.name} if g.name else {})} for g in guests]


def _guest_line(guests: list[Guest], mails: bool, notes: dict[str, str]) -> str:
    """메일을 받는 사람을 모두 적는다. notes 는 주소 뒤에 붙일 말이다."""
    sent = "메일이 나감" if mails else "메일이 나가지 않음"
    return f"참석자 {len(guests)}명에게 {sent}: {', '.join(_each_guest(guests, notes))}"


def _each_guest(guests: list[Guest], notes: dict[str, str]) -> list[str]:
    mixed = len({guest.new for guest in guests}) > 1
    return [
        (f"{one_line(g.name)} <{g.email}>" if g.name else g.email)
        + notes.get(g.email.lower(), "")
        + (" (새로 초대)" if mixed and g.new else "")
        + (" (초대 취소)" if g.gone else "")
        for g in guests
    ]


def _shown_guests(guests: list[Guest], notes: dict[str, str]) -> list[Line]:
    of = ("attendees", "remove_attendees", "notify_guests")
    return [Line("참석자", "\n".join(_each_guest(guests, notes)), of)] if guests else []


def _told_guests(guests: list[Guest], mails: bool) -> tuple[str, ...]:
    return (f"참석자에게 메일이 {'나감' if mails else '나가지 않음'}",) if guests else ()


def _ago(minutes: int) -> str:
    """시작 몇 분 전인지."""
    days, rest = divmod(minutes, 1440)
    hours, rest = divmod(rest, 60)
    parts = [f"{n}{unit}" for n, unit in ((days, "일"), (hours, "시간"), (rest, "분")) if n]
    return f"{' '.join(parts)} 전" if parts else "시작할 때"


def _shown_fields(fields: dict[str, Any], guests: list[Guest]) -> list[Line]:
    """Google 에 보낼 내용 가운데 때와 참석자가 아닌 것."""
    lines = []
    if "location" in fields:
        lines.append(Line("장소", one_line(fields["location"]) or ERASED, ("location",)))
    if "reminders" in fields:
        times = [_ago(one["minutes"]) for one in fields["reminders"]["overrides"]]
        lines.append(Line("알림", ", ".join(times) or "없음", ("reminder_minutes",)))
    if "description" in fields:
        label = "메모" if all(guest.gone for guest in guests) else SEEN_BY_GUESTS
        lines.append(Line(label, fields["description"] or ERASED, ("description",), long=True))
    if "recurrence" in fields:
        rule = "\n".join(fields["recurrence"])
        lines.append(Line("반복 규칙", rule, ("recurrence",), aside=True))
    return lines


def _shown_zone(arguments: dict[str, Any]) -> list[Line]:
    if arguments.get("timezone") is None:
        return []
    zone = _zone(arguments).key
    return [Line("시간대", zone, ("timezone",), aside=zone == DEFAULT_ZONE)]


def _shown_title(arguments: dict[str, Any]) -> Line:
    return Line("일정", one_line(text_argument(arguments, "title") or ""), ("title",))


def _shown_range(scope: str) -> tuple[Line, ...]:
    """지난 회차까지 바뀌는 것은 '전체: 끝나는 날 없이 계속' 만으로는 알 수 없다."""
    return (Line("반복 범위", SCOPES[ALL], ("scope",)),) if scope == ALL else ()


def _shown_aside(arguments: dict[str, Any], mails: bool) -> list[Line]:
    """일정을 가리키는 데 쓰거나, 반복이나 참석자가 없는 일정에는 뜻이 없는 인자."""
    lines = []
    for name, label in (("event_id", "일정 ID"), ("calendar_id", "캘린더 ID")):
        if value := text_argument(arguments, name):
            lines.append(Line(label, value, (name,), aside=True))
    if scope := arguments.get("scope"):
        lines.append(Line("반복 범위", SCOPES[scope], ("scope",), aside=True))
    if arguments.get("notify_guests") is not None:
        # 새로 초대하거나 보낼 사람이 없으면 적은 대로 되지 않는다.
        sent = "보냄" if mails else "보내지 않음"
        lines.append(Line("알림 메일", sent, ("notify_guests",), aside=True))
    if (shared := arguments.get("share_description")) is not None:
        asked = "보여도 된다고 확인함" if shared is True else "확인하지 않음"
        lines.append(Line("적힌 설명", asked, ("share_description",), aside=True))
    return lines


def _new_event(arguments: dict[str, Any], me: str = "") -> tuple[dict[str, Any], Moment, Moment]:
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
    if "recurrence" in body:
        _repeated(body, start)
    if guests := _invited(arguments, me=me):
        body["attendees"] = _as_attendees(guests)
    return body, start, end


def _new_times(
    arguments: dict[str, Any], old_start: Moment, old_end: Moment, zone: ZoneInfo
) -> tuple[Moment, Moment]:
    """바꾼 뒤의 시작과 끝. zone 은 시간대를 적지 않은 시각을 읽는 데 쓴다."""
    read_in = _zone(arguments, zone.key)
    start, end = (
        moment.astimezone(zone) if isinstance(moment, datetime) else moment
        for moment in (_moment(arguments, name, read_in) for name in ("start", "end"))
    )
    if start is None and end is None:
        return old_start, old_end
    if start is None:
        start = old_start
    # 시작만 옮기면 길이를 그대로 둔다.
    same_kind = _all_day(start) == _all_day(old_start)
    start, end = _span(start, end, old_end - old_start if same_kind else None)
    check_weekday(arguments, start)
    return start, end


def _new_guests(
    arguments: dict[str, Any], event: dict[str, Any], me: str, others: Iterable[dict[str, Any]] = ()
) -> tuple[list[Guest], list[dict[str, Any]] | None]:
    """카드에 적을 참석자와, 바꾼 뒤의 참석자. 바꾸지 않으면 뒤의 것은 None 이다. others 는 함께 바뀌는 회차."""
    already = {guest.email.lower(): guest for guest in _guests([event])}
    added = _invited(arguments, already.values(), me)
    gone = {email.lower() for _, email in recipients(arguments, "remove_attendees")}
    if gone - already.keys():
        now = ", ".join(_names(list(already.values()))) or "없음"
        raise ToolError(f"초대하지 않은 사람은 뺄 수 없습니다. 지금 참석자: {now}")
    shown = {guest.email.lower(): guest for guest in _guests([event, *others])}
    shown |= {email: replace(already[email], gone=True) for email in already if email in gone}
    shown |= {guest.email.lower(): guest for guest in added}
    if not added and not gone:
        return list(shown.values()), None
    kept = [p for p in event.get("attendees") or [] if str(p.get("email")).lower() not in gone]
    return list(shown.values()), [*kept, *_as_attendees(added)]


def _new_fields(
    arguments: dict[str, Any], attendees: list[dict[str, Any]] | None
) -> dict[str, Any]:
    fields = _optional_fields(arguments)
    title = text_argument(arguments, "new_title")
    if title:
        fields["summary"] = title
    if attendees is not None:
        fields["attendees"] = attendees
    return fields


def _is_mine(event: dict[str, Any], me: str) -> bool:
    """내가 만들었거나 가겠다고 한 일정인지."""
    if event.get("status") == "cancelled" or event.get("eventType", "default") != "default":
        return False
    answer = next((a.get("responseStatus") for a in event.get("attendees") or [] if a.get("self")), None)
    made = str((event.get("creator") or {}).get("email") or "").lower() == me
    return answer == "accepted" or (made and answer != "declined")


def _is_guest(event: dict[str, Any]) -> bool:
    """다른 사람이 만들어 나를 초대한 일정인지."""
    organizer = event.get("organizer")
    return bool(organizer) and not organizer.get("self")


@dataclass(frozen=True)
class Repeating:
    """반복 일정과 그 가운데 고른 회차. 회차는 옮기지 않았을 때의 시작으로 가리킨다."""

    event: dict[str, Any]
    # 이 시리즈의 시간대. 반복은 그곳 시각을 따른다.
    zone: ZoneInfo
    # 사용자가 말하고 카드에 적는 시각의 시간대
    seen_in: ZoneInfo
    series: Series
    length: timedelta
    target: Moment
    # 고른 회차보다 앞선 회차. 지운 것은 뺀다.
    ahead: list[Moment]
    deleted: set[Moment]
    # 따로 고친 회차
    edited: dict[Moment, dict[str, Any]]
    # EXDATE 가 아니라 회차를 하나씩 지운 자리. 시리즈를 옮긴 뒤에도 남아 같은 때의 새 회차를 가린다.
    cancelled: set[Moment]
    # 규칙에는 있는데 찾지 못한 회차. 지운 것이 아니라 찾아본 기간 밖으로 옮겨 둔 것일 수 있다.
    lost: set[Moment]

    def seen(self, moment: Moment) -> Moment:
        return moment.astimezone(self.seen_in) if isinstance(moment, datetime) else moment

    def upcoming(self) -> str:
        """그대로 두는 앞 회차가 어디까지이고, 아직 하지 않은 것이 언제인지. 적지 않으면 모델이 지어낸다."""
        now = datetime.now(self.seen_in)
        times = sorted(
            self.seen(_event_times(self.edited[m], self.zone)[0] if m in self.edited else m)
            for m in self.ahead
        )
        text = f"앞의 회차는 그대로이고 {_show(times[-1])} 회차가 마지막이다"
        left = [_show(m) for m in times if m >= _like(m, now)]
        if not left:
            return f"{text}. 모두 이미 지났다"
        more = f" 등 {len(left)}회" if len(left) > CARD_DATES else ""
        return f"{text}. 지금은 {_show(now)} 이고 {', '.join(left[:CARD_DATES])}{more}는 아직 하지 않았으며 그대로 한다"

    def rest(self) -> Iterator[Moment]:
        """고른 회차부터. 지운 회차도 들어 있다."""
        return dropwhile(lambda moment: moment < self.target, self.series)

    def left(self) -> Iterator[Moment]:
        return (moment for moment in self.rest() if moment not in self.deleted)

    def how_many_left(self) -> str:
        return "끝나는 날 없이 계속" if self.series.endless else f"{sum(1 for _ in self.left())}회"

    def everything(self) -> str:
        """시리즈 전체가 몇 회인지."""
        now = datetime.now(self.zone)
        past = sum(1 for m in takewhile(lambda m: m < _like(m, now), self.series) if m not in self.deleted)
        if self.series.endless:
            return f"지난 {past}회와 앞으로 계속" if past else "끝나는 날 없이 계속"
        total = sum(1 for moment in self.series if moment not in self.deleted)
        return f"{total}회" + (f" (지난 {past}회 포함)" if past else "")


def _like(moment: Moment, now: datetime) -> Moment:
    """moment 와 견줄 수 있는 모양의 지금."""
    return now if isinstance(moment, datetime) else now.date()


@dataclass(frozen=True)
class Plan:
    """승인받을 일. 읽어 본 일정으로 만들고, 실행하기 직전에 다시 만들어 견준다."""

    # 카드의 첫 줄과 그 아래에 적을 것. 참석자 줄은 뺀다. 글만 있는 것은 사람이 읽는 줄에서는 told 가 알려 준다.
    head: str
    notes: list[Line | str]
    guests: list[Guest]
    mails: bool
    calendar_id: str
    # 바꾸거나 지울 일정과 바꿀 내용. 내용이 없으면 지운다.
    event: dict[str, Any]
    body: dict[str, Any] | None
    zone: ZoneInfo
    # 이번부터 바꿀 때 만들 새 시리즈
    new: dict[str, Any] | None = None
    # 이번부터일 때 그 회차
    since: Moment | None = None
    # 이번부터일 때, 그대로 두는 앞 회차에 대해 모델에 알릴 말
    before: str = ""
    # 바꾼 뒤 처음 몇 번의 시작
    dates: list[Moment] | None = None
    # 원래 시리즈가 바뀐 뒤 갈 곳이 없어지는, 따로 고친 회차의 id
    orphans: tuple[str, ...] = ()
    # 사람이 읽는 줄에서 notes 의 앞과 뒤에 더 적을 것
    told: tuple[Line, ...] = ()
    more: tuple[Line, ...] = ()
    deletes: bool = False
    # 회의실도 잡혀 있는지. guests 에는 회의실이 없다.
    room: bool = False
    # 새로 초대하는 사람에게 보이는 글을 모델이 먼저 확인하게 하는 말
    ask: str = ""
    # 그 글에 목록에서 잘린 것이 있는지
    clipped: bool = False

    def card(self, notes: dict[str, str] | None = None) -> str:
        line = [_guest_line(self.guests, self.mails, notes or {})] if self.guests else []
        return "\n".join([self.head, *map(_as_text, self.notes), *line])

    def _effects(self) -> tuple[str, ...]:
        """누구의 캘린더가 바뀌는지. 만든 사람이 바꾸거나 지우면 초대한 사람과 회의실의 캘린더도 따라간다."""
        mine, invited = self.calendar_id == "primary", _is_guest(self.event)
        if not self.deletes:
            alone = mine and not (invited or self.guests or self.room)
            return ("내 캘린더만 바뀜" if alone else "일정이 바뀜",)
        if invited:
            return (f"{'내' if mine else '이'} 캘린더에서만 지워짐",)
        room = ("회의실 예약도 지워짐",) if self.room else ()
        if self.guests:
            return ("참석자의 캘린더에서도 지워짐", *room)
        return ("내 캘린더에서 지워짐" if mine else "캘린더에서 지워짐", *room)

    def plain(self, notes: dict[str, str] | None = None) -> Plain:
        told = [note for note in self.notes if isinstance(note, Line)]
        guests = _shown_guests(self.guests, notes or {})
        # 앞에 보인 것은 '자세히' 에 또 적지 않는다.
        more = [line for line in self.more if line.label not in {first.label for first in self.told}]
        return Plain(
            (*self._effects(), *_told_guests(self.guests, self.mails)),
            (*self.told, *told, *guests, *more),
        )


def _as_text(note: Line | str) -> str:
    if isinstance(note, str):
        return note
    return f"{note.label}: {note.text}" if note.label else note.text


def _send_updates(mails: bool) -> dict[str, str]:
    return {"sendUpdates": "all" if mails else "none"}


def _error(response: httpx.Response) -> str:
    if response.status_code in (404, 410):
        return "없는 일정입니다. calendar_list_events 로 다시 확인하세요"
    if response.status_code == 412:
        return "그 사이 일정이 바뀌었습니다. 다시 확인하고 요청하세요"
    return error_text(response, "Google Calendar", LIBRARY)


class GoogleCalendar:
    def __init__(self, google: Connector, redact: Callable[[str], str]) -> None:
        self._google = google
        self._redact = redact
        # 시간 상한에 닿은 뒤에도 마저 하는 일
        self._unfinished: set[asyncio.Task[dict[str, Any]]] = set()
        # 모델에 확인하게 했고 아직 카드를 띄우지 않은 일정과 그 말
        self._asked: set[tuple[str, str]] = set()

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

    async def own_events(
        self, start: datetime, end: datetime, limit: int
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """내 캘린더에서 내가 만들었거나 가겠다고 한 일정의 회차와, 다 읽지 못한 캘린더의 이름.

        답하지 않은 초대와 메일에서 저절로 생긴 일정은 남이 쓴 글이라 뺀다.
        """
        me, found, incomplete = await self._me(), [], []
        for calendar in await self._calendars():
            if not calendar.get("primary") and calendar.get("accessRole") != "owner":
                continue
            params = {
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": "250",
            }
            while True:
                page = await self._read(self._events(calendar["id"]), params)
                found += [e for e in page.get("items", []) if _is_mine(e, me)]
                if not page.get("nextPageToken"):
                    break
                if len(found) >= limit:
                    incomplete.append(calendar.get("summary") or calendar["id"])
                    break
                params["pageToken"] = page["nextPageToken"]
        return found, incomplete

    def _show_event(self, event: dict[str, Any], zone: ZoneInfo) -> dict[str, Any]:
        start, end = _event_times(event, zone)
        # 자른 뒤에는 그 자리에 걸친 볼트 값의 앞부분을 알아볼 수 없다.
        description = self._redact(event.get("description") or "")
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
            "attendees": _names(_guests([event])),
            "repeats": bool(event.get("recurringEventId") or event.get("recurrence")),
            "link": event.get("htmlLink"),
        }
        return {k: v for k, v in shown.items() if v}

    async def list_events(self, arguments: dict[str, Any]) -> str:
        zone = _zone(arguments)
        begins, ends = read_span(arguments)
        query = text_argument(arguments, "query")
        events, incomplete = await self._between(begins, ends, zone, query)
        result: dict[str, Any] = {
            "from": _show(begins),
            "to": _show(ends),
            "events": events[:LIST_LIMIT],
        }
        if query and not events:
            result["note"] = "그 낱말이 적힌 일정이 없습니다. 이름이 다르게 적혀 있을 수 있으니 query 를 빼고 다시 보세요"
        if len(events) > LIST_LIMIT:
            result["more"] = "일정이 더 있습니다. 기간을 좁혀 다시 찾으세요"
        if incomplete:
            result["incomplete_calendars"] = incomplete
        return json.dumps(result, ensure_ascii=False)

    # --- 등록 ---

    async def check_new(self, arguments: dict[str, Any]) -> Card | None:
        _, start, _ = _new_event(arguments)
        await self._google.require(CALENDAR_EVENTS)
        guests = _invited(arguments, me=await self._me())
        if not guests:
            return None
        _still_ahead(start, _zone(arguments), PASSED_SINCE)
        me = await self._me()
        notes = await self._strangers(guests)
        about = _about_text({}, _optional_fields(arguments), guests)
        card = [_describe_new(arguments), *map(_as_text, about), _guest_line(guests, True, notes)]
        return Card("\n".join(card), s.RiskLevel.HIGH, _plain_new(arguments, me, notes))

    async def plain_new(self, arguments: dict[str, Any]) -> Plain:
        return _plain_new(arguments, await self._me(), {})

    async def create_event(self, arguments: dict[str, Any]) -> str:
        zone = _zone(arguments)
        body, start, end = _new_event(arguments, await self._me())
        mails = "attendees" in body
        if mails:
            _still_ahead(start, zone)
        event, confirmed = await self._insert(
            "primary", {"id": uuid4().hex, **body}, _send_updates(mails)
        )
        result = {
            "saved": True,
            "confirmed_by_reading_back": confirmed,
            **self._show_event(event, zone),
        }
        if mails:
            result["invitations_sent"] = True
        others = await self._overlapping(event["id"], start, end, zone)
        if others:
            result["overlaps"] = others
        return json.dumps(result, ensure_ascii=False)

    async def _insert(
        self, calendar_id: str, body: dict[str, Any], params: dict[str, str]
    ) -> tuple[dict[str, Any], bool]:
        """등록한 일정과, 다시 읽어 확인했는지. 답을 받지 못하면 같은 id 로 한 번 더 요청한다."""
        response = None
        # 앞의 요청이 등록하고도 답을 주지 못했을 수 있다.
        maybe_saved = False
        for _ in range(2):
            try:
                response = await self._google.request(
                    CALENDAR_EVENTS, "POST", self._events(calendar_id), params=params, json=body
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
        try:
            return await self._read(self._events(calendar_id, body["id"])), True
        except ToolError:
            if response is None or response.status_code != 200:
                raise RuntimeError("calendar event could not be confirmed") from None
            return response.json(), False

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
        calendar_id = text_argument(arguments, "calendar_id") or "primary"
        event = await self._read(self._events(calendar_id, event_id))
        if event.get("status") == "cancelled":
            raise ToolError("이미 지운 일정입니다")
        actual = (event.get("summary") or "(제목 없음)").strip()
        if actual != title:
            raise ToolError(f"이 event_id 의 일정은 '{actual}' 입니다. 어떤 일정인지 다시 확인하세요")
        return calendar_id, event

    async def _repeating(
        self, calendar_id: str, event: dict[str, Any], seen_in: ZoneInfo
    ) -> Repeating:
        """고른 회차가 든 시리즈를 읽는다. 규칙으로 센 회차가 Google 이 보여 주는 회차와 다르면 OddRule 이다."""
        whole = event
        if series_id := event.get("recurringEventId"):
            whole = await self._read(self._events(calendar_id, series_id))
        series, skip = _opened(whole)
        zone = seen_in if _all_day(series.start) else series.start.tzinfo
        start, end = _event_times(whole, zone)
        target = _original(event, zone) if series_id else start
        last = max(target, _like(target, datetime.now(zone)))
        until = _aware(last, zone) + LOOK_AHEAD
        if not series.endless:
            until = max(_aware(m, zone) for m in (last, *series)) + ASIDE
        params = {
            "showDeleted": "true",
            "maxResults": "2500",
            "timeMin": (_aware(start, zone) - ASIDE).isoformat(),
            "timeMax": until.isoformat(),
            "fields": INSTANCE_FIELDS,
        }
        # 고른 회차는 멀리 옮겨 두었어도 이미 읽었다.
        found = {target: event} if series_id else {}
        while True:
            page = await self._read(f"{self._events(calendar_id, whole['id'])}/instances", params)
            found |= {_original(one, zone): one for one in page.get("items", [])}
            if not page.get("nextPageToken"):
                break
            params["pageToken"] = page["nextPageToken"]
        furthest = max([target, *found])
        # 종일 일정은 캘린더의 시간대에 따라 하루쯤 어긋나므로, 물어본 기간의 끝은 보지 않는다.
        sure = until - timedelta(days=2)
        counted = list(takewhile(lambda m: m <= furthest or _aware(m, zone) < sure, series))
        cancelled = {m for m, one in found.items() if one.get("status") == "cancelled"}
        # 시리즈의 시각을 바꾸기 전에 지운 회차는 옛 시각으로 남아 있을 수 있다. 보이지 않으니 규칙에 없어도 된다.
        if target not in counted or found.keys() - cancelled - set(counted):
            raise OddRule(series.rule)
        deleted = cancelled & set(counted)
        deleted |= skip & set(takewhile(lambda m: m <= max(skip), series)) if skip else set()
        lost = {m for m in counted if m not in found and m not in skip and _aware(m, zone) < sure}
        edited = {
            m: one
            for m, one in found.items()
            if m not in cancelled | deleted and _edited(one, whole, m, zone)
        }
        ahead = [m for m in counted if m < target and m not in deleted]
        length = end - start
        return Repeating(
            whole, zone, seen_in, series, length, target, ahead, deleted, edited, cancelled, lost
        )

    async def _me(self) -> str:
        return ((await self._google.status()).account or "").lower()

    async def _plan_update(self, arguments: dict[str, Any]) -> Plan:
        calendar_id, event = await self._target(arguments)
        scope = _scope(arguments, event)
        try:
            if scope != THIS:
                one = await self._repeating(calendar_id, event, _zone(arguments))
                return _series_update(
                    arguments, scope, calendar_id, one, await self._me(), self._redact
                )
            return _event_update(arguments, calendar_id, event, await self._me(), self._redact)
        except OddRule:
            raise ToolError(ODD_RULE) from None

    async def _plan_delete(self, arguments: dict[str, Any]) -> Plan:
        zone = _zone(arguments)
        calendar_id, event = await self._target(arguments)
        start, end = _event_times(event, zone)
        if _moment(arguments, "start", zone) != start:
            raise ToolError(f"이 일정의 시작은 {_show(start)} 입니다. 어떤 일정인지 다시 확인하세요")
        scope = _scope(arguments, event)
        if scope == THIS:
            plan = _event_delete(arguments, calendar_id, event, start)
        else:
            try:
                one = await self._repeating(calendar_id, event, zone)
                plan = _series_delete(arguments, scope, calendar_id, one)
            except OddRule:
                raise ToolError(ODD_RULE) from None
        when = Line("언제", _card_span(start, end), ("start",))
        told = (_shown_title(arguments), when, *_shown_zone(arguments), *_shown_range(scope))
        return replace(plan, told=told, more=tuple(_shown_aside(arguments, plan.mails)))

    async def _card(self, plan: Plan) -> Card:
        notes = await self._strangers(plan.guests)
        risk = s.RiskLevel.HIGH if plan.mails else s.RiskLevel.LOW
        return Card(plan.card(notes), risk, plan.plain(notes))

    async def _strangers(self, guests: Iterable[Guest]) -> dict[str, str]:
        """새로 초대하는 주소 가운데 카드에 표시할 것. 모델이 지어낸 주소일 수 있다."""
        notes = {}
        for guest in guests:
            if not guest.new:
                continue
            try:
                known = await has_mailed(self._google, guest.email.lower())
            except ToolError:
                notes[guest.email.lower()] = UNCHECKED
            else:
                notes[guest.email.lower()] = "" if known else STRANGER
        return notes

    async def _same_since_asked(self, arguments: dict[str, Any]) -> None:
        """다시 묻는 카드는 앞의 카드를 띄운 뒤 일정이 바뀌었으면 띄우지 않는다. 앞의 일이 실제로 됐을 때도 바뀌어 있다."""
        shown_at = card_shown_at.get()
        if shown_at is None:
            return
        _, event = await self._target(arguments)
        changed = event.get("updated")
        if changed is None or datetime.fromisoformat(changed) <= shown_at:
            return
        now = _card_span(*_event_times(event, _zone(arguments)))
        place = one_line(event.get("location") or "")[:SHOWN_PLACE_CHARS]
        raise ToolError(CHANGED_SINCE.format(f"{now}, 장소 {place}" if place else now))

    async def check_update(self, arguments: dict[str, Any]) -> Card:
        """보여도 된다고 적었어도, 모델이 볼 수 없던 글이 있으면 한 번은 읽게 한다."""
        await self._same_since_asked(arguments)
        plan = await self._plan_update(arguments)
        _in_time(plan, PASSED_SINCE)
        asked = (plan.event["id"], plan.ask)
        if plan.ask and (_unshared(arguments) or (plan.clipped and asked not in self._asked)):
            self._asked.add(asked)
            raise ToolError(plan.ask)
        self._asked.discard(asked)
        return await self._card(plan)

    async def check_delete(self, arguments: dict[str, Any]) -> Card:
        await self._same_since_asked(arguments)
        plan = await self._plan_delete(arguments)
        _in_time(plan, PASSED_SINCE)
        return await self._card(plan)

    async def update_event(self, arguments: dict[str, Any]) -> str:
        plan = _as_approved(await self._plan_update(arguments))
        if plan.ask and _unshared(arguments):
            raise ToolError(plan.ask)
        if plan.new is None:
            event = (await self._write("PATCH", plan, json=plan.body)).json()
        else:
            event = await self._to_the_end(self._split(plan))
        result = {"saved": True, **self._show_event(event, plan.zone)}
        if plan.since is not None:
            # 시리즈의 시작은 첫 회차라 지난 날일 수 있다.
            del result["start"], result["end"]
            result |= await self._read_back(plan, event["id"])
        if plan.before:
            result["before"] = f"{_show(plan.since)} 회차부터 모두 바뀌었다. {plan.before}"
        if plan.mails:
            result["guests_notified"] = True
        return json.dumps(result, ensure_ascii=False)

    async def delete_event(self, arguments: dict[str, Any]) -> str:
        plan = _as_approved(await self._plan_delete(arguments))
        if plan.body is None:
            await self._write("DELETE", plan)
        else:
            await self._shorten(plan)
        kept = await self._clear(plan)
        what = "반복 일정" if plan.since is not None else "일정"
        since = f"을 {_card_time(plan.since)}부터 모두" if plan.body is not None else "을"
        done = f"캘린더에서 '{arguments['title']}' {what}{since} 지웠습니다"
        return ". ".join(filter(None, [done, plan.before, kept]))

    async def _write(self, method: str, plan: Plan, **kwargs: Any) -> Any:
        response = await self._google.request(
            CALENDAR_EVENTS,
            method,
            self._events(plan.calendar_id, plan.event["id"]),
            headers={"If-Match": plan.event["etag"]},
            params=_send_updates(plan.mails),
            **kwargs,
        )
        if response.status_code >= 500:
            raise RuntimeError(f"calendar {method} returned {response.status_code}")
        if response.status_code not in (200, 204):
            raise ToolError(_error(response))
        return response

    async def _shorten(self, plan: Plan) -> None:
        """원래 시리즈를 고른 회차 앞에서 끝낸다. 그대로인 것이 확실하면 ToolError, 모르면 ToolUnsure 이다."""
        refused, lost = "", False
        for _ in range(2):
            try:
                await self._write("PATCH", plan, json=plan.body)
                return
            except httpx.HTTPError:
                lost = True
            except RuntimeError:
                refused = "Google 이 답하지 않습니다"
            except ToolError as exc:
                refused = str(exc)
            # 답을 받지 못했거나, 앞의 요청이 됐는데 답만 잃어 다시 한 요청이 거절됐을 수 있다.
            try:
                now = await self._read(self._events(plan.calendar_id, plan.event["id"]))
            except ToolError:
                raise ToolUnsure(MAYBE_ENDED) from None
            ended = _has_ended(now, plan)
            if ended:
                return
            if ended is None:
                raise ToolUnsure(MAYBE_ENDED)
            if now["etag"] != plan.event["etag"]:
                break
        # 답을 잃은 요청은 늦게라도 처리될 수 있다.
        raise ToolUnsure(MAYBE_ENDED) if lost else ToolError(refused)

    async def _split(self, plan: Plan) -> dict[str, Any]:
        """새 시리즈를 만들고 원래 시리즈를 끝낸다. 끝내지 못하면 새것을 지워 원래대로 둔다."""
        params = {**_send_updates(plan.mails), "conferenceDataVersion": "1", "supportsAttachments": "true"}
        twice = MAYBE_TWICE.format(_card_time(plan.since), plan.event.get("summary"))
        new = plan.new
        try:
            event, _ = await self._insert(plan.calendar_id, new, params)
            if event.get("status") == "cancelled":
                # 같은 일을 하다가 전에 되돌리며 지운 것이다.
                new = {**new, "id": uuid4().hex}
                event, _ = await self._insert(plan.calendar_id, new, params)
        except (ToolUnsure, RuntimeError):
            refused = "Google 이 답하지 않습니다"
        else:
            try:
                await self._shorten(plan)
                return event
            except ToolUnsure:
                # 원래 것이 이미 끝났을 수 있다. 새것까지 지우면 일정이 사라진다.
                raise ToolUnsure(twice) from None
            except ToolError as exc:
                refused = str(exc)
        if await self._remove(plan.calendar_id, new["id"], plan.mails):
            mailed = f". {MAILED_ANYWAY}" if plan.mails else ""
            raise ToolError(f"반복 일정을 바꾸지 못해 원래대로 두었습니다. {refused}{mailed}")
        raise ToolUnsure(twice)

    async def _to_the_end(self, work: Coroutine[Any, Any, dict[str, Any]]) -> dict[str, Any]:
        """시간 상한에 닿아도 하던 일은 마친다. 중간에 멈추면 일정이 두 벌로 남는다."""
        task = asyncio.create_task(work)
        self._unfinished.add(task)
        task.add_done_callback(self._unfinished.discard)
        return await asyncio.shield(task)

    async def _remove(self, calendar_id: str, event_id: str, mails: bool) -> bool:
        """지웠거나 이미 없으면 참."""
        for _ in range(2):
            with suppress(httpx.HTTPError, ToolError):
                response = await self._google.request(
                    CALENDAR_EVENTS,
                    "DELETE",
                    self._events(calendar_id, event_id),
                    params=_send_updates(mails),
                )
                if response.status_code in (200, 204, 404, 410):
                    return True
        return False

    async def _clear(self, plan: Plan) -> str:
        """따로 고친 회차가 원래 시리즈를 바꾼 뒤에도 남아 있으면 지운다. 못 지웠으면 그 말을 돌려준다."""
        gone = [await self._remove(plan.calendar_id, one, plan.mails) for one in plan.orphans]
        return "" if all(gone) else "따로 고쳤던 회차가 남아 있을 수 있으니 캘린더에서 확인하세요"

    async def _read_back(self, plan: Plan, event_id: str) -> dict[str, Any]:
        """바꾼 뒤의 날짜를 Google 에서 다시 읽어 카드에 적은 것과 견준다."""
        notes = [await self._clear(plan)]
        result: dict[str, Any] = {"confirmed_by_reading_back": False}
        since = plan.dates[0] if plan.dates else datetime.now(plan.zone)
        params = {
            "timeMin": _aware(since, plan.zone).isoformat(),
            "maxResults": str(CARD_DATES),
            "fields": INSTANCE_FIELDS,
        }
        if plan.dates:
            params["timeMax"] = (_aware(plan.dates[-1], plan.zone) + timedelta(seconds=1)).isoformat()
        with suppress(ToolError):
            page = await self._read(f"{self._events(plan.calendar_id, event_id)}/instances", params)
            found = page.get("items", [])
            starts = sorted(_event_times(one, plan.zone)[0] for one in found)
            result = {"next": [_show(moment) for moment in starts]}
            if plan.dates and sorted(_original(one, plan.zone) for one in found) != plan.dates:
                notes.append("Google 에 저장된 날짜(next)가 승인한 카드와 다릅니다. 사용자에게 알리고 캘린더에서 확인하게 하세요")
        return {**result, **({"note": ". ".join(filter(None, notes))} if any(notes) else {})}


def _scope(arguments: dict[str, Any], event: dict[str, Any]) -> str:
    scope = text_argument(arguments, "scope") or ""
    if scope and scope not in SCOPES:
        raise ToolError("scope 는 this, following, all 가운데 하나입니다")
    if not event.get("recurringEventId") and not event.get("recurrence"):
        return THIS
    if not scope:
        raise ToolError(ASK_SCOPE)
    if scope == THIS and event.get("recurrence"):
        raise ToolError(
            "event_id 가 반복 일정 전체의 것입니다. calendar_list_events 로 그 회차의 event_id 를 찾으세요"
        )
    return scope


def _aware(moment: Moment, zone: ZoneInfo) -> datetime:
    return moment if isinstance(moment, datetime) else datetime.combine(moment, time(), zone)


def _opened(event: dict[str, Any]) -> tuple[Series, set[Moment]]:
    """일정에 적힌 대로의 반복과, 그 가운데 빼 둔 날. 카드에 적는 날짜도 Google 에 보낼 내용을 이것으로 펼친 것이다."""
    lines = sorted(event.get("recurrence") or [], key=lambda line: not line.startswith("RRULE:"))
    kinds = [re.split("[:;]", line)[0] for line in lines]
    if kinds[:1] != ["RRULE"] or set(kinds[1:]) - {"EXDATE"}:
        raise OddRule(str(lines))
    start = _event_times(event, _zone({}, event["start"].get("timeZone") or DEFAULT_ZONE))[0]
    return Series(lines[0].removeprefix("RRULE:"), start), skipped(lines[1:], start)


def _has_ended(now: dict[str, Any], plan: Plan) -> bool | None:
    """원래 시리즈가 고른 회차 앞에서 끝났는지. 그대로면 거짓, 어느 쪽도 아니면 None 이다.

    Google 이 규칙을 다르게 적어 돌려줄 수 있어 글자가 아니라 펼친 날짜로 본다.
    """

    def rest(event: dict[str, Any]) -> list[Moment]:
        series, skip = _opened(event)
        days = dropwhile(lambda m: m < plan.since, series)
        return list(islice((m for m in days if m not in skip), PAIRS))

    try:
        if now.get("status") == "cancelled":
            return None
        left = rest(now)
        return True if not left else False if left == rest(plan.event) else None
    except (OddRule, ToolError, KeyError, TypeError):
        return None


def _edited(
    one: dict[str, Any], whole: dict[str, Any], begins: Moment, zone: ZoneInfo
) -> bool:
    """시리즈와 다르게 고친 회차인지."""
    (start, end), (first, last) = _event_times(one, zone), _event_times(whole, zone)
    texts = ("summary", "location", "description")
    return (
        (start, end - start) != (begins, last - first)
        or any((one.get(name) or "") != (whole.get(name) or "") for name in texts)
        or _emails(one) != _emails(whole)
    )


def _as_approved(plan: Plan) -> Plan:
    """승인받은 카드와 지금 하려는 일이 같은지 확인한다."""
    approved = approved_card.get()
    if approved is None:
        return plan
    for note in (STRANGER, UNCHECKED):
        approved = approved.replace(note, "")
    # 참석자는 앞의 글에 모두 있다. 줄에는 주소 뒤에 붙인 말이 있어 글자로는 견줄 수 없다.
    lines = replace(plan, guests=[]).plain().lines
    if approved != plan.card() or not as_shown(replace(plan.plain(), lines=lines)):
        raise ToolError(CHANGED_MEANWHILE)
    _in_time(plan)
    return plan


def _in_time(plan: Plan, why: str = TOO_LATE) -> None:
    if plan.mails:
        after = {**plan.event, **(plan.body or {})}
        dates = plan.dates or [plan.since or _event_times(after, plan.zone)[0]]
        _still_ahead(dates[0], plan.zone, why)


def _still_ahead(start: Moment, zone: ZoneInfo, why: str = TOO_LATE) -> None:
    """참석자에게 메일이 가는 일은, 승인을 기다리는 사이 그 시각이 지났으면 하지 않는다. 다시 묻는 카드는 띄우지도 않는다."""
    shown_at = card_shown_at.get()
    if shown_at is not None and shown_at < _aware(start, zone) <= datetime.now(zone):
        raise ToolError(why)


def _mails(arguments: dict[str, Any], guests: list[Guest], fields: Iterable[str] | None = None) -> bool:
    """참석자에게 메일을 보낼지. 새로 초대하면 언제나 보내고, 내 알림만 바꾸면 보내지 않는다."""
    if not guests or (fields is not None and not set(fields) - {"reminders"}):
        return False
    return any(guest.new for guest in guests) or arguments.get("notify_guests") is not False


def _event_update(
    arguments: dict[str, Any],
    calendar_id: str,
    event: dict[str, Any],
    me: str,
    redact: Callable[[str], str],
) -> Plan:
    zone = _zone(arguments)
    guests, attendees = _new_guests(arguments, event, me)
    fields = _new_fields(arguments, attendees)
    old = _event_times(event, zone)
    start, end = _new_times(arguments, *old, zone)
    repeats = bool(event.get("recurringEventId"))
    if "recurrence" in fields and repeats:
        raise ToolError("반복 규칙을 바꾸려면 scope 를 following 이나 all 로 적으세요")
    title = text_argument(arguments, "title")
    head = f"일정 수정 · {title}" + (f" → {_card_time(start)}" if start != old[0] else "")
    notes: list[Line | str] = []
    if repeats:
        notes.append(Line("", f"이 회차만 바꿈: {_card_time(old[0])}", ("scope",)))
    if "recurrence" in fields:
        notes.append(Line("반복", _card_series(_repeated(fields, start)), ("recurrence",)))
    if end - start != old[1] - old[0]:
        notes.append(f"끝: {_card_time(end)}")
    notes += _about_text(event, fields, guests)
    ask, clipped = _to_confirm(event, fields, guests, redact)
    if (start, end) != old or "recurrence" in fields:
        fields |= {"start": _api_time(start, zone), "end": _api_time(end, zone, last_day=True)}
    _may_change(event, fields)
    mails = _mails(arguments, guests, fields)
    return Plan(
        head,
        notes,
        guests,
        mails,
        calendar_id,
        event,
        fields,
        zone,
        ask=ask,
        clipped=clipped,
        told=_shown_change(arguments, fields, old, (start, end)),
        more=(*_shown_fields(fields, guests), *_shown_aside(arguments, mails)),
        room=_has_room([event]),
    )


def _shown_change(
    arguments: dict[str, Any],
    fields: dict[str, Any],
    old: tuple[Moment, Moment],
    new: tuple[Moment, Moment],
) -> tuple[Line, ...]:
    """무엇을 언제로 바꾸는지. 반복 일정이면 고른 회차의 때이다."""
    of = ("start", "end", "weekday")
    lines = [_shown_title(arguments)]
    if "summary" in fields:
        lines.append(Line("새 제목", one_line(fields["summary"]), ("new_title",)))
    if new == old:
        lines.append(Line("언제", _card_span(*old), of))
    else:
        lines += [Line("원래 시간", _card_span(*old)), Line("새 시간", _card_span(*new), of)]
    return (*lines, *_shown_zone(arguments))


def _repeated(fields: dict[str, Any], start: Moment) -> Series:
    """모델이 적은 반복 규칙. 첫 회차가 규칙에 맞는지 확인하고, 날짜만 적은 끝을 그날 끝으로 고쳐 fields 에 넣는다."""
    written = fields["recurrence"][0].removeprefix("RRULE:")
    try:
        series = Series(exact_until(written, start), start)
        first = next(iter(series), None)
        if not series.endless:
            _card_end(series, False)
    except OddRule:
        raise ToolError(
            "recurrence 는 FREQ=WEEKLY;BYDAY=MO 같은 RRULE 로 적으세요. 끝이 있으면 1만 회 안이어야 합니다"
        ) from None
    if first != start:
        raise ToolError(f"recurrence 대로면 {_show(start)} 는 반복하는 날이 아닙니다. start 와 맞추세요")
    fields["recurrence"] = [f"RRULE:{series.rule}"]
    return series


def _may_change(event: dict[str, Any], fields: dict[str, Any]) -> None:
    if not fields:
        raise ToolError("바꿀 내용이 없습니다")
    if _is_guest(event) and not event.get("guestsCanModify") and set(fields) - {"reminders"}:
        raise ToolError(NOT_YOURS)


def _series_update(
    arguments: dict[str, Any],
    scope: str,
    calendar_id: str,
    one: Repeating,
    me: str,
    redact: Callable[[str], str],
) -> Plan:
    if one.lost:
        raise ToolError(NOT_FOUND.format(_days(map(one.seen, one.lost))))
    target, whole = one.target, scope == ALL or not one.ahead
    changed = {m: e for m, e in one.edited.items() if whole or m >= target}
    guests, attendees = _new_guests(arguments, one.event, me, changed.values())
    fields = _new_fields(arguments, attendees)
    old = target, target + one.length
    start, end = _new_times(arguments, *map(one.seen, old), one.seen_in)
    moved = (start, end) != old
    timed = moved or "recurrence" in fields
    if not fields and not timed:
        raise ToolError("바꿀 내용이 없습니다")
    _may_change(one.event, fields | ({"start": start} if timed or not whole else {}))

    gone = {m for m in one.deleted if whole or m >= target}
    zone, forgotten = one.zone, set()
    if timed or not whole:
        series, skip, forgotten = _new_series(fields, one, start, whole, gone)
        zone = series.start.tzinfo if isinstance(series.start, datetime) else one.zone
        fields |= {
            "start": _api_time(series.start, zone),
            "end": _api_time(series.start + (end - start), zone, last_day=True),
            "recurrence": [f"RRULE:{series.rule}", *map(skip_line, skip)],
        }
    after, skipping = _opened({**one.event, **fields})
    if not timed and whole:
        skipping |= gone
    orphans = {m: e for m, e in changed.items() if not whole or not _still_on(after, m)}
    kept = changed.keys() - orphans.keys()
    hidden = {m for m in one.cancelled if whole and timed and m not in skipping and _still_on(after, m)}
    for what, inside in (("고친", kept if moved else ()), ("지운", hidden)):
        if inside:
            raise ToolError(EDITED_INSIDE.format(what, _days(map(one.seen, inside))))

    now = datetime.now(zone)
    coming = (m for m in after if m not in skipping and (not whole or m >= _like(m, now)))
    dates = [one.seen(moment) for moment in islice(coming, CARD_DATES + 1)]
    title = text_argument(arguments, "title")
    notes: list[Line | str] = []
    if whole:
        notes.append(Line("전체", one.everything(), ("scope",)))
    else:
        since = f"{_card_time(one.seen(target))}부터 {one.how_many_left()}"
        kept_before = f"그 앞의 {len(_kept(one))}회는 그대로"
        notes.append(Line("", f"이번부터 모두: {since}. {kept_before}", ("scope",)))
    left = [] if after.endless else [one.seen(m) for m in after if m not in skipping]
    if not after.endless and not left:
        raise ToolError("그렇게 바꾸면 남는 회차가 없습니다. 지우려면 calendar_delete_event 를 쓰세요")
    days = _card_dates(dates) if dates else "앞으로 남은 회차 없음"
    until = _card_end(left, after.endless)
    notes.append(Line("바뀐 뒤" if timed else "바꾸는 날", f"{days} ({until})"))
    if end - start != one.length:
        notes.append(f"끝: {_card_time(end)}")
    if isinstance(start, datetime) and start.utcoffset() != start.astimezone(one.zone).utcoffset():
        there = _card_time(start.astimezone(zone))
        notes.append(Line("", f"반복은 {zone} 시각을 따름: {there}"))
    if orphans:
        notes.append(Line("", f"따로 고친 {_days(map(one.seen, orphans))}의 고친 내용은 없어짐"))
    if kept:
        notes.append(Line("", f"따로 고친 {_days(map(one.seen, kept))}는 고친 내용이 남을 수 있음"))
    if skipping and (timed or not whole):
        notes.append(Line("", f"지운 회차는 계속 빼 둠: {_days(map(one.seen, skipping))}"))
    if forgotten:
        lost = _days(map(one.seen, forgotten))
        notes.append(Line("", f"지웠던 {lost}는 새 규칙과 날이 달라 반영하지 않음"))
    for guest in guests:
        still = [m for m in kept if guest.gone and guest.email.lower() in _emails(changed[m])]
        if still:
            days = _days(map(one.seen, still))
            notes.append(Line("", f"따로 고친 {days}에는 초대가 남을 수 있음: {_names([guest])[0]}"))
    apart = [changed[m] for m in sorted(kept)]
    notes += _about_text(one.event, fields, guests, apart)
    ask, clipped = _to_confirm(one.event, fields, guests, redact, apart)

    seen_old = one.seen(old[0]), one.seen(old[1])
    mails = _mails(arguments, guests, fields if whole else None)
    plan = Plan(
        f"반복 일정 수정 · {title}",
        notes,
        guests,
        mails,
        calendar_id,
        one.event,
        fields,
        one.seen_in,
        since=one.seen(target),
        dates=dates[:CARD_DATES] if timed or not whole else None,
        orphans=tuple(event["id"] for event in orphans.values()),
        ask=ask,
        clipped=clipped,
        told=(*_shown_change(arguments, fields, seen_old, (start, end)), *_shown_range(scope)),
        more=(*_shown_fields(fields, guests), *_shown_aside(arguments, mails)),
        room=_has_room([one.event, *changed.values()]),
    )
    if whole:
        return plan
    copied = {name: one.event[name] for name in COPIED if name in one.event}
    if attendees is None:
        attendees = one.event.get("attendees") or []
    new = {**copied, **fields, "attendees": [_asked_again(person) for person in attendees]}
    # 하다가 멈춘 같은 일을 다시 하면 같은 id 가 되어 두 벌이 생기지 않는다.
    made_from = json.dumps([one.event["etag"], new], sort_keys=True).encode()
    new["id"] = hashlib.sha256(made_from).hexdigest()[:32]
    if guests and not plan.mails:
        notes.append(Line("", NOT_SYNCED))
    return replace(plan, new=new, body=_ended(one), before=one.upcoming())


def _new_series(
    fields: dict[str, Any], one: Repeating, start: Moment, whole: bool, gone: set[Moment]
) -> tuple[Series, list[Moment], set[Moment]]:
    """고른 회차를 start 로 옮긴 시리즈, 거기서 계속 빼 둘 날, 새 시리즈에 자리가 없는 지운 날."""
    target, rule = one.target, one.series.rule
    there = start.astimezone(one.zone) if isinstance(start, datetime) else start
    written = fields.get("recurrence", [""])[0].removeprefix("RRULE:")
    try:
        moved = moved_rule(rule, _day(target), _day(there))
    except OddRule:
        moved, why = None, WHICH_DAY
    if moved is not None and (not written or same_rule(exact_until(written, there), moved)):
        if series := _in_step(one, moved, there, whole):
            old = one.series if whole else one.rest()
            pairs = takewhile(lambda pair: pair[0] <= max(gone), zip(old, series)) if gone else ()
            return series, [new for before, new in pairs if before in gone], set()
        why = NOT_IN_STEP
    if not written:
        raise ToolError(why.format(rule))
    # 새 규칙의 요일은 사용자가 있는 곳의 요일이다.
    begun = Series(rule, one.seen(one.series.start))
    first = moved_start(begun, rule, one.seen(target), start) if whole else start
    series = _repeated(fields, first)
    days = {_day(one.seen(m)): m for m in gone}
    near = takewhile(lambda m: _day(m) <= max(days), series) if days else ()
    skip = [m for m in near if _day(m) in days]
    return series, skip, gone - {days[_day(m)] for m in skip}


def _in_step(one: Repeating, moved: str, there: Moment, whole: bool) -> Series | None:
    """옮긴 시리즈. 앞의 회차와 하나씩 짝이 맞지 않으면 None 이다."""

    def old() -> Iterable[Moment]:
        return one.series if whole else one.rest()

    try:
        first = moved_start(one.series, moved, one.target, there) if whole else there
        if not one.series.endless:
            # 끝나는 날이 적힌 시리즈를 뒤로 옮기면 마지막 회차가 그 끝을 넘을 수 있어 횟수로 적는다.
            moved = with_count(moved, sum(1 for _ in old()))
        series = Series(moved, first)
        # UTC 의 매월 30일은 한국에서 31일이나 1일이 된다. 사용자가 보는 날로도 짝이 맞아야 한다.
        in_step = keeps_step(moved, old(), series, one.target, there) and keeps_step(
            moved, map(one.seen, old()), map(one.seen, series), one.seen(one.target), one.seen(there)
        )
    except OddRule:
        return None
    # 시리즈의 시작이 규칙에 맞지 않으면 Google 은 그날을 회차로 하나 더 넣는다.
    starts_right = next(iter(series), None) == first
    return series if in_step and starts_right and _still_on(series, there) else None


def _still_on(series: Series, moment: Moment) -> bool:
    return next(dropwhile(lambda m: _day(m) < _day(moment), series), None) == moment


def _days(moments: Iterable[Moment]) -> str:
    shown = sorted(moments)
    more = f" 외 {len(shown) - CARD_DATES}회" if len(shown) > CARD_DATES else ""
    return f"{len(shown)}회({', '.join(_short(shown[:CARD_DATES]))}{more})"


def _asked_again(person: dict[str, Any]) -> dict[str, Any]:
    """새 시리즈에 초대할 참석자. 앞 시리즈에 한 대답은 옮기지 않고, 나의 대답만 그대로 둔다."""
    kept = ("email", "displayName", "optional", "resource", "additionalGuests")
    kept += ("responseStatus",) if person.get("self") else ()
    return {name: person[name] for name in kept if name in person}


def _kept(one: Repeating) -> list[Moment]:
    """원래 시리즈를 끝낸 뒤 남는 회차. 보낼 내용을 펼친 것이 지금의 앞 회차와 다르면 OddRule 이다."""
    series, skip = _opened({**one.event, **_ended(one)})
    left = [m for m in series if m not in skip | one.deleted]
    if left != one.ahead:
        raise OddRule(series.rule)
    return left


def _ended(one: Repeating) -> dict[str, Any]:
    """고른 회차 앞에서 끝난 원래 시리즈의 규칙. 규칙을 바꾸면 하나씩 지운 회차가 되살아날 수 있어 EXDATE 로도 적는다."""
    exdates = [line for line in one.event["recurrence"] if line.startswith("EXDATE")]
    already = skipped(exdates, one.series.start)
    more = sorted(m for m in one.cancelled & one.deleted - already if m < one.target)
    rule = f"RRULE:{one.series.ending_before(one.target)}"
    return {"recurrence": [rule, *exdates, *map(skip_line, more)]}


def _about_text(
    event: dict[str, Any],
    fields: dict[str, Any],
    guests: list[Guest],
    edited: Collection[dict[str, Any]] = (),
) -> list[Line | str]:
    """없어지는 설명과, 이번에 참석자에게 새로 보이는 글. edited 는 함께 초대되는, 따로 고친 회차."""

    def shown(text: str) -> str:
        more = f"… (모두 {len(text)}자)" if len(text) > DESCRIPTION_CLIP else ""
        return text[:DESCRIPTION_CLIP] + more

    old = (event.get("description") or "").strip()
    text = fields.get("description", old)
    lines: list[Line | str] = [Line("없어지는 설명", shown(old), long=True)] if old not in text else []
    invites = any(guest.new for guest in guests)
    if all(guest.gone for guest in guests) or not (invites or "description" in fields):
        return lines
    if text or lines:
        # 전에 적어 둔 글이 새로 보이면, 사용자가 잊은 메모가 있을 수 있어 자르지 않는다.
        seen = (text if invites and old else shown(text)) or "없음"
        # 새로 적은 설명은 _shown_fields 가 자르지 않고 적는다.
        new = "description" in fields
        lines.append(f"{SEEN_BY_GUESTS}: {seen}" if new else Line(SEEN_BY_GUESTS, seen, long=True))
    for name, what in (("summary", "제목"), ("location", "장소"), ("description", "설명")):
        if invites and (apart := _apart(name, event, edited)):
            lines.append(Line(f"따로 고친 회차의 {what}도 보일 수 있음", " / ".join(apart), long=True))
    return lines


def _apart(name: str, event: dict[str, Any], edited: Iterable[dict[str, Any]]) -> list[str]:
    """따로 고친 회차에 시리즈와 다르게 적힌 글."""
    texts = {(one.get(name) or "").strip() for one in edited}
    return sorted(texts - {"", (event.get(name) or "").strip()})


def _to_confirm(
    event: dict[str, Any],
    fields: dict[str, Any],
    guests: list[Guest],
    redact: Callable[[str], str],
    edited: Collection[dict[str, Any]] = (),
) -> tuple[str, bool]:
    """초대하면 새로 보이는, 전에 적어 둔 설명을 모델이 먼저 확인하게 하는 말. 목록에서 잘린 글이 있으면 뒤의 것이 참이다."""
    if not any(guest.new for guest in guests):
        return "", False
    asks = []
    # 목록에 보인 글(_show_event)의 뒷부분이라 같은 글을 같은 자리에서 자른다.
    old = "" if "description" in fields else redact(event.get("description") or "")
    if old.strip():
        asks.append(GUESTS_WILL_SEE)
    if rest := old[DESCRIPTION_CLIP:].strip():
        asks.append(CLIPPED.format(rest))
    notes = _apart("description", event, edited)
    if notes:
        asks.append(GUESTS_MAY_SEE.format(" / ".join(notes)))
    return "\n".join(asks), any(len(text) > DESCRIPTION_CLIP for text in (old, *notes))


def _unshared(arguments: dict[str, Any]) -> bool:
    return arguments.get("share_description") is not True


def _event_delete(
    arguments: dict[str, Any], calendar_id: str, event: dict[str, Any], start: Moment
) -> Plan:
    head = f"일정 삭제 · {_card_time(start)} · {text_argument(arguments, 'title')}"
    only = [Line("", "이 회차만 지움", ("scope",))] if event.get("recurringEventId") else []
    return _deleting(arguments, head, only, calendar_id, event, [event])


def _series_delete(arguments: dict[str, Any], scope: str, calendar_id: str, one: Repeating) -> Plan:
    whole = scope == ALL or not one.ahead
    head = f"반복 일정 삭제 · {text_argument(arguments, 'title')}"
    missing = _days(map(one.seen, one.lost)) if one.lost else ""
    if missing and not whole:
        raise ToolError(NOT_FOUND.format(missing))
    if whole:
        notes = [Line("전체", one.everything(), ("scope",))]
        if missing:
            far = "멀리 옮겨 둔 것일 수 있고, 거기에만 초대한 사람은 여기 적지 못함"
            notes.append(Line("", f"찾지 못한 {missing}도 지움. {far}"))
        seen = [one.event, *one.edited.values()]
        return replace(
            _deleting(arguments, head, notes, calendar_id, one.event, seen),
            since=one.seen(one.target),
        )
    if _is_guest(one.event):
        raise ToolError(NOT_YOURS)
    changed = {m: e for m, e in one.edited.items() if m >= one.target}
    kept = _kept(one)
    since = f"{_card_time(one.seen(one.target))}부터 {one.how_many_left()}"
    notes = [
        Line("", f"이번부터 모두: {since}", ("scope",)),
        Line("지우는 날", _card_dates(map(one.seen, one.left()))),
        Line("남는 회차", f"{len(kept)}회. 마지막은 {_card_time(one.seen(kept[-1]))}"),
    ]
    if changed:
        notes.append(Line("", f"따로 고친 {_days(map(one.seen, changed))}도 지움"))
    return replace(
        _deleting(arguments, head, notes, calendar_id, one.event, [one.event, *changed.values()]),
        body=_ended(one),
        since=one.seen(one.target),
        orphans=tuple(event["id"] for event in changed.values()),
        before=one.upcoming(),
    )


def _deleting(
    arguments: dict[str, Any],
    head: str,
    notes: list[Line],
    calendar_id: str,
    event: dict[str, Any],
    seen: list[dict[str, Any]],
) -> Plan:
    guests = _guests(seen)
    if _is_guest(event):
        where = "내" if calendar_id == "primary" else "이"
        notes = [*notes, Line("", f"초대받은 일정이라 {where} 캘린더에서만 지움")]
    mails = not _is_guest(event) and _mails(arguments, guests)
    zone = _zone(arguments)
    return Plan(
        head, notes, guests, mails, calendar_id, event, None, zone, deletes=True, room=_has_room(seen)
    )


def _describe_new(arguments: dict[str, Any]) -> str:
    body, start, _ = _new_event(arguments)
    card = f"캘린더에 추가 · {_card_time(start)} · {text_argument(arguments, 'title')}"
    if "recurrence" not in body:
        return card
    return f"{card}\n반복: {_card_series(_opened(body)[0])}"


def _plain_new(arguments: dict[str, Any], me: str, notes: dict[str, str]) -> Plain:
    body, start, end = _new_event(arguments, me)
    guests = _invited(arguments, me=me)
    lines = [
        Line("제목", one_line(body["summary"]), ("title",)),
        Line("언제", _card_span(start, end), ("start", "end", "weekday")),
        *_shown_zone(arguments),
    ]
    if "recurrence" in body:
        lines.append(Line("반복", _card_series(_opened(body)[0]), ("recurrence",)))
    lines += [*_shown_guests(guests, notes), *_shown_fields(body, guests)]
    if not guests:
        if arguments.get("attendees"):
            lines.append(Line("참석자", "나 말고 없음", ("attendees",), aside=True))
        return Plain(("내 캘린더만 바뀜",), tuple(lines))
    return Plain(("내 캘린더에 추가됨", "참석자에게 초대 메일이 나감"), tuple(lines))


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
        "메모이므로 확인한 사실만 적고 사용자에게 하는 말이나 질문은 답에 쓴다. 참석자에게도 보이므로, 초대할 때는 사용자의 다른 "
        "일정이나 주고받은 메일의 내용을 적지 않는다",
    },
    "reminder_minutes": {
        "type": "array",
        "items": {"type": "integer"},
        "description": "시작 몇 분 전에 폰 캘린더가 알릴지 (예: [1440, 60]). 비우면 기본 알림",
    },
    "recurrence": {
        "type": "string",
        "description": "반복 규칙 RRULE (예: FREQ=WEEKLY;BYDAY=MO;UNTIL=20270131). 고칠 때 요일이나 시각만 옮기면 비운다",
    },
    "attendees": {
        "type": "array",
        "items": {"type": "string"},
        "description": "초대할 사람. 이름과 메일 주소를 함께 적는다. 예: ['지수 <jisu@example.com>']. 이 사람에게 초대 메일이 "
        "나간다. 주소를 모르면 memory_search 와 gmail_search 로 찾고, 없으면 사용자에게 묻는다. 지어내지 않는다",
    },
    "timezone": {"type": "string", "description": f"IANA 시간대. 기본값 {DEFAULT_ZONE}"},
}
_TARGET = {
    "event_id": {"type": "string", "description": "calendar_list_events 의 event_id"},
    "calendar_id": {"type": "string", "description": "목록에 calendar_id 가 있으면 그대로 넣는다"},
    "title": {"type": "string", "description": "그 일정의 지금 제목 그대로"},
    "scope": {
        "type": "string",
        "enum": list(SCOPES),
        "description": "반복 일정이면 어디까지인지. this 는 그 회차만, following 은 그 회차부터 모두('이제', '앞으로는', "
        "'이번 달까지만'), all 은 지난 회차까지 전체. 사용자의 말에서 분명하지 않으면 부르기 전에 짧게 묻는다",
    },
    "notify_guests": {
        "type": "boolean",
        "description": "참석자에게 메일로 알릴지. 사용자가 알리지 말라고 할 때만 false",
    },
}


def build_calendar_tools(google: Connector, redact: Callable[[str], str]) -> list[Tool]:
    calendar = GoogleCalendar(google, redact)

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
            "사용자의 Google 계정(캘린더, Gmail, 할 일, 드라이브)을 연결할 링크를 만든다. 사용자가 연결해 달라고 하거나 툴이 "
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
            "적고, overlaps 가 있으면 알린다. 누구를 초대해 달라고 하면 attendees 에 넣는다.",
            {"title": {"type": "string"}, "start": {"type": "string", "description": _WHEN}, **_FIELDS},
            ["title", "start", "weekday"],
            risk=s.RiskLevel.MEDIUM,
            handler=calendar.create_event,
            check=calendar.check_new,
            describe=_describe_new,
            plain=calendar.plain_new,
            about=lambda arguments: f"{arguments['title']} {arguments['start']}",
        ),
        tool(
            "calendar_update_event",
            "캘린더 일정 수정",
            "일정의 시간, 제목, 장소, 설명, 알림, 반복 규칙을 바꾸거나 사람을 더 초대하거나 뺀다. 적은 항목만 바뀐다. start 만 적으면 "
            "길이는 그대로 옮긴다. 반복 일정은 scope 로 어디까지 바꿀지 정하고, start 에는 event_id 의 회차를 옮길 때를 적는다. "
            "'매주 월요일 회의를 이제 화요일로' 는 다음 월요일 회차의 event_id 와 그 주 화요일의 start, scope=following 이다.",
            {
                **_TARGET,
                "new_title": {"type": "string", "description": "제목을 바꿀 때만"},
                "start": {"type": "string", "description": _WHEN},
                **_FIELDS,
                "remove_attendees": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "초대를 취소할 사람. calendar_list_events 의 attendees 에 적힌 그대로. 나머지 참석자는 남는다",
                },
                "share_description": {
                    "type": "boolean",
                    "description": "초대할 일정에 이미 적힌 설명을 상대에게 그대로 보여도 되는지 확인했을 때만 true. 사적인 메모면 "
                    "지우지 말고 사용자에게 먼저 묻는다",
                },
            },
            ["event_id", "title"],
            risk=s.RiskLevel.MEDIUM,
            handler=calendar.update_event,
            check=calendar.check_update,
        ),
        tool(
            "calendar_delete_event",
            "캘린더 일정 삭제",
            "일정을 지운다. 반복 일정은 scope 로 어디까지 지울지 정한다. '수영 이번 달까지만 하고 끝내 줘' 는 다음 달 첫 회차를 "
            "찾아 그 event_id 와 start, scope=following 으로 지운다.",
            {
                **_TARGET,
                "start": {"type": "string", "description": f"그 일정의 지금 시작. {_WHEN}"},
                "timezone": _FIELDS["timezone"],
            },
            ["event_id", "title", "start"],
            risk=s.RiskLevel.HIGH,
            handler=calendar.delete_event,
            check=calendar.check_delete,
        ),
    ]
