"""승인 게이트: 위험도 판단, 승인된 작업의 1회 실행, 실행 확인 문구.

실행할 인자는 모델이 다시 보낸 값이 아니라 승인 기록에 저장된 값이다. 그래서 승인 뒤에
수신자나 금액이 바뀔 수 없고, 다른 인자가 필요하면 새 승인을 받아야 한다.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterable
from contextlib import suppress
from typing import Any

from .schemas import RiskLevel
from .store import Store
from .tools.registry import Tool, ToolError, ToolOutcome

logger = logging.getLogger("open_pickle.approvals")

RISK_ORDER = (RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH)


class ApprovalDenied(Exception):
    """사용자가 거절했거나 시간이 지났다. 메시지는 그 이유다. 없어도 답할 수 있는 툴이 아니면 태스크는 이미 canceled 다."""


class OutcomeUnknown(Exception):
    """실행을 시작했지만 결과를 모른다. 중복 실행을 막기 위해 다시 실행하지 않는다."""

    def __init__(self, tool_name: str) -> None:
        super().__init__(
            f"승인된 작업({tool_name})의 결과를 확인하지 못했습니다(미확인). "
            "이미 실행됐을 수 있어 다시 실행하지 않습니다. 직접 확인해 주세요"
        )


def assess_risk(tool: Tool, arguments: dict[str, Any]) -> RiskLevel:
    """툴에 선언된 위험도가 하한이다. 인자 검사는 올리기만 하고, 검사에 실패하면 high 로 본다."""
    if tool.assess is None:
        return tool.risk
    try:
        return raise_risk(tool.risk, tool.assess(arguments))
    except Exception:
        logger.exception("risk assessment failed: %s", tool.spec.name)
        return RiskLevel.HIGH


def raise_risk(risk: RiskLevel, floor: RiskLevel) -> RiskLevel:
    return max(risk, floor, key=RISK_ORDER.index)


def needs_approval(risk: RiskLevel, auto_approve_max_risk: RiskLevel) -> bool:
    return RISK_ORDER.index(risk) > RISK_ORDER.index(auto_approve_max_risk)


async def execute_approved(
    store: Store, approval_id: str, tool: Tool, timeout: float
) -> ToolOutcome:
    """승인 하나를 최대 한 번 실행한다. 시작 기록을 남긴 쪽만 실행할 수 있다."""
    approval = await store.start_execution(approval_id)
    if approval is None:
        raise RuntimeError(f"approval {approval_id} is not approved or was already executed")
    name = tool.spec.name
    try:
        try:
            async with asyncio.timeout(timeout):
                content = await tool.handler(approval.arguments)
        except ToolError as exc:
            await store.finish_execution(approval_id, "failed")
            return ToolOutcome(name, False, str(exc), approval_id)
        await store.finish_execution(approval_id, "succeeded")
        return ToolOutcome(name, True, content, approval_id)
    except Exception as exc:
        logger.exception("approved tool outcome unknown: %s", name)
        with suppress(Exception):
            await store.finish_execution(approval_id, "unknown")
        raise OutcomeUnknown(name) from exc


def _last_by_tool(outcomes: Iterable[ToolOutcome]) -> list[ToolOutcome]:
    return list({outcome.name: outcome for outcome in outcomes}.values())


def failed_action(outcomes: list[ToolOutcome]) -> ToolOutcome | None:
    """승인받은 작업 중 끝내 성공하지 못한 것. 있으면 태스크를 완료로 처리하지 않는다."""
    approved = [o for o in outcomes if o.approval_id]
    return next((o for o in _last_by_tool(approved) if not o.ok), None)


def _link(outcome: ToolOutcome) -> str:
    """툴이 확인할 주소(link)를 돌려줬으면 붙인다."""
    try:
        link = json.loads(outcome.content)["link"]
    except (ValueError, TypeError, KeyError):
        return ""
    return f" · {link}" if isinstance(link, str) and link.startswith("https://") else ""


def receipt(outcomes: list[ToolOutcome]) -> str:
    """모델의 말이 아니라 실제 실행 기록으로 만든 확인 문구. 보여 줄 것이 없으면 빈 문자열."""
    lines = [
        f"✅ {o.name}: 승인 후 실행됨{_link(o)}" if o.ok else f"⚠️ {o.name}: 실패 - {o.content}"
        for o in outcomes
        if o.approval_id
    ]
    unapproved = _last_by_tool(o for o in outcomes if not o.approval_id)
    lines += [
        f"⚠️ {o.name}: 승인하지 않아 하지 않음" if o.denied else f"⚠️ {o.name}: 실패 - {o.content}"
        for o in unapproved
        if not o.ok
    ]
    return "[실행 기록]\n" + "\n".join(lines) if lines else ""
