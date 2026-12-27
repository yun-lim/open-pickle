"""장기 기억: 사용자에 대해 기억한 사실을 모든 대화에 넣고, 지난 대화를 찾아본다.

기억은 이후의 모든 대화에 들어가므로, 웹페이지 같은 외부 글에 속아 저장하면 오래 남는다. 그래서
외부 글을 읽은 대화에서 저장하거나 고치려면 사용자 승인을 받는다(Tool.confirm_after_untrusted).
지우기는 되돌릴 수 없어 항상 승인을 받고, 승인 카드에 지울 내용이 그대로 보이게 한다.
"""
from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .. import schemas as s
from ..agent import MEMORY_FOOTER, MEMORY_HEADER, MEMORY_NAME, TOOL_HISTORY_NAME
from ..answer_check import NOTHING_DONE, find_claim
from ..router import ToolSpec
from ..store import Store
from .registry import Tool, ToolError

DISPLAY_ZONE = ZoneInfo("Asia/Seoul")
# 모든 요청에 붙으므로 상한을 둔다. 최근에 저장하거나 고친 것부터 이 길이까지 넣고,
# 넘친 기억은 memory_search 로 찾는다. 개수 상한은 두지 않는다 — 땅콩 알레르기·거주지처럼
# 일찍 말한 중요한 사실이 새 기억에 밀려 잊히지 않게 한다.
MEMORY_BLOCK_MAX_CHARS = 4_000
MEMORY_LINE_MAX_CHARS = 600
MEMORY_MORE_NOTE = "- (더 있음. memory_search 로 찾는다)"
VAULT_VALUE_MESSAGE = "볼트에 있는 값은 기억에 저장할 수 없습니다"
SEARCH_LIMIT = 8
SEARCH_MAX_TERMS = 8
SEARCH_SNIPPET_CHARS = 300
NEVER_DONE = "실행 기록을 보면 이때 등록, 예약, 전송, 저장한 것은 없음"
FALSE_ANSWER = "(하지 않은 일을 했다고 한 답이라 내용을 뺐다)"
SAID_NOTE = (
    "(비서의 말은 그때 한 말일 뿐 지금도 맞는지는 모른다. 일정, 예약, 보낸 메일처럼 지금 상태를 말할 때는 "
    "해당 툴로 확인한 것만 있다고 말하고, 확인하지 못했으면 있다고 하지 않는다)"
)

# 지금 답하고 있는 사용자 메시지. 검색 결과에서 질문 자신을 뺀다.
asking_message_id: ContextVar[str | None] = ContextVar("asking_message_id", default=None)


def _day(value: datetime) -> str:
    return value.astimezone(DISPLAY_ZONE).strftime("%Y-%m-%d")


def _memory_line(memory: s.Memory) -> str:
    # 기억 속 글에 구분 블록 이름이 있어도 블록을 닫거나 다른 블록을 열지 못하게 바꾼다.
    content = " ".join(memory.content.split())
    for name in (MEMORY_NAME, TOOL_HISTORY_NAME):
        content = content.replace(name, "…")
    line = f"- {memory.id} ({_day(memory.updated_at)}): {content}"
    if len(line) > MEMORY_LINE_MAX_CHARS:
        line = line[: MEMORY_LINE_MAX_CHARS - 1] + "…"
    return line


def memory_block(memories: list[s.Memory]) -> str:
    """시스템 프롬프트에 붙일 기억 목록을 참고 자료 구분 블록으로 만든다.

    최근에 저장하거나 고친 것부터 블록 전체가 MEMORY_BLOCK_MAX_CHARS 자가 될 때까지
    넣는다. 개수 상한은 두지 않는다. 남은 기억이 있으면 memory_search 로 찾으라고
    한 줄 덧붙인다. 기억이 없으면 빈 문자열이라 아무 블록도 붙지 않는다.
    """
    if not memories:
        return ""
    # 머리글·꼬리글과 줄바꿈 자리를 뺀 만큼만 기억 줄에 쓴다.
    budget = MEMORY_BLOCK_MAX_CHARS - len(MEMORY_HEADER) - len(MEMORY_FOOTER) - 2
    lines: list[str] = []
    used = 0
    for memory in memories:
        line = _memory_line(memory)
        extra = len(line) + (1 if lines else 0)
        if used + extra > budget:
            break
        lines.append(line)
        used += extra
    if len(memories) > len(lines):
        extra = len(MEMORY_MORE_NOTE) + (1 if lines else 0)
        if used + extra > budget and lines:
            used -= len(lines.pop()) + (1 if lines else 0)
            extra = len(MEMORY_MORE_NOTE) + (1 if lines else 0)
        if used + extra <= budget:
            lines.append(MEMORY_MORE_NOTE)
    return "\n".join([MEMORY_HEADER, *lines, MEMORY_FOOTER])


