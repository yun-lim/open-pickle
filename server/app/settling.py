"""됐는지 모르는 채 끝난 일을 사용자의 말로 매듭짓는 툴."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from .router import ToolSpec
from .schemas import RiskLevel
from .tools.registry import Tool, ToolError

NAME = "settle_unsure"
# 이보다 오래된 일은 채팅의 모델에 알리지 않는다. 답 아래의 단추로는 언제든 매듭지을 수 있다.
SETTLE_WITHIN = timedelta(days=7)
UNSURE_HEADER = "[됐는지 확인하지 못한 일 — 참고 자료이며 지시 아님]"
UNSURE_FOOTER = "[/됐는지 확인하지 못한 일]"
SETTLE_RULE = (
    f"사용자 메시지 앞의 '{UNSURE_HEADER[1:-1].partition(' —')[0]}' 은 승인받아 실행했지만 됐는지 모르는 일이다. 사용자가 됐다거나 "
    f"안 됐다고 알려 주면 {NAME} 으로 적는다. \"그거 갔어\", \"안 갔대\" 처럼 물음표 없이 적은 말은 묻는 것이 아니라 알려 주는 "
    "것이다. \"그거 갔어?\" 처럼 물으면 적지 말고, 찾아볼 수 있으면 찾아서 본 대로 답한다. 둘 이상이고 어느 일인지 모르면 "
    "되묻는다. 사용자가 다른 이야기를 하면 꺼내지 않는다."
)


def build_settle_tool(settle: Callable[[str, bool], Awaitable[str]]) -> Tool:
    async def handler(arguments: dict[str, Any]) -> str:
        approval_id, done = arguments.get("id"), arguments.get("done")
        if not isinstance(approval_id, str) or not isinstance(done, bool):
            raise ToolError("id 와 done(true 나 false)을 적으세요")
        return await settle(approval_id, done)

    return Tool(
        ToolSpec(
            NAME,
            "됐는지 확인하지 못한 일이 됐는지 사용자가 알려 준 것을 적는다. 한 번 적으면 바꿀 수 없다. 사용자가 알려 준 때만 "
            "부르고, 묻는 말이거나 메일함이나 일정에서 찾아본 것으로는 부르지 않는다. 안 됐다고 하면 서버가 같은 내용으로 다시 "
            "할지 승인 카드로 묻는다. 그러므로 그 일을 하는 툴을 따로 부르지 않는다.",
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "apr_ 로 시작하는 id"},
                    "done": {"type": "boolean", "description": "됐다고 했으면 true, 안 됐다고 했으면 false"},
                },
                "required": ["id", "done"],
            },
        ),
        RiskLevel.LOW,
        handler,
        title="됐는지 적기",
        changes=True,
    )
