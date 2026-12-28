"""대화에 붙은 파일을 다시 읽고 찾는 툴 (#59). 새로 붙인 파일은 메시지와 함께 바로 보인다."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

from .. import schemas as s
from ..agent import CREATE_FILE
from ..documents import FORMATS, make_file
from ..files import (
    ONLY_FOR_USER,
    READ_MAX_CHARS,
    FileRejected,
    clock_text,
    label,
    read_pages,
    scene_pages,
    scene_times,
    scenes_on,
    unseen_scenes,
)
from ..office_writer import count_slides
from ..router import ToolSpec
from ..store import FileRecord, Store, new_id
from .browser_worker import BrowserToolError
from .memory import DISPLAY_ZONE
from .registry import Tool, ToolError, ToolResult

SEARCH_MAX_WORDS = 5
SEARCH_TALK_CHARS = 200
CONTENT_MAX_CHARS = 100_000
NEW_FILE = (
    "\n(새로 만든 파일이다. 사용자가 준 파일을 고친 것이면, 원래 파일은 그대로이고 글꼴, 색, 그림, 링크, "
    "머리말, 쪽 배치는 옮겨지지 않았다고 답에 적는다)"
)

# 이번 답에 붙일, 모델이 만든 파일
made_files: ContextVar[list[s.FileInfo]] = ContextVar("made_files")


def room_for_file() -> list[s.FileInfo]:
    """이번 답에 붙일 파일의 목록. 더 붙일 수 없으면 알린다."""
    made = made_files.get()
    if len(made) >= s.MAX_MESSAGE_FILES:
        raise ToolError(f"한 답에는 파일을 {s.MAX_MESSAGE_FILES}개까지만 붙일 수 있습니다")
    return made


def build_file_tools(
    store: Store, redact: Callable[[str], str], print_pdf: Callable[[str], Awaitable[bytes]]
) -> list[Tool]:
    async def create(arguments: dict[str, Any]) -> str:
        name, content = arguments.get("name"), arguments.get("content")
        if not isinstance(name, str) or not isinstance(content, str) or not content.strip():
            raise ToolError("name 과 content 를 모두 넣어 주세요")
        if len(content) > CONTENT_MAX_CHARS:
            raise ToolError(f"content 는 {CONTENT_MAX_CHARS:,}자 이하여야 합니다")
        if redact(name + content) != name + content:
            raise ToolError("볼트에 있는 값은 파일에 넣을 수 없습니다")
        made = room_for_file()
        try:
            file = await make_file(new_id("file"), name, content, print_pdf)
        except (FileRejected, BrowserToolError) as exc:
            raise ToolError(str(exc)) from None
        await store.add_file(file)
        made.append(file.info)
        # 긴 글은 저절로 여러 장으로 나뉜다. 모델이 쓴 장 수와 다를 수 있다.
        count = f" (슬라이드 {count_slides(file.data)}장)" if file.name.lower().endswith(".pptx") else ""
        return f"만들어 이번 답에 붙였습니다: {file.id}: {file.name}{count}{NEW_FILE}"

    async def read(arguments: dict[str, Any]) -> str | ToolResult:
        file = await store.get_file(str(arguments.get("file_id")))
        made = {info.id for info in made_files.get([])}
        if file is None or (file.message_id is None and file.id not in made):
            raise ToolError("그런 파일이 없습니다. file_search 로 file_id 를 찾으세요")
        page, pages = arguments.get("page", 1), max(len(file.pages), scene_pages(file), 1)
        if not isinstance(page, int) or not 1 <= page <= pages:
            raise ToolError(f"page 는 1부터 {pages}까지입니다")
        if file.scenes_ms:
            return look(file, page, pages)
        text, more = read_pages(file, page, READ_MAX_CHARS, redact)
        lines = [f"{file.name} ({label(file)})", text]
        if more is not None:
            lines.append(f"(더 있다. page={more} 로 이어 읽는다)")
        if file.kind == "video":
            lines.append("(영상의 내용은 볼 수 없다)")
        if file.kind == "image" and not file.images:
            lines.append(f"({ONLY_FOR_USER} 볼 수 없다)")
        images = tuple(file.images) if page == 1 else ()
        if images:
            lines.append(f"(사진 {len(images)}장을 이어서 붙였다)")
        return ToolResult(redact("\n".join(line for line in lines if line)), images)

    def look(file: FileRecord, page: int, pages: int) -> ToolResult:
        scenes = scenes_on(file, page)
        unseen = unseen_scenes.get({}).setdefault(file.id, set(range(len(file.scenes_ms))))
        unseen.difference_update(scenes)
        lines = [
            f"{file.name} (영상 {clock_text(file.duration_ms or 0)}, 소리는 들을 수 없음)",
            f"(장면 {len(scenes)}장을 이어서 붙였다. 차례로 {scene_times(file, scenes)})",
        ]
        if page < pages:
            lines.append(f"(보지 않은 장면이 더 있다. page={page + 1} 로 이어 본다)")
        return ToolResult(redact("\n".join(lines)), tuple(file.images[n] for n in scenes))

    async def search(arguments: dict[str, Any]) -> str:
        query = arguments.get("query")
        words = query.split()[:SEARCH_MAX_WORDS] if isinstance(query, str) else []
        files = await store.search_files(words)
        if not files:
            return "찾은 파일이 없습니다. 낱말을 줄이거나 query 를 비우고 최근 파일을 보세요"
        lines = []
        for file, talk in files:
            day = f"{file.created_at.astimezone(DISPLAY_ZONE):%Y-%m-%d %H:%M}"
            lines.append(f"- {file.id} ({day}): {file.name} ({label(file)})")
            if talk := " ".join(redact(talk).split())[:SEARCH_TALK_CHARS]:
                lines.append(f"  그때 나눈 말: {talk}")
        return redact("\n".join(lines))

    return [
        Tool(
            ToolSpec(
                CREATE_FILE,
                "내려받을 문서나 표를 만들어 이번 답에 붙인다. 사용자가 파일, PDF, 워드, PPT, 엑셀, 문서로 "
                "달라고 하거나 인쇄하고 제출할 글일 때 쓴다. 그냥 물어본 것은 파일 없이 답한다. "
                "PDF, 워드(docx), 파워포인트(pptx)는 content 에 쓴 마크다운(제목, 목록, 표)을 조판하고, "
                "엑셀(xlsx)은 쉼표로 나눈 표로 만든다. 그림, 차트, 애니메이션은 넣지 못한다. "
                "한글(hwp, hwpx) 파일은 만들지 못하니, 한글에서 열 수 있는 워드로 만들지 물어본다. "
                "파일을 고쳐 달라고 하면 read_file 로 끝까지 읽고 고친 전체 내용으로 새로 만든다. 사용자가 준 "
                "파일도 글로 새로 만드는 것이라 원래의 글꼴, 색, 그림, 링크, 머리말, 쪽 배치는 지키지 못한다. "
                "답에는 파일에 무엇을 담았는지만 짧게 적고 내용을 되풀이하지 않는다.",
                {
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "description": f"확장자({', '.join(FORMATS)})까지 쓴 파일 이름. "
                            "예: '1월 가계부.xlsx'",
                        },
                        "content": {
                            "type": "string",
                            "description": "pdf, docx, md 는 마크다운. pptx 도 마크다운이고 '# 제목' 은 표지, "
                            "'## 제목' 마다 한 장이다. 한 장에는 짧은 목록 3~6개나 표 하나만 두고, 발표할 말은 "
                            "그 장 끝에 '메모: …' 한 문단으로 적는다. xlsx 와 csv 는 첫 줄이 제목인, "
                            "쉼표로 나눈 표. 쉼표나 줄바꿈이 든 칸은 큰따옴표로 감싸고, "
                            "합계는 수식 대신 계산한 값을 적는다",
                        },
                    },
                    "required": ["name", "content"],
                },
            ),
            s.RiskLevel.LOW,
            create,
            title="파일 만들기",
            changes=True,
        ),
        Tool(
            ToolSpec(
                "read_file",
                "사용자가 대화에 붙였던 파일의 글과 사진, 영상의 장면을 다시 본다. 이번 메시지에 붙은 파일은 이미 "
                "보이므로, 앞선 대화의 파일이나 길어서 잘린 뒷부분, 아직 보지 않은 장면을 볼 때 쓴다.",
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
