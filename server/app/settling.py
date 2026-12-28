"""됐는지 모르는 채 끝난 일을 사용자의 말로 매듭짓는 툴."""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from .approvals import asked_first
from .router import ToolSpec
from .schemas import Approval, RiskLevel
from .store import Store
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

AFTER_READING = (
    "이번 답에서 메일이나 페이지를 읽은 뒤라 적지 않았습니다. 사용자가 알려 준 것이면 그 답 아래의 '됐음', '안 됐음' 을 누르면 "
    "된다고 알리세요"
)
WHICH = (
    "바로 앞의 이야기가 그 일이 아니고 이번 말에도 그 일을 가리키는 낱말이 없어 적지 않았습니다. 바로 앞의 이야기에 대한 말이면 "
    "그것에 답하세요. 모르겠으면 '{}' 를 말하는지 그 일의 이름을 넣어 되물으세요"
)
_WORD = re.compile(r"[가-힣]{2,}|[a-z]{3,}")
# 어느 일에나 쓰여 그 일을 가리키지 못하는 말. 한글은 앞의 두 글자만 본다.
_ANY_WORK = frozenset(
    "그거 그것 그건 그게 그때 그런 그럼 그리 근데 이거 이것 이건 이게 이런 저거 저것 아까 방금 지금 이제 오늘 내일 어제 모레 "
    "이번 다음 다시 먼저 빨리 바로 혹시 한번 하나 우리 제가 내가 나한 저한 보내 보냈 전해 알려 말해 해줘 해주 해달 부탁 주세 "
    "주십 줄래 있어 있는 없어 됐어 됐는 됐다 갔어 갔는 갔다 안녕 감사 고마 확인 추가 수정 변경 com net org www http https gmail "
    "naver".split()
)
# 무슨 종류의 일인지만 말하는 낱말
_KIND = frozenset("메일 답장 일정 캘린 회의 예약 주문 결제".split())


def _keys(text: str) -> set[str]:
    """조사와 어미가 달라지므로 한글은 앞의 두 글자로 견준다."""
    words = _WORD.findall(text.casefold().replace("이메일", "메일"))
    return {word[:2] if "가" <= word[0] else word for word in words}


async def points_at(store: Store, approval: Approval, message_id: str, said: str) -> bool:
    """이번 말이 그 일을 가리키는지. 모델은 다른 이야기에 한 "아 그거 갔어" 도 매듭짓지 않은 일의 것으로 본다.

    답장한 글이나 바로 앞의 답이 그 일의 것이거나 그 일을 되물은 것이면 그렇고, 아니면 이번 말에 그 일의 낱말이
    있어야 한다.
    """
    message = await store.get_message(message_id)
    if message.reply_to_message_id:
        before = await store.get_message(message.reply_to_message_id)
    else:
        recent, _ = await store.list_messages(message.conversation_id, limit=50, cursor=message_id)
        before = next((m for m in reversed(recent) if m.role == "assistant"), None)
    if before is not None and before.task_id == approval.task_id:
        return True
    asked = [m.text for m in await store.list_task_messages(approval.task_id) if m.role == "user"]
    names = _keys(" ".join([*asked, asked_first(approval)])) - _ANY_WORK
    # "메일" 처럼 종류만 말하는 낱말은, 바로 앞에서 다른 메일 이야기를 했으면 이 일을 가리키지 못한다.
    talk = [before.text] if before is not None else []
    if before is not None and before.task_id:
        talk += [m.text for m in await store.list_task_messages(before.task_id) if m.role == "user"]
    if names & _keys(said) - (_KIND & _keys(" ".join(talk))):
        return True
    asked_back = before is not None and before.role == "assistant" and "?" in before.text
    return asked_back and bool(names) and len(names & _keys(before.text)) >= min(2, len(names))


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
