"""승인 카드에 사람이 읽게 적을 것을 만든다.

줄은 툴이 실행할 때 쓰는 것과 같은 함수로 인자를 읽어 만들고(Tool.plain, Card.plain), 여기서는 그 줄이 알려 주지 않은
인자를 원래 이름으로 더한다. 그래서 툴이 빠뜨린 인자도 카드에서 사라지지 않는다.
"""
from __future__ import annotations

import json
import logging
from inspect import isawaitable
from typing import Any

from . import schemas as s
from .tools.registry import Line, Tool, ToolError

logger = logging.getLogger("open_pickle.cards")

EMPTY = "비어 있음"


async def plain_card(tool: Tool, arguments: dict[str, Any]) -> s.ApprovalCard | None:
    """만들지 못하면 None 이고, 그러면 앱은 모든 인자를 원래 이름으로 보인다."""
    if tool.plain is None:
        return None
    try:
        plain = tool.plain(arguments)
        if isawaitable(plain):
            plain = await plain
    except ToolError:
        return None
    except Exception:
        logger.exception("could not write a plain card: %s", tool.spec.name)
        return None
    told = {name for line in plain.lines for name in line.of}
    rest = [_as_written(name, value) for name, value in arguments.items() if name not in told]
    lines = [*plain.lines, *rest]
    return s.ApprovalCard(
        title=plain.title or tool.title,
        effects=list(plain.effects),
        lines=[_shown(line) for line in lines if not line.aside],
        details=[_shown(line) for line in lines if line.aside],
    )


def _shown(line: Line) -> s.ApprovalLine:
    return s.ApprovalLine(label=line.label, text=line.text, long=line.long)


def _as_written(name: str, value: Any) -> Line:
    if value is None or value in ("", [], {}):
        return Line(name, EMPTY, aside=True)
    plain = isinstance(value, str) and value == value.strip() and value.isprintable()
    # 무엇인지 모르는 값이라 접지 않는다.
    return Line(name, value if plain else json.dumps(value, ensure_ascii=False))
