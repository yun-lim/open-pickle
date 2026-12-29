"""그림이나 사진 위에 글자를 얹는다.

그림 모델은 한글을 거의 틀리게 그린다. 그래서 글자는 PDF 를 조판하는 브라우저가 같은 한글 글꼴로 쓴다.
"""
from __future__ import annotations

import asyncio
import base64
import io
import math
import re
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path
from typing import Any

from PIL import Image

from . import schemas as s
from .agent import WRITE_ON_IMAGE
from .documents import FONTS
from .files import ONLY_FOR_USER, FileRecord, read_upload
from .router import ToolSpec
from .store import Store, new_id
from .tools.browser_worker import BrowserLoadError, BrowserToolError
from .tools.files import room_for_file
from .tools.registry import Tool, ToolError

MAX_CHARS = 200
MAX_LINES = 6
DRAW_SECONDS = 30.0
JPEG_QUALITY = 92
# 첫 줄의 가장 큰 크기(그림의 짧은 변에 견준 비율)와, 첫 줄에 견준 나머지 줄의 크기
LARGEST = 0.13
REST = 0.5
LINE_HEIGHT = 1.3
SPACE = 0.35
SMALLER = 0.7
# 글자가 덮는 높이와 양옆에 비우는 폭 (그림에 견준 비율)
TALLEST = 0.45
SIDE = 0.07
# 이보다 긴 낱말은 줄을 나눠도 된다. 한글로 센 글자 수다.
LONG_WORD = 12
PLACES = {"top": "flex-start", "center": "center", "bottom": "flex-end"}
PLACE_NAMES = {"top": "위", "center": "가운데", "bottom": "아래"}
PARAMETERS = {
    "text": {
        "type": "string",
        "maxLength": MAX_CHARS,
        "description": f"그림 위에 얹을 글자. 사용자가 쓴 그대로 적고, 줄을 바꾸면 {MAX_LINES}줄까지 된다. 첫 줄은 크게, "
        "나머지는 작게 나온다. 예: 그랜드 오픈\\n5월 3일 토요일 오전 10시",
    },
    "position": {
        "type": "string",
        "enum": list(PLACES),
        "description": "글자를 놓을 곳. 비우면 아래(bottom)",
    },
}

# 글자를 넣기 전 그림의 이름에 붙이는 말
PLAIN = " (글자 없음)"
_PLAIN_ID = re.compile(r"글자를 넣기 전 그림: (file_\w+)")

# 바탕이 무엇이든 글자와의 명암비가 4.5 를 넘도록, 글자 뒤에 반투명한 띠를 깔고 가장자리를 흐린다.
_ON_DARK = ("#fff", "rgba(0, 0, 0, .55)")
_ON_LIGHT = ("#161616", "rgba(255, 255, 255, .6)")
_PAGE = """<!doctype html><html lang="ko"><meta charset="utf-8"><style>
body {{ margin: 0; height: 100vh; display: flex; flex-direction: column; justify-content: {place};
  overflow: hidden }}
img {{ position: fixed; inset: 0; width: 100%; height: 100%; z-index: -1 }}
div {{ padding: {pad}px {side}px; text-align: center; color: {ink}; background: {shade};
  box-shadow: 0 0 {fade}px {half}px {shade}; font: 700 {rest}px/{line} {fonts};
  word-break: keep-all; overflow-wrap: anywhere; text-wrap: balance }}
h1, p {{ margin: 0; text-shadow: 0 0 .2em {shade} }}
h1 {{ font-size: {size}px }}
</style><img src="data:image/jpeg;base64,{photo}"><div><h1>{first}</h1>{others}</div></html>"""

Draw = Callable[..., Awaitable[bytes]]


@dataclass(frozen=True)
class Lettering:
    lines: tuple[str, ...]
    position: str


def lettering_in(arguments: dict[str, Any], redact: Callable[[str], str]) -> Lettering | None:
    """얹을 글자. 적지 않았으면 None."""
    text, position = arguments.get("text") or "", arguments.get("position") or "bottom"
    if not isinstance(text, str) or len(text) > MAX_CHARS:
        raise ToolError(f"text 는 {MAX_CHARS}자 이하의 글이어야 합니다")
    if position not in PLACES:
        raise ToolError(f"position 은 {', '.join(PLACES)} 가운데 하나여야 합니다")
    if redact(text) != text:
        raise ToolError("볼트에 있는 값은 그림에 넣을 수 없습니다")
    lines = tuple(filter(None, (" ".join(line.split()) for line in text.splitlines())))
    if len(lines) > MAX_LINES:
        raise ToolError(f"text 는 {MAX_LINES}줄까지 넣을 수 있습니다")
    return Lettering(lines, position) if lines else None


def _wide(text: str) -> float:
    """글자의 폭을 글자 크기에 견준 값. 글꼴이 달라도 넘치지 않게 넉넉히 센다."""
    return sum(
        1.0 if unicodedata.east_asian_width(c) in "WF" else 0.8 if c.isupper() else 0.65 for c in text
    )


def _rows(line: str, em: float) -> int:
    """폭이 글자 크기의 em 배인 자리에 몇 줄로 들어가는지."""
    rows, left = 1, em
    for word in line.split():
        wide = _wide(word)
        if wide > left and left < em:
            rows, left = rows + 1, em
        rows += max(math.ceil(wide / em) - 1, 0)
        left -= wide % em + SPACE
    return rows


