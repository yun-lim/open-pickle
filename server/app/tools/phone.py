"""사용자의 폰에서 연락처와 일정을 찾는 툴. 읽기만 한다.

찾는 일은 앱이 폰 안에서 한다(android 의 PhoneLookups.kt). 서버는 무엇을 찾을지 열린 연결로 알리고, 앱은 맞는 것만
돌려준다. 연락처 전체는 서버로 오지 않고, 돌려받은 것도 대화의 툴 기록에 남기지 않는다(Tool.private).
"""
from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

from .. import schemas as s
from ..router import ToolSpec
from ..store import new_id
from .google_calendar import read_span, text_argument
from .registry import Tool, ToolError, ToolRegistry

CONTACTS, CALENDAR = "phone_contacts", "phone_calendar"
PHONE_TOOLS = (CONTACTS, CALENDAR)
_KINDS = {CONTACTS: "contacts", CALENDAR: "calendar"}
_NAMES = {"contacts": "연락처", "calendar": "캘린더"}
# 앱이 /ws/chat 에 연결할 때 볼 수 있는 것과 그 상태를 알리는 헤더. "contacts=ask, calendar=on"
HEADER = "x-app-phone"
# on 은 바로 볼 수 있고, ask 는 처음 쓸 때 앱이 권한을 묻고, off 는 사용자가 거절했거나 설정에서 껐다.
STATES = ("on", "ask", "off")

# 앱이 답하기를 기다리는 시간. 연결이 잠깐 끊겼으면 그 안에 다시 붙은 앱이 찾는다.
ANSWER_SECONDS = 10.0
# 연결한 폰이 없을 때 기다리는 시간. 맥에서 물으면 폰은 꺼져 있을 수 있다. 막 끊긴 앱은 1초, 다시 2초 뒤에 연결해 본다.
AWAY_SECONDS = 3.0
# 폰에 권한 창이 떠 있는 동안 기다리는 시간
ASKING_SECONDS = 60.0
MAX_NAMES = 5
NAME_MAX_CHARS = 40
# 메일 주소는 이름보다 길 수 있다.
EMAIL_MAX_CHARS = 254
MAX_CONTACTS = 10
MAX_EVENTS = 50

NOT_SEEN = "없다는 뜻이 아니니 없다고 하지 말고, 못 봤다고 까닭과 함께 짧게 답하세요. 이번 답에서는 다시 부르지 마세요"
NO_ANSWER = f"폰의 앱이 답하지 않아 폰의 {{}}를 보지 못했습니다. 앱이 꺼져 있거나 연결이 끊겼을 수 있습니다. {NOT_SEEN}"
NOT_PRESSED = f"폰에 뜬 권한 창에 사용자가 답하지 않아 폰의 {{}}를 보지 못했습니다. {NOT_SEEN}"
OLD_APP = f"폰의 앱이 {{}}를 찾지 못하는 옛 앱입니다. 앱을 업데이트하면 볼 수 있습니다. {NOT_SEEN}"
WHY_NOT = {
    "denied": f"사용자가 폰의 {{}} 권한을 허용하지 않아 보지 못했습니다. 폰 앱 설정의 '폰에서 찾기' 에서 켤 수 있다고만 알리고 켜 달라고 조르지 마세요. {NOT_SEEN}",
    "off": f"사용자가 폰 앱 설정의 '폰에서 찾기' 에서 {{}}를 꺼 두어 보지 못했습니다. {NOT_SEEN}",
    "closed": f"아직 권한을 허용받지 않았는데 앱이 화면에 없어 묻지 못했고, 폰의 {{}}를 보지 못했습니다. 폰에서 앱을 열고 다시 말해 달라고 하세요. {NOT_SEEN}",
    "failed": f"폰이 {{}}를 읽다가 실패해 보지 못했습니다. {NOT_SEEN}",
}
NOBODY = "폰의 연락처를 모두 봤지만 맞는 사람이 없습니다. 다르게 저장했을 수 있으니 무엇으로 찾았는지 알리고, 어떤 이름으로 저장했는지 물으세요"
WHICH_ONE = "맞는 사람이 여럿입니다. 누구인지 분명하지 않으면 번호를 고르지 말고, 이름과 회사로 구별해 누구인지 물으세요"
MORE_PEOPLE = "맞는 사람이 {}명인데 {}명만 왔습니다. 더 자세한 이름이나 회사를 물어 다시 찾으세요"
NO_EVENTS = "이 기간의 폰 캘린더에는 맞는 일정이 없습니다. 폰의 캘린더 앱에 보이는 것만 찾았습니다"
MORE_EVENTS = "일정이 {}개인데 앞의 {}개만 왔습니다. 기간을 좁혀 다시 찾으세요"

