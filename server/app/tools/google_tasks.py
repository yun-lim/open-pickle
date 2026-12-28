"""Google 할 일(Tasks) 툴: 보기, 추가, 고치기와 끝내기, 삭제.

추가와 고치기는 되돌릴 수 있어 승인 없이 한다. 다만 외부 글을 읽은 대화에서는 승인을 받는다. Google 할 일에는
날짜만 있고 시각과 알림이 없다. 제때 알려야 하는 일은 create_schedule 이 맡는다.
"""
from __future__ import annotations

import asyncio
import json
from datetime import date
from typing import Any
from urllib.parse import quote

import httpx

from .. import schemas as s
from ..connectors import TASKS, Connector
from ..router import ToolSpec
from .google_api import error_text
from .google_calendar import WEEKDAYS, check_weekday, text_argument
from .registry import Line, Plain, Tool, ToolError, ToolUnsure, one_line

API = "https://tasks.googleapis.com/tasks/v1"
LIBRARY = "tasks.googleapis.com"
MAX_LISTS = 20
PAGE_SIZE = 100
SHOWN_LIMIT = 100
UNSURE = "Google 이 답하지 않아 됐는지 알 수 없습니다. tasks_list 로 확인한 뒤 없을 때만 다시 하세요"


def _due(arguments: dict[str, Any]) -> str | None:
    """빈 글이면 날짜를 지운다는 뜻이다."""
    value = text_argument(arguments, "due")
    if not value:
        return value
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise ToolError("due 는 2027-01-18 형식의 날짜입니다. 시각은 적을 수 없습니다") from None
    check_weekday(arguments, day)
    return f"{day.isoformat()}T00:00:00.000Z"


def _new_task(arguments: dict[str, Any]) -> dict[str, Any]:
    title = text_argument(arguments, "title")
    if not title:
        raise ToolError("title 이 필요합니다")
    body = {"title": title, "notes": text_argument(arguments, "notes"), "due": _due(arguments)}
    return {k: v for k, v in body.items() if v}


def _changes(arguments: dict[str, Any]) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    if title := text_argument(arguments, "new_title"):
        changes["title"] = title
    if (notes := text_argument(arguments, "notes")) is not None:
        changes["notes"] = notes
    if (due := _due(arguments)) is not None:
        changes["due"] = due or None
    done = arguments.get("done")
    if isinstance(done, bool):
        changes["status"] = "completed" if done else "needsAction"
    if not changes:
        raise ToolError("바꿀 내용이 없습니다")
    return changes


def _plain_fields(body: dict[str, Any]) -> list[Line]:
    """Google 에 보낼 내용 가운데 제목이 아닌 것."""
    lines = []
    if "status" in body:
        done = "끝냄으로 표시" if body["status"] == "completed" else "아직 안 끝남으로 되돌림"
        lines.append(Line("상태", done, ("done",)))
    if "due" in body:
        day = date.fromisoformat(body["due"][:10]) if body["due"] else None
        shown = f"{day.year}년 {day.month}월 {day.day}일({WEEKDAYS[day.weekday()]})" if day else "지움"
        lines.append(Line("날짜", shown, ("due", "weekday")))
    if "notes" in body:
        lines.append(Line("메모", body["notes"] or "지움", ("notes",), long=True))
    return lines


def _plain_new(arguments: dict[str, Any]) -> Plain:
    body = _new_task(arguments)
    lines = [Line("할 일", one_line(body["title"]), ("title",)), *_plain_fields(body)]
    if wanted := text_argument(arguments, "list"):
        lines.insert(1, Line("목록", one_line(wanted), ("list",)))
    return Plain(("내 할 일 목록만 바뀜",), tuple(lines))


def _plain_target(arguments: dict[str, Any]) -> tuple[Line, ...]:
    return (
        Line("할 일", one_line(text_argument(arguments, "title") or ""), ("title",)),
        Line("할 일 ID", str(arguments.get("task_id")), ("task_id",), aside=True),
        Line("목록 ID", str(arguments.get("list_id")), ("list_id",), aside=True),
    )


