"""스케줄러 LLM 툴: create_schedule / list_schedules / update_schedule / disable_schedule.

모델이 "매일 아침 9시에 날씨 알려줘" 같은 요청을 스케줄로 남길 수 있게 한다.
`create_schedule` 은 MEDIUM 위험도다. 모델이 읽은 웹페이지 같은 외부 글에 속아 사용자 모르게
반복 스케줄을 만들면 대화가 끝난 뒤에도 계속 실행되고 비용이 나가므로, #21 승인 게이트를 거쳐
사용자 승인을 받은 뒤에만 실행된다. `list_schedules` 는 읽기 전용이라 LOW 로 승인 없이 실행된다.
interval 은 REST API 와 같은 최소 간격(schemas.MIN_INTERVAL_SECONDS) 이상만 허용해 폭주를 막는다.
"""
from __future__ import annotations

import json
from collections.abc import Collection
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from .. import schemas as s
from ..router import ToolSpec
from ..scheduler import merge_schedule_update
from ..store import ScheduleNotFound, Store
from .registry import Line, Plain, Tool, ToolError, as_shown, one_line

# 사용자가 부탁한 때. "2분 뒤" 는 모델이 답하거나 사용자가 승인한 때가 아니라 여기서부터 센다.
asked_at: ContextVar[datetime | None] = ContextVar("asked_at", default=None)
SEOUL = ZoneInfo("Asia/Seoul")
MAX_AFTER_MINUTES = 366 * 24 * 60
TOOL_MIN_INTERVAL_SECONDS = s.MIN_INTERVAL_SECONDS
LIST_LIMIT = 50
FIELDS = {
    "title": {"type": "string", "description": "스케줄 이름 (짧게)"},
    "prompt": {
        "type": "string",
        "description": (
            "실행할 때 에이전트에게 보낼 지시. 메일이나 웹처럼 툴로 알아볼 수 있는 일이면 사용자에게 확인하라고 알리지 "
            "말고, 그때 찾아보고 결과를 알리라고 적는다. 메일은 보낸 사람 하나로 좁히지 말고 물건 이름이나 송장번호로도 "
            "찾으라고 적는다(택배의 도착 안내는 판 곳이 아니라 택배사가 보내기도 한다). 약 먹을 시간처럼 알아볼 것이 없으면 "
            "알릴 말만 적는다"
        ),
    },
    "schedule_type": {
        "type": "string",
        "enum": [kind.value for kind in s.ScheduleType],
    },
    "run_at": {
        "type": "string",
        "description": "once: 실행할 ISO 8601 시각 (예: 2026-12-27T09:00:00+09:00)",
    },
    "after_minutes": {
        "type": "number",
        "description": (
            "once: '2분 뒤', '1시간 반 뒤'처럼 지금부터 센 시간이면 run_at 대신 몇 분 뒤인지만 적는다"
            "(1시간 반이면 90). 시각은 서버가 계산한다"
        ),
    },
    "interval_seconds": {
        "type": "integer",
        "description": "interval: 반복 간격(초, 60 이상)",
    },
    "daily_time": {
        "type": "string",
        "description": "daily·weekly·monthly: 실행할 HH:MM (예: 09:00)",
    },
    "weekdays": {
        "type": "array",
        "items": {"type": "integer", "minimum": 0, "maximum": 6},
        "description": s.WEEKDAYS_HELP,
    },
    "month_day": {"type": "integer", "description": s.MONTH_DAY_HELP},
    "timezone": {
        "type": "string",
        "description": "IANA 시간대 이름. 기본값 Asia/Seoul",
    },
    "silent_if_unchanged": {
        "type": "boolean",
        "description": (
            "true 면 지난 결과와 같을 때 알리지 않는다. condition 과 함께 쓰면 "
            "조건이 계속 맞는 동안 처음 한 번만 알린다"
        ),
    },
    "condition": {
        "type": "string",
        "description": (
            "알릴 조건. 실행할 때 참인지 거짓인지 확인할 수 있게 구체적으로 적는다 "
            "(예: 서울에 오늘 비 예보가 있다)"
        ),
    },
    "stop_when_met": {
        "type": "boolean",
        "description": (
            "조건이 맞아 한 번 알리면 스케줄을 끈다. '내려가면 알려줘'처럼 한 번만 "
            "알리면 되는 부탁은 true, '비 오는 날마다'처럼 계속 필요한 부탁은 false"
        ),
    },
}

