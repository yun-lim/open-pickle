"""열어 둔 웹페이지를 사진으로 찍어 이번 답에 붙인다 (browser_photo).

- 사진은 사용자에게만 간다. 모델에는 붙였다는 것만 알리고, 모델에 보일 그림(FileRecord.images)도 두지 않아
  read_file 이나 다음 차례의 대화로도 가지 않는다.
- 사진은 DB 에 남는다. 그래서 모델에 숨기는 값(browser_session.is_private, 사용자가 넘겨받아 적은 글, 볼트 값)은
  사진에서도 가린다. 이 세션에서 넣은 볼트 값은 본문에서 가리지 않는 짧은 이름과 유효기간까지 가린다.
- 페이지 안을 고쳐 가리지 않고, 가릴 글의 자리를 재서 찍은 그림 위에 덮는다. 페이지에서 가리면 그 페이지가
  어느 글이 볼트 값과 같은지 알아낼 수 있다. 모델이 찾는 글(around)도 페이지에 넘기지 않는다.
- 그림이나 canvas 속의 글과 닫힌 shadow DOM 의 글은 읽을 수 없어 가리지 못한다.
- 창의 크기는 바꾸지 않는다. 크기가 바뀌면 새로 고치는 페이지가 있고, 폼을 보내 받은 화면이면 같은 주문이 다시 들어간다.
  긴 페이지는 스크롤하며 나눠 찍어 이어 붙인다.
"""
from __future__ import annotations

import asyncio
import base64
import io
import re
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, replace
from typing import Any

from PIL import Image, ImageDraw

from .. import schemas as s
from ..agent import PAGE_PHOTO
from ..files import ONLY_FOR_USER_MARK, FileRecord, clean_name
from ..media import title_in
from ..router import ToolSpec
from ..store import Store, new_id
from ..vault import Vault
from .browser_session import (
    DESCRIBE_JS,
    SAFE_METHODS,
    BrowserSessions,
    Session,
    element_key,
    is_private,
    request_address,
)
from .browser_worker import read_value
from .files import room_for_file
from .registry import Tool, ToolError

# 한 장에 담는 높이 (CSS 픽셀). 더 긴 페이지는 위쪽만 찍는다.
MAX_HEIGHT = 3_600
# 부분만 찍을 때, 찾은 글을 담은 덩어리가 이보다 작으면 그 바깥 덩어리를 찍는다.
PART_WIDTH, PART_HEIGHT = 320, 160
PADDING = 16
# 폰에서 키워 봐도 글자가 또렷하게 두 배로 찍는다. 크면 이만큼의 화소까지만 키운다.
MAX_SCALE = 2
MAX_PIXELS = 6_000_000
JPEG_QUALITY = 85
COVER = (128, 128, 136)
COVER_MARGIN = 2
MAX_AROUND_CHARS = 100
# 찍는 동안 가릴 자리가 바뀌면 조금 쉬었다가 이만큼까지 다시 찍는다. 천천히 나타나는 글은 1초 안팎이면 멈춘다.
TRIES, REST_SECONDS = 4, 0.4
# 긴 글이 든 페이지는 읽는 데 몇 초가 걸린다. 광고처럼 답하지 않는 프레임은 오래 기다리지 않는다.
PAGE_SECONDS, FRAME_SECONDS = 10, 3
PHOTO_SECONDS = 40
# 스크롤할 때마다, 그때부터 받는 그림을 이만큼까지 기다린다.
IMAGES_MS = 2_500
# 스크롤을 되돌린 뒤, 페이지가 그 스크롤에 답해 보내는 것까지 끊는다.
SETTLE_SECONDS = 0.3

HIDDEN = "비밀번호나 직접 적은 값처럼 숨길 곳은 사진에서 가렸습니다."
CUT = "길어서 일부만 찍었습니다. 다른 곳이 필요하면 around 에 그곳의 글을 적으세요."
SHIFTED = (
    "찍는 사이에 페이지의 길이가 바뀌어 일부만 찍었습니다. 가운데에 빠진 줄이 있을 수 있으니, 중요한 곳은 around 로 따로 "
    "찍으세요."
)
STOPPED = (
    "스크롤하는 동안 페이지가 보내려던 요청을 막았습니다. 그 때문에 화면에 오류나 실패가 나올 수 있으니, 그것만 보고 "
    "실패했다고 답하지 마세요."
)

