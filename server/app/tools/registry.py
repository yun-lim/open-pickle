"""툴 레지스트리. 여기에 등록한 툴만 실행할 수 있고, 위험도는 모델이 아니라 여기서 정한다."""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..router import ToolSpec
from ..schemas import RiskLevel


class ToolError(Exception):
    """모델에게 그대로 알려도 되는 툴 실패."""


@dataclass(frozen=True)
class Tool:
    spec: ToolSpec
    risk: RiskLevel
    handler: Callable[[dict[str, Any]], Awaitable[str]]


class ToolRegistry:
    def __init__(self, tools: list[Tool]) -> None:
        self._tools = {tool.spec.name: tool for tool in tools}

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def register(self, tool: Tool) -> None:
        """툴 하나를 추가한다 (같은 이름이면 대체)."""
        self._tools[tool.spec.name] = tool

    def extend(self, tools: Iterable[Tool]) -> None:
        for tool in tools:
            self.register(tool)

    @property
    def specs(self) -> list[ToolSpec]:
        return [tool.spec for tool in self._tools.values()]


async def _current_time(arguments: dict[str, Any]) -> str:
    name = arguments.get("timezone", "Asia/Seoul")
    try:
        zone = ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, TypeError, OSError):
        raise ToolError("알 수 없는 시간대입니다. Asia/Seoul 같은 IANA 이름을 쓰세요") from None
    return datetime.now(UTC).astimezone(zone).strftime("%Y-%m-%d %H:%M:%S %Z (%A)")


def build_default_registry() -> ToolRegistry:
    return ToolRegistry(
        [
            Tool(
                spec=ToolSpec(
                    name="get_current_time",
                    description="지정한 시간대의 현재 날짜, 시각, 요일을 알려준다.",
                    parameters={
                        "type": "object",
                        "properties": {
                            "timezone": {
                                "type": "string",
                                "description": "IANA 시간대 이름. 기본값은 Asia/Seoul",
                            }
                        },
                    },
                ),
                risk=RiskLevel.LOW,
                handler=_current_time,
            )
        ]
    )
