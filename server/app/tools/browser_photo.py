"""열어 둔 웹페이지를 사진으로 찍어 이번 답에 붙인다 (browser_photo).

- 사진은 사용자에게만 간다. 모델에는 붙였다는 것만 알리고, 모델에 보일 그림(FileRecord.images)도 두지 않아
  read_file 이나 다음 차례의 대화로도 가지 않는다.
- 사진은 DB 에 남는다. 그래서 모델에 숨기는 값(browser_session.is_private, 사용자가 넘겨받아 적은 글, 볼트 값)은
  사진에서도 가린다. 이 세션에서 넣은 볼트 값은 본문에서 가리지 않는 짧은 이름과 유효기간까지 가린다.
- 페이지 안을 고쳐 가리지 않고, 가릴 글의 자리를 재서 찍은 그림 위에 덮는다. 페이지에서 가리면 그 페이지가
  어느 글이 볼트 값과 같은지 알아낼 수 있다. 모델이 찾는 글(around)도 페이지에 넘기지 않는다.
- 그림이나 canvas 속의 글과 닫힌 shadow DOM 의 글은 읽을 수 없어 가리지 못한다.
"""
from __future__ import annotations

import asyncio
import base64
import io
import re
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, replace
from typing import Any

from PIL import Image, ImageDraw

from .. import schemas as s
from ..agent import PAGE_PHOTO
from ..files import FileRecord, clean_name
from ..media import title_in
from ..router import ToolSpec
from ..store import Store, new_id
from ..vault import Vault
from .browser_session import DESCRIBE_JS, BrowserSessions, Session, element_key, is_private
from .files import room_for_file
from .registry import Tool, ToolError

# 한 장에 담는 높이 (CSS 픽셀). 더 긴 페이지는 위쪽만 찍는다.
MAX_HEIGHT = 3_600
# 부분만 찍을 때, 찾은 글을 담은 덩어리가 이보다 작으면 그 바깥 덩어리를 찍는다. 바깥이 PART_MOST 보다 길면 그 둘레까지만
# 찍는다.
PART_WIDTH, PART_HEIGHT, PART_MOST = 320, 160, 1_200
PADDING = 16
# 페이지에 고정된 머리띠가 찍을 덩어리를 덮지 않게, 덩어리의 위아래로 비워 두는 창의 높이
ROOM = 160
# 폰에서 키워 봐도 글자가 또렷하게 두 배로 찍는다. 크면 이만큼의 화소까지만 키운다.
MAX_SCALE = 2
MAX_PIXELS = 6_000_000
JPEG_QUALITY = 85
COVER = (128, 128, 136)
COVER_MARGIN = 2
MAX_AROUND_CHARS = 100
# 찍는 동안 가릴 자리가 바뀌면 이만큼까지 다시 찍는다.
TRIES = 4
# 긴 글이 든 페이지는 읽는 데 몇 초가 걸린다. 광고처럼 답하지 않는 프레임은 오래 기다리지 않는다.
PAGE_SECONDS, FRAME_SECONDS = 10, 3
PHOTO_SECONDS = 40
IMAGES_MS = 4_000

