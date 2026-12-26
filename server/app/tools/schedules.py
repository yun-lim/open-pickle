"""스케줄러 LLM 툴: create_schedule / list_schedules.

모델이 "매일 아침 9시에 날씨 알려줘" 같은 요청을 스케줄로 남길 수 있게 한다.
두 툴 모두 LOW 위험도(되돌리기 쉬운 사용자 공간의 변경)라 현재 에이전트 루프에서 승인 없이
실행된다. 대신 모델이 만드는 interval 은 최소 60초로 제한해 폭주를 막는다.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from .. import schemas as s
from ..router import ToolSpec
from ..store import Store
from .registry import Tool, ToolError

TOOL_MIN_INTERVAL_SECONDS = 60
LIST_LIMIT = 50


def _validation_message(exc: ValidationError) -> str:
    for error in exc.errors():
        message = str(error.get("msg", "인자가 올바르지 않습니다"))
        return message.removeprefix("Value error, ")
    return "인자가 올바르지 않습니다"


def build_schedule_tools(store: Store) -> list[Tool]:
    async def create_schedule(arguments: dict[str, Any]) -> str:
        try:
            body = s.ScheduleCreate.model_validate(arguments)
        except ValidationError as exc:
            raise ToolError(_validation_message(exc)) from None
        if (
            body.schedule_type is s.ScheduleType.INTERVAL
            and body.interval_seconds is not None
            and body.interval_seconds < TOOL_MIN_INTERVAL_SECONDS
        ):
            raise ToolError(
                f"interval_seconds 는 {TOOL_MIN_INTERVAL_SECONDS} 이상이어야 합니다 "
                "(너무 잦은 반복은 만들 수 없습니다)"
            )
        if (
            body.schedule_type is s.ScheduleType.ONCE
            and body.run_at is not None
            and body.run_at <= datetime.now(UTC)
        ):
            raise ToolError("run_at 은 현재보다 미래 시각이어야 합니다")
        record = await store.create_schedule(
            title=body.title,
            prompt=body.prompt,
            schedule_type=body.schedule_type,
            run_at=body.run_at,
            interval_seconds=body.interval_seconds,
            daily_time=body.daily_time,
            timezone=body.timezone,
            enabled=body.enabled,
            silent_if_unchanged=body.silent_if_unchanged,
        )
        return json.dumps(record.model_dump(mode="json"), ensure_ascii=False)

    async def list_schedules(_arguments: dict[str, Any]) -> str:
        records = (await store.list_schedules())[:LIST_LIMIT]
        return json.dumps(
            {"items": [record.model_dump(mode="json") for record in records]},
            ensure_ascii=False,
        )

    return [
        Tool(
            spec=ToolSpec(
                name="create_schedule",
                description=(
                    "스케줄을 만들어 예약 시각이 되면 서버가 prompt 를 사용자 메시지로 보내 "
                    "에이전트를 실행하게 한다. schedule_type 은 once(특정 시각 1회, run_at), "
                    "interval(N초마다, interval_seconds), daily(매일 HH:MM, daily_time) 중 "
                    f"하나. interval 은 최소 {TOOL_MIN_INTERVAL_SECONDS}초 이상. timezone 기본값은 "
                    "Asia/Seoul. silent_if_unchanged 가 true 면 지난 실행과 결과가 같을 때 알리지 "
                    "않는다. 실행이 생성된 스케줄의 id·종류·next_run_at 을 돌려준다."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "스케줄 이름 (짧게)"},
                        "prompt": {
                            "type": "string",
                            "description": "실행할 때 에이전트에게 보낼 지시",
                        },
                        "schedule_type": {
                            "type": "string",
                            "enum": ["once", "interval", "daily"],
                        },
                        "run_at": {
                            "type": "string",
                            "description": "once: 실행할 ISO 8601 시각 (예: 2026-12-27T09:00:00+09:00)",
                        },
                        "interval_seconds": {
                            "type": "integer",
                            "description": "interval: 반복 간격(초, 60 이상)",
                        },
                        "daily_time": {
                            "type": "string",
                            "description": "daily: 매일 실행할 HH:MM (예: 09:00)",
                        },
                        "timezone": {
                            "type": "string",
                            "description": "IANA 시간대 이름. 기본값 Asia/Seoul",
                        },
                        "silent_if_unchanged": {
                            "type": "boolean",
                            "description": "true 면 지난 결과와 같을 때 알리지 않는다",
                        },
                    },
                    "required": ["title", "prompt", "schedule_type"],
                },
            ),
            risk=s.RiskLevel.LOW,
            handler=create_schedule,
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
        ),
    ]
