"""브라우저 화면을 잠시 사용자의 폰으로 넘긴다 (browser_ask_user).

- 로그인, 캡차, 2단계 인증, 결제의 마지막 버튼은 사용자가 직접 한다. 지금 화면을 폰에 보여 주고, 사용자가
  누르고 쓴 것을 그 페이지에 그대로 전한다. 끝냈다고 하면 비서가 같은 자리에서 이어 간다.
- 넘긴 동안 모델 쪽 툴은 그 세션을 만질 수 없다(BrowserSessions.lend). 통신은 똑같이 검사 프록시를 지난다.
- 입력한 글, 화면 그림, 누른 자리는 로그, 감사 로그, DB, 모델 어디에도 남기지 않는다. 입력한 글은 페이지에
  다시 보일 때 가리려고 그 세션의 메모리에만 둔다.
- 상태는 메모리에만 있다. 서버가 다시 시작하면 넘긴 것은 없던 것이 된다.
"""
from __future__ import annotations

import asyncio
import base64
import html
import itertools
import json
import logging
import math
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal

from .. import schemas as s
from ..router import ToolSpec
from ..store import new_id, utcnow
from .browser_session import (
    ELEMENT_SELECTOR,
    BrowserSessions,
    Session,
    _host,
    browser_conversation_id,
    browser_task_id,
)
from .browser_window import Window
from .browser_worker import WebPageReader
from .refused_login import GoogleLogin
from .registry import Tool, ToolError, ToolUnsure

logger = logging.getLogger(__name__)

WAIT_SECONDS = 10 * 60
# 폰에서 보기 좋은 화면 크기 (CSS 픽셀). 글자가 또렷하도록 그림은 두 배로 그린다.
WIDTH, HEIGHT = 420, 800
PIXEL_RATIO = 2
JPEG_QUALITY = 70
ACTION_SECONDS = 10
READ_SECONDS = 60
# 새 페이지로 바뀌는 동안 그리다 오류가 나면 이만큼까지 쉬며 다시 그린다. 다음 페이지를 기다린 시간은 세지 않는다.
MOVING_SECONDS = 3
REASON_MAX_CHARS = 200
READ_FIELD_SECONDS = 2
MAX_REMEMBERED = 100

DONE = "사용자가 끝냈다고 했습니다. 아래 화면에서 실제로 됐는지 확인하고 이어 가세요"
NOT_AGAIN = "이번 답에서는 다시 넘기지 말고, 이 일 없이 할 수 있는 만큼 답하세요"
CANCELED = f"사용자가 직접 하지 않겠다고 했습니다. {NOT_AGAIN}"
EXPIRED = f"{WAIT_SECONDS // 60}분 안에 사용자가 끝내지 않아 넘긴 화면을 닫았습니다. {NOT_AGAIN}"

MOVED = "화면이 바뀌어 누르지 않았습니다. 다시 눌러 주세요"
SEND_AGAIN = (
    "이 화면을 다시 열려면 앞에서 보낸 내용을 한 번 더 보내야 합니다. 주문이나 신청이 한 번 더 들어갈 수 있습니다.\n\n"
    "결제가 됐는지는 이 사이트의 주문 내역에서 볼 수 있습니다."
)

# alert 와 confirm 창은 화면 그림에 나오지 않아 같은 자리에 그려서 보여 준다. 버튼이 놓인 세로 범위(비율)
DIALOG_BUTTONS = (0.6, 0.7)
# 창이 폰에 보인 지 얼마 되지 않았으면 답으로 받지 않는다. "결제" 를 두 번 누른 것이 확인이 되지 않게 한다.
DIALOG_SECONDS = 0.7
# 창에 답한 뒤 그 뒤의 화면을 폰에 보내고 이만큼 지나야 누른 것을 받는다. 그림이 가고 누른 것이 오는 시간까지 넣은 것이다.
BEHIND_SECONDS = 1.5
# 답한 뒤 이 안에 또 누르면 연달아 누르는 것으로 보고 다음 화면부터 다시 센다. 계속 그러면 천천히 다시 눌러도 받지 못한다.
REPEAT_SECONDS = 3
# 어느 그림을 보고 눌렀는지 알리지 않는 옛 앱에만 쓴다. 새 페이지의 첫 그림을 보내고 이 안에 온 것은 앞 그림을 보고 누른 것으로 본다.
UNSEEN_SECONDS = 0.8
DIALOG_HTML = """<!doctype html><meta charset="utf-8"><style>
body {{ margin: 0; height: 100vh; background: #5b5b60; font: 17px/1.5 sans-serif; color: #111 }}
main {{ position: absolute; left: 24px; right: 24px; bottom: 30%; background: #fff; border-radius: 14px }}
small {{ display: block; padding: 20px 20px 0; color: #666 }}
p {{ margin: 8px 20px 20px; max-height: 340px; overflow: hidden; white-space: pre-wrap; word-break: break-word }}
nav {{ display: flex; height: 80px; border-top: 1px solid #ddd }}
b {{ flex: 1; text-align: center; line-height: 80px }} b + b {{ border-left: 1px solid #ddd }}
</style><main><small>{site}</small><p>{message}</p><nav>{buttons}</nav></main>"""