# 칸의 지금 값과 자리, 글의 낱말과 창에 들어온 낱말마다의 자리. 어느 것을 가릴지는 서버가 정한다. 긴 글의 낱말을 모두
# 재면 몇 초가 걸려 창 밖의 것은 재지 않는다.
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
  const fields = [], words = [], spots = [];
  let block, spaced = true;
  while (roots.length) {
    const walker = document.createTreeWalker(roots.pop(), NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let node = walker.currentNode; node; node = walker.nextNode()) {
      if (node.shadowRoot) roots.push(node.shadowRoot);
      if (node.nodeType === Node.ELEMENT_NODE &&
          node.matches('input, textarea, select, [contenteditable]:not([contenteditable=false])') &&
          shown(node.getBoundingClientRect()) && visible(node)) fields.push(node);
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
    ...info, text: info.kind === 'button' ? fields[i].value : info.value,
    box: box(fields[i].getBoundingClientRect()),
  }));
  return {spots, seen: {root: box(document.documentElement.getBoundingClientRect()), fields: about, words}};
}
""".replace("DESCRIBE", DESCRIBE_JS.strip())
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
# 낱말이 있는 줄을 창의 가운데로 옮기고, 그 줄이 block 의 위에서 얼마나 떨어져 있는지 돌려준다.
LINE_JS = """
({spots}, [index, block]) => {
  const [, node, start, end] = spots[index], range = document.createRange();
  range.setStart(node, start);
  range.setEnd(node, end);
  scrollBy({top: range.getBoundingClientRect().y - innerHeight / 2, behavior: 'instant'});
  return range.getBoundingClientRect().y - block.getBoundingClientRect().y;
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
# 창이 height 로 바뀌기를 기다려, 페이지를 다 보이려면 창이 얼마나 길어야 하는지 돌려준다. 페이지 안의 상자가
# 스크롤되는 사이트도 있다.
NEEDS_JS = """
async height => {
  for (let n = 0; n < 20 && innerHeight !== height; n++) await new Promise(done => setTimeout(done, 50));
  const inner = [...document.querySelectorAll('body *')].filter(el =>
    el.clientHeight > innerHeight / 2 && el.scrollHeight > el.clientHeight + 1 &&
    /auto|scroll/.test(getComputedStyle(el).overflowY)).map(el => el.scrollHeight - el.clientHeight);
  return Math.max(document.scrollingElement.scrollHeight, innerHeight + Math.max(0, ...inner));
}
"""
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

# x, y, 너비, 높이
Box = tuple[float, float, float, float]


@dataclass
class _Seen:
    """한 프레임에서 읽은 것. 자리는 맨 위 페이지의 창을 기준으로 한다."""

    frame: Any
    # SEE_JS 의 결과가 페이지에 남아 있는 핸들
    handle: Any
    fields: list[dict[str, Any]]
    # (앞 낱말과의 사이, 낱말, 자리들)
    words: list[tuple[str, str, list[Box]]]

    def text(self, between: str = "") -> tuple[str, list[int]]:
        """낱말을 이은 글과, 글자마다 몇 번째 낱말인지. between 은 요소는 다르지만 붙어 있는 낱말 사이에 넣는다."""
        parts = [(gap or between) + word for gap, word, _ in self.words]
        return "".join(parts), [n for n, part in enumerate(parts) for _ in part]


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


def _box(found: dict[str, float] | None) -> Box:
    if found is None:
        raise ToolError("그사이 화면이 바뀌어 찍지 못했습니다. browser_look 으로 다시 확인하세요")
    return found["x"], found["y"], found["width"], found["height"]


def _paint(png: bytes, clip: Box, covers: list[Box]) -> FileRecord:
    """가릴 자리를 덮은 JPEG. 모델에 보일 그림(images)은 두지 않는다."""
    image = Image.open(io.BytesIO(png)).convert("RGB")
    draw, scale = ImageDraw.Draw(image), image.width / clip[2]
    for x, y, width, height in covers:
        left, top = x - clip[0] - COVER_MARGIN, y - clip[1] - COVER_MARGIN
        right, bottom = left + width + 2 * COVER_MARGIN, top + height + 2 * COVER_MARGIN
        draw.rectangle([at * scale for at in (left, top, right, bottom)], fill=COVER)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=JPEG_QUALITY)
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
            file, hidden, cut = await self._photograph(session, around.strip())
        file = replace(file, name=clean_name(f"{title}.jpg"))
        await self._store.add_file(file)
        made.append(file.info)
        told = [f"사진을 찍어 이번 답에 붙였습니다: {file.id}: {file.name}."]
        if hidden:
            told.append(f"비밀번호나 직접 적은 값처럼 숨길 {hidden}곳은 사진에서 가렸습니다.")
        if cut:
            told.append("길어서 일부만 찍었습니다. 다른 곳이 필요하면 around 에 그곳의 글을 적으세요.")
        told.append("사진은 사용자에게만 보입니다. 화면에 대해서는 browser_look 으로 읽은 것만 말하세요.")
        return " ".join(told)

    async def _photograph(self, session: Session, around: str) -> tuple[FileRecord, int, bool]:
        from playwright.async_api import Error as PlaywrightError

        page = session.page
        try:
            async with asyncio.timeout(PHOTO_SECONDS), self._as_it_was(page):
                clip, cut = await (self._part(page, around) if around else self._whole(page))
                file, hidden = await self._shoot(session, page, clip)
        except (PlaywrightError, TimeoutError):
            raise ToolError("사진을 찍지 못했습니다. 잠시 뒤 다시 하거나, 안 되면 사진 없이 답하세요") from None
        return file, hidden, cut

    @asynccontextmanager
    async def _as_it_was(self, page: Any) -> AsyncIterator[None]:
        """찍느라 바꾼 창의 크기와 스크롤을 되돌린다."""
        size, restores = page.viewport_size, []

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
                async with asyncio.timeout(FRAME_SECONDS * 2):
                    await page.set_viewport_size(size)
                    await page.evaluate(NEEDS_JS, size["height"])
                    for restore in restores:
                        with suppress(Exception):
                            await restore.evaluate("restore => restore()")

    async def _whole(self, page: Any) -> tuple[Box, bool]:
        """맨 위부터 한 장에 담을 수 있는 데까지. 창을 늘려 찍어야 고정된 머리띠가 한 번만 나오고 그림이 다 그려진다."""
        width, screen = page.viewport_size["width"], page.viewport_size["height"]
        await page.evaluate("scrollTo({top: 0, left: 0, behavior: 'instant'})")
        needs = await page.evaluate(NEEDS_JS, screen)
        height = min(max(needs, screen), MAX_HEIGHT)
        if height > screen:
            await page.set_viewport_size({"width": width, "height": height})
            if await page.evaluate(NEEDS_JS, height) > needs + (height - screen) / 2:
                # 창의 높이에 맞춰 늘어나는 페이지는 늘리면 모양이 틀어진다. 첫 화면만 찍는다.
                height = screen
                await page.set_viewport_size({"width": width, "height": height})
        await page.evaluate(DRAWN_JS, IMAGES_MS)
        return (0, 0, width, height), await page.evaluate(NEEDS_JS, height) > height + PADDING

    async def _part(self, page: Any, around: str) -> tuple[Box, bool]:
        """around 가 적힌 곳을 담은 덩어리."""
        wanted = "".join(around.split()).lower()
        for seen in await asyncio.gather(*map(self._see, page.frames), return_exceptions=True):
            if isinstance(seen, _Seen):
                # 띄어쓰기를 다르게 적어도 찾는다.
                letters = [(at, owner) for at, owner in zip(*seen.text(), strict=True) if not at.isspace()]
                start = "".join(at for at, _ in letters).lower().find(wanted)
                if start >= 0:
                    word = letters[start][1]
                    break
        else:
            raise ToolError("화면에서 그 글을 찾지 못했습니다. browser_look 에 나온 글의 일부를 그대로 적으세요")

        text = (await seen.handle.evaluate_handle("({spots}, n) => spots[n][0]", word)).as_element()
        least = [word, PART_WIDTH, PART_HEIGHT, PART_MOST]
        block = (await seen.handle.evaluate_handle(BLOCK_JS, least)).as_element()
        tall = _box(await block.bounding_box())[3]
        cut = tall > PART_MOST
        width = page.viewport_size["width"]
        height = max(page.viewport_size["height"], round(min(tall, PART_MOST)) + 2 * ROOM)
        await page.set_viewport_size({"width": width, "height": height})
        await page.evaluate(NEEDS_JS, height)
        # 덩어리 안에서 스크롤되는 상자가 있으면 글이 있는 데까지 먼저 내린다.
        for target in (text, block):
            await target.evaluate("el => el.scrollIntoView({block: 'center', behavior: 'instant'})")
            # 다른 사이트의 프레임 안에 있으면 바깥 페이지도 옮긴다.
            await target.scroll_into_view_if_needed(timeout=FRAME_SECONDS * 1000)
        if cut:
            # 요소 하나가 아주 길면 그 안에서 글이 있는 줄로 옮긴다.
            down = await seen.handle.evaluate(LINE_JS, [word, block])
        await page.evaluate(DRAWN_JS, IMAGES_MS)
        left, top, across, tall = _box(await block.bounding_box())
        if cut:
            top, tall = top + down - PART_MOST / 2, PART_MOST
        beside, above = max(PADDING, (PART_WIDTH - across) / 2), max(PADDING, (PART_HEIGHT - tall) / 2)
        wide = left - beside, top - above, across + 2 * beside, tall + 2 * above
        clip = _overlap(wide, (0, 0, width, height))
        if clip is None:
            raise ToolError("그 글이 있는 곳은 지금 화면에 보이지 않아 찍지 못했습니다")
        return clip, cut

    async def _shoot(self, session: Session, page: Any, clip: Box) -> tuple[FileRecord, int]:
        left, top, width, height = clip
        scale = max(1, min(MAX_SCALE, (MAX_PIXELS / (width * height)) ** 0.5))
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
            else:
                raise ToolError(
                    "화면이 계속 움직여 숨길 값을 가릴 수 없으므로 찍지 않았습니다. 움직임이 끝난 뒤 다시 하거나 "
                    "사진 없이 답하세요"
                )
        finally:
            await cdp.detach()
        hidden = [place for place in places if any(_overlap(box, clip) for box in place)]
        covers = [box for place in hidden for box in place]
        png = base64.b64decode(shot["data"])
        return await asyncio.to_thread(_paint, png, clip, covers), len(hidden)

    async def _see(self, frame: Any) -> _Seen:
        async with asyncio.timeout(FRAME_SECONDS if frame.parent_frame else PAGE_SECONDS):
            handle = await frame.evaluate_handle(SEE_JS)
            seen = await handle.evaluate("({seen}) => seen")
            root = _box(await (await frame.query_selector("html")).bounding_box())
        # 프레임 안에서 잰 자리를 맨 위 페이지의 자리로 옮긴다.
        inner = seen["root"]
        across, down = root[2] / inner[2], root[3] / inner[3]

        def place(box: list[float]) -> Box:
            x, y = root[0] + (box[0] - inner[0]) * across, root[1] + (box[1] - inner[1]) * down
            return round(x, 1), round(y, 1), round(box[2] * across, 1), round(box[3] * down, 1)

        for info in seen["fields"]:
            info["box"] = place(info["box"])
        words = [(gap, word, [*map(place, boxes)]) for gap, word, boxes in seen["words"]]
        return _Seen(frame, handle, seen["fields"], words)

    async def _places(self, session: Session, page: Any) -> list[list[Box]]:
        """사진에서 가릴 곳마다 그 자리들. 읽지 못한 프레임은 통째로 가린다."""
        frames = {page.main_frame: None}
        for frame in page.frames[1:]:
            owner = await frame.frame_element()
            if await owner.is_visible():
                frames[frame] = _box(await owner.bounding_box())
        found = await asyncio.gather(*map(self._see, frames), return_exceptions=True)
        if isinstance(found[0], BaseException):
            raise found[0]
        patterns = _patterns(session)

        def spans(text: str) -> list[tuple[int, int]]:
            return [*self._vault.spans(text), *(m.span() for p in patterns for m in p.finditer(text))]

        seen = [one for one in found if isinstance(one, _Seen)]
        same = Counter(element_key(one.frame, info) for one in seen for info in one.fields)
        places: list[list[Box]] = []
        for one, outer in zip(found, frames.values(), strict=True):
            if not isinstance(one, _Seen):
                places.append([outer])
                continue
            mine: list[list[Box]] = []
            for info in one.fields:
                key = element_key(one.frame, info)
                private = info["filled"] and is_private(session, key, same[key] == 1, info)
                if private or spans(info["text"] or ""):
                    mine.append([info["box"]])
            hidden: set[int] = set()
            # 이름의 가운데에서 요소가 나뉘기도 하고, 다른 번호가 바로 옆 요소에 붙어 있기도 하다.
            for between in ("", " "):
                text, owners = one.text(between)
                hidden |= {owners[at] for start, end in spans(text) for at in range(start, end)}
            for n in sorted(hidden):
                if n - 1 not in hidden:
                    mine.append([])
                mine[-1] += one.words[n][2]
            if outer is not None:
                mine = [[part for box in place if (part := _overlap(box, outer))] for place in mine]
            places += filter(None, mine)
        return places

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