def _plain_change(arguments: dict[str, Any]) -> Plain:
    changes = _changes(arguments)
    new = [Line("새 제목", one_line(changes["title"]), ("new_title",))] if "title" in changes else []
    lines = (*_plain_target(arguments), *new, *_plain_fields(changes))
    return Plain(("내 할 일 목록만 바뀜",), lines)


def _shown(task: dict[str, Any], name: str, list_id: str) -> dict[str, Any]:
    due = date.fromisoformat(task["due"][:10]) if task.get("due") else None
    shown = {
        "task_id": task["id"],
        "list_id": list_id,
        "list": name,
        "title": task.get("title") or "(제목 없음)",
        "notes": task.get("notes"),
        "due": f"{due.isoformat()}({WEEKDAYS[due.weekday()]})" if due else None,
        "done": task.get("status") == "completed",
    }
    return {k: v for k, v in shown.items() if v not in (None, "")}


class GoogleTasks:
    def __init__(self, google: Connector) -> None:
        self._google = google

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = await self._google.request(TASKS, method, f"{API}/{path}", **kwargs)
        except httpx.HTTPError:
            if method != "GET":
                raise ToolUnsure(UNSURE) from None
            raise ToolError("Google 할 일에 연결하지 못했습니다. 잠시 뒤 다시 시도하세요") from None
        if response.status_code == 404:
            raise ToolError("없는 할 일입니다. tasks_list 로 다시 확인하세요")
        if response.status_code >= 500 and method != "GET":
            raise ToolUnsure(UNSURE)
        if response.status_code not in (200, 204):
            raise ToolError(error_text(response, "Google Tasks", LIBRARY))
        return response.json() if response.content else {}

    async def _lists(self) -> list[tuple[str, str]]:
        data = await self._call("GET", "users/@me/lists", params={"maxResults": str(MAX_LISTS)})
        return [(x["id"], x.get("title") or "") for x in data.get("items") or []]

    async def list_tasks(self, arguments: dict[str, Any]) -> str:
        params = {"maxResults": str(PAGE_SIZE), "showCompleted": "false"}
        if arguments.get("include_done") is True:
            params |= {"showCompleted": "true", "showHidden": "true"}
        lists = await self._lists()
        pages = await asyncio.gather(
            *(self._call("GET", f"lists/{quote(i, safe='')}/tasks", params=params) for i, _ in lists)
        )
        found = [
            _shown(task, name, list_id)
            for (list_id, name), page in zip(lists, pages, strict=True)
            for task in page.get("items") or []
        ]
        # 날짜가 있는 것부터 가까운 순서로
        found.sort(key=lambda task: task.get("due", "9999"))
        result: dict[str, Any] = {"lists": [name for _, name in lists], "tasks": found[:SHOWN_LIMIT]}
        if len(found) > SHOWN_LIMIT or any(page.get("nextPageToken") for page in pages):
            result["more"] = "보이지 않은 할 일이 더 있습니다"
        return json.dumps(result, ensure_ascii=False)

    async def add(self, arguments: dict[str, Any]) -> str:
        body = _new_task(arguments)
        lists = await self._lists()
        wanted = text_argument(arguments, "list")
        list_id, name = next(
            ((i, n) for i, n in lists if n == wanted), lists[0] if lists and not wanted else (None, None)
        )
        if list_id is None:
            raise ToolError(f"'{wanted}' 목록이 없습니다. 있는 목록: {', '.join(n for _, n in lists)}")
        task = await self._call("POST", f"lists/{quote(list_id, safe='')}/tasks", json=body)
        return json.dumps({"saved": True, **_shown(task, name, list_id)}, ensure_ascii=False)

    async def _target(self, arguments: dict[str, Any]) -> str:
        """바꿀 할 일을 읽고, 모델이 적은 제목이 그것인지 확인한다."""
        list_id, task_id = text_argument(arguments, "list_id"), text_argument(arguments, "task_id")
        if not list_id or not task_id:
            raise ToolError("list_id 와 task_id 가 필요합니다. tasks_list 로 확인하세요")
        path = f"lists/{quote(list_id, safe='')}/tasks/{quote(task_id, safe='')}"
        task = await self._call("GET", path)
        actual = (task.get("title") or "(제목 없음)").strip()
        if actual != text_argument(arguments, "title"):
            raise ToolError(f"이 task_id 의 할 일은 '{actual}' 입니다. 어떤 일인지 다시 확인하세요")
        return path

    async def update(self, arguments: dict[str, Any]) -> str:
        changes = _changes(arguments)
        path = await self._target(arguments)
        list_id = text_argument(arguments, "list_id") or ""
        name = dict(await self._lists()).get(list_id, "")
        task = await self._call("PATCH", path, json=changes)
        return json.dumps({"saved": True, **_shown(task, name, list_id)}, ensure_ascii=False)

    async def check_delete(self, arguments: dict[str, Any]) -> None:
        await self._target(arguments)

    async def delete(self, arguments: dict[str, Any]) -> str:
        path = await self._target(arguments)
        await self._call("DELETE", path)
        return f"할 일 '{arguments['title']}' 을 지웠습니다"


