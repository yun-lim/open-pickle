"""맥헙 LLM 툴: machub_run / machub_status / machub_stop.

맥헙은 사용자의 맥에서 앱과 파일을 다루는 다른 비서다. 되돌릴 수 없는 일은 맥헙이 폰에 따로 승인을
묻고 그 승인은 폰의 키로만 할 수 있으므로, 여기서 한 번 더 묻지 않는다. 외부 글에 속아 맡긴 일일 수도
있지만, 맥헙은 이 서버가 맡긴 일을 사용자의 말로 치지 않고 처음부터 외부 글을 읽은 상태로 다룬다.
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Any

from ..machub.link import MacHub
from ..machub.runs import INSTRUCTION_MAX_CHARS
from ..router import ToolSpec
from ..schemas import RiskLevel
from .registry import Tool, ToolError

APPROVAL_TITLE_CHARS = 200

# 지금 실행 중인 채팅의 (대화 id, 태스크 id). 늦게 온 답을 같은 대화에 남길 때 쓴다.
machub_chat: ContextVar[tuple[str, str] | None] = ContextVar("machub_chat", default=None)


def _instruction(arguments: dict[str, Any]) -> str:
    text = arguments.get("instruction")
    if not isinstance(text, str) or not text.strip():
        raise ToolError("instruction 에 맥헙에 시킬 일을 적어야 합니다")
    text = text.strip()
    if len(text) > INSTRUCTION_MAX_CHARS:
        raise ToolError(f"instruction 은 {INSTRUCTION_MAX_CHARS}자 이하여야 합니다")
    try:
        text.encode()
    except UnicodeEncodeError:
        raise ToolError("instruction 에 쓸 수 없는 글자가 있습니다") from None
    return text


def build_machub_tools(machub: MacHub) -> list[Tool]:
    async def check_run(arguments: dict[str, Any]) -> None:
        _instruction(arguments)
        await machub.require_link()

    async def run(arguments: dict[str, Any]) -> str:
        chat = machub_chat.get()
        if chat is None:
            raise ToolError("대화 안에서만 맥헙에 일을 맡길 수 있습니다")
        return await machub.run(_instruction(arguments), conversation_id=chat[0], task_id=chat[1])

    async def show_status(_arguments: dict[str, Any]) -> str:
        return await machub.summary()

    async def stop(_arguments: dict[str, Any]) -> str:
        return await machub.stop()

    empty = {"type": "object", "properties": {}}
    return [
        Tool(
            ToolSpec(
                "machub_run",
                "사용자의 맥에서 일하는 비서 '맥헙'에 일을 맡긴다. 맥의 앱, 파일, 캘린더, 메시지처럼 "
                "맥에서 해야 하는 일에 쓴다. 되돌릴 수 없는 일은 맥헙이 폰에 따로 승인을 묻는다. "
                "'하는 중' 이라는 결과가 오면 나중에 답이 대화에 올라오므로 같은 일을 다시 맡기지 않는다.",
                {
                    "type": "object",
                    "properties": {
                        "instruction": {
                            "type": "string",
                            "description": "맥헙이 이것만 읽고 할 수 있게 쓴 지시. 대화의 앞뒤 내용은 전달되지 않는다",
                        }
                    },
                    "required": ["instruction"],
                },
            ),
            RiskLevel.LOW,
            run,
            title="맥헙에 일 맡기기",
            returns_untrusted=True,
            check=check_run,
            describe=lambda arguments: "맥헙에 맡기기: "
            + str(arguments.get("instruction"))[:APPROVAL_TITLE_CHARS],
        ),
        Tool(
            ToolSpec(
                "machub_status",
                "맥헙이 연결되어 있는지, 맡긴 일이 어떻게 되고 있는지 알려준다.",
                empty,
            ),
            RiskLevel.LOW,
            show_status,
            title="맥헙 상태 보기",
            returns_untrusted=True,
        ),
        Tool(
            ToolSpec(
                "machub_stop",
                "맥헙이 지금 하는 일을 모두 멈춘다. 사용자가 멈추라고 할 때 쓴다.",
                empty,
            ),
            RiskLevel.LOW,
            stop,
            title="맥헙 멈추기",
        ),
    ]