# 커서가 있는 요소와, 그것이 글을 쓰는 칸이면 지금 들어 있는 글
FOCUSED_JS = """() => {
  let el = document.activeElement;
  while (el?.shadowRoot?.activeElement) el = el.shadowRoot.activeElement;
  return el;
}"""
WRITTEN_JS = """el => {
  if (el.isContentEditable) return el.innerText;
  const other = ['button', 'submit', 'reset', 'image', 'checkbox', 'radio', 'range', 'color', 'file'];
  return el.matches('textarea') || (el.matches('input') && !other.includes(el.type)) ? el.value : '';
}"""

# 그 자리에 누를 수 있는 것이 있는지. 스크립트로만 받는 것은 손가락 모양 커서로 알아본다.
PRESSABLE_JS = """([x, y, buttons]) => {
  let el = document.elementFromPoint(x, y);
  for (let inner; (inner = el?.shadowRoot?.elementFromPoint(x, y)) && inner !== el;) el = inner;
  if (el && ['pointer', 'grab'].includes(getComputedStyle(el).cursor)) return true;
  for (; el && el !== document.body; el = el.parentElement || el.getRootNode().host)
    if (el.matches(buttons)) return true;
  return false;
}"""


def _site(url: str) -> str:
    return _host(url) or "주소가 없는 화면"


class HandoverError(Exception):
    """사용자의 요청을 처리할 수 없다. 메시지는 앱에 그대로 보여 준다."""

    status = 503


class HandoverNotFound(HandoverError):
    status = 404


class HandoverEnded(HandoverError):
    status = 410


class HandoverConflict(HandoverError):
    status = 409


class HandoverMoved(HandoverError):
    """앞 화면을 보고 누른 것이라 누르지 않았다."""

    status = 412


@dataclass
class _Resend:
    """폼을 다시 보낼지 묻는 창. 페이지의 confirm 창처럼 보여 준다."""

    answer: asyncio.Future[bool]
    message: str = SEND_AGAIN
    type: str = "confirm"

    async def accept(self) -> None:
        self._settle(True)

    async def dismiss(self) -> None:
        self._settle(False)

    def _settle(self, sends: bool) -> None:
        if not self.answer.done():
            self.answer.set_result(sends)