# 칸의 지금 값과 자리, 글의 낱말과 창에 들어온 낱말마다의 자리. 어느 것을 가릴지는 서버가 정한다. 긴 글의 낱말을 모두
# 재면 몇 초가 걸려 창 밖의 것은 재지 않는다. labels 는 글 요소가 아닌데 글이 보이는 것(펼쳐진 목록의 항목, 받지 못한
# 그림의 이름)이다.
SEE_JS = r"""
() => {
  const describe = DESCRIBE;
  const box = r => [r.x, r.y, r.width, r.height];
  const shown = r => r.width > 0 && r.height > 0;
  const visible = el => getComputedStyle(el).visibility === 'visible';
  const blockOf = el => {
    while (el && /^(inline|contents)/.test(getComputedStyle(el).display)) el = el.parentElement;
    return el;
  };
  const range = document.createRange(), roots = [document.documentElement];
  const fields = [], words = [], spots = [], labels = [];
  let block, spaced = true;
  while (roots.length) {
    const walker = document.createTreeWalker(roots.pop(), NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let node = walker.currentNode; node; node = walker.nextNode()) {
      if (node.shadowRoot) roots.push(node.shadowRoot);
      if (node.nodeType === Node.ELEMENT_NODE &&
          node.matches('input, textarea, select, [contenteditable]:not([contenteditable=false])') &&
          shown(node.getBoundingClientRect()) && visible(node)) fields.push(node);
      const label = node.nodeName === 'OPTION' ? node.label
        : node.nodeName === 'IMG' && node.complete && !node.naturalWidth ? node.alt : '';
      if (label && shown(node.getBoundingClientRect()) && visible(node))
        labels.push([label, box(node.getBoundingClientRect())]);
      if (node.nodeName === 'BR') block = null;
      if (node.nodeType !== Node.TEXT_NODE) continue;
      const parent = node.parentElement || node.getRootNode().host;
      range.selectNodeContents(node);
      const lines = [...range.getClientRects()].filter(shown);
      if (!lines.length || !visible(parent)) continue;
      const near = lines.some(r => r.bottom > 0 && r.top < innerHeight);
      const inside = blockOf(parent);
      let gap = inside !== block ? '\n' : spaced || /^\s/.test(node.data) ? ' ' : '';
      for (const word of node.data.matchAll(/\S+/g)) {
        const spot = [parent, node, word.index, word.index + word[0].length];
        if (near) {
          range.setStart(node, spot[2]);
          range.setEnd(node, spot[3]);
        }
        words.push([gap, word[0], near ? [...range.getClientRects()].filter(shown).map(box) : []]);
        spots.push(spot);
        gap = ' ';
      }
      block = inside;
      spaced = /\s$/.test(node.data);
    }
  }
  const about = describe(fields).map((info, i) => ({
    ...info, text: info.kind === 'button' ? fields[i].value : info.value || fields[i].placeholder,
    box: box(fields[i].getBoundingClientRect()),
  }));
  return {spots, seen: {size: [innerWidth, innerHeight], fields: about, words, labels}};
}
""".replace("DESCRIBE", DESCRIBE_JS.strip())
# 프레임이 바깥 페이지의 어디에 있는지. inner 는 프레임 안의 페이지가 그려지는 자리이다. straight 가 거짓이면 돌리거나
# 뒤집은 프레임이다.
OWNER_JS = """
el => {
  const r = el.getBoundingClientRect(), style = getComputedStyle(el);
  const edge = side => parseFloat(style['border' + side + 'Width']) + parseFloat(style['padding' + side]);
  let straight = true;
  for (let up = el; up; up = up.assignedSlot || up.parentElement || up.getRootNode().host) {
    const {transform, rotate, scale, offsetPath} = getComputedStyle(up), m = new DOMMatrix(transform);
    if (m.a <= 0 || m.d <= 0 || m.b || m.c || rotate !== 'none' || scale !== 'none' || offsetPath !== 'none')
      straight = false;
  }
  return {
    shown: r.width > 0 && r.height > 0 && style.visibility === 'visible', straight,
    outer: [r.x, r.y, r.width, r.height],
    inner: [r.x + edge('Left'), r.y + edge('Top'), r.width - edge('Left') - edge('Right'),
            r.height - edge('Top') - edge('Bottom')],
  };
}
"""
BLOCK_JS = """
({spots}, [index, width, height, most]) => {
  let el = spots[index][0];
  for (;;) {
    const r = el.getBoundingClientRect(), up = el.parentElement || el.getRootNode().host;
    if (r.width >= width && r.height >= height || !up || up === document.body ||
        up.getBoundingClientRect().height > most) return el;
    el = up;
  }
}
"""
BOX_JS = "el => { const r = el.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; }"
# 낱말이 있는 줄을 창의 가운데로 옮긴다.
LINE_JS = """
({spots}, index) => {
  const [, node, start, end] = spots[index], range = document.createRange();
  range.setStart(node, start);
  range.setEnd(node, end);
  scrollBy({top: range.getBoundingClientRect().y - innerHeight / 2, behavior: 'instant'});
}
"""
# 찍느라 옮긴 스크롤을 되돌리는 함수
SCROLLS_JS = """
() => {
  const kept = [...document.querySelectorAll('*')]
    .filter(el => el.scrollHeight > el.clientHeight || el.scrollWidth > el.clientWidth)
    .map(el => [el, el.scrollTop, el.scrollLeft]);
  return () => kept.forEach(([el, top, left]) => {
    if (el.scrollTop !== top || el.scrollLeft !== left) el.scrollTo({top, left, behavior: 'instant'});
  });
}
"""
# 창의 위아래에 붙어 있는 머리띠와 막대를 뺀, 글이 지나가는 자리의 위와 아래. 창을 덮은 알림창이 떠 있으면 위가 아래보다
# 아래에 있다. el 은 그 안에서 스크롤되는 상자이다. 키워 찍을 때 머리띠의 끝줄이 따라오지 않게 1픽셀씩 더 뺀다.
BAND_JS = """
([start, end], el) => {
  const stuck = y => {
    let at = document.elementFromPoint(innerWidth / 2, y);
    for (; at && at !== el; at = at.parentElement || at.getRootNode().host)
      if (/fixed|sticky/.test(getComputedStyle(at).position)) return at.getBoundingClientRect();
  };
  let top = start, bottom = end;
  for (let r; top < end && (r = stuck(top + 1)) && r.bottom > top + 1;) top = Math.ceil(r.bottom) + 1;
  for (let r; bottom > start && (r = stuck(bottom - 1)) && r.top < bottom - 1;) bottom = Math.floor(r.top) - 1;
  return [top, bottom];
}
"""
# 창 전체의 그 자리. 창을 덮은 것이 있으면 창 전체이다.
ROOM_JS = """
() => {
  const [top, bottom] = (BAND)([0, innerHeight]);
  return bottom - top < innerHeight / 2 ? [0, innerHeight] : [top, bottom];
}
""".replace("BAND", BAND_JS.strip())
# 화면에 들어온 그림을 다 받을 때까지 잠깐 기다린다.
DRAWN_JS = """
async wait => {
  const sleep = ms => new Promise(done => setTimeout(done, ms));
  await sleep(300);
  const near = [...document.images].filter(img => {
    const r = img.getBoundingClientRect();
    return r.width > 0 && r.bottom > 0 && r.top < innerHeight;
  });
  await Promise.race([sleep(wait), Promise.all(near.map(img => img.decode().catch(() => {})))]);
}
"""
# 페이지를 끝까지 보이려면 스크롤할 상자. 페이지가 통째로 스크롤되지 않고 그 안의 상자가 스크롤되는 사이트도 있다.
SCROLLER_JS = """
() => {
  const page = document.scrollingElement || document.documentElement, size = el => el.clientWidth * el.clientHeight;
  if (page.scrollHeight > innerHeight + 1) return page;
  return [...document.querySelectorAll('body, body *')].filter(el =>
    el.clientHeight > innerHeight / 2 && el.scrollHeight > el.clientHeight + 1 &&
    /auto|scroll/.test(getComputedStyle(el).overflowY)).sort((a, b) => size(b) - size(a))[0] || page;
}
"""
# 상자의 위에서 wanted 만큼 내려온 줄부터 보이게 스크롤하고, 창에서 새로 찍을 자리(from, to)를 돌려준다. 머리띠와 막대는
# 맨 위와 맨 아래를 찍을 때만 넣는다. 더 내려가지 않거나 창을 덮은 것이 있으면 null 이다. above 는 앞에서 본 머리띠의 아래
# 끝이다. 그만큼 비워 두고 내려야, 올리면 다시 나오는 머리띠가 찍을 줄을 덮지 않는다.
STEP_JS = """
async (el, [wanted, above, wait]) => {
  const band = BAND, drawn = DRAWN;
  const page = el === (document.scrollingElement || document.documentElement);
  const base = page ? 0 : el.getBoundingClientRect().top + el.clientTop;
  const start = Math.max(0, Math.ceil(base)), end = Math.min(innerHeight, page ? innerHeight : base + el.clientHeight);
  let top = Math.max(start, above), bottom;
  for (let n = 0; n < 3; n++) {
    el.scrollTo({top: wanted + base - top, behavior: 'instant'});
    await new Promise(done => setTimeout(done, 50));
    [top] = band([start, Math.floor(end)], el);
    if (!wanted || wanted + base - el.scrollTop >= top - 1) break;
  }
  await drawn(wait);
  [top, bottom] = band([start, Math.floor(end)], el);
  const from = wanted + base - el.scrollTop;
  if (wanted && (from < top - 1 || from >= bottom)) return null;
  const last = el.scrollTop + el.clientHeight >= el.scrollHeight - 1;
  const covered = bottom - top < innerHeight / 2, to = last || covered ? innerHeight : bottom;
  return {
    from: wanted ? Math.round(from) : 0, to, last, covered, top,
    next: el.scrollTop + to - base, tall: innerHeight + el.scrollHeight - el.clientHeight,
  };
}
""".replace("BAND", BAND_JS.strip()).replace("DRAWN", DRAWN_JS.strip())

