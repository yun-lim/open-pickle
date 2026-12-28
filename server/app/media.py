"""그림과 영상 만들기에 함께 쓰는 것: 언제 무엇을 할 수 있다고 말할지, 대화에 남길 글, 인자 읽기."""
from __future__ import annotations

import re
from typing import Any

from . import schemas as s
from .agent import CREATE_IMAGE, CREATE_VIDEO
from .files import FileRecord
from .store import Store
from .tools.registry import ToolError, ToolRegistry

TITLE_MAX_CHARS = 60
MEDIA_ASKED = re.compile(
    "그림|그려|그리기|이미지|사진|일러스트|로고|포스터|배너|썸네일|영상|비디오|애니메이션"
    "|image|picture|photo|logo|video",
    re.IGNORECASE,
)
VIDEO_ASKED = re.compile("영상|비디오|애니메이션|video", re.IGNORECASE)
NOT_LINKED = (
    "그림과 영상 만들기는 아직 연결되지 않았다. 부탁받으면 아직 연결되지 않아 만들 수 없다고 말하고, "
    "글자로 그리거나 다른 파일로 대신하지 않는다."
)
ONLY_IN_CHAT = "그림과 영상은 사용자가 대화에서 부탁할 때만 만들 수 있고 지금은 만들 수 없다."
NO_VIDEO = "영상 만들기는 이 서버에서 꺼 두었다. 부탁받으면 만들 수 없다고 말하고 그림으로 대신하지 않는다."


class MediaFailed(Exception):
    """그림이나 영상을 받지 못했다. 메시지는 사용자에게 그대로 보여 준다."""


def media_rule(said: str, server: ToolRegistry, now: ToolRegistry) -> str:
    """그림과 영상을 부탁받았는데 만들 수 없을 때 할 말. server 는 서버에 있는 툴, now 는 지금 쓸 수 있는 툴이다.

    모든 요청이 길어지지 않게 그런 말(said)을 했을 때만 돌려준다.
    """
    if not MEDIA_ASKED.search(said):
        return ""
    if server.get(CREATE_IMAGE) is None:
        return NOT_LINKED
    if now.get(CREATE_IMAGE) is None:
        return ONLY_IN_CHAT
    return NO_VIDEO if VIDEO_ASKED.search(said) and now.get(CREATE_VIDEO) is None else ""


def media_report(title: str, failure: str = "") -> str:
    return f"{title}을 만들지 못했습니다.\n\n{failure}" if failure else f"{title}을 만들었습니다."


def media_record(tool_name: str, file: s.FileInfo) -> str:
    """대화에 남길 툴 기록. 다음 답에서 다시 보거나 고칠 수 있게 file_id 를 적는다."""
    done = "그려" if tool_name == CREATE_IMAGE else "만들어"
    return f"{tool_name}: 다 {done} 대화에 붙였습니다: {file.id}: {file.name}"


def text_in(arguments: dict[str, Any], name: str, limit: int) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{name} 을 적어 주세요")
    if len(value) > limit:
        raise ToolError(f"{name} 은 {limit:,}자 이하여야 합니다")
    return value.strip()


def title_in(arguments: dict[str, Any]) -> str:
    return " ".join(text_in(arguments, "title", TITLE_MAX_CHARS).split())


async def photo_of(store: Store, file_id: object) -> FileRecord:
    """대화에 붙은 사진."""
    file = await store.get_file(str(file_id))
    if file is None or file.message_id is None:
        raise ToolError(f"그런 파일이 없습니다: {file_id}. file_search 로 file_id 를 찾으세요")
    if file.kind != "image":
        raise ToolError(f"사진만 쓸 수 있습니다: {file.name}")
    return file
