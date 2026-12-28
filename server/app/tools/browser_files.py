"""열어 둔 웹페이지가 내려받게 하는 파일을 받아 이번 답에 붙인다.

- 사용자는 답에 붙은 파일을 비서가 골라 준 것으로 믿고 연다. 그래서 비서가 연 주소가 바로 그 파일이거나, 비서나 넘겨받은
  사용자가 누른 뒤에 시작한 것만 받는다. 페이지가 스스로 밀어 넣은 것은 버리고 이름만 모델에 알린다.
- 누르는 규칙과 승인은 browser_session 그대로이고, 페이지와 같은 검사 프록시를 지나므로 내부 주소에서는 받지 못한다.
- 사진과 문서만 받는다. 종류는 이름이 아니라 내용으로 정하고, 매크로가 든 문서는 받지 않는다(files.read_download).
- 크기를 알리지 않는 파일이 있어 받는 동안 센다. 받은 양은 CDP 만 알려 주고, 새 창에서 받는 것은 페이지에 건 CDP 에 나오지
  않아 브라우저에 건다. 보기만 하고 아무것도 멈추지 않으므로 서버가 갑자기 죽어도 브라우저의 페이지는 그대로 열린다.
"""
from __future__ import annotations

import asyncio
import re
import tempfile
import time
from collections.abc import Callable, Coroutine
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .. import schemas as s
from ..files import MAX_FILE_BYTES, FileRejected, clean_name, hide_pieces, label, read_download
from ..store import Store, new_id
from .browser_window import _address
from .registry import made_files

# 한 번에 이만큼까지 받기를 기다린다. 더 걸리면 이어서 받고 모델에는 받는 중이라고 알린다. 파일 하나를 받는 시간은 모두 합쳐
# FILE_SECONDS 까지이다. 끝나지 않는 파일도 있다.
DOWNLOAD_SECONDS, FILE_SECONDS = 30, 90
# 누른 뒤에 보낸 요청의 답을 기다리는 시간. 새 페이지나 파일이 오는 요청과 페이지 안에서 자료를 받는 요청. 늘 무언가를
# 받는 페이지가 있어 뒤의 것은 짧다.
PAGE_SECONDS, DATA_SECONDS = 15, 3
# 답이 오지 않은 채 돌려준 뒤 browser_look 으로 다시 볼 때 기다리는 시간
LATE_SECONDS = 10
CHORE_SECONDS = 5
# 파일 이름은 사용자에게도 보이므로 가린 자리를 짧게 적는다.
HIDDEN = re.compile(r"\[[^\[\]]*숨김\]")

TOO_BIG = f"{MAX_FILE_BYTES // 1024 // 1024}MB 보다 커서 받지 않았습니다"
TOO_MANY = f"한 답에는 파일을 {s.MAX_MESSAGE_FILES}개까지만 붙일 수 있어 받지 않았습니다"
NOT_RECEIVED = "사이트가 파일을 끝까지 보내지 않아 받지 못했습니다"
TOO_SLOW = f"{FILE_SECONDS}초 안에 다 오지 않아 받지 않았습니다"
UNASKED = (
    "비서나 사용자가 눌러서 받은 것이 아니라 페이지가 스스로 보낸 파일이라 붙이지 않고 버렸습니다. 사용자가 부탁한 파일이면 "
    "그 파일을 받는 링크나 버튼을 누르세요"
)
LEFT = "앞의 답이 끝날 때까지 다 오지 않아 버렸습니다. 지금도 필요하면 다시 받으세요"
STILL_COMING = "아직 받는 중입니다. 다시 누르지 말고 browser_look 을 부르면 이어서 받아 붙입니다"
STILL_LOADING = (
    "누른 뒤에 보낸 요청의 답이 아직 오지 않았습니다. 파일을 만드는 중일 수 있으니 다시 누르지 말고 browser_look 으로 "
    "확인하세요"
)


