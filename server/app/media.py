"""그림과 영상 만들기에 함께 쓰는 것: 언제 무엇을 할 수 있다고 말할지, 대화에 남길 글, 인자 읽기."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .agent import CREATE_IMAGE, CREATE_VIDEO, RECEIVE_VIDEO, WRITE_ON_IMAGE
from .files import ONLY_FOR_USER, FileRecord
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
    "그림 그리기, 사진 고치기, 영상 만들기는 아직 연결되지 않았다. 부탁받으면 아직 연결되지 않아 할 수 없다고 "
    "말하고, 글자로 그리거나 다른 파일로 대신하지 않는다."
)
ONLY_IN_CHAT = "그림과 영상은 사용자가 대화에서 부탁할 때만 만들 수 있고 지금은 만들 수 없다."
TEXT_ONLY = f"사진에 글자를 넣는 것은 {WRITE_ON_IMAGE} 로 지금도 할 수 있다."
NO_VIDEO = "영상 만들기는 이 서버에서 꺼 두었다. 부탁받으면 만들 수 없다고 말하고 그림으로 대신하지 않는다."
TAKEN_ONLY = f"끄기 전에 맡긴 영상은 {RECEIVE_VIDEO} 로 다시 받을 수 있다."


class MediaFailed(Exception):
    """그림이나 영상을 받지 못했다. 메시지는 사용자에게 그대로 보여 준다."""


@dataclass(frozen=True)
class Made:
    file: FileRecord
    # 글자를 얹었으면 그 전의 그림. 사용자에게는 보이지 않고, 글자나 그림을 고칠 때 쓴다.
    plain: FileRecord | None = None
    # 답에 덧붙일 말
    note: str = ""


def media_rule(said: str, server: ToolRegistry, now: ToolRegistry) -> str:
    """그림과 영상을 부탁받았는데 만들 수 없을 때 할 말. server 는 서버에 있는 툴, now 는 지금 쓸 수 있는 툴이다.

    모든 요청이 길어지지 않게 그런 말(said)을 했을 때만 돌려준다.
    """
    if not MEDIA_ASKED.search(said):
        return ""
    if now.get(CREATE_IMAGE) is not None:
        if now.get(CREATE_VIDEO) is not None or not VIDEO_ASKED.search(said):
            return ""
        return NO_VIDEO if now.get(RECEIVE_VIDEO) is None else f"{NO_VIDEO} {TAKEN_ONLY}"
    rule = NOT_LINKED if server.get(CREATE_IMAGE) is None else ONLY_IN_CHAT
    return rule if now.get(WRITE_ON_IMAGE) is None else f"{rule} {TEXT_ONLY}"


def media_report(title: str, why: str, failed: bool) -> str:
    report = f"{title}을 만들지 못했습니다." if failed else f"{title}을 만들었습니다."
    return f"{report}\n\n{why}" if why else report


def media_record(tool_name: str, made: Made) -> str:
    """대화에 남길 툴 기록. 다음 답에서 다시 보거나 고칠 수 있게 file_id 를 적는다."""
    done = "그려" if tool_name == CREATE_IMAGE else "만들어"
    record = f"{tool_name}: 다 {done} 대화에 붙였습니다: {made.file.id}: {made.file.name}"
    if made.plain is None:
        return record
    return (
        f"{record}. 글자를 넣기 전 그림은 {made.plain.id} 이다. 글자를 고칠 때는 {WRITE_ON_IMAGE} 에, 그림을 고칠 "
        f"때는 {CREATE_IMAGE} 에 이것을 넣는다"
    )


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
        raise ToolError(f"사진만 고칠 수 있습니다: {file.name}")
    if not file.images:
        raise ToolError(f"{ONLY_FOR_USER} 고칠 수 없습니다: {file.name}")
    return file
