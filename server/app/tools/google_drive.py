"""Google 드라이브 툴: 파일 찾기, 읽기, 답에 붙이기. 읽기만 하고 만들거나 고치거나 지우거나 공유하지 않는다.

- 이름과 내용은 다른 사람이 쓴 글일 수 있어 모두 외부 글로 다룬다.
- 구글 문서, 시트, 슬라이드는 워드, 엑셀, 파워포인트로 내보내고 나머지는 그대로 내려받아, 대화에 붙인 파일과 같은 길
  (files.read_upload)로 읽는다. 읽기만 한 파일은 저장하지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx

from .. import schemas as s
from ..agent import DRIVE_ATTACH
from ..connectors import DRIVE_READ, Connector
from ..documents import MIMES
from ..files import (
    MAX_FILE_BYTES,
    MIME_LABELS,
    ONLY_FOR_USER,
    ONLY_FOR_USER_MARK,
    READ_MAX_CHARS,
    FileRecord,
    FileRejected,
    read_download,
    read_pages,
    read_upload,
)
from ..router import ToolSpec
from ..store import Store, new_id
from .browser_files import HIDDEN
from .files import room_for_file
from .google_api import error_text, reason_of
from .google_calendar import WEEKDAYS, text_argument
from .google_mail import ZONE
from .registry import Tool, ToolError, ToolResult

API = "https://www.googleapis.com/drive/v3/files"
LIBRARY = "drive.googleapis.com"
# 이름으로 찾은 것과 내용으로 찾은 것을 각각 이만큼까지 보인다. 찾는 말이 없으면 합친 만큼 보인다.
SHOWN_EACH = 10
MAX_WORDS = 8
# 다 채우지 않은 쪽을 주기도 해서 이만큼까지 이어서 청한다.
MAX_PAGES = 3
DOWNLOAD_SECONDS = 60.0
FIELDS = (
    "id,name,mimeType,size,modifiedTime,webViewLink,owners(displayName,emailAddress,me),"
    "shortcutDetails(targetId,targetMimeType),capabilities(canDownload)"
)
GOOGLE = "application/vnd.google-apps."
FOLDER, SHORTCUT = f"{GOOGLE}folder", f"{GOOGLE}shortcut"
# 내보낼 형식
EXPORTS = {f"{GOOGLE}document": ".docx", f"{GOOGLE}spreadsheet": ".xlsx", f"{GOOGLE}presentation": ".pptx"}
KINDS = {
    f"{GOOGLE}document": "구글 문서", f"{GOOGLE}spreadsheet": "구글 시트", f"{GOOGLE}presentation": "구글 슬라이드",
    f"{GOOGLE}form": "구글 설문지", FOLDER: "폴더", **MIME_LABELS, "hwp": "한글", "/pdf": "PDF", "image/": "사진",
    "video/": "영상", "audio/": "소리", "text/": "글",
}
OPEN_IT = "사용자에게 link 를 알려 드라이브에서 직접 열게 하세요"


def _quoted(text: str) -> str:
    """검색식(q)에 넣을 글. 따옴표를 닫고 다른 조건을 붙이지 못하게 한다."""
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _all(field: str, words: list[str]) -> str:
    return " and ".join(f"{field} contains {_quoted(word)}" for word in words)


def _kind(file: dict[str, Any]) -> str:
    mime = str(file.get("mimeType"))
    return next((label for part, label in KINDS.items() if part in mime), "파일")


def _when(file: dict[str, Any]) -> str:
    try:
        moment = datetime.fromisoformat(str(file.get("modifiedTime"))).astimezone(ZONE)
    except ValueError:
        return ""
    return f"{moment:%Y-%m-%d}({WEEKDAYS[moment.weekday()]}) {moment:%H:%M}"


def _owner(file: dict[str, Any]) -> str:
    owner = next(iter(file.get("owners") or []), {})
    return "나" if owner.get("me") else " ".join(filter(None, map(owner.get, ("displayName", "emailAddress"))))


def _name(file: dict[str, Any], redact: Callable[[str], str]) -> str:
    # 맥에서 올린 이름은 자모가 풀려 있어 모아야 볼트 값을 알아본다.
    return redact(unicodedata.normalize("NFC", str(file.get("name") or "")))


def _shown(file: dict[str, Any], redact: Callable[[str], str]) -> dict[str, Any]:
    shown = {
        "file_id": file["id"],
        "name": _name(file, redact),
        "type": _kind(file),
        "modified": _when(file),
        "owner": redact(_owner(file)),
        "link": file.get("webViewLink"),
    }
    return {k: v for k, v in shown.items() if v}


def _target(file: dict[str, Any]) -> dict[str, Any]:
    """바로가기면 그것이 가리키는 파일."""
    target = file.get("shortcutDetails") or {}
    if not target.get("targetId"):
        return file
    return {**file, "id": target["targetId"], "mimeType": target.get("targetMimeType")}


def _error(response: httpx.Response) -> str:
    if response.status_code == 404:
        return "드라이브에 없거나 이 계정으로 볼 수 없는 파일입니다. drive_search 로 다시 확인하세요"
    # 구글 문서에서 이 이름은 확인하지 못했다. 아래로 보내면 …imitExceeded 라서 잠시 막은 것으로 읽는다.
    if reason_of(response) == "exportSizeLimitExceeded":
        return f"구글이 10MB 가 넘는 문서는 내보내 주지 않아 읽을 수 없습니다. {OPEN_IT}"
    return error_text(response, "Google Drive", LIBRARY)


class GoogleDrive:
    def __init__(self, google: Connector, store: Store, redact: Callable[[str], str]) -> None:
        self._google = google
        self._store = store
        self._redact = redact
        # 마지막에 읽은 파일의 id, 고친 때, 글. 이어 읽을 때마다 다시 받지 않는다.
        self._last: tuple[str, Any, FileRecord] | None = None

    async def _get(self, path: str, params: dict[str, str], **kwargs: Any) -> httpx.Response:
        try:
            response = await self._google.request(DRIVE_READ, "GET", f"{API}{path}", params=params, **kwargs)
        except httpx.HTTPError:
            raise ToolError("Google Drive 에 연결하지 못했습니다. 잠시 뒤 다시 시도하세요") from None
        if response.status_code != 200:
            raise ToolError(_error(response))
        return response

    # --- 찾기 ---

    async def _find(self, condition: str, limit: int, order: str = "") -> tuple[list[dict[str, Any]], bool]:
        """찾은 파일과, 보이지 않은 것이 더 있는지."""
        params = {
            "q": f"{condition} and trashed = false" if condition else "trashed = false",
            "pageSize": str(limit),
            "fields": f"nextPageToken,incompleteSearch,files({FIELDS})",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
            **({"orderBy": order} if order else {}),
        }
        found: list[dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            page = (await self._get("", params)).json()
            found += page.get("files") or []
            params["pageToken"] = page.get("nextPageToken") or ""
            if not params["pageToken"] or len(found) >= limit:
                break
        more = bool(params["pageToken"] or page.get("incompleteSearch") or len(found) > limit)
        return [_target(file) for file in found[:limit]], more

    async def search(self, arguments: dict[str, Any]) -> str:
        query = unicodedata.normalize("NFC", text_argument(arguments, "query") or "")
        # 큰따옴표는 검색식에서 '이 순서 그대로' 라는 뜻이라 뺀다.
        words = query.replace('"', " ").split()
        words, unused = words[:MAX_WORDS], words[MAX_WORDS:]
        folder = text_argument(arguments, "folder_id")
        inside = f"{_quoted(folder)} in parents" if folder else ""
        latest = "modifiedTime desc"
        if words:
            # 이름에 있는 것은 최근에 고친 것부터 받는다. 내용으로 찾으며 차례를 함께 청하면 거절하는 것으로 알려져(문서에서는
            # 확인하지 못했다) 차례 없이 받아 여기서 늘어놓는다.
            (named, more_named), (inner, more_inner) = await asyncio.gather(
                *(
                    self._find(" and ".join(filter(None, (_all(field, words), inside))), SHOWN_EACH, order)
                    for field, order in (("name", latest), ("fullText", ""))
                )
            )
            inner.sort(key=lambda file: str(file.get("modifiedTime")), reverse=True)
            files, more = [*named, *inner], more_named or more_inner
        else:
            files, more = await self._find(inside, 2 * SHOWN_EACH, latest)
        shown: dict[str, dict[str, Any]] = {}
        for file in files:
            shown.setdefault(file["id"], _shown(file, self._redact))
        result: dict[str, Any] = {"files": list(shown.values())}
        if words and shown:
            result["order"] = "이름에 그 말이 있는 파일이 먼저이고, 내용에만 있는 파일이 뒤이다. 저마다 최근에 고친 것부터"
        if more:
            result["more"] = "이것이 전부가 아니다. 맞는 파일이 더 있으니, 찾는 것이 없으면 낱말을 더해 좁혀 다시 찾는다"
        if unused:
            result["unused"] = f"낱말은 {MAX_WORDS}개까지만 찾는다. 이 말은 쓰지 않았으니 맞는지는 읽어 확인한다: {' '.join(unused)}"
        if not shown:
            result["note"] = (
                "찾은 파일이 없습니다. 낱말을 줄이거나 다른 말로 찾으세요. 이름이 IMG_1234.jpg 같은 사진이나 스캔본은 있어도 "
                "나오지 않을 수 있으니, 끝내 못 찾으면 없다고 하지 말고 찾지 못했다고 답하세요"
            )
        return json.dumps(result, ensure_ascii=False)

    # --- 받기 ---

    async def _about(self, file_id: str) -> dict[str, Any]:
        """받을 수 있는 파일의 정보. 폴더처럼 받을 내용이 없거나 너무 크면 알린다."""
        for _ in range(2):
            path = f"/{quote(file_id, safe='')}"
            file = (await self._get(path, {"fields": FIELDS, "supportsAllDrives": "true"})).json()
            if file.get("mimeType") != SHORTCUT:
                break
            file_id = _target(file)["id"]
        mime = str(file.get("mimeType"))
        if mime == FOLDER:
            raise ToolError("폴더입니다. drive_search 의 folder_id 에 이 id 를 넣어 안의 파일을 찾으세요")
        if mime.startswith(GOOGLE) and mime not in EXPORTS:
            raise ToolError(f"이 종류의 구글 파일은 읽을 수 없습니다. {OPEN_IT}")
        if (file.get("capabilities") or {}).get("canDownload") is False:
            raise ToolError(f"파일 주인이 내려받기를 막아 두어 읽을 수 없습니다. {OPEN_IT}")
        if int(file.get("size") or 0) > MAX_FILE_BYTES and mime not in EXPORTS:
            raise ToolError(f"{MAX_FILE_BYTES // 1024 // 1024}MB 보다 큰 파일은 읽을 수 없습니다. {OPEN_IT}")
        return file

    async def _receive(
        self, file: dict[str, Any], open_: Callable[[str, str, bytes], Awaitable[FileRecord]]
    ) -> FileRecord:
        path = f"/{quote(file['id'], safe='')}"
        # 긴 이름은 뒤에서 자르므로 그 전에 가린다. '2026/12/28 회의록' 의 빗금을 그대로 두면 경로로 보고 앞을 뺀다.
        name = HIDDEN.sub("○○○", _name(file, self._redact)).replace("/", "-")
        if file["mimeType"] in EXPORTS:
            suffix = EXPORTS[file["mimeType"]]
            path, params = f"{path}/export", {"mimeType": MIMES[suffix]}
            name += suffix
        else:
            params = {"alt": "media", "supportsAllDrives": "true"}
        response = await self._get(path, params, timeout=DOWNLOAD_SECONDS)
        try:
            received = await open_(new_id("file"), name, response.content)
        except FileRejected as exc:
            raise ToolError(f"{name}: {exc}. {OPEN_IT}") from None
        if received.kind == "image" and ONLY_FOR_USER_MARK in received.data[:1_000]:
            received.images.clear()
        return received

    async def read(self, arguments: dict[str, Any]) -> ToolResult:
        file = await self._about(_file_id(arguments))
        page, version = arguments.get("page", 1), file.get("modifiedTime")
        if page != 1 and self._last is not None and self._last[:2] == (file["id"], version):
            received = self._last[2]
        else:
            received = await self._receive(file, read_upload)
            self._last = file["id"], version, replace(received, data=b"", images=[])
        pages = max(len(received.pages), 1)
        if type(page) is not int or not 1 <= page <= pages:
            raise ToolError(f"page 는 1부터 {pages}까지입니다")
        text, more = read_pages(received, page, READ_MAX_CHARS, self._redact)
        lines = [f"{_name(file, self._redact)} ({_kind(file)}, {_when(file)} 고침)", text]
        if more is not None:
            lines.append(f"(더 있다. page={more} 로 이어 읽는다)")
        images = tuple(received.images) if page == 1 else ()
        if images:
            lines.append(f"(사진 {len(images)}장을 이어서 붙였다)")
        elif received.kind == "image":
            lines.append(f"({ONLY_FOR_USER} 볼 수 없다)")
        return ToolResult("\n".join(line for line in lines if line), images)

    async def attach(self, arguments: dict[str, Any]) -> str:
        made = room_for_file()
        # 사용자가 열어 볼 파일이라, 웹사이트에서 내려받은 것처럼 매크로가 든 문서는 막고 암호가 걸린 문서는 그대로 준다.
        file = await self._receive(await self._about(_file_id(arguments)), read_download)
        await self._store.add_file(file)
        made.append(file.info)
        return f"이번 답에 붙였습니다: {file.id}: {file.name}"


def _file_id(arguments: dict[str, Any]) -> str:
    file_id = text_argument(arguments, "file_id")
    # 점만 있으면 파일이 아니라 목록이나 그 위의 주소가 된다.
    if not file_id or not file_id.strip("."):
        raise ToolError("file_id 가 필요합니다. drive_search 로 찾으세요")
    return file_id


def build_drive_tools(google: Connector, store: Store, redact: Callable[[str], str]) -> list[Tool]:
    drive = GoogleDrive(google, store, redact)
    file_id = {"type": "string", "description": "drive_search 의 file_id. 링크를 받았으면 /d/ 뒤의 글자"}

    def tool(
        name: str, title: str, description: str, properties: dict[str, Any], required: list[str], **kw: Any
    ) -> Tool:
        schema = {"type": "object", "properties": properties, "required": required}
        return Tool(
            ToolSpec(name, description, schema), s.RiskLevel.LOW, title=title, returns_untrusted=True, **kw
        )

    return [
        tool(
            "drive_search",
            "드라이브 파일 찾기",
            "사용자의 Google 드라이브에서 파일을 이름과 내용으로 찾는다. 내용이 필요하면 drive_read 로 읽는다. 드라이브의 "
            "파일을 만들거나 고치거나 옮기거나 지우거나 공유하는 툴은 없으니, 부탁받으면 못 한다고 답한다.",
            {
                "query": {"type": "string", "description": "모두 들어 있어야 하는 낱말. 비우면 최근 파일"},
                "folder_id": {"type": "string", "description": "이 폴더 바로 안에서만 찾을 때. 찾은 폴더의 file_id"},
            },
            [],
            handler=drive.search,
        ),
        tool(
            "drive_read",
            "드라이브 파일 읽기",
            "드라이브의 구글 문서, 시트, 슬라이드와 PDF, 워드, 엑셀, 파워포인트, 한글, 글, 사진을 읽는다. 시트의 합계를 "
            "물으면 필요한 줄을 끝까지 읽고 calculate 로 더한다.",
            {
                "file_id": file_id,
                "page": {"type": "integer", "minimum": 1, "description": "읽기 시작할 쪽"},
            },
            ["file_id"],
            handler=drive.read,
        ),
        tool(
            DRIVE_ATTACH,
            "드라이브 파일 붙이기",
            "드라이브의 파일을 이번 답에 붙인다. 사용자가 파일을 달라고 할 때만 쓴다. 구글 문서, 시트, 슬라이드는 워드, "
            "엑셀, 파워포인트 파일로 바꿔 붙인다.",
            {"file_id": file_id},
            ["file_id"],
            handler=drive.attach,
            changes=True,
        ),
    ]