def _seconds(request: Any) -> float | None:
    """그 요청의 답을 기다릴 시간. 그림이나 광고처럼 기다리지 않을 것이면 None."""
    from playwright.async_api import Error as PlaywrightError

    if request.is_navigation_request():
        try:
            top = request.frame.parent_frame is None
        except PlaywrightError:
            top = True  # 새 창의 첫 요청은 Playwright 가 그 창을 알기 전에 온다.
        return PAGE_SECONDS if top else DATA_SECONDS
    return DATA_SECONDS if request.resource_type in ("fetch", "xhr") else None


class Answers:
    """누르거나 링크를 연 뒤에 보낸 요청 가운데 아직 답이 오지 않은 것.

    서버가 파일을 만드느라 몇 초 뒤에 답하기도 한다. 그 전에 화면을 읽으면 파일을 놓치고, 모델은 눌리지 않은 줄 알고 다시
    누른다.
    """

    def __init__(self, context: Any) -> None:
        self._context = context
        self._waiting: dict[Any, float] = {}
        self._looked = False
        context.on("request", self._sent)
        context.on("response", self._answered)
        context.on("requestfinished", self._ended)
        context.on("requestfailed", self._ended)

    def _sent(self, request: Any) -> None:
        if not self._looked and (seconds := _seconds(request)) is not None:
            self._waiting[request] = seconds

    def _answered(self, response: Any) -> None:
        # 페이지나 파일은 답이 오기 시작하면 그 뒤를 화면 읽기와 내려받기가 기다린다. 자료는 다 받아야 파일로 바뀐다.
        if response.request.is_navigation_request():
            self._ended(response.request)

    def _ended(self, request: Any) -> None:
        self._waiting.pop(request, None)

    @property
    def all_came(self) -> bool:
        return not self._waiting

    @property
    def page_due(self) -> bool:
        """페이지나 파일이 오는 요청의 답이 아직 오지 않았는지."""
        return PAGE_SECONDS in self._waiting.values()

    async def wait(self) -> bool:
        """답이 모두 왔는지. 정한 시간까지 기다리고, 처음 기다린 뒤에 새로 보낸 요청은 보지 않는다."""
        loop = asyncio.get_running_loop()
        began, waited = loop.time(), False
        while any(
            loop.time() - began < (LATE_SECONDS if self._looked else seconds)
            for seconds in self._waiting.values()
        ):
            waited = True
            await asyncio.sleep(0.1)
        if self._looked:
            # 늘 자료를 받는 페이지도 있다. 두 번 기다렸으면 페이지나 파일이 오는 요청만 더 기다린다.
            for request in [r for r, seconds in self._waiting.items() if seconds != PAGE_SECONDS]:
                del self._waiting[request]
        self._looked = True
        if waited:
            # 받은 자료로 파일을 만들거나 화면을 고칠 틈
            await asyncio.sleep(0.3)
        return self.all_came

    def stop(self) -> None:
        for event, handler in (
            ("request", self._sent),
            ("response", self._answered),
            ("requestfinished", self._ended),
            ("requestfailed", self._ended),
        ):
            self._context.remove_listener(event, handler)


@dataclass(eq=False)
class Coming:
    """받고 있는 파일."""

    download: Any
    # 다 받으면 None, 받지 못하면 그 까닭
    ended: asyncio.Task[str | None]
    began: float
    waited: bool = False
    too_big: bool = False


async def _failure(download: Any) -> str | None:
    try:
        return await download.failure()
    except Exception:
        return "closed"