# x, y, 너비, 높이
Box = tuple[float, float, float, float]
Finder = Callable[[str], list[tuple[int, int]]]


@dataclass
class _Seen:
    """한 프레임에서 읽은 것. 자리는 그 프레임의 창을 기준으로 한다."""

    # SEE_JS 의 결과가 페이지에 남아 있는 핸들
    handle: Any
    # 그 프레임 안에서 본 창의 크기
    size: tuple[int, int]
    fields: list[dict[str, Any]]
    # (앞 낱말과의 사이, 낱말, 자리들)
    words: list[tuple[str, str, list[Box]]]
    labels: list[tuple[str, Box]]

    def text(self, between: str = "") -> tuple[str, list[int]]:
        """낱말을 이은 글과, 글자마다 몇 번째 낱말인지. between 은 요소는 다르지만 붙어 있는 낱말 사이에 넣는다."""
        parts = [(gap or between) + word for gap, word, _ in self.words]
        return "".join(parts), [n for n, part in enumerate(parts) for _ in part]

    def hidden(self, spans: Finder) -> set[int]:
        """숨길 글이 든 낱말들."""
        hidden: set[int] = set()
        # 이름의 가운데에서 요소가 나뉘기도 하고, 다른 번호가 바로 옆 요소에 붙어 있기도 하다.
        for between in ("", " "):
            text, owners = self.text(between)
            hidden |= {owners[at] for start, end in spans(text) for at in range(start, end)}
        return hidden