_CALENDAR = "사용자 폰의 캘린더 앱(삼성 캘린더 등)에 보이는 일정을 시간순으로 읽는다. 비우면 오늘부터 7일이다. 읽기만 하고 고치거나 지우지 못한다. "
WITH_GOOGLE = (
    "일정을 물으면 calendar_list_events 와 함께 부른다. 폰 캘린더에는 같은 Google 일정도 들어 있으니 제목과 시각이 같으면 하나로 본다."
)
ONLY_WHEN_NEEDED = (
    "사용자가 폰이나 삼성 캘린더를 말했거나, Google 캘린더를 볼 수 없거나(툴이 없거나 연결되지 않음), 거기서 찾지 못했을 때만 부른다."
)
# 거절하거나 끈 뒤에는 Google 캘린더가 비어 있을 때마다 못 봤다고 적거나 켜자고 하지 않게 한다.
ONLY_WHEN_NAMED = (
    "사용자가 꺼 두어 지금은 볼 수 없다. 사용자가 폰이나 삼성 캘린더를 말했거나 Google 캘린더를 볼 수 없을 때(툴이 없거나 연결되지 "
    "않음)만 부르고, 거기에 일정이 없다는 것만으로는 부르지도, 폰도 볼지 묻지도, 켜자고 하지도 않는다."
)


@dataclass
class _Lookup:
    info: s.PhoneLookup
    answer: asyncio.Future[s.PhoneAnswer]
    # 앱이 답할 때까지 기다리는 시계
    clock: asyncio.Timeout | None = None
    # 폰에 권한 창이 떴다.
    asking: bool = False