class PageFiles:
    """한 세션에서 받기 시작했지만 아직 답에 붙이지 않은 파일과, 지금 시작하는 것을 받아도 되는지."""

    def __init__(self) -> None:
        self._going: list[Coming] = []
        # 받지 않은 파일의 이름과 까닭
        self._refused: list[tuple[str, str]] = []
        # 승인받아 눌렀거나 사용자가 누른 뒤인지, 승인 없이 누르고 다음 페이지가 아직 열리지 않았는지
        self._approved = self._pressed = False
        # 답이 끝났고 다음 일을 아직 하지 않았는지
        self._over = False
        # 비서가 연 주소와 그 주소가 넘긴 곳. 페이지가 열리면 비운다.
        self._opened: set[object] = set()
        # 비서가 연 페이지가 열렸는지와, 그 페이지가 다 열리기 전에 파일을 보냈을 수 있는지. 그러면 DOMContentLoaded 가 오지 않는다.
        self._landed = self.cut_short = False
        self._browser: Any = None
        self._cdp: Any = None
        self._chores: set[asyncio.Task[None]] = set()

    def _soon(self, work: Coroutine[Any, Any, None]) -> None:
        async def quietly() -> None:
            with suppress(Exception):
                async with asyncio.timeout(CHORE_SECONDS):
                    await work

        task = asyncio.ensure_future(quietly())
        self._chores.add(task)
        task.add_done_callback(self._chores.discard)

    # --- 받을 것 가르기 ---

    def ask(self, *, pressed: bool = False, approved: bool = False) -> None:
        """비서나 사용자가 다음 일을 하기 바로 앞에 부른다. 앞의 일로 받을 수 있던 것은 여기서 끝난다."""
        self._pressed, self._approved, self._opened = pressed, approved, set()
        self._over = False

    def open(self, url: str) -> None:
        self._opened = {_address(url)}
        self._landed = self.cut_short = False

    def forget(self) -> None:
        """답이 끝났다. 다 오지 않은 파일과 그 뒤에 시작하는 파일이 다음 답에 붙지 않게 한다."""
        self._over = True
        self._refused = []
        for coming in self._going:
            self._refuse(coming.download, LEFT)
        self._going = []

    def follow(self, page: Any) -> None:
        page.on("download", self._begun)
        page.on("framenavigated", self._moved)

    def sent(self, request: Any) -> None:
        before = request.redirected_from
        if before is not None and _address(before.url) in self._opened:
            self._opened.add(_address(request.url))

    def _moved(self, frame: Any) -> None:
        """새로 열린 페이지가 시작하는 것은 비서가 연 파일이 아니다. 승인은 '발급했습니다' 같은 다음 페이지까지 이어진다."""
        if frame.parent_frame is None and frame.url not in ("", "about:blank"):
            self._pressed, self._opened = False, set()
            self._landed, self.cut_short = True, False

    def _begun(self, download: Any) -> None:
        self._soon(self._close_empty(download.page))
        self.cut_short = self._landed
        if not (self._approved or self._pressed or _address(download.url) in self._opened):
            self._refuse(download, UNASKED)
        elif self._over:
            self._refuse(download, LEFT)
        elif len(self._going) >= s.MAX_MESSAGE_FILES:
            self._refuse(download, TOO_MANY)
        else:
            self._going.append(Coming(download, asyncio.ensure_future(_failure(download)), time.monotonic()))

    def _refuse(self, download: Any, why: str) -> None:
        self._soon(self._discard(download))
        refused = download.suggested_filename, why
        if refused not in self._refused and len(self._refused) < s.MAX_MESSAGE_FILES:
            self._refused.append(refused)

    @staticmethod
    async def _discard(download: Any) -> None:
        await download.cancel()
        await download.delete()

    @staticmethod
    async def _close_empty(started_in: Any) -> None:
        """새 창으로 받으면 빈 창이 남는다. 보통 브라우저처럼 닫아 원래 화면으로 돌아간다.

        주소도 없는 창은 첫 요청이 파일이 되어 아무것도 열지 못한 창이다. 그 밖의 빈 창에는 페이지가 곧 결제 폼을 보낼 수 있다.
        """
        await asyncio.sleep(0.3)
        for page in started_in.context.pages:
            empty = not page.url or (page is started_in and page.url == "about:blank")
            if empty and await page.opener() is not None:
                if not await page.evaluate("document.documentElement.innerText.trim()"):
                    await page.close()

    # --- 받기 ---

    async def watch(self, browser: Any) -> None:
        """이 브라우저에서 받는 양을 세어 너무 큰 파일은 받다가 끊는다."""
        if browser is self._browser:
            return
        await self.close()
        cdp = await browser.new_browser_cdp_session()
        begun: dict[str, tuple[str, str]] = {}

        def begin(event: dict[str, Any]) -> None:
            begun[event["guid"]] = event["url"], event["suggestedFilename"]

        def count(event: dict[str, Any]) -> None:
            if max(event["receivedBytes"], event["totalBytes"]) > MAX_FILE_BYTES:
                name = begun.get(event["guid"])
                for coming in self._going:
                    download = coming.download
                    if (download.url, download.suggested_filename) == name and not coming.too_big:
                        coming.too_big = True
                        self._soon(download.cancel())
            if event["state"] != "inProgress":
                begun.pop(event["guid"], None)

        cdp.on("Browser.downloadWillBegin", begin)
        cdp.on("Browser.downloadProgress", count)
        await cdp.send("Browser.setDownloadBehavior", {"behavior": "default", "eventsEnabled": True})
        self._browser, self._cdp = browser, cdp

    async def close(self) -> None:
        cdp, self._browser, self._cdp = self._cdp, None, None
        if cdp is not None:
            with suppress(Exception):
                await cdp.detach()

    async def receive(self, store: Store, hide: Callable[[str], str], *, look: bool) -> list[str]:
        """받기 시작한 파일을 이번 답에 붙이고, 파일마다 어떻게 됐는지 적는다. hide 는 모델에 숨길 값을 가린다.

        한 번 기다린 파일은 다시 보려고(look) 부를 때만 더 기다린다. 다른 것을 하는 동안에는 그사이 다 온 것만 붙인다.
        """
        def named(name: str) -> str:
            return clean_name(HIDDEN.sub("○○○", hide(name)))

        told = [f"{named(name)}: {why}" for name, why in self._refused]
        self._refused = []
        deadline = time.monotonic() + DOWNLOAD_SECONDS
        for coming in list(self._going):
            name = named(coming.download.suggested_filename)
            last = coming.began + FILE_SECONDS
            until = min(deadline, last) if look or not coming.waited else 0
            await asyncio.wait([coming.ended], timeout=max(0, until - time.monotonic()))
            if not coming.ended.done() and time.monotonic() < last:
                coming.waited = True
                told.append(f"{name}: {STILL_COMING}")
                continue
            try:
                data, reason = await self._data(coming), ""
            except FileRejected as exc:
                data, reason = None, str(exc)
            self._going.remove(coming)
            self._soon(self._discard(coming.download))
            told.append(f"{name}: {reason}" if data is None else await self._attach(store, name, data, hide))
        await asyncio.gather(*self._chores)
        return told

    @staticmethod
    async def _data(coming: Coming) -> bytes:
        from playwright.async_api import Error as PlaywrightError

        if coming.too_big:
            raise FileRejected(TOO_BIG)
        if not coming.ended.done():
            raise FileRejected(TOO_SLOW)
        if coming.ended.result():
            raise FileRejected(NOT_RECEIVED)
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "file"
                async with asyncio.timeout(DOWNLOAD_SECONDS):
                    # 브라우저가 다른 컨테이너에 있어도 된다.
                    await coming.download.save_as(path)
                if path.stat().st_size > MAX_FILE_BYTES:
                    raise FileRejected(TOO_BIG)
                return await asyncio.to_thread(path.read_bytes)
        except (PlaywrightError, TimeoutError):
            raise FileRejected(NOT_RECEIVED) from None

    async def _attach(self, store: Store, name: str, data: bytes, hide: Callable[[str], str]) -> str:
        made = made_files.get()
        if len(made) >= s.MAX_MESSAGE_FILES:
            return f"{name}: {TOO_MANY}"
        try:
            file = await read_download(new_id("file"), name, data)
        except FileRejected as exc:
            return f"{name}: 붙이지 않았습니다. {exc}"
        # 사용자가 넘겨받아 적은 글은 파일을 읽을 때도 모델에 보이지 않게 한다. 파일은 받은 그대로 둔다.
        file = replace(file, pages=hide_pieces(file.pages, hide))
        await store.add_file(file)
        made.append(file.info)
        return f"{file.name}: 받아서 이번 답에 붙였습니다 ({file.id}, {label(file)})"