@dataclass
class _Handover:
    info: s.BrowserHandover
    # 끝나면 비운다. 입력한 글이 끝난 기록에 남지 않게 한다.
    session: Session | None
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    # 화면 그리기, 입력, 끝내기를 한 번에 하나씩 한다.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # 폰 크기로 바꾼 창과 그 창의 CDP 연결
    windows: dict[Any, Any] = field(default_factory=dict)
    dialogs: list[Any] = field(default_factory=list)
    # 맨 앞 창의 그림을 보냈는지와, 그 뒤 앱이 다음 화면을 요청한 때. 앱은 앞 그림을 받아야 다음을 요청한다.
    dialog_sent: bool = False
    dialog_seen_at: float | None = None
    dialog_opened: asyncio.Event = field(default_factory=asyncio.Event)
    # 창에 마지막으로 답한 때와, 창 뒤의 화면을 폰에 보낸 때. 아직 보내지 않았으면 inf 다.
    answered_at: float = -math.inf
    behind_at: float = -math.inf
    # 창마다 새 페이지가 열린 횟수
    opens: dict[Any, int] = field(default_factory=dict)
    # 폰에 보낸 페이지들과 그 첫 그림을 보낸 때. 그림의 번호는 여기서 몇 번째인지다.
    shown: list[tuple[tuple[Any, ...], float]] = field(default_factory=list)
    # 앞의 입력도 글이나 지우기여서 한 칸에 쓰는 중이면 그 창
    writing: Any = None
    # 이어서 보낸 글. 인증번호처럼 칸이 나뉘어도 하나로 가린다.
    run: str = ""
    # 사용자가 글을 입력한 적이 있는지. 만지기만 했으면 로그인하지 않았을 수 있다.
    wrote: bool = False
    # 폼을 다시 보내지 않겠다고 한 뒤 아직 무언가를 누르지 않았는지
    declined: bool = False
    google: GoogleLogin = field(default_factory=GoogleLogin)

    def on_dialog(self, dialog: Any) -> None:
        self.dialogs.append(dialog)
        self.dialog_opened.set()

    def close_dialog(self, dialog: Any) -> None:
        """답했거나 묻던 화면이 없어진 창을 닫는다. 그 단추를 누르려던 것은 창 뒤의 화면에 전하지 않는다."""
        if dialog is self.dialogs[0]:
            self.dialog_sent, self.dialog_seen_at = False, None
        self.dialogs.remove(dialog)
        self.answered_at, self.behind_at = asyncio.get_running_loop().time(), math.inf
        if not self.dialogs:
            self.dialog_opened.clear()

    def wait_ms(self) -> int:
        """막 뜬 창이나 방금 답한 창 뒤의 화면을 눌러도 되기까지 남은 시간. 지금 보내는 화면이 그 첫 화면일 수도 있다."""
        now = asyncio.get_running_loop().time()
        if self.dialogs:
            since, needs = 0 if self.dialog_seen_at is None else now - self.dialog_seen_at, DIALOG_SECONDS
        else:
            since, needs = max(0, now - self.behind_at), BEHIND_SECONDS
        return math.ceil(max(0, needs - since) * 1000)

    def showing(self) -> tuple[Any, ...]:
        """지금 페이지. 새 페이지가 열리거나 주소가 바뀌면 달라진다."""
        page = self.session.page
        return page, self.opens.get(page), page.url

    def saw(self, screen: int | None, sent_at: float, parts: int = 3) -> bool:
        """누른 사람이 지금 페이지를 보고 있었는지. screen 은 보던 그림의 번호이고 옛 앱은 알리지 않는다.

        글을 쓰면 주소가 바뀌는 페이지도 있다. 엔터는 주소를 빼고(parts=2) 견준다.
        """
        if not self.shown:
            return True
        now = self.showing()[:parts]
        if screen is not None:
            return 0 < screen <= len(self.shown) and self.shown[screen - 1][0][:parts] == now
        since = list(itertools.takewhile(lambda one: one[0][:parts] == now, reversed(self.shown)))
        if not since:
            return False
        return len(since) == len(self.shown) or sent_at - since[-1][1] >= UNSEEN_SECONDS

    async def sends_again(self, leaves: asyncio.Future[None]) -> bool:
        """폼을 다시 보내도 되는지 사용자가 고를 때까지 기다린다. 묻던 화면이 없어지면(leaves) 창을 닫고 보내지 않는다."""
        # 스스로 되풀이해서 새로 고치는 페이지가 창으로 화면을 계속 가리지 않게, 누르기 전에는 또 묻지 않는다.
        if self.declined:
            return False
        answer = asyncio.get_running_loop().create_future()
        asking = next((dialog for dialog in self.dialogs if isinstance(dialog, _Resend)), None)
        if asking is None:
            asking = _Resend(answer)
            self.on_dialog(asking)
            # 묻기 바로 전에 누른 것이 다음 새로 고침을 허락하면, 답하기 전에 폼이 나간다.
            self.session.window.pressed_at = -math.inf
        else:
            # 창은 하나만 두고, 답은 마지막에 끊은 것에 쓴다.
            await asking.dismiss()
            asking.answer = answer
        await asyncio.wait({answer, leaves}, return_when=asyncio.FIRST_COMPLETED)
        if answer.done():
            return answer.result()
        self.close_dialog(asking)
        return False