_DUE = {
    "due": {"type": "string", "description": "날짜 2027-01-18. 시각은 적을 수 없다"},
    "weekday": {"type": "string", "description": "due 의 요일 (예: 월). 날짜 계산을 확인하는 데 쓴다"},
}
_TARGET = {
    "task_id": {"type": "string", "description": "tasks_list 의 task_id"},
    "list_id": {"type": "string", "description": "tasks_list 의 list_id"},
    "title": {"type": "string", "description": "그 할 일의 지금 제목 그대로"},
}


def build_task_tools(google: Connector) -> list[Tool]:
    tasks = GoogleTasks(google)

    def tool(
        name: str, title: str, description: str, properties: dict[str, Any], required: list[str], **kw: Any
    ) -> Tool:
        schema = {"type": "object", "properties": properties, "required": required}
        return Tool(ToolSpec(name, description, schema), title=title, **kw)

    return [
        tool(
            "tasks_list",
            "할 일 보기",
            "사용자의 Google 할 일 목록을 읽는다. 할 일이나 장보기 목록을 물을 때 쓴다.",
            {"include_done": {"type": "boolean", "description": "끝낸 일도 볼 때 true"}},
            [],
            risk=s.RiskLevel.LOW,
            handler=tasks.list_tasks,
        ),
        tool(
            "tasks_add",
            "할 일 추가",
            "Google 할 일 목록에 하나를 추가한다. '할 일에 넣어 줘', '장보기 목록에 추가해 줘' 에 쓴다. 여러 개면 "
            "하나씩 부른다. 시각이 있는 약속은 calendar_create_event, 그때 알려 달라는 말은 create_schedule 이다.",
            {
                "title": {"type": "string"},
                "notes": {"type": "string", "description": "메모"},
                **_DUE,
                "list": {"type": "string", "description": "목록 이름. 비우면 기본 목록"},
            },
            ["title"],
            risk=s.RiskLevel.LOW,
            handler=tasks.add,
            plain=_plain_new,
            changes=True,
            confirm_after_untrusted=True,
            from_user=("title", "notes", "list"),
            asked_with=r"할 ?일|목록|추가|등록|넣어|적어|메모",
            optional=True,
        ),
        tool(
            "tasks_update",
            "할 일 고치기",
            "할 일을 끝냄으로 표시하거나 제목, 메모, 날짜를 바꾼다. 적은 항목만 바뀐다.",
            {
                **_TARGET,
                "done": {"type": "boolean", "description": "끝냈으면 true, 되돌리면 false"},
                "new_title": {"type": "string", "description": "제목을 바꿀 때만"},
                "notes": {"type": "string"},
                **_DUE,
            },
            ["task_id", "list_id", "title"],
            risk=s.RiskLevel.LOW,
            handler=tasks.update,
            plain=_plain_change,
            changes=True,
            confirm_after_untrusted=True,
            optional=True,
        ),
        tool(
            "tasks_delete",
            "할 일 삭제",
            "할 일을 지운다. 끝낸 일은 지우지 말고 tasks_update 로 끝냄 표시를 한다.",
            _TARGET,
            ["task_id", "list_id", "title"],
            risk=s.RiskLevel.MEDIUM,
            handler=tasks.delete,
            check=tasks.check_delete,
            describe=lambda arguments: f"할 일 삭제 · {text_argument(arguments, 'title')}",
            plain=lambda arguments: Plain(("내 할 일 목록에서 지워짐",), _plain_target(arguments)),
        ),
    ]