@dataclass
class _View:
    """맨 위 페이지의 창에서 보이는 프레임."""

    frame: Any
    # 읽지 못했으면 None
    seen: _Seen | None
    # 프레임 안의 (0, 0) 이 있는 자리. 확대하거나 돌린 프레임처럼 정확히 셈할 수 없으면 None
    at: tuple[float, float] | None
    # 프레임이 차지한 자리. 맨 위 페이지는 None
    outer: Box | None

    def place(self, box: Box) -> Box | None:
        """프레임 안에서 잰 자리를 맨 위 페이지의 자리로. 셈할 수 없으면 프레임 전체이고, 프레임 밖이면 None."""
        if self.at is None:
            return self.outer
        moved = box[0] + self.at[0], box[1] + self.at[1], box[2], box[3]
        return moved if self.outer is None else _overlap(moved, self.outer)


def _pattern(value: str) -> re.Pattern[str]:
    """띄어쓰기나 줄표를 다르게 적어도 찾는다. 짧은 값은 다른 낱말이나 번호의 가운데에서 찾지 않는다."""
    digits = re.sub(r"[\s.-]", "", value)
    if digits.isdecimal():
        gap = r"[\s.-]?" if len(digits) >= 4 else ""
        return re.compile(rf"(?<!\d){gap.join(digits)}(?!\d)")
    words = r"\s*".join(map(re.escape, value.split()))
    return re.compile(rf"(?<!\w){words}" if len(value) < 4 else words, re.IGNORECASE)


def _patterns(session: Session) -> list[re.Pattern[str]]:
    """사용자가 넘겨받아 적은 글과 이 세션에서 넣은 볼트 값."""
    patterns = [*session.typed.values(), *map(_pattern, session.typed)]
    month = year = ""
    for name, value in session.vault_values:
        # 달과 해는 날짜에도 나와 따로는 가리지 않고, 카드에 적힌 꼴(08/27)로 이어진 것만 가린다.
        if name == "exp_month":
            month = value.strip().lstrip("0")
        elif name == "exp_year":
            year = value.strip()[-2:]
        elif value.strip():
            patterns.append(_pattern(value))
    if month and year:
        expiry = rf"(?<![\d/])0?{re.escape(month)}\s*/\s*(?:20)?{re.escape(year)}(?![\d/])"
        patterns.append(re.compile(expiry))
    return patterns