class BrowserHandovers:
    def __init__(
        self,
        sessions: BrowserSessions,
        reader: WebPageReader,
        announce: Callable[..., Awaitable[None]],
    ) -> None:
        self._sessions = sessions
        self._reader = reader
        # 넘길 때와 끝날 때, 그리고 다른 사이트로 옮겨 갔을 때(moved=True) 부른다.
        self._announce = announce
        self._handovers: dict[str, _Handover] = {}

    # --- 모델 쪽: 넘기고 기다린다 ---

    async def ask_user(self, arguments: dict[str, Any]) -> str:
        reason = " ".join(str(arguments.get("reason") or "").split())[:REASON_MAX_CHARS]
        if not reason:
            raise ToolError("reason 에는 사용자가 직접 할 일을 짧게 적어야 합니다")
        async with self._sessions.lend() as session:
            seen = await self.hand_over(session, reason)
        return await self.read_after({"handover": f"{DONE}. {seen}" if seen else DONE})

    async def hand_over(self, session: Session, reason: str) -> str:
        """lend 로 빌린 세션을 넘기고, 사용자가 끝냈다고 할 때까지 기다린다. 끝내지 않으면 ToolError 다.

        넘긴 화면에서 본 것 가운데 모델에 알릴 말을 돌려준다. 없으면 비어 있다.
        """
        session.refuse_again()
        session.lent = True
        session.checked.clear()
        status, seen = await self._hand_over(session, reason, browser_task_id.get())
        if status == "expired":
            # 끝을 누르지 않았어도 로그인이나 결제까지 해 두었을 수 있다.
            raise session.decline(ToolUnsure(f"{EXPIRED}. {seen}"))
        if status != "done":
            raise session.decline(ToolError(f"{CANCELED}. {seen}"))
        return seen

    async def read_after(self, note: dict[str, str]) -> str:
        """사용자가 끝낸 뒤의 화면을 모델에 돌려준다."""
        try:
            async with asyncio.timeout(READ_SECONDS):
                page = json.loads(await self._sessions.look({}))
        except ToolError as exc:
            raise ToolUnsure(f"사용자는 끝냈다고 했지만 화면을 읽지 못해 됐는지 알 수 없습니다. {exc}") from None
        return json.dumps({**note, **page}, ensure_ascii=False)

    async def _hand_over(
        self, session: Session, reason: str, task_id: str | None
    ) -> tuple[str, str]:
        """넘기고 기다린다. 어떻게 끝났는지와, 그 화면에서 본 것을 모델에 알릴 말을 돌려준다."""
        now = utcnow()
        size = session.page.viewport_size
        async with asyncio.timeout(ACTION_SECONDS):
            title = session.hide(await session.page.title())
        handover = _Handover(
            s.BrowserHandover(
                id=new_id("hov"),
                conversation_id=browser_conversation_id.get() or "",
                task_id=task_id or "",
                site=_site(session.page.url),
                title=title,
                reason=reason,
                status="waiting",
                width=WIDTH,
                height=HEIGHT,
                created_at=now,
                expires_at=now + timedelta(seconds=WAIT_SECONDS),
            ),
            session,
        )
        session.on_dialog = handover.on_dialog
        session.window.sends_again, session.window.lent = handover.sends_again, True
        session.window.reopened.clear()
        try:
            async with asyncio.timeout(ACTION_SECONDS):
                await self._window(handover)
            handover.info.note = await self._google_note(handover)
            while len(self._handovers) >= MAX_REMEMBERED:
                self._handovers.pop(next(iter(self._handovers)))
            self._handovers[handover.info.id] = handover
            await self._announce(handover.info)
            with suppress(TimeoutError):
                async with asyncio.timeout(WAIT_SECONDS):
                    await handover.ended.wait()
            await self._end(handover, "expired")
            await self._google_note(handover)
            if handover.info.status == "done":
                seen = handover.google.told(_site(session.page.url))
            else:
                seen = await self._stopped_at(handover)
        finally:
            # 태스크가 중단돼도 앱에 끝난 것으로 보이게 한다.
            try:
                await self._end(handover, "canceled")
            finally:
                await self._give_back(handover, size)
        return handover.info.status, seen

    async def _stopped_at(self, handover: _Handover) -> str:
        """사용자가 끝내지 않은 화면. 입력한 글과 볼트 값이 제목에 있으면, 잘리기 전에 가린다."""
        session, title = handover.session, ""
        with suppress(Exception):
            async with asyncio.timeout(READ_FIELD_SECONDS):
                title = self._sessions.hide(session, await session.page.title())
        return handover.google.stopped(_site(session.page.url), title)

    async def _google_note(self, handover: _Handover) -> str:
        """지금 화면에 Google 로그인이 있으면 앱에 보일 말. 이동하거나 창이 떠서 읽지 못하면 앞의 것을 둔다."""
        from playwright.async_api import Error as PlaywrightError

        if not handover.dialogs:
            with suppress(PlaywrightError, TimeoutError):
                async with asyncio.timeout(READ_FIELD_SECONDS):
                    look = handover.google.look(handover.session.page)
                    await self._unless_dialog(handover, look)
        return handover.google.note

    async def _end(
        self, handover: _Handover, status: Literal["done", "canceled", "expired"]
    ) -> None:
        async with handover.lock:
            if handover.info.status != "waiting":
                return
            handover.info = handover.info.model_copy(update={"status": status})
            handover.ended.set()
        if handover.info.id in self._handovers:
            await self._announce(handover.info)

    async def _give_back(self, handover: _Handover, size: Any) -> None:
        """모델이 보던 크기로 되돌리고, 답하지 않은 창은 닫는다."""
        session = handover.session
        session.on_dialog = None
        # 사용자가 앞서 누른 것은 여기서 끝난다.
        session.window.sends_again, session.window.pressed_at = None, -math.inf
        if session.window.sites:
            host = _host(session.page.url)
            # 다른 사이트의 계정으로 로그인하면 돌아온 사이트에도 로그인된다.
            await (session.signed_in(host) if handover.wrote else session.window.sign_in(host))
        with suppress(Exception):
            async with asyncio.timeout(ACTION_SECONDS):
                for dialog in handover.dialogs:
                    await dialog.dismiss()
                for page, cdp in handover.windows.items():
                    if not page.is_closed():
                        await cdp.detach()
                        await page.set_viewport_size(size)
        handover.windows.clear()
        handover.dialogs.clear()
        handover.session = None

    # --- 사용자 쪽: 화면을 보고 만진다 ---

    def waiting(self) -> list[s.BrowserHandover]:
        return [h.info for h in self._handovers.values() if h.info.status == "waiting"]

    def _find(self, handover_id: str) -> _Handover:
        handover = self._handovers.get(handover_id)
        if handover is None:
            raise HandoverNotFound("넘긴 화면을 찾을 수 없습니다")
        return handover

    async def finish(
        self, handover_id: str, result: Literal["done", "canceled"]
    ) -> s.BrowserHandover:
        handover = self._find(handover_id)
        await self._end(handover, result)
        if handover.info.status != result:
            raise HandoverConflict("이미 끝난 화면입니다")
        return handover.info

    async def screen(self, handover_id: str) -> tuple[bytes, str, int, int]:
        """지금 화면 (JPEG), 그 그림에 나온 페이지의 호스트, 눌러도 되기까지 남은 밀리초, 그 페이지의 번호.

        주소가 없는 페이지면 호스트는 빈 글이다. 번호는 누른 것을 send 로 보낼 때 함께 준다.
        """
        handover = self._find(handover_id)
        if handover.dialog_sent and handover.dialog_seen_at is None:
            handover.dialog_seen_at = asyncio.get_running_loop().time()
        return await self._with_page(handover_id, self._draw)

    async def send(self, handover_id: str, action: s.BrowserInput, screen: int | None = None) -> None:
        """사용자가 누르거나 쓴 것을 페이지에 전한다. screen 은 누를 때 보던 그림의 번호다."""
        # 앞의 일을 기다리다 늦게 처리돼도 누른 때로 판단한다.
        sent_at = asyncio.get_running_loop().time()
        await self._with_page(handover_id, lambda handover: self._apply(handover, action, sent_at, screen))

    async def _with_page(
        self, handover_id: str, work: Callable[[_Handover], Awaitable[Any]]
    ) -> Any:
        handover = self._find(handover_id)
        async with handover.lock:
            if handover.info.status != "waiting":
                raise HandoverEnded("이미 끝난 화면입니다")
            try:
                async with asyncio.timeout(ACTION_SECONDS):
                    return await work(handover)
            except HandoverMoved:
                raise
            except Exception as exc:
                # 오류에 입력한 글이 들어 있을 수 있어 종류만 남긴다.
                logger.warning("넘겨받은 화면을 다루지 못함: %s", type(exc).__name__)
                failed = True
        if failed:
            raise HandoverError("지금은 화면을 다룰 수 없습니다. 잠시 뒤 다시 해 주세요")

    async def _window(self, handover: _Handover, waits: bool = True) -> Any:
        """지금 창을 폰 크기로 바꾸고 CDP 연결을 돌려준다. 폭이 고정된 페이지는 폰처럼 줄여서 다 보인다.

        다음 페이지가 늦게 오는 동안에는 그 페이지가 열릴 때까지 답이 오지 않는다. 지금 화면을 그릴 때는 기다리지
        않는다(waits). 보낸 차례대로 되므로 그다음에 그리는 것에는 이미 맞아 있다.
        """
        page = handover.session.page
        cdp = handover.windows.get(page)
        if cdp is None:
            await page.set_viewport_size({"width": WIDTH, "height": HEIGHT})
            cdp = handover.windows[page] = await page.context.new_cdp_session(page)
            handover.opens[page] = 0

            def on_opened(event: dict[str, Any]) -> None:
                if "parentId" not in event["frame"]:
                    handover.opens[page] += 1

            cdp.on("Page.frameNavigated", on_opened)
            enabling = asyncio.ensure_future(cdp.send("Page.enable"))
            enabling.add_done_callback(lambda t: t.cancelled() or t.exception())
        # Chromium 은 그림을 그리는 동안 배율을 바꿔 둔다. 그리다 페이지가 넘어가면 되돌리지 않아, 그 뒤에 누른 것이
        # 보이는 곳이 아닌 다른 곳에 떨어진다. 그리거나 누르기 전마다 다시 맞춘다. 그대로면 아무것도 바뀌지 않는다.
        size = {"width": WIDTH, "height": HEIGHT, "deviceScaleFactor": PIXEL_RATIO, "mobile": True}
        sizing = asyncio.ensure_future(cdp.send("Emulation.setDeviceMetricsOverride", size))
        sizing.add_done_callback(lambda t: t.cancelled() or t.exception())
        if waits:
            await sizing
        return cdp

    async def _unless_dialog(self, handover: _Handover, work: Awaitable[Any]) -> Any:
        """alert, confirm 창이 뜨면 페이지가 멈춰 work 가 끝나지 않는다. 그때는 기다리지 않는다."""
        task = asyncio.ensure_future(work)
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
        opened = asyncio.ensure_future(handover.dialog_opened.wait())
        try:
            await asyncio.wait({task, opened}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            opened.cancel()
            if not handover.dialogs:
                task.cancel()
        return task.result() if task.done() else None

    async def _draw(self, handover: _Handover) -> tuple[bytes, str, int, int]:
        while True:
            host = _host(handover.session.page.url)
            image = await self._capture(handover)
            # 그리는 사이 다른 사이트로 옮겨 갔으면 어느 쪽 그림인지 알 수 없어 다시 그린다.
            if host == _host(handover.session.page.url):
                break
        # 그림에는 주소가 없다. 다른 사이트로 옮겨 갔으면 그 그림을 보내기 전에 이름부터 알린다.
        seen = {"site": _site(handover.session.page.url), "note": await self._google_note(handover)}
        moved = handover.info.model_copy(update=seen)
        if moved != handover.info:
            await self._announce(moved, moved=True)
            handover.info = moved
        return image, host, handover.wait_ms(), len(handover.shown)

    @staticmethod
    async def _shoot(cdp: Any) -> dict[str, Any] | None:
        """페이지의 그림. 그리는 사이 새 페이지가 열리면 Chromium 이 끝내 답하지 않기도 하므로 기다리지 않고 None 을 준다."""
        moved = asyncio.Event()

        def on_opened(event: dict[str, Any]) -> None:
            if "parentId" not in event["frame"]:
                moved.set()

        cdp.on("Page.frameNavigated", on_opened)
        shot = asyncio.ensure_future(
            cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": JPEG_QUALITY})
        )
        leaves = asyncio.ensure_future(moved.wait())
        try:
            await asyncio.wait({shot, leaves}, return_when=asyncio.FIRST_COMPLETED)
            return shot.result() if shot.done() else None
        finally:
            cdp.remove_listener("Page.frameNavigated", on_opened)
            shot.cancel()
            leaves.cancel()

    async def _capture(self, handover: _Handover) -> bytes:
        from playwright.async_api import Error as PlaywrightError

        rested, again = 0.0, True
        while not handover.dialogs:
            page = handover.session.page
            try:
                cdp = await self._window(handover, waits=False)
                showing = handover.showing()
                shot = await self._unless_dialog(handover, self._shoot(cdp))
            except PlaywrightError:
                # 창이 닫혔으면 남은 창을 그린다. 남은 창이 없으면 기다려도 그릴 것이 없다.
                gone = page.is_closed() and handover.session.page is page
                if gone or rested > MOVING_SECONDS:
                    raise
                await asyncio.sleep(0.05)
                rested += 0.05
                continue
            if shot is not None and showing != handover.showing() and again:
                # 그리는 사이 주소가 바뀌어 어느 쪽 그림인지 알 수 없다. 계속 바뀌는 페이지도 있으므로 한 번만 다시 그린다.
                again = False
            elif shot is not None:
                now = asyncio.get_running_loop().time()
                handover.behind_at = min(handover.behind_at, now)
                if not handover.shown or handover.shown[-1][0] != showing:
                    handover.shown.append((showing, now))
                return base64.b64decode(shot["data"])
        dialog = handover.dialogs[0]
        asks_us = isinstance(dialog, _Resend)
        labels = ["확인"] if dialog.type == "alert" else ["취소", "다시 보내기" if asks_us else "확인"]
        image = await self._reader.draw(
            DIALOG_HTML.format(
                site="오픈 피클" if asks_us else html.escape(_site(handover.session.page.url)),
                message=html.escape(dialog.message[:600] or "이 페이지에서 나갈까요?"),
                buttons="".join(f"<b>{label}</b>" for label in labels),
            ),
            width=WIDTH,
            height=HEIGHT,
            scale=PIXEL_RATIO,
            quality=JPEG_QUALITY,
        )
        # 그리는 사이 없어졌거나 바뀐 창은 폰이 본 것으로 치지 않는다.
        handover.dialog_sent = handover.dialogs[:1] == [dialog]
        return image

    async def _apply(
        self, handover: _Handover, action: s.BrowserInput, sent_at: float, screen: int | None
    ) -> None:
        from playwright.async_api import Error as PlaywrightError

        # 창의 단추를 여러 번 누르면 뒤의 것은 창 뒤의 결제 버튼에 떨어진다. 그 버튼에 커서가 있으면 엔터도 그것을 누른다.
        early = not handover.dialogs and sent_at - handover.behind_at < BEHIND_SECONDS
        if early and not isinstance(action, s.BrowserScroll | s.BrowserBack):
            if isinstance(action, s.BrowserText | s.BrowserKey):
                # 글만 빠지고 이어서 보낸 엔터가 다른 것을 누르지 않게, 앱이 뒤의 것도 버리게 한다.
                raise HandoverError("방금 답한 창 뒤의 화면입니다")
            # 앱은 새 화면이 올 때까지 누른 것을 보내지 않으므로, 연달아 눌러도 띄엄띄엄 온다.
            if sent_at - handover.answered_at < REPEAT_SECONDS:
                handover.behind_at = math.inf
            return
        # 앞 화면을 보고 누른 것이 그사이 열린 페이지의 같은 자리에 있는 결제 버튼을 누르지 않게 한다.
        points = isinstance(action, s.BrowserTap | s.BrowserDrag)
        enters = isinstance(action, s.BrowserKey) and action.key == "Enter"

        def moved() -> bool:
            return (points or enters) and not handover.saw(screen, sent_at, 3 if points else 2)

        if not handover.dialogs and moved():
            raise HandoverMoved(MOVED)
        window, host = handover.session.window, _host(handover.session.page.url)
        # 기다리는 사이 창이 없어져도, 창에 하려던 것이 새 화면의 버튼을 누르지 않게 한다.
        asked = bool(handover.dialogs)
        # 무엇을 하려고 만졌는지는 알 수 없으므로 로그인한 것으로 보고 지킨다. 돌아올 창으로는 글을 쓴 곳만 본다.
        await window.sign_in(host)
        if isinstance(action, s.BrowserText):
            handover.wrote = True
            await handover.session.signed_in(host, typed=True)
        window.press(handover.session.page)
        if not isinstance(action, s.BrowserScroll):
            handover.session.files.ask(approved=not isinstance(action, s.BrowserBack))
        if asked or handover.dialogs:
            await self._answer_dialog(handover, action, sent_at)
            return
        page = handover.session.page
        types = isinstance(action, s.BrowserText)
        writing = types or (isinstance(action, s.BrowserKey) and action.key == "Backspace")
        was_writing, handover.writing = handover.writing, None
        if was_writing not in (None, page) and (types or isinstance(action, s.BrowserKey)):
            # 쓰던 창이 닫혔다. 이어서 보낸 엔터가 남은 창의 버튼을 누르지 않게 하고, 다음 글은 따로 가린다.
            handover.run = ""
            raise HandoverError("쓰던 창이 닫혔습니다")
        if writing:
            handover.writing = page
        if types:
            handover.run += action.text.get_secret_value()
            handover.session.remember(handover.run)
        else:
            handover.run = ""
        cdp = await self._window(handover)
        view = (await cdp.send("Page.getLayoutMetrics"))["cssVisualViewport"]
        width, height = view["clientWidth"], view["clientHeight"]
        mouse, keyboard = page.mouse, page.keyboard
        presses = types or enters
        hosts: list[str] = []
        if points:
            hosts, presses = await self._at(page, action.x * width, action.y * height)

        async def act() -> None:
            # 엔터나 버튼으로 페이지가 넘어가기 전에, 사이트가 고쳐 쓴 것까지 읽어 둔다.
            if was_writing and not writing:
                await self._remember_written(handover.session, page)
            # 다음 페이지가 늦으면 위의 일들이 그 페이지가 열릴 때까지 기다린다.
            if moved():
                raise HandoverMoved(MOVED)
            if isinstance(action, s.BrowserTap):
                window.press(page, *hosts)
            # 누를 자리를 보는 사이 묻는 창이 떴으면, 이 누르기가 다음 새로 고침을 허락하지 않는다.
            if presses and not handover.dialogs:
                window.presses()
            if presses or isinstance(action, s.BrowserBack):
                handover.declined = False
            match action:
                case s.BrowserTap():
                    await mouse.click(action.x * width, action.y * height)
                case s.BrowserDrag():
                    await mouse.move(action.x * width, action.y * height)
                    await mouse.down()
                    await mouse.move(action.to_x * width, action.to_y * height, steps=20)
                    await mouse.up()
                case s.BrowserText():
                    await keyboard.type(action.text.get_secret_value())
                case s.BrowserKey():
                    await keyboard.press(action.key)
                case s.BrowserScroll():
                    await mouse.move(width / 2, height / 2)
                    await mouse.wheel(0, action.dy * height)
                case s.BrowserBack():
                    await self._back(window, page, cdp)
            if writing:
                await self._remember_written(handover.session, page)

        try:
            await self._unless_dialog(handover, act())
        except PlaywrightError:
            # 누른 버튼이 그 창을 닫으면, 이미 눌렸어도 다 눌렀다는 답을 받지 못한다. 글은 뒷부분이 빠졌을 수 있다.
            if types or not page.is_closed():
                raise

    @staticmethod
    async def _at(page: Any, x: float, y: float) -> tuple[list[str], bool]:
        """누른 자리에 있는 프레임의 호스트와, 거기에 누를 수 있는 것이 있는지."""
        from playwright.async_api import Error as PlaywrightError

        hosts, pressable = [], False
        for frame in page.frames:
            with suppress(PlaywrightError):
                left = top = 0
                if frame is not page.main_frame:
                    box = await (await frame.frame_element()).bounding_box()
                    if not box or not (0 <= x - box["x"] <= box["width"] and 0 <= y - box["y"] <= box["height"]):
                        continue
                    left, top = box["x"], box["y"]
                    hosts.append(_host(frame.url))
                buttons = f"{ELEMENT_SELECTOR}, label, [onclick]"
                pressable = pressable or await frame.evaluate(PRESSABLE_JS, [x - left, y - top, buttons])
        return hosts, pressable

    @staticmethod
    async def _back(window: Window, page: Any, cdp: Any) -> None:
        from playwright.async_api import Error as PlaywrightError

        history = await cdp.send("Page.getNavigationHistory")
        before = history["entries"][: history["currentIndex"]]
        if before and before[-1]["url"] != "about:blank":
            opened, backs = window.opened, window.backs
            window.opened = before[-1]["url"]
            try:
                await page.go_back(wait_until="commit", timeout=ACTION_SECONDS * 1000)
            except PlaywrightError:
                # 폼을 다시 보내지 않으려고 멈췄으면 화면에서 사용자에게 묻는다.
                if window.backs == backs:
                    raise
                window.opened = opened
        elif len(page.context.pages) > 1:
            await page.close()

    @staticmethod
    async def _remember_written(session: Session, page: Any) -> None:
        """커서가 있는 칸에 실제로 들어 있는 글을 가릴 글에 더한다. 칸이 iframe 안에 있어도 읽는다."""
        from playwright.async_api import Error as PlaywrightError

        # 쓰자마자 페이지가 넘어갔으면 읽을 칸이 없다.
        with suppress(PlaywrightError, TimeoutError):
            async with asyncio.timeout(READ_FIELD_SECONDS):
                frame = page.main_frame
                while frame is not None:
                    focused = (await frame.evaluate_handle(FOCUSED_JS)).as_element()
                    if focused is None:
                        return
                    frame = await focused.content_frame()
                session.remember(await focused.evaluate(WRITTEN_JS))

    @staticmethod
    async def _answer_dialog(
        handover: _Handover, action: s.BrowserInput, sent_at: float
    ) -> None:
        top, bottom = DIALOG_BUTTONS
        if not isinstance(action, s.BrowserTap) or not top <= action.y <= bottom:
            return
        if handover.dialog_seen_at is None or sent_at - handover.dialog_seen_at < DIALOG_SECONDS:
            return
        dialog = handover.dialogs[0]
        handover.close_dialog(dialog)
        agrees = dialog.type == "alert" or action.x >= 0.5
        handover.declined = isinstance(dialog, _Resend) and not agrees
        if not isinstance(dialog, _Resend):
            handover.session.window.presses()
        await (dialog.accept() if agrees else dialog.dismiss())

    # --- 툴 ---

    def tools(self) -> list[Tool]:
        return [
            Tool(
                ToolSpec(
                    "browser_ask_user",
                    "browser_visit 으로 열어 둔 화면을 사용자의 폰으로 넘겨 직접 하게 한다. 볼트로 안 되는 로그인, "
                    "캡차, 2단계 인증, 결제의 마지막 버튼에 쓴다. 사용자가 끝냈다고 하면 바뀐 화면을 돌려준다. "
                    "끝날 때까지 기다리므로 넘기기 전에 할 수 있는 입력은 먼저 해 둔다. Google 로 로그인하는 길은 "
                    "Google 이 막으므로 권하지 않는다.",
                    {
                        "type": "object",
                        "properties": {
                            "reason": {
                                "type": "string",
                                "description": "사용자가 할 일을 끝까지 적은 짧은 한 문장. "
                                "예: '로그인 버튼까지 눌러 로그인해 주세요'",
                            }
                        },
                        "required": ["reason"],
                    },
                ),
                s.RiskLevel.LOW,
                self.ask_user,
                title="사용자에게 화면 넘기기",
                # 로그인이나 결제처럼 사용자가 그 사이트에서 무언가를 했다.
                changes=True,
                returns_untrusted=True,
                returns_screen=True,
                waits_for_user=True,
            )
        ]