def _snippet(text: str, terms: list[str]) -> str:
    text = " ".join(text.split())
    found = [i for i in (text.lower().find(term) for term in terms) if i >= 0]
    start = max(0, min(found, default=0) - SEARCH_SNIPPET_CHARS // 3)
    part = text[start : start + SEARCH_SNIPPET_CHARS]
    return ("…" if start else "") + part + ("…" if start + len(part) < len(text) else "")


def build_memory_tools(store: Store, redact: Callable[[str], str]) -> list[Tool]:
    def _content(arguments: dict[str, Any]) -> str:
        content = arguments.get("content")
        content = " ".join(content.split()) if isinstance(content, str) else ""
        if not content or len(content) > s.MEMORY_MAX_CHARS:
            raise ToolError(f"content 는 1자 이상 {s.MEMORY_MAX_CHARS}자 이하여야 합니다")
        if redact(content) != content:
            raise ToolError(VAULT_VALUE_MESSAGE)
        return content

    async def save(arguments: dict[str, Any]) -> str:
        content = _content(arguments)
        memory_id = arguments.get("memory_id")
        if memory_id:
            memory = await store.update_memory(str(memory_id), content, actor="system")
            if memory is None:
                raise ToolError("고칠 기억을 찾지 못했습니다")
            return f"고쳤습니다: {memory.id}: {memory.content}"
        for memory in await store.list_memories():
            if memory.content == content:
                return f"이미 기억하고 있습니다: {memory.id}: {memory.content}"
        memory = await store.add_memory(content, actor="system")
        return f"기억했습니다: {memory.id}: {memory.content}"

    async def forget(arguments: dict[str, Any]) -> str:
        memory_id, content = str(arguments.get("memory_id")), arguments.get("content")
        # 승인을 기다리는 동안 내용이 바뀌었으면 지우지 않도록 승인한 내용과 함께 지운다.
        if not isinstance(content, str) or not await store.delete_memory(
            memory_id, content=content, actor="system"
        ):
            raise ToolError("memory_id 와 content 가 저장된 기억과 같아야 지울 수 있습니다")
        return f"지웠습니다: {content}"

    async def search(arguments: dict[str, Any]) -> str:
        query = arguments.get("query")
        words = query.lower().split() if isinstance(query, str) else []
        terms = list(dict.fromkeys(words))[:SEARCH_MAX_TERMS]
        if not terms:
            raise ToolError("query 에 찾을 낱말을 넣어 주세요")
        lines = [
            f"- 기억 {m.id} ({_day(m.updated_at)}): {m.content}"
            for m in await store.list_memories()
            if any(term in m.content.lower() for term in terms)
        ][:SEARCH_LIMIT]
        said = False
        for message in await store.search_messages(
            terms, exclude_id=asking_message_id.get(), limit=SEARCH_LIMIT
        ):
            asked = message.role == "user"
            who = "사용자" if asked else "비서"
            snippet = _snippet(message.text, terms)
            task = await store.get_task(message.task_id) if message.task_id else None
            if asked and task is not None and task.kind == "background":
                continue  # 지금 뒤에서 하는 일에 모델이 적은 지시다
            answer = (task and task.result or "") if asked else message.text
            said = said or not asked
            if asked and task is not None and task.error:
                snippet += f" → 하지 않고 끝남: {task.error}"
            elif find_claim(answer) and not (task and await store.changed_anything(task.id)):
                # 했다는 거짓 답을 나중에 사실로 옮기지 않게 한다.
                if asked:
                    snippet += f" → {NEVER_DONE}"
                else:
                    who += f"({NEVER_DONE})"
                    if NOTHING_DONE in answer:
                        snippet = FALSE_ANSWER
            lines.append(f"- 대화 {_day(message.created_at)} {who}: {snippet}")
        if said:
            lines.append(SAID_NOTE)
        return "\n".join(lines) if lines else "찾은 기록이 없습니다"

    return [
        Tool(
            ToolSpec(
                "memory_save",
                "앞으로의 모든 대화에서 쓸 사용자의 사실, 선호, 약속을 한 문장으로 기억한다. "
                "이미 있는 기억이 바뀌었으면 memory_id 를 넣어 고친다. "
                "비밀번호, 카드번호, 인증번호, API 키는 저장하지 않는다.",
                {
                    "type": "object",
                    "properties": {
                        "content": {
                            "type": "string",
                            "maxLength": s.MEMORY_MAX_CHARS,
                            "description": "나중에 이것만 읽어도 뜻이 통하는 한 문장. "
                            "'내일' 같은 말은 날짜로 바꿔 적는다",
                        },
                        "memory_id": {"type": "string", "description": "고칠 기억의 id"},
                    },
                    "required": ["content"],
                },
            ),
            s.RiskLevel.LOW,
            save,
            title="기억 저장",
            changes=True,
            confirm_after_untrusted=True,
            from_user=("content", "memory_id"),
            asked_with=r"기억|잊지|외워|외우|저장|메모|적어",
            optional=True,
        ),
        Tool(
            ToolSpec(
                "memory_forget",
                "사용자가 잊어 달라고 한 기억 하나를 지운다. 되돌릴 수 없다.",
                {
                    "type": "object",
                    "properties": {
                        "memory_id": {"type": "string"},
                        "content": {
                            "type": "string",
                            "description": "지울 기억의 내용. 저장된 글과 똑같이 적는다",
                        },
                    },
                    "required": ["memory_id", "content"],
                },
            ),
            s.RiskLevel.MEDIUM,
            forget,
            title="기억 삭제",
        ),
        Tool(
            ToolSpec(
                "memory_search",
                "저장한 기억과 지난 대화 전체에서 낱말로 찾는다. 뜻이 아니라 글자를 찾으므로 "
                "조사를 뺀 핵심 낱말과 비슷한 말을 띄어쓰기로 여러 개 넣는다. "
                "부탁한 말이 나와도 실제로 됐다는 뜻은 아니므로, 일정이나 스케줄이 있는지는 그 툴로 확인한다. "
                "예: '제주 여행 숙소 호텔'",
                {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            ),
            s.RiskLevel.LOW,
            search,
            title="지난 대화 찾기",
            returns_untrusted=True,
        ),
    ]