def _overlap(a: Box, b: Box) -> Box | None:
    left, top = max(a[0], b[0]), max(a[1], b[1])
    width, height = min(a[0] + a[2], b[0] + b[2]) - left, min(a[1] + a[3], b[1] + b[3]) - top
    return (left, top, width, height) if width > 0 and height > 0 else None


def _address(url: str) -> str:
    """페이지 안의 자리(#)를 뺀 주소."""
    return url.partition("#")[0]


def _scale(width: float, height: float) -> float:
    return max(1, min(MAX_SCALE, (MAX_PIXELS / (width * height)) ** 0.5))


def _paint(png: bytes, clip: Box, covers: list[Box]) -> Image.Image:
    """찍은 그림에서 가릴 자리를 덮는다."""
    image = Image.open(io.BytesIO(png)).convert("RGB")
    draw, scale = ImageDraw.Draw(image), image.width / clip[2]
    for x, y, width, height in covers:
        left, top = x - clip[0] - COVER_MARGIN, y - clip[1] - COVER_MARGIN
        right, bottom = left + width + 2 * COVER_MARGIN, top + height + 2 * COVER_MARGIN
        draw.rectangle([at * scale for at in (left, top, right, bottom)], fill=COVER)
    return image


def _join(strips: list[Image.Image]) -> FileRecord:
    """나눠 찍은 것을 위에서부터 이어 붙인 JPEG. 모델에 보일 그림(images)은 두지 않는다."""
    image = Image.new("RGB", (strips[0].width, sum(strip.height for strip in strips)))
    top = 0
    for strip in strips:
        image.paste(strip, (0, top))
        top += strip.height
    out = io.BytesIO()
    image.save(out, "JPEG", quality=JPEG_QUALITY, comment=ONLY_FOR_USER_MARK)
    data = out.getvalue()
    return FileRecord(
        id=new_id("file"),
        name="",
        mime="image/jpeg",
        kind="image",
        size=len(data),
        data=data,
        width=image.width,
        height=image.height,
    )


