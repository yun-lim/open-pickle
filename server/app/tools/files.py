"""대화에 붙은 파일을 다시 읽고 찾는 툴 (#59). 새로 붙인 파일은 메시지와 함께 바로 보인다."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .. import schemas as s
from ..files import KIND_LABELS, READ_MAX_CHARS, read_pages
from ..router import ToolSpec
from ..store import Store
from .memory import DISPLAY_ZONE
from .registry import Tool, ToolError, ToolResult

SEARCH_MAX_WORDS = 5
SEARCH_TALK_CHARS = 200


def build_file_tools(store: Store, redact: Callable[[str], str]) -> list[Tool]:
    async def read(arguments: dict[str, Any]) -> str | ToolResult:
        file = await store.get_file(str(arguments.get("file_id")))
        if file is None or file.message_id is None:
            raise ToolError("그런 파일이 없습니다. file_search 로 file_id 를 찾으세요")
        page = arguments.get("page", 1)
        if not isinstance(page, int) or not 1 <= page <= max(len(file.pages), 1):
            raise ToolError(f"page 는 1부터 {max(len(file.pages), 1)}까지입니다")
        text, more = read_pages(file, page, READ_MAX_CHARS)
        lines = [f"{file.name} ({KIND_LABELS[file.kind]})", text]
        if more is not None:
            lines.append(f"(더 있다. page={more} 로 이어 읽는다)")
        images = tuple(file.images) if page == 1 else ()
        if images:
            lines.append(f"(사진 {len(images)}장을 이어서 붙였다)")
        return ToolResult(redact("\n".join(line for line in lines if line)), images)

    async def search(arguments: dict[str, Any]) -> str:
        query = arguments.get("query")
        words = query.split()[:SEARCH_MAX_WORDS] if isinstance(query, str) else []
        files = await store.search_files(words)
        if not files:
            return "찾은 파일이 없습니다. 낱말을 줄이거나 query 를 비우고 최근 파일을 보세요"
        lines = []
        for file, talk in files:
            day = f"{file.created_at.astimezone(DISPLAY_ZONE):%Y-%m-%d %H:%M}"
            lines.append(f"- {file.id} ({day}): {file.name} ({KIND_LABELS[file.kind]})")
            if talk := " ".join(talk.split())[:SEARCH_TALK_CHARS]:
                lines.append(f"  그때 나눈 말: {talk}")
        return redact("\n".join(lines))

    return [
        Tool(
            ToolSpec(
                "read_file",
                "사용자가 대화에 붙였던 파일의 글과 사진을 다시 읽는다. 이번 메시지에 붙은 파일은 이미 "
                "보이므로, 앞선 대화의 파일이나 길어서 잘린 뒷부분을 읽을 때 쓴다.",
                {
                    "type": "object",
                    "properties": {
                        "file_id": {"type": "string", "description": "file_ 로 시작하는 id"},
                        "page": {"type": "integer", "minimum": 1, "description": "읽기 시작할 쪽"},
                    },
                    "required": ["file_id"],
                },
            ),
            s.RiskLevel.LOW,
            read,
            title="파일 읽기",
            returns_untrusted=True,
        ),
        Tool(
            ToolSpec(
                "file_search",
                "지난 모든 대화에서 받은 파일을 이름, 문서의 글, 그때 나눈 말로 찾아 최근 것부터 보여 "
                "준다. query 를 비우면 최근 파일을 보여 준다. 지난 파일에 대해 물으면 대화 기록만 보고 "
                "없다고 하지 말고, 여기서 찾아 read_file 로 직접 확인한다.",
                {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "모두 들어 있어야 하는 낱말. 띄어쓰기로 나눈다",
                        }
                    },
                },
            ),
            s.RiskLevel.LOW,
            search,
            title="받은 파일 찾기",
            returns_untrusted=True,
        ),
    ]