DAY_NAMES = "월화수목금토일"
UNKNOWN_ID = "없는 스케줄입니다. list_schedules 로 id 를 확인하세요"
CHANGED_MEANWHILE = "승인을 기다리는 동안 스케줄이 바뀌어 하지 않았습니다. list_schedules 로 확인하고 다시 요청하세요"
OTHER_TITLE = "current_title 이 지금 스케줄 이름과 다릅니다. list_schedules 로 확인하세요"
CURRENT_TITLE = {
    "type": "string",
    "description": "바꾸거나 끌 스케줄의 지금 이름. 승인 카드에서 사용자가 본다",
}

# "알려 줘"라는 부탁을 예약된 시각에 다시 읽으면 모델이 또 예약하려고 승인을 청하고, 알림은 가지 않는다.
SCHEDULING_TOOLS = ("create_schedule", "update_schedule")


def due_now(prompt: str, *, manual: bool = False) -> str:
    """스케줄의 부탁 앞에 지금 할 일임을 적는다. manual 은 사용자가 "지금 실행"을 누른 것이다."""
    if manual:
        why = (
            "[지금 실행] 사용자가 예약해 둔 아래 부탁을 지금 해 보라고 직접 눌렀다. 예약은 그대로 남아 있으므로 다시 "
            "예약하지 않는다."
        )
    else:
        why = (
            "[예약 실행] 예약해 둔 시각이 되어 아래 부탁을 지금 한다. 사용자는 이 자리에 없다. 시각은 이미 됐으므로 다시 "
            "예약하지 않는다."
        )
    return (
        f"{why} 네 답이 그대로 폰 알림으로 간다. 무엇을 알려 달라는 부탁이면 그 내용을 바로 답으로 쓴다. 무엇을 "
        "하라는 부탁이면 하고 나서 결과를 쓰고, 못 했으면 못 했다고 쓴다. 알림을 보냈다거나 보내겠다고 쓰지 말고 알릴 "
        f"내용만 쓴다.\n\n{prompt}"
    )


REPORT_CONDITION = "report_condition"
CONDITION_REPLIES = {
    "met": "사용자에게 알립니다. 알릴 내용만 짧게 답하세요.",
    "not_met": "사용자에게 알리지 않습니다. 확인한 값을 한 문장으로 적고 끝내세요.",
    "unknown": "확인하지 못했다고 기록합니다. 이유를 한 문장으로 적고 끝내세요.",
}


@dataclass
class ConditionCheck:
    """스케줄 실행 한 번에서 조건이 맞는지 모델이 알려 온 결과. met 이 None 이면 확인하지 못한 것이다."""

    condition: str
    met: bool | None = None

    def instructions(self, prompt: str) -> str:
        return (
            f"{prompt}\n\n[조건부 알림] 아래 조건이 지금 맞을 때만 사용자에게 알린다.\n"
            f"조건: {self.condition}\n"
            "먼저 필요한 사실을 찾아 확인하고 report_condition 을 호출한 다음 답한다. "
            "짐작으로 정하지 말고, 확인할 수 없으면 unknown 으로 알린다."
        )

    async def report(self, arguments: dict[str, Any]) -> str:
        status = arguments.get("status")
        if status not in CONDITION_REPLIES:
            raise ToolError("status 는 met, not_met, unknown 중 하나여야 합니다")
        self.met = {"met": True, "not_met": False}.get(status)
        return CONDITION_REPLIES[status]

    def recall(self, reply: str) -> None:
        """서버가 꺼지기 전에 알려 온 결과를, 그때 report 가 돌려준 글에서 되살린다."""
        self.met = {CONDITION_REPLIES["met"]: True, CONDITION_REPLIES["not_met"]: False}.get(reply)

    def tool(self) -> Tool:
        return Tool(
            spec=ToolSpec(
                name=REPORT_CONDITION,
                description=(
                    "조건부 알림의 조건이 지금 맞는지 확인한 결과를 알린다. "
                    "met 이면 사용자에게 알리고 not_met 이면 알리지 않는다."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "status": {"type": "string", "enum": list(CONDITION_REPLIES)},
                    },
                    "required": ["status"],
                },
            ),
            risk=s.RiskLevel.LOW,
            handler=self.report,
            title="조건 확인",
        )