class PagePhotos:
    def __init__(self, sessions: BrowserSessions, vault: Vault, store: Store) -> None:
        self._sessions = sessions
        self._vault = vault
        self._store = store

    async def take(self, arguments: dict[str, Any]) -> str:
        title, around = title_in(arguments), arguments.get("around") or ""
        if not isinstance(around, str) or len(around) > MAX_AROUND_CHARS:
            raise ToolError(f"around 에는 화면에 나온 글을 {MAX_AROUND_CHARS}자까지 적습니다")
        made = room_for_file()
        async with self._sessions.using() as session:
            if self._vault.redact(session.hide(title)) != title:
                raise ToolError("title 에 볼트 값이나 사용자가 직접 적은 값을 넣을 수 없습니다")
            file, notes = await self._photograph(session, around.strip())
        file = replace(file, name=clean_name(f"{title}.jpg"))
        await self._store.add_file(file)
        made.append(file.info)
        told = [
            f"사진을 찍어 이번 답에 붙였습니다: {file.id}: {file.name}.",
            *notes,
            "사진은 사용자에게만 보입니다. 화면에 대해서는 browser_look 으로 읽은 것만 말하세요.",
        ]
        return " ".join(told)

    async def _photograph(self, session: Session, around: str) -> tuple[FileRecord, list[str]]:
        """찍은 사진과, 모델에 함께 알릴 것."""
        from playwright.async_api import Error as PlaywrightError

        page = session.page
        address = _address(page.url)
        try:
            async with (
                asyncio.timeout(PHOTO_SECONDS),
                self._sends_nothing(session, page, bool(around)) as stopped,
                self._as_it_was(page),
            ):
                if around:
                    strips, notes = await self._part(session, page, around)
                else:
                    strips, notes = await self._whole(session, page)
        except (PlaywrightError, TimeoutError):
            if _address(page.url) != address:
                session.elements = {}
                raise ToolError(
                    "찍는 동안 페이지가 다른 주소로 옮겨 가 찍지 못했습니다. browser_look 으로 지금 화면을 확인하세요"
                ) from None
            raise ToolError("사진을 찍지 못했습니다. 잠시 뒤 다시 하거나, 안 되면 사진 없이 답하세요") from None
        if stopped:
            notes.append(STOPPED)
        return await asyncio.to_thread(_join, strips), notes

    @asynccontextmanager
    async def _sends_nothing(self, session: Session, page: Any, scrolls: bool) -> AsyncIterator[list[str]]:
        """스크롤하며 찍는 동안 GET 이 아닌 요청을 끊는다. 스크롤하면 읽음으로 치거나 폼을 보내는 페이지가 있다.

        찍기 전부터 보내던 것은 보낸다. 결제 상태를 계속 묻는 화면에서 끊으면 결제에 실패했다고 나온다. 스크롤하지 않고
        찍을 수 있으면 우리 때문에 보내는 것이 없으므로 아무것도 끊지 않는다. 끊은 것 가운데 답을 받지 않아 화면이 바뀌지
        않는 것(sendBeacon)을 뺀 것의 주소를 돌려준다.
        """
        scroller = await page.evaluate_handle(SCROLLER_JS)
        if not scrolls and not await scroller.evaluate("el => el.scrollHeight > el.clientHeight + 1"):
            yield []
            return
        quiet, stopped, sent = True, [], frozenset(session.sent.get(page, ()))

        async def stop(route: Any) -> None:
            request = route.request
            with suppress(Exception):
                known = request_address(request) in sent and not request.is_navigation_request()
                if not quiet or known or request.method in SAFE_METHODS:
                    await route.fallback()
                    return
                if request.resource_type != "ping":
                    stopped.append(request.url)
                await route.abort("aborted")

        session.photographed = True
        try:
            await page.route("**/*", stop)
            yield stopped
        finally:
            quiet = session.photographed = False
            with suppress(Exception):
                async with asyncio.timeout(FRAME_SECONDS):
                    await page.unroute("**/*", stop)

    @asynccontextmanager
    async def _as_it_was(self, page: Any) -> AsyncIterator[None]:
        """찍느라 옮긴 스크롤을 되돌린다."""
        restores = []

        async def keep(frame: Any) -> None:
            # 읽지 못하는 프레임은 스크롤도 옮기지 않는다.
            with suppress(Exception):
                async with asyncio.timeout(FRAME_SECONDS):
                    restores.append(await frame.evaluate_handle(SCROLLS_JS))

        await asyncio.gather(*map(keep, page.frames))
        try:
            yield
        finally:
            with suppress(Exception):
                async with asyncio.timeout(FRAME_SECONDS):
                    for restore in restores:
                        with suppress(Exception):
                            await restore.evaluate("restore => restore()")
            await asyncio.sleep(SETTLE_SECONDS)

    async def _whole(self, session: Session, page: Any) -> tuple[list[Image.Image], list[str]]:
        """맨 위부터 한 장에 담을 수 있는 데까지."""
        scroller, width = await page.evaluate_handle(SCROLLER_JS), page.viewport_size["width"]
        strips: list[Image.Image] = []
        hidden = shifted = False
        cut = True
        wanted, above, left, tall, scale = 0, 0, 0, 0, 0.0
        while step := await read_value(scroller, STEP_JS, [wanted, above, IMAGES_MS]):
            if not strips:
                tall = step["tall"]
                left = step["to"] if step["covered"] else min(tall, MAX_HEIGHT)
                scale = _scale(width, left)
            shifted = shifted or abs(step["tall"] - tall) > 1
            height = min(step["to"] - step["from"], left)
            strip, some = await self._shoot(session, page, (0, step["from"], width, height), scale)
            strips.append(strip)
            hidden, left = hidden or some, left - height
            wanted, above = step["next"], max(above, step["top"])
            if step["last"] and step["from"] + height == step["to"]:
                cut = False
                break
            if step["covered"] or left < 1:
                break
        return strips, [*[HIDDEN] * hidden, *([CUT] if cut else [SHIFTED] * shifted)]

    async def _part(self, session: Session, page: Any, around: str) -> tuple[list[Image.Image], list[str]]:
        """around 가 적힌 곳을 담은 덩어리. 창에 보이는 만큼만 찍는다."""
        view, word = await self._find(session, page, around)
        frame, handle = view.frame, view.seen.handle
        width, height = page.viewport_size["width"], page.viewport_size["height"]
        top, bottom = await read_value(page, ROOM_JS)
        text = (await handle.evaluate_handle("({spots}, n) => spots[n][0]", word)).as_element()
        least = [word, PART_WIDTH, PART_HEIGHT, bottom - top]
        block = (await handle.evaluate_handle(BLOCK_JS, least)).as_element()
        # 덩어리 안에서 스크롤되는 상자가 있으면 글이 있는 데까지 먼저 내린다.
        for target in (text, block):
            await target.evaluate("el => el.scrollIntoView({block: 'center', behavior: 'instant'})")
            # 다른 사이트의 프레임 안에 있으면 바깥 페이지도 옮긴다.
            await target.scroll_into_view_if_needed(timeout=FRAME_SECONDS * 1000)
        cut = (await read_value(block, BOX_JS))[3] > bottom - top
        if cut:
            # 덩어리가 길면 그 안에서 글이 있는 줄로 옮긴다.
            await handle.evaluate(LINE_JS, word)
        # 머리띠와 막대 사이의 가운데로
        await page.evaluate("y => scrollBy({top: y, behavior: 'instant'})", (height - top - bottom) / 2)
        await page.evaluate(DRAWN_JS, IMAGES_MS)
        top, bottom = await read_value(page, ROOM_JS)
        now = next((one for one in await self._look(page) if one.frame is frame), None)
        found = now and now.place(tuple(await read_value(block, BOX_JS)))
        if not found or not _overlap(found, (0, 0, width, height)):
            raise ToolError("그 글이 있는 곳은 지금 화면에 보이지 않아 찍지 못했습니다")
        if not _overlap(found, (0, top, width, bottom - top)):
            # 머리띠나 막대에 적힌 글이다.
            top, bottom = 0, height
        left, above, across, tall = found
        beside, over = max(PADDING, (PART_WIDTH - across) / 2), max(PADDING, (PART_HEIGHT - tall) / 2)
        wide = left - beside, above - over, across + 2 * beside, tall + 2 * over
        clip = _overlap(wide, (0, top, width, bottom - top))
        strip, hidden = await self._shoot(session, page, clip, _scale(clip[2], clip[3]))
        return [strip], [*[HIDDEN] * hidden, *[CUT] * cut]

    async def _find(self, session: Session, page: Any, around: str) -> tuple[_View, int]:
        """around 가 적힌 프레임과 낱말. 숨길 낱말에 닿는 자리는 없는 글과 똑같이 답해, 숨긴 값을 맞혀 볼 수 없게 한다."""
        wanted, spans = "".join(around.lower().split()), self._finder(session)
        for view in await self._look(page):
            if view.seen is None:
                continue
            hidden = view.seen.hidden(spans)
            # 띄어쓰기를 다르게 적어도 찾는다.
            letters = [
                (at, owner)
                for letter, owner in zip(*view.seen.text(), strict=True)
                for at in letter.lower()
                if not at.isspace()
            ]
            text = "".join(at for at, _ in letters)
            for start in (m.start() for m in re.finditer(f"(?={re.escape(wanted)})", text)):
                owners = [owner for _, owner in letters[start : start + len(wanted)]]
                if hidden.isdisjoint(owners):
                    return view, owners[0]
        raise ToolError("화면에서 그 글을 찾지 못했습니다. browser_look 에 나온 글의 일부를 그대로 적으세요")

    async def _shoot(
        self, session: Session, page: Any, clip: Box, scale: float
    ) -> tuple[Image.Image, bool]:
        """창 안의 clip 을 찍어 가린 그림과, 가린 것이 있는지."""
        left, top, width, height = clip
        cdp = await page.context.new_cdp_session(page)
        try:
            places = await self._places(session, page)
            for _ in range(TRIES):
                view = (await cdp.send("Page.getLayoutMetrics"))["cssVisualViewport"]
                area = {
                    "x": view["pageX"] + left,
                    "y": view["pageY"] + top,
                    "width": width,
                    "height": height,
                    "scale": scale,
                }
                shot = await cdp.send("Page.captureScreenshot", {"format": "png", "clip": area})
                before, places = places, await self._places(session, page)
                if before == places:
                    break
                await asyncio.sleep(REST_SECONDS)
                places = await self._places(session, page)
            else:
                raise ToolError(
                    "화면이 계속 움직여 숨길 값을 가릴 수 없으므로 찍지 않았습니다. 움직임이 끝난 뒤 다시 하거나 "
                    "사진 없이 답하세요"
                )
        finally:
            await cdp.detach()
        covers = [box for box in places if _overlap(box, clip)]
        png = base64.b64decode(shot["data"])
        return await asyncio.to_thread(_paint, png, clip, covers), bool(covers)

    async def _see(self, frame: Any) -> _Seen:
        async with asyncio.timeout(FRAME_SECONDS if frame.parent_frame else PAGE_SECONDS):
            handle = await frame.evaluate_handle(SEE_JS)
            return _Seen(handle, **await read_value(handle, "({seen}) => seen"))

    async def _owner(self, frame: Any) -> dict[str, Any]:
        async with asyncio.timeout(FRAME_SECONDS):
            return await read_value(await frame.frame_element(), OWNER_JS)

    async def _look(self, page: Any) -> list[_View]:
        """맨 위 페이지와, 보이는 프레임마다 읽은 것과 자리."""
        frames = [page.main_frame]
        for frame in frames:
            frames += frame.child_frames
        # 첫 프레임은 맨 위 페이지라 담은 요소가 없다.
        owners = asyncio.gather(*map(self._owner, frames[1:]), return_exceptions=True)
        found = await asyncio.gather(*map(self._see, frames), return_exceptions=True)
        if isinstance(found[0], BaseException):
            raise found[0]
        views = {page.main_frame: _View(page.main_frame, found[0], (0, 0), None)}
        for frame, one, owner in zip(frames[1:], found[1:], await owners, strict=True):
            above = views.get(frame.parent_frame)
            if above is None:
                continue
            seen = one if isinstance(one, _Seen) else None
            if above.at is None:
                views[frame] = _View(frame, seen, None, above.outer)
                continue
            if isinstance(owner, BaseException):
                raise owner
            outer = above.place(owner["outer"])
            if not owner["shown"] or outer is None:
                continue
            x, y, *size = owner["inner"]
            # 확대하거나 줄인 프레임은 안에서 본 창의 크기가 바깥에서 잰 크기와 다르다.
            exact = seen and owner["straight"] and all(abs(a - b) <= 1 for a, b in zip(size, seen.size, strict=True))
            views[frame] = _View(frame, seen, (above.at[0] + x, above.at[1] + y) if exact else None, outer)
        return list(views.values())

    def _finder(self, session: Session) -> Finder:
        """글에서 숨길 자리들을 찾는 함수."""
        patterns = _patterns(session)

        def spans(text: str) -> list[tuple[int, int]]:
            return [*self._vault.spans(text), *(m.span() for p in patterns for m in p.finditer(text))]

        return spans

    async def _places(self, session: Session, page: Any) -> list[Box]:
        """사진에서 가릴 자리들. 읽지 못한 프레임은 통째로 가리고, 자리를 셈할 수 없는 프레임은 숨길 것이 있으면 통째로
        가린다."""
        views, spans = await self._look(page), self._finder(session)
        same = Counter(
            element_key(view.frame, info) for view in views if view.seen for info in view.seen.fields
        )
        places: list[Box | None] = []
        for view in views:
            if view.seen is None:
                places.append(view.outer)
                continue
            for info in view.seen.fields:
                key = element_key(view.frame, info)
                private = info["filled"] and is_private(session, key, same[key] == 1, info)
                if private or spans(info["text"] or ""):
                    places.append(view.place(info["box"]))
            places += [view.place(box) for text, box in view.seen.labels if spans(text)]
            places += [view.place(box) for n in sorted(view.seen.hidden(spans)) for box in view.seen.words[n][2]]
        # 잰 것을 페이지에 남겨 두지 않는다.
        await asyncio.gather(*(view.seen.handle.dispose() for view in views if view.seen), return_exceptions=True)
        return [tuple(round(at, 1) for at in box) for box in places if box]

    def tool(self) -> Tool:
        return Tool(
            ToolSpec(
                PAGE_PHOTO,
                "browser_visit 으로 열어 둔 페이지를 사진으로 찍어 이번 답에 붙인다. 사용자가 화면, 캡처, 사진으로 보여 "
                "달라고 할 때 쓰고, 예약, 주문, 신청, 접수가 끝난 것을 화면에서 확인했으면 부탁받지 않아도 그 화면을 한 "
                "번 붙인다. 확인하지 못했거나 실패한 화면은 부탁받았을 때만 찍는다. 사진은 사용자에게만 보이고 너는 볼 "
                "수 없으므로, 번호와 날짜처럼 중요한 것은 읽은 대로 답에도 적는다.",
                {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "무슨 화면인지 짧게. 예: 별빛 식당 예약 확인"},
                        "around": {
                            "type": "string",
                            "description": "한 부분만 찍을 때, 그 부분에 적힌 글의 일부. 예: 예약번호. 비우면 "
                            "페이지를 맨 위부터 찍는다",
                        },
                    },
                    "required": ["title"],
                },
            ),
            s.RiskLevel.LOW,
            self.take,
            title="화면 사진 붙이기",
            changes=True,
        )