class PhoneLookups:
    def __init__(self, announce: Callable[[s.PhoneLookup], Awaitable[None]]) -> None:
        # 열린 연결에 무엇을 찾을지 알린다.
        self._announce = announce
        self._lookups: dict[str, _Lookup] = {}
        # 마지막으로 연결한 앱이 볼 수 있는 것과 그 상태. 옛 앱이면 비어 있고, 서버를 켠 뒤 아직 연결한 앱이 없으면 None 이다.
        self._app: dict[str, str] | None = None
        # 지금 열려 있는 폰의 연결
        self._open = 0

    # --- 앱 쪽 ---

    def connected(self, header: str | None) -> None:
        told = dict(part.strip().split("=", 1) for part in (header or "").split(",") if "=" in part)
        self._app = {kind: told[kind] for kind in _NAMES if told.get(kind) in STATES}
        self._open += 1
        for lookup in self._lookups.values():
            if not lookup.asking and lookup.clock is not None and not lookup.clock.expired():
                lookup.clock.reschedule(asyncio.get_running_loop().time() + ANSWER_SECONDS)

    def left(self) -> None:
        self._open -= 1

    def waiting(self) -> list[s.PhoneLookup]:
        """앱의 답을 기다리는 것. 막 연결한 앱에 다시 알린다."""
        return [lookup.info for lookup in self._lookups.values()]

    def answer(self, lookup_id: str, answer: s.PhoneAnswer) -> bool:
        """앱의 답을 넘긴다. 이미 답했거나 기다리다 끝났으면 거짓이다."""
        lookup = self._lookups.get(lookup_id)
        if lookup is None or lookup.answer.done():
            return False
        if answer.status == "asking":
            if not lookup.asking and lookup.clock is not None:
                lookup.asking = True
                lookup.clock.reschedule(asyncio.get_running_loop().time() + ASKING_SECONDS)
            return True
        lookup.answer.set_result(answer)
        if self._app and answer.status in ("found", "denied", "off"):
            self._app[lookup.info.kind] = "on" if answer.status == "found" else "off"
        return True

    # --- 모델 쪽 ---

    def unseen(self) -> tuple[str, ...]:
        """지금 앱이 하지 못해 모델에 보이지 않을 툴. 서버를 켠 뒤 연결한 앱이 없으면 아직 모르므로 보인다."""
        return () if self._app is None else tuple(name for name in PHONE_TOOLS if _KINDS[name] not in self._app)

    def fit(self, tools: ToolRegistry) -> ToolRegistry:
        """지금 앱에 맞춘 레지스트리. 폰의 일정은 이미 볼 수 있을 때만 늘 함께 보게 하고, 꺼 두었으면 더 아껴 쓰게 한다."""
        # 뺄 것이 없으면 그대로 준다. 답하는 도중에 등록한 툴도 쓸 수 있어야 한다.
        if unseen := self.unseen():
            tools = tools.without(*unseen)
        calendar = tools.get(CALENDAR)
        when = {"on": WITH_GOOGLE, "off": ONLY_WHEN_NAMED}.get((self._app or {}).get("calendar", ""))
        if calendar is None or when is None:
            return tools
        return tools.with_tool(replace(calendar, spec=replace(calendar.spec, description=_CALENDAR + when)))

    async def _ask(self, kind: str, **query: Any) -> s.PhoneAnswer:
        name = _NAMES[kind]
        lookup = _Lookup(
            s.PhoneLookup(id=new_id("phl"), kind=kind, **query), asyncio.get_running_loop().create_future()
        )
        self._lookups[lookup.info.id] = lookup
        # 서버를 켠 뒤 아직 연결한 폰이 없으면 다시 연결하는 중일 수 있어 다 기다린다.
        away = self._app is not None and not self._open
        try:
            async with asyncio.timeout(AWAY_SECONDS if away else ANSWER_SECONDS) as lookup.clock:
                await self._announce(lookup.info)
                answer = await lookup.answer
        except TimeoutError:
            old = self._app is not None and kind not in self._app
            raise ToolError((OLD_APP if old else NOT_PRESSED if lookup.asking else NO_ANSWER).format(name)) from None
        finally:
            del self._lookups[lookup.info.id]
        if answer.status != "found":
            raise ToolError(WHY_NOT[answer.status].format(name))
        return answer

    async def contacts(self, arguments: dict[str, Any]) -> str:
        names = arguments.get("names")
        if (
            not isinstance(names, list)
            or not 1 <= len(names) <= MAX_NAMES
            or not all(
                isinstance(n, str) and len(n) <= (EMAIL_MAX_CHARS if "@" in n else NAME_MAX_CHARS) and re.search(r"[^\W_]", n)
                for n in names
            )
        ):
            raise ToolError(f"names 에는 찾을 이름을 {NAME_MAX_CHARS}자 안으로 1~{MAX_NAMES}개 적으세요")
        answer = await self._ask("contacts", names=names, limit=MAX_CONTACTS)
        people = answer.contacts[:MAX_CONTACTS]
        total = max(answer.total, len(people))
        result: dict[str, Any] = {"contacts": [_filled(one) for one in people]}
        if not people:
            result["note"] = NOBODY
        elif total > len(people):
            result["note"] = MORE_PEOPLE.format(total, len(people))
        elif total > 1:
            result["note"] = WHICH_ONE
        return json.dumps(result, ensure_ascii=False)

    async def calendar(self, arguments: dict[str, Any]) -> str:
        start, end = read_span(arguments)
        query = text_argument(arguments, "query") or ""
        answer = await self._ask("calendar", start=start, end=end, query=query[:NAME_MAX_CHARS], limit=MAX_EVENTS)
        events = answer.events[:MAX_EVENTS]
        total = max(answer.total, len(events))
        result: dict[str, Any] = {"events": [_filled(one) for one in events]}
        if not events:
            result["note"] = NO_EVENTS
        elif total > len(events):
            result["note"] = MORE_EVENTS.format(total, len(events))
        return json.dumps(result, ensure_ascii=False)

    def tools(self) -> list[Tool]:
        return [
            Tool(
                ToolSpec(
                    CONTACTS,
                    "사용자 폰의 연락처에서 사람을 찾아 이름, 별명, 회사, 직함, 전화번호, 이메일을 읽는다. '김대리 번호 뭐야' 처럼 아는 "
                    "사람의 번호나 메일 주소를 묻거나, 누구에게 보낼 주소가 필요하거나, 어떤 번호가 누구인지 물을 때 부른다. 가게나 "
                    "병원의 번호는 웹에서 찾는다. 읽기만 하고 고치거나 전화하거나 문자를 보내지 못한다. 문자를 써 달라고 하면 글만 써 "
                    "주고 사용자가 보내며, 번호가 필요한 말이 아니면 이 툴은 부르지 않는다.",
                    {
                        "type": "object",
                        "properties": {
                            "names": {
                                "type": "array",
                                "minItems": 1,
                                "maxItems": MAX_NAMES,
                                "items": {"type": "string"},
                                "description": "찾을 이름, 호칭, 회사, 전화번호, 메일 주소. 하나라도 맞으면 찾는다. 가족처럼 저장한 이름이 여러 "
                                "가지일 수 있으면 함께 적는다(엄마면 엄마, 어머니, 맘). '김대리' 는 그대로 적으면 이름이 김철수이고 "
                                "직함이 대리인 사람도 찾는다",
                            }
                        },
                        "required": ["names"],
                    },
                ),
                s.RiskLevel.LOW,
                self.contacts,
                title="폰 연락처 찾기",
                # 이름과 회사는 받은 명함이나 남이 보낸 것을 그대로 저장한 글일 수 있다.
                returns_untrusted=True,
                private=True,
            ),
            Tool(
                ToolSpec(
                    CALENDAR,
                    _CALENDAR + ONLY_WHEN_NEEDED,
                    {
                        "type": "object",
                        "properties": {
                            "start": {"type": "string", "description": "2027-01-18 또는 2027-01-18T10:00"},
                            "end": {"type": "string", "description": "날짜만 적으면 그날 끝까지"},
                            "query": {"type": "string", "description": "제목, 장소, 설명에서 찾을 낱말"},
                        },
                    },
                ),
                s.RiskLevel.LOW,
                self.calendar,
                title="폰 캘린더 보기",
                # 초대받은 일정의 제목과 설명은 다른 사람이 쓴 글이다.
                returns_untrusted=True,
                private=True,
            ),
        ]


def _filled(found: s.PhoneContact | s.PhoneEvent) -> dict[str, Any]:
    """비어 있는 칸은 모델에 보이지 않는다."""
    return found.model_dump(exclude_defaults=True)