def _size(lines: tuple[str, ...], width: int, height: int) -> tuple[float, float]:
    """자리에 들어가는 가장 큰 첫 줄의 크기와, 글자 전체의 높이."""
    room = width * (1 - 2 * SIDE)
    size = min(width, height) * LARGEST
    # 조금만 줄이면 첫 줄이 나뉘지 않을 때는 줄인다.
    in_one_row = 0.99 * room / (_wide(lines[0].replace(" ", "")) + SPACE * lines[0].count(" "))
    if SMALLER * size < in_one_row < size:
        size = in_one_row
    while True:
        sizes = [size] + [size * REST] * (len(lines) - 1)
        tall = sum(_rows(line, room / em) * em for line, em in zip(lines, sizes, strict=True))
        words = [
            min(_wide(word), LONG_WORD) * em
            for line, em in zip(lines, sizes, strict=True)
            for word in line.split()
        ]
        if tall * LINE_HEIGHT <= height * TALLEST and max(words) <= room:
            return size, tall * LINE_HEIGHT
        size *= 0.95


def _is_light(image: Image.Image, position: str, tall: float) -> bool:
    top = {"top": 0.0, "center": (image.height - tall) / 2, "bottom": image.height - tall}[position]
    band = image.convert("L").crop((0, int(top), image.width, math.ceil(top + tall)))
    return band.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0)) > 140


def page_with(photo: bytes, lettering: Lettering) -> tuple[str, int, int]:
    """그림과 글자를 함께 놓은 HTML 과 그 크기."""
    with Image.open(io.BytesIO(photo)) as image:
        width, height = image.size
        size, tall = _size(lettering.lines, width, height)
        pad = size * 0.6
        ink, shade = _ON_LIGHT if _is_light(image, lettering.position, tall + 2 * pad) else _ON_DARK
    first, *others = map(escape, lettering.lines)
    page = _PAGE.format(
        place=PLACES[lettering.position],
        pad=pad,
        side=width * SIDE,
        ink=ink,
        shade=shade,
        fade=size * 1.2,
        half=size * 0.6,
        size=size,
        rest=size * REST,
        line=LINE_HEIGHT,
        fonts=FONTS,
        photo=base64.b64encode(photo).decode(),
        first=first,
        others="".join(f"<p>{line}</p>" for line in others),
    )
    return page, width, height


async def put_text(
    draw: Draw, picture: FileRecord, lettering: Lettering, *, file_id: str, title: str
) -> FileRecord:
    """picture 에 글자를 얹은 새 그림. 얹은 글자와 picture 의 id 를 파일의 글로 남겨 찾고 고칠 수 있게 한다."""
    page, width, height = page_with(picture.images[0], lettering)
    try:
        async with asyncio.timeout(DRAW_SECONDS):
            data = await draw(page, width=width, height=height, scale=1, quality=JPEG_QUALITY)
    except TimeoutError:
        raise BrowserLoadError("그림에 글자를 넣는 데 너무 오래 걸려 멈췄습니다") from None
    file = await read_upload(file_id, f"{title}.jpg", data)
    note = "\n".join(["얹은 글자:", *lettering.lines, f"글자를 넣기 전 그림: {picture.id}"])
    return replace(file, pages=[note], made=True)


def without_text(picture: FileRecord) -> FileRecord:
    """이미 글자를 얹은 그림에 또 얹거나, 그것을 모델에 고치게 하면 글자가 겹치거나 뭉개진다."""
    if found := _PLAIN_ID.search("\n".join(picture.pages)):
        raise ToolError(
            f"{picture.id} 에는 이미 글자를 얹었습니다. 글자를 넣기 전 그림 {found[1]} 로 다시 부르세요"
        )
    return picture


def build_text_tool(store: Store, redact: Callable[[str], str], draw: Draw) -> Tool:
    async def write(arguments: dict[str, Any]) -> str:
        lettering = lettering_in(arguments, redact)
        if lettering is None:
            raise ToolError("text 를 적어 주세요")
        made = room_for_file()
        picture = await store.get_file(str(arguments.get("file_id")))
        if picture is None or (picture.message_id is None and picture.info not in made):
            raise ToolError("그런 파일이 없습니다. file_search 로 file_id 를 찾으세요")
        if picture.kind != "image":
            raise ToolError(f"사진이나 그림에만 넣을 수 있습니다: {picture.name}")
        if not picture.images:
            raise ToolError(f"{ONLY_FOR_USER} 글자를 넣을 수 없습니다: {picture.name}")
        title = Path(without_text(picture).name).stem.removesuffix(PLAIN)
        try:
            file = await put_text(draw, picture, lettering, file_id=new_id("file"), title=title)
        except BrowserToolError as exc:
            raise ToolError(str(exc)) from None
        await store.add_file(file)
        made.append(file.info)
        return (
            f"글자를 넣어 이번 답에 붙였습니다: {file.id}: {file.name}. 글자를 또 바꿀 때는 글자를 넣기 전 그림 "
            f"{picture.id} 를 쓴다"
        )

    return Tool(
        ToolSpec(
            WRITE_ON_IMAGE,
            "사진이나 만든 그림은 그대로 두고 그 위에 글자만 얹는다. 붙인 사진에 글자를 넣어 달라거나, 만든 그림의 글자를 "
            "고치거나 옮겨 달라고 할 때 쓴다. 바로 되고, 한글도 틀리지 않으며, 밖으로 나가는 것이 없다. 색과 글꼴은 고를 수 "
            "없고 배경에 맞춰 잘 보이게 정해진다.",
            {
                "type": "object",
                "properties": {
                    "file_id": {
                        "type": "string",
                        "description": "글자를 넣을 사진이나 그림. 이미 글자를 얹은 그림이면 글자를 넣기 전 그림의 id",
                    },
                    **PARAMETERS,
                },
                "required": ["file_id", "text"],
            },
        ),
        s.RiskLevel.LOW,
        write,
        title="그림에 글자 넣기",
        changes=True,
    )