def _validation_message(exc: ValidationError) -> str:
    for error in exc.errors():
        message = str(error.get("msg", "인자가 올바르지 않습니다"))
        return message.removeprefix("Value error, ")
    return "인자가 올바르지 않습니다"


def _when(arguments: dict[str, Any]) -> str:
    """승인 카드에 보일 실행 시각. 값이 이상하면 있는 그대로 적는다."""
    at = arguments.get("daily_time") or ""
    days = arguments.get("weekdays")
    if isinstance(days, list) and days:
        names = [DAY_NAMES[d] if type(d) is int and 0 <= d <= 6 else str(d) for d in days]
        return f"매주 {'·'.join(names)}요일 {at}".strip()
    if arguments.get("month_day") is not None:
        return f"매월 {arguments['month_day']}일 {at}".strip()
    if at:
        return f"매일 {at}" if arguments.get("schedule_type") == "daily" else str(at)
    seconds = arguments.get("interval_seconds")
    if type(seconds) is int:
        hours, minutes = divmod(seconds // 60, 60)
        spoken = " ".join([f"{hours}시간"] * bool(hours) + [f"{minutes}분"] * bool(minutes))
        return f"{spoken or f'{seconds}초'}마다"
    try:
        run_at = datetime.fromisoformat(str(arguments.get("run_at")))
    except ValueError:
        return str(arguments.get("run_at") or "")
    return f"{run_at.month}월 {run_at.day}일({DAY_NAMES[run_at.weekday()]}) {run_at:%H:%M}"


def _counted(arguments: dict[str, Any]) -> dict[str, Any]:
    """after_minutes 를 run_at 으로 바꾼다. 늦게 승인해 이미 지났으면 바로 알린다."""
    if arguments.get("after_minutes") is None:
        return arguments
    minutes = arguments["after_minutes"]
    if type(minutes) not in (int, float) or not 0 < minutes <= MAX_AFTER_MINUTES:
        raise ToolError(f"after_minutes 는 0보다 크고 {MAX_AFTER_MINUTES} 이하인 숫자여야 합니다")
    now = datetime.now(UTC)
    run_at = max((asked_at.get() or now) + timedelta(minutes=minutes), now + timedelta(seconds=1))
    rest = {name: value for name, value in arguments.items() if name != "after_minutes"}
    return {**rest, "run_at": run_at.astimezone(SEOUL).isoformat()}


def _describe_new(arguments: dict[str, Any]) -> str:
    when = _when(_counted(arguments))
    return " · ".join(filter(None, ["스케줄 만들기", when, str(arguments.get("title"))]))


def _describe_change(arguments: dict[str, Any]) -> str:
    switched = {True: "켜기", False: "끄기"}.get(arguments.get("enabled"))
    parts = ["스케줄 바꾸기", str(arguments.get("current_title")), _when(_counted(arguments)), switched]
    return " · ".join(filter(None, parts))


# 카드의 '언제' 에 들어가는 인자
TIMING = (*s.SCHEDULE_TIMING_NAMES, "schedule_type", "after_minutes", "timezone")


def _runs_at(schedule: s.ScheduleCreate | s.Schedule) -> str:
    """실행하는 때를 그 스케줄의 시간대로 적는다."""
    given = schedule.model_dump(mode="json", include={"schedule_type", *s.SCHEDULE_TIMING_NAMES})
    year = ""
    if schedule.run_at is not None:
        run_at = schedule.run_at.astimezone(ZoneInfo(schedule.timezone))
        given["run_at"] = run_at.isoformat()
        # 올해라고 빼면, 해가 바뀐 뒤 승인했을 때 카드와 다른 때로 보인다 (as_shown).
        year = f"{run_at.year}년 "
    elsewhere = schedule.timezone != SEOUL.key and schedule.interval_seconds is None
    return f"{year}{_when(given)}" + (f" ({schedule.timezone} 시각)" if elsewhere else "")


def _plain_fields(
    schedule: s.ScheduleCreate | s.Schedule, arguments: Collection[str], minutes: float | None = None
) -> list[Line]:
    """저장할 스케줄에서, 이번에 적은 인자(arguments)가 정한 것을 적는다."""
    lines = []
    if any(name in arguments for name in TIMING):
        counted = f" (부탁한 때부터 {minutes:g}분 뒤)" if minutes is not None else ""
        lines.append(Line("언제", _runs_at(schedule) + counted, TIMING))
    if "timezone" in arguments:
        lines.append(Line("시간대", schedule.timezone, aside=True))
    if "condition" in arguments:
        lines.append(Line("조건", schedule.condition or "없음", ("condition",)))
    if "silent_if_unchanged" in arguments:
        same = "조건이 계속 맞는 동안은" if schedule.condition else "지난번과 결과가 같으면"
        text = f"{same} 다시 알리지 않음" if schedule.silent_if_unchanged else "같은 결과라도 매번 알림"
        lines.append(Line("되풀이", text, ("silent_if_unchanged",)))
    if "stop_when_met" in arguments:
        text = "한 번 알리면 꺼짐" if schedule.stop_when_met else "한 번 알린 뒤에도 꺼지지 않음"
        lines.append(Line("끝", text, ("stop_when_met",)))
    if "prompt" in arguments:
        lines.append(Line("할 일", schedule.prompt, ("prompt",), long=True))
    return lines


def _plain_target(arguments: dict[str, Any]) -> tuple[Line, ...]:
    return (
        Line("이름", one_line(str(arguments.get("current_title"))), ("current_title",)),
        Line("스케줄 ID", str(arguments.get("schedule_id")), ("schedule_id",), aside=True),
    )


def _told(schedule: s.ScheduleCreate | s.Schedule) -> str:
    return "조건이 맞을 때만 알림이 옴" if schedule.condition else "정한 때 알림이 옴"


def build_schedule_tools(store: Store) -> list[Tool]:
    async def planned(arguments: dict[str, Any]) -> tuple[s.Schedule, dict[str, Any]]:
        try:
            current = await store.get_schedule(str(arguments.get("schedule_id")))
        except ScheduleNotFound:
            raise ToolError(UNKNOWN_ID) from None
        if arguments.get("current_title") != current.title:
            raise ToolError(OTHER_TITLE)
        arguments = _counted(arguments)
        try:
            patch = s.ScheduleUpdate.model_validate(
                {name: arguments[name] for name in ("enabled", *FIELDS) if name in arguments}
            )
            now = datetime.now(UTC)
            changes = merge_schedule_update(current, patch, now)
        except ValidationError as exc:
            raise ToolError(_validation_message(exc)) from None
        if not changes:
            raise ToolError("바꿀 내용이 없습니다. 이미 그렇게 되어 있습니다")
        updated = current.model_copy(update=changes)
        if updated.enabled and updated.next_run_at is not None and updated.next_run_at <= now:
            # 지난 시각을 그대로 두고 다시 켜면 바로 실행된다.
            raise ToolError("run_at 은 현재보다 미래 시각이어야 합니다")
        return current, changes

    async def check_update(arguments: dict[str, Any]) -> None:
        await planned(arguments)

    def plain_change(
        arguments: dict[str, Any], current: s.Schedule, changes: dict[str, Any]
    ) -> Plain:
        updated = current.model_copy(update=changes)
        lines = [*_plain_target(arguments)]
        if "title" in arguments:
            lines.append(Line("새 이름", one_line(updated.title), ("title",)))
        if "enabled" in arguments:
            lines.append(Line("상태", "켬" if updated.enabled else "끔", ("enabled",)))
        lines += _plain_fields(updated, arguments, arguments.get("after_minutes"))
        if updated.enabled:
            effect = _told(updated)
        else:
            effect = "더는 알림이 오지 않음" if current.enabled else "꺼져 있어 알림이 오지 않음"
        return Plain((effect,), tuple(lines))

    async def plain_update(arguments: dict[str, Any]) -> Plain:
        return plain_change(arguments, *await planned(arguments))

    async def update_schedule(arguments: dict[str, Any]) -> str:
        current, changes = await planned(arguments)
        # '2분 뒤' 를 늦게 승인하면 바로 알린다. 카드에 적은 때와 다른 것이 맞다.
        counted = arguments.get("after_minutes") is not None
        if not counted and not as_shown(plain_change(arguments, current, changes)):
            raise ToolError(CHANGED_MEANWHILE)
        record = await store.update_schedule(current.id, **changes)
        return json.dumps(record.model_dump(mode="json"), ensure_ascii=False)

    def new_schedule(arguments: dict[str, Any]) -> s.ScheduleCreate:
        arguments = _counted(arguments)
        raw_interval = arguments.get("interval_seconds")
        if (
            arguments.get("schedule_type") == s.ScheduleType.INTERVAL.value
            and isinstance(raw_interval, int)
            and not isinstance(raw_interval, bool)
            and raw_interval < TOOL_MIN_INTERVAL_SECONDS
        ):
            raise ToolError(
                f"interval_seconds 는 {TOOL_MIN_INTERVAL_SECONDS} 이상이어야 합니다 "
                "(너무 잦은 반복은 만들 수 없습니다)"
            )
        try:
            body = s.ScheduleCreate.model_validate(arguments)
        except ValidationError as exc:
            raise ToolError(_validation_message(exc)) from None
        if (
            body.schedule_type is s.ScheduleType.ONCE
            and body.run_at is not None
            and body.run_at <= datetime.now(UTC)
        ):
            raise ToolError("run_at 은 현재보다 미래 시각이어야 합니다")
        return body

    async def check_new(arguments: dict[str, Any]) -> None:
        new_schedule(arguments)

    def plain_new(arguments: dict[str, Any]) -> Plain:
        body = new_schedule(arguments)
        name = Line("이름", one_line(body.title), ("title",))
        lines = _plain_fields(body, arguments, arguments.get("after_minutes"))
        return Plain((_told(body), "언제든 끌 수 있음"), (name, *lines))

    async def create_schedule(arguments: dict[str, Any]) -> str:
        body = new_schedule(arguments)
        record = await store.create_schedule(
            title=body.title,
            prompt=body.prompt,
            schedule_type=body.schedule_type,
            run_at=body.run_at,
            interval_seconds=body.interval_seconds,
            daily_time=body.daily_time,
            weekdays=body.weekdays,
            month_day=body.month_day,
            timezone=body.timezone,
            enabled=body.enabled,
            silent_if_unchanged=body.silent_if_unchanged,
            condition=body.condition,
            stop_when_met=body.stop_when_met,
        )
        return json.dumps(record.model_dump(mode="json"), ensure_ascii=False)

    async def list_schedules(_arguments: dict[str, Any]) -> str:
        records = (await store.list_schedules())[:LIST_LIMIT]
        return json.dumps(
            {"items": [record.model_dump(mode="json") for record in records]},
            ensure_ascii=False,
        )

    async def check_disable(arguments: dict[str, Any]) -> None:
        try:
            current = await store.get_schedule(str(arguments.get("schedule_id")))
        except ScheduleNotFound:
            raise ToolError(UNKNOWN_ID) from None
        if arguments.get("current_title") != current.title:
            raise ToolError(OTHER_TITLE)

    async def disable_schedule(arguments: dict[str, Any]) -> str:
        schedule_id = arguments.get("schedule_id")
        if not isinstance(schedule_id, str):
            raise ToolError("schedule_id 가 필요합니다. list_schedules 로 확인하세요")
        try:
            record = await store.update_schedule(schedule_id, enabled=False, next_run_at=None)
        except ScheduleNotFound:
            raise ToolError(UNKNOWN_ID) from None
        return f"스케줄 '{record.title}' 을 껐습니다"

    return [
        Tool(
            spec=ToolSpec(
                name="create_schedule",
                description=(
                    "스케줄을 만들어 예약 시각이 되면 서버가 prompt 를 사용자 메시지로 보내 "
                    "에이전트를 실행하게 한다. schedule_type 은 once(한 번, run_at 이나 after_minutes), "
                    "interval(N초마다, interval_seconds), daily(매일, daily_time), "
                    "weekly(매주·평일·주말, daily_time 과 weekdays), monthly(매월, daily_time 과 month_day) 중 "
                    f"하나. interval 은 최소 {TOOL_MIN_INTERVAL_SECONDS}초 이상. timezone 기본값은 "
                    "Asia/Seoul. '비 오면 알려줘', '1400원 아래로 내려가면 알려줘'처럼 조건이 있는 부탁은 "
                    "condition 에 조건을 적는다. 그러면 실행할 때마다 조건을 확인해 맞을 때만 알린다. "
                    "실행이 생성된 스케줄의 id·종류·next_run_at 을 돌려준다."
                ),
                parameters={
                    "type": "object",
                    "properties": FIELDS,
                    "required": ["title", "prompt", "schedule_type"],
                },
            ),
            risk=s.RiskLevel.MEDIUM,
            handler=create_schedule,
            check=check_new,
            title="스케줄 만들기",
            describe=_describe_new,
            plain=plain_new,
        ),
        Tool(
            spec=ToolSpec(
                name="list_schedules",
                description=(
                    "등록된 스케줄 목록을 돌려준다. 각 항목에 id, title, 종류, 다음 실행 시각"
                    "(next_run_at), 최근 실행 시각·상태·결과(last_run_at·last_status·last_result), "
                    "enabled 가 들어 있다."
                ),
                parameters={"type": "object", "properties": {}},
            ),
            risk=s.RiskLevel.LOW,
            handler=list_schedules,
            title="스케줄 목록 보기",
        ),
        Tool(
            spec=ToolSpec(
                name="update_schedule",
                description=(
                    "이미 있는 스케줄의 시각이나 내용을 바꾸거나 껐던 스케줄을 다시 켠다(enabled=true). "
                    "새로 만들지 말고 이 툴로 고친다. 바꿀 값만 보낸다. id 는 list_schedules 로 확인한다. "
                    "prompt 는 통째로 바뀌므로 지금 내용에서 고칠 곳만 고쳐 전부 보낸다. "
                    "알림을 만든 뒤 사용자가 '네가 확인해 줘', '메일 보고 알려 줘' 라고 하면, 지금 찾아보는 데서 그치지 말고 "
                    "그 스케줄의 prompt 도 그때 네가 찾아보고 결과를 알리는 일로 바꾼다. "
                    "조건을 없애려면 condition 에 null 을 보낸다."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "schedule_id": {"type": "string"},
                        "current_title": CURRENT_TITLE,
                        "enabled": {"type": "boolean"},
                        **FIELDS,
                    },
                    "required": ["schedule_id", "current_title"],
                },
            ),
            risk=s.RiskLevel.MEDIUM,
            handler=update_schedule,
            check=check_update,
            title="스케줄 바꾸기",
            describe=_describe_change,
            plain=plain_update,
        ),
        Tool(
            spec=ToolSpec(
                name="disable_schedule",
                description=(
                    "스케줄을 꺼서 더 이상 실행되지 않게 한다. id 는 list_schedules 로 확인한다. "
                    "이미 시작한 실행은 멈추지 않는다."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "schedule_id": {"type": "string"},
                        "current_title": CURRENT_TITLE,
                    },
                    "required": ["schedule_id", "current_title"],
                },
            ),
            risk=s.RiskLevel.LOW,
            handler=disable_schedule,
            check=check_disable,
            describe=lambda arguments: f"스케줄 끄기 · {arguments.get('current_title')}",
            plain=lambda arguments: Plain(
                ("더는 알림이 오지 않음", "다시 켤 수 있음"), _plain_target(arguments)
            ),
            title="스케줄 끄기",
            changes=True,
            confirm_after_untrusted=True,
            # schedule_id 는 check 가 이름과 맞춰 본다.
            from_user=("current_title",),
            asked_with=r"꺼(?!내)|끄|그만|중지|중단|취소|멈춰|멈추|해제",
        ),
    ]
