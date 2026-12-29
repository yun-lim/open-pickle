"""로그인한 창에서 맨 위 페이지가 어디로 가도 되는지 정한다.

로그인한 창 안에도 다른 사이트의 글이 들어온다. 광고 프레임이 맨 위 페이지를 옮기거나 새 창을 열고, 바깥 링크용
주소는 302 로 다른 사이트에 보낸다. 그대로 두면 그 사이트가 로그인된 채로 로그인한 사이트를 부른다. 규칙은 둘이다.

- 비서가 승인 없이 연 주소는 그 사이트 안에서만 이어진다. 밖으로 보내면 보내기 전에 끊고, 로그인하지 않은 창에서
  연다(left). 새 창은 열지 않는다.
- 승인받아 누르거나 사용자가 만진 뒤에는 어디로든 이어진다. 결제와 다른 계정으로 로그인하기가 다른 사이트와 새 창을
  거치기 때문이다. 건너온 사이트에서 승인 없이 링크를 열면 이미 거쳐 온 사이트 사이로 좁아지고(within), 그 밖의 다음
  일을 승인 없이 하면 거기서 끝난다. 다만 다른 사이트의 프레임이 일으킨 것은 그 프레임을 눌렀을 때만이고, 로그인하기
  전에 열려 있던 다른 사이트의 페이지는 자기 사이트로만 간다(strangers).

규칙이 "승인받은 것에서 이어진 이동만 둔다" 하나로 끝나지 않는 까닭은 승인받은 뒤의 페이지에도 광고 프레임이 있고,
CDP 가 어느 프레임이 이동을 일으켰는지 알려 주지 않기 때문이다. 새 창은 연 프레임을 알 수 있고, 이동은 Referer 로
안다. Referer 는 페이지가 적지 않게 할 수 있으므로, 없으면 누르지 않은 다른 사이트의 프레임이 있을 때 로그인이 실리는
이동만 끊는다. 누르지 않은 프레임이 맨 위 페이지를 다른 사이트로 옮기는 것은 Chromium 이 막는다. 새 창은 우리가
두기로 한 창의 페이지가 연 것만 친다. 프레임이 연 빈 창은 닫히기 전에 다시 창을 열 수 있다.

요청은 두 곳에서 멈춘다. Playwright 의 route 는 302 로 이어진 요청을 놓치고, 페이지마다 거는 CDP 는 새 창의 첫 요청을
놓친다. 브라우저 전체에 CDP 를 하나 걸면 다 보이지만, 서버가 죽어도 컨테이너의 브라우저에 남아 모든 페이지를 멈춘다.
route 를 걸면 Playwright 가 그 창의 캐시를 끄고, 다른 CDP 연결로는 다시 켜지지 않는다.

로그인과 상관없이, 폼을 보내 받은 페이지로 주문이 다시 가지 못하게 한다. 그런 페이지를 스크립트가 새로 고치면 Chromium 은
묻지 않고 그 폼을 다시 보낸다. route 를 건 창에서는 뒤로 갈 때도 그렇다. 캐시가 꺼져 있으면 Chromium 이 멈추지 않는다.

- 뒤로나 앞으로 가면서 폼을 다시 보내려는 것은 언제나 끊는다.
- 넘겨받기는 창을 폰 크기로 바꿨다가 되돌리고, 크기가 바뀌면 새로 고치는 페이지가 있다. 얼마나 기다렸다 새로 고치는지는
  페이지마다 다르므로, 크기가 바뀐 뒤로는 언제든 끊는다. 승인받아 누르거나 사용자가 누른 바로 뒤의 새로 고침 한 번만 눌러서
  한 것으로 보아 둔다.
- 화면을 넘겨받은 사용자가 있으면 끊은 뒤에 다시 보낼지 묻고, 그러겠다고 하면 같은 이동을 한 번 한다. 요청을 붙들어 두고
  물으면 그동안 Chromium 이 그 페이지로 가는 다른 명령에 답하지 않는다.
- 돌려받은 뒤에는 보고 답할 사람이 없으므로, 누르지 않았는데 앞에서 보낸 폼을 다시 보내려는 것을 모두 끊는다.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from .addresses import KnownAddresses
from .look_around import site_of, takes_payment

# 눌러서 한 새로 고침으로 볼 시간. 0.7초 뒤에 새로 고치는 버튼까지 되게 한다.
RELOAD_SECONDS = 1.5
# 페이지가 열린 뒤 이만큼은 눌러도 새로 고치려는 것으로 보지 않는다. 주문을 두 번 누르면 둘째가 완료 화면에 떨어진다.
SETTLED_SECONDS = 0.7


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _address(url: str) -> object:
    """비서가 적은 주소와 브라우저가 고쳐 쓴 주소를 견준다."""
    try:
        address = httpx.URL(url)
        return address.scheme, address.host, address.port, unquote(address.raw_path)
    except (httpx.InvalidURL, ValueError):
        return url


# 다른 계정으로 로그인하는 화면이 있는 곳. 누구나 글을 올리는 곳(blog.naver.com, sites.google.com)은 넣지 않는다.
ACCOUNT_SITES = (
    "nid.naver.com",
    "kauth.kakao.com",
    "accounts.kakao.com",
    "accounts.google.com",
    "appleid.apple.com",
    "facebook.com",
    "access.line.me",
    "id.payco.com",
)


def _is_account_site(url: str) -> bool:
    return url.startswith("https://") and any(
        f".{_host(url)}".endswith(f".{site}") for site in ACCOUNT_SITES
    )


def _blank(page: Any) -> bool:
    """아직 사이트를 열지 않은 창인지. about:blank#x 나 blob: 은 그 창을 연 프레임이 마음대로 채운다."""
    return not page.url.startswith(("http://", "https://"))


def _form(request: dict[str, Any]) -> bytes | None:
    """폼을 보내는 요청의 주소와 내용을 알아보는 표시. 비밀번호가 들어 있을 수 있어 내용은 두지 않는다."""
    if request["method"] == "GET" or (request.get("hasPostData") and "postData" not in request):
        return None
    # 파일을 함께 보내는 폼은 같은 것을 보내도 칸을 나누는 글자가 매번 다르다.
    boundary = request["headers"].get("Content-Type", "").partition("boundary=")[2]
    body = (request.get("postData") or "").replace(boundary or "\0", "")
    return hashlib.sha256(json.dumps([request["url"], body]).encode()).digest()


@dataclass(frozen=True)
class Departure:
    """로그인한 창에서 끊은 이동. 폼으로 보낸 것이면 보내려던 내용이 있다."""

    url: str
    body: bytes | None = field(default=None, repr=False)
    content_type: str = ""
    # 앞의 사이트가 폼을 받고 307 로 넘긴 것인지. 이미 접수됐을 수 있어 이어 가지 않는다.
    taken: bool = False


@dataclass
class Window:
    """브라우저 컨텍스트 하나에서 로그인한 사이트와, 지금 페이지가 어떻게 열렸는지.

    로그인한 창에서 다른 사이트로 가면 새 컨텍스트를 연다. 그 사이트의 링크, 되돌려 보내기, 스크립트가
    어디로 가든 로그인은 실리지 않는다. 떠난 창은 닫고 state 만 메모리에 두었다가 돌아올 때 되살린다.
    """

    # 볼트 값을 넣었거나 사용자가 넘겨받아 만진 사이트, 로그인한 창에서 승인받아 눌러 도착한 사이트(호스트).
    # 비어 있으면 로그인하지 않은 창이다.
    sites: set[str] = field(default_factory=set)
    # sites 가운데 비서가 돌아올 때 이 창을 쓸 사이트(Session.signed_in)
    homes: set[str] = field(default_factory=set)
    # 비서가 주소로 열었거나 로그인한 사이트. 결제창처럼 승인받아 건너온 사이트는 들어 있지 않다.
    entered: set[str] = field(default_factory=set)
    # 이 창에서 연 페이지와, 그 페이지에 있던 같은 사이트의 링크
    known: KnownAddresses = field(default_factory=KnownAddresses)
    # 여러 호스트가 함께 쓰는 쿠키의 도메인. co.kr 이나 github.io 같은 공용 도메인은 Chromium 이 받지 않는다.
    domains: set[str] = field(default_factory=set)
    # 떠날 때의 쿠키와 저장소
    state: Any = field(default=None, repr=False)
    context: Any = field(default=None, repr=False)
    # 떠나서 곧 닫을 창. 아무 데도 가지 못한다.
    leaving: bool = False
    # 비서가 마지막으로 연 주소와 그 페이지
    opened: str = ""
    opened_in: Any = field(default=None, repr=False)
    # 그 뒤에 승인받아 누르거나 사용자가 만졌는지와, 그때 누른 프레임의 호스트
    approved: bool = False
    # 승인받아 건너온 사이트에서 승인 없이 링크를 열었으면 그때까지 거쳐 온 사이트. 승인이 이 사이로 좁아진다. 비어 있으면
    # 어디로든 이어진다.
    within: tuple[str, ...] = ()
    pressed: set[str] = field(default_factory=set)
    # 계정 연결 링크를 열었는지. 잘 알려진 계정 사이트로 가면 승인받은 것으로 잇는다.
    connecting: bool = False
    # 이어진 승인으로 누른 사이트들의 호스트. 결제창에서 앞의 것(결제를 시작한 가게)으로 돌아갈 수 있다.
    trail: list[str] = field(default_factory=list)
    # 이 창에서 승인받아 누르거나 사용자가 만진 적이 있는지
    touched: bool = False
    # 누를 수 있는 것을 마지막으로 누른 때. 그 뒤에 페이지가 한 번 옮겨 가면 비운다.
    pressed_at: float = -math.inf
    # 폼을 다시 보내려는 새로 고침을 끊어 옛 화면이 남은 프레임. 새 페이지가 열리면 빠진다.
    stale: dict[Any, set[str]] = field(default_factory=dict)
    # 뒤로나 앞으로 가면서 폼을 다시 보내려는 것을 끊은 횟수(모델에 알리면 비운다)
    backs: int = 0
    # '이 사이트에서 찾아보기'를 승인받은 태스크와 페이지와 사이트(look_around)
    looking: tuple[str | None, Any, str] | None = field(default=None, repr=False)
    # 글을 적거나 파일을 넣었거나, 약속이 될 것을 승인받았거나, 결제 화면이 떠서 찾아보기 없이 누를 때마다 묻는 사이트
    guarded: set[str] = field(default_factory=set)
    # 폼을 다시 보내도 되는지 화면을 보고 있는 사용자에게 묻는 것. 비서가 혼자 쓰는 창이면 없다.
    sends_again: Callable[[asyncio.Future[None]], Awaitable[bool]] | None = field(default=None, repr=False)
    # 사용자에게 넘긴 적이 있는지. 그 뒤로는 크기가 바뀐 적이 없어도 스스로 폼을 다시 보내지 못한다.
    lent: bool = False
    # 이 창에서 보낸 폼. 돌려받은 뒤 스크립트가 같은 것을 다시 보내는지 본다.
    sent: set[bytes] = field(default_factory=set, repr=False)
    # 돌려받은 뒤 비서가 새로 연 페이지와, 그 화면부터 보낸 폼. 이런 페이지는 sent 말고 이것과 견준다. 다시 넘기면 비운다.
    reopened: dict[Any, set[bytes]] = field(default_factory=dict, repr=False)
    # 비서가 지금 주소를 열고 있는 페이지. 새 화면이 뜨면 비운다.
    opening: Any = field(default=None, repr=False)
    # 지금 페이지에 있는 다른 사이트의 프레임
    frames: set[str] = field(default_factory=set)
    # 방금 닫힌 창의 주소. 결제창은 원래 창을 옮기고 곧바로 닫힌다.
    closed: set[str] = field(default_factory=set)
    # 끊은 이동. 로그인하지 않은 창에서 이어서 연다.
    left: Departure | None = None
    # 페이지마다 건 CDP 연결과 그 창의 정보
    watching: dict[Any, asyncio.Future[tuple[Any, dict[str, Any]]]] = field(default_factory=dict)
    # 첫 요청을 끊은 새 창(CDP target)
    refused: set[str] = field(default_factory=set)
    # 우리가 연 첫 페이지와, 두기로 한 새 창(CDP target)
    admitted: set[str] = field(default_factory=set)
    # 로그인할 때 이미 열려 있던 다른 사이트의 페이지(CDP target)와 그 사이트. 그 페이지가 옮긴 창도 넣는다.
    strangers: dict[str, str] = field(default_factory=dict)
    routed: bool = False

    async def enter(self, context: Any) -> None:
        """새 컨텍스트에서 시작한다. 떠났던 창이면 로그인이 되살아나 있다."""
        self.context, self.state, self.leaving, self.routed = context, None, False, False
        for left in (
            self.watching, self.refused, self.admitted, self.strangers, self.frames, self.closed
        ):
            left.clear()
        await self.sign_in()

    async def sign_in(self, *hosts: str) -> None:
        from playwright.async_api import Error as PlaywrightError

        first = not self.sites
        self.sites.update(filter(None, hosts))
        if self.sites and not self.routed:
            self.routed = True
            await self.context.route("**/*", self._on_route)
        for page in self.context.pages if first and self.sites else ():
            if not self.carries(_host(page.url)):
                with suppress(PlaywrightError):
                    _, target = await self.watch(page)
                    self.strangers[target["targetId"]] = _host(page.url)

    def same_site(self, a: str, b: str) -> bool:
        a, b = a.removeprefix("www."), b.removeprefix("www.")
        return a == b or any(f".{a}".endswith(d) and f".{b}".endswith(d) for d in self.domains)

    def carries(self, host: str) -> bool:
        """이 창에서 그 호스트를 열면 로그인이 실리는지."""
        return any(self.same_site(site, host) for site in self.sites)

    def is_home(self, host: str) -> bool:
        return any(self.same_site(home, host) for home in self.homes)

    async def learn_domains(self) -> None:
        self.domains = {
            cookie["domain"]
            for cookie in await self.context.cookies()
            if cookie["domain"].startswith(".")
        }

    def open(
        self,
        url: str,
        page: Any,
        *,
        approved: bool = False,
        connecting: bool = False,
        within: tuple[str, ...] = (),
    ) -> None:
        """비서가 주소를 열거나, 승인을 받지 않고 지금 페이지를 만진다. approved 는 승인이 이어지는 링크인지다."""
        self.opened, self.opened_in, self.approved, self.left = url, page, approved, None
        self.connecting, self.within = connecting, within
        self.pressed.clear()
        self.closed.clear()
        if not approved:
            self.trail.clear()

    def press(self, page: Any, *frames: str) -> None:
        """승인받아 page 를 누르거나 사용자가 만졌다. frames 는 누른 자리에 있는 프레임의 호스트다."""
        self.approved, self.touched, self.left, self.within = True, True, None, ()
        self.pressed.update(filter(None, frames))
        here = _host(page.url)
        self.trail[self._step_of(here) :] = [here]
        # 닫힌 페이지와 방금 누른 사이트는 더 가리지 않는다. 다른 계정으로 로그인하고 돌아온 가게에서 결제할 수 있다.
        open_now = {self._target(p) for p in self.context.pages}
        self.strangers = {
            target: site
            for target, site in self.strangers.items()
            if target in open_now and not self.same_site(site, here)
        }

    def presses(self) -> None:
        """승인받은 누르기나 사용자의 누르기를 지금 페이지에 전한다."""
        self.pressed_at = time.monotonic()

    def _asked_since(self, then: float) -> bool:
        """지금의 이동이 그 뒤에 눌러서 한 것인지. 한 번 누른 것은 이동 하나에만 친다."""
        pressed, self.pressed_at = self.pressed_at, -math.inf
        return then < pressed and time.monotonic() - pressed < RELOAD_SECONDS

    def _step_of(self, host: str) -> int:
        """이어진 승인으로 누른 사이트 가운데 몇 번째인지. 누른 적이 없으면 맨 뒤다."""
        sites = enumerate(self.trail)
        return next((n for n, site in sites if self.same_site(site, host)), len(self.trail))

    def crossed(self, host: str) -> bool:
        """승인받아 건너온 사이트인지. 결제창에서는 승인 없는 링크를 열어도 가게로 돌아갈 수 있어야 한다."""
        return self.approved and not any(self.same_site(site, host) for site in self.entered)

    def reaches(self, host: str) -> bool:
        """승인이 이어져 그 사이트로도 갈 수 있는지."""
        return self.approved and (not self.within or any(self.same_site(site, host) for site in self.within))

    def goes_back(self, page: Any, to: str) -> bool:
        """승인받아 건너온 page 에서 to 로 가는 링크가 결제를 시작한 가게로 돌아가는 것인지."""
        if not self.approved or self._target(page) in self.strangers:
            return False
        return self.carries(to) and self._step_of(to) < self._step_of(_host(page.url))

    def follow(self, page: Any) -> None:
        def closed(_: Any) -> None:
            self.stale.pop(page, None)
            if self._target(page) not in self.strangers:
                self.closed.add(page.url.partition("#")[0])

        page.on("framenavigated", self._on_frame)
        page.on("close", closed)
        self._on_frame(page.main_frame)

    def _on_frame(self, frame: Any) -> None:
        """프레임이 다른 페이지로 갔다. 이동을 일으키고 곧바로 떠난 프레임도 남긴다."""
        top = _host(frame.page.url)
        if takes_payment(frame.url):
            # 누른 사이트에서 옮겨 왔거나, 그 사이트가 창이나 프레임으로 띄웠다.
            hosts = {*self.trail, _host(self.opened), *(_host(page.url) for page in self.context.pages)}
            self.guarded |= {site_of(host) for host in hosts if host}
            self.looking = None
        elif self.looking is not None:
            _, page, site = self.looking
            if page is not frame.page or (frame.parent_frame is None and site_of(top) != site):
                self.looking = None
        moved = [frame] if frame.parent_frame else frame.page.frames[1:]
        hosts = {host for f in moved if (host := _host(f.url)) and not self.same_site(host, top)}
        if frame.parent_frame is None:
            self.closed.clear()
            if len(self.context.pages) == 1:
                self.frames.clear()
        self.frames |= hosts

    async def admits(self, page: Any) -> bool:
        """새로 열린 창을 둘지. 누르지 않았는데 열린 광고 창은 닫는다."""
        if not self.approved:
            return False
        _, target = await self.watch(page)
        if self.sites and (
            target["targetId"] in self.refused
            or not (self._by_page([target]) or not _blank(page) or self.frames <= self.pressed)
        ):
            return False
        self.admitted.add(target["targetId"])
        return True

    def _by_page(self, targets: list[dict[str, Any]]) -> bool:
        """우리가 둔 창의 페이지가 연 새 창인지. 프레임이나, 아직 정하지 않았거나 닫은 창이 연 것은 아니다."""
        return bool(targets) and all(
            t.get("openerFrameId") == t.get("openerId")
            and t.get("openerId") in self.admitted
            and t["openerId"] not in self.strangers
            for t in targets
        )

    def _target(self, page: Any) -> str:
        """그 페이지의 CDP target. 아직 모르면 빈 글이다."""
        watched = self.watching.get(page)
        if watched is None or not watched.done() or watched.cancelled() or watched.exception():
            return ""
        return watched.result()[1]["targetId"]

    def watch(self, page: Any) -> asyncio.Future[tuple[Any, dict[str, Any]]]:
        """그 페이지에서 302 로 이어진 요청과 다시 보내는 폼을 보내기 전에 본다."""
        if page not in self.watching:
            self.watching[page] = asyncio.ensure_future(self._watch(page))
        return self.watching[page]

    async def _watch(self, page: Any) -> tuple[Any, dict[str, Any]]:
        from playwright.async_api import Error as PlaywrightError

        cdp = await self.context.new_cdp_session(page)
        target = (await cdp.send("Target.getTargetInfo"))["targetInfo"]
        resized = -math.inf
        # 프레임마다 지금 페이지를 연 때와, 폼을 다시 보내는 것이면 끊을 이동("back" 이나 "reload")과 그 이동을 시작한 페이지를 연 때
        # 새 창은 첫 페이지가 열린 것을 듣지 못하기도 하므로 지금으로 둔다. 비우면 그 창을 연 누르기가 주문의 새로 고침까지 허락한다.
        opened = {target["targetId"]: time.monotonic()}
        again: dict[str, tuple[str, float]] = {}
        # 다시 보낼지 묻는 프레임마다, 묻던 페이지가 없어지면 끝나는 것
        asking: dict[str, asyncio.Future[None]] = {}
        # 끊은 이동을 다시 하겠다고 사용자가 답한 때와 그 폼, 그 답으로 시작한 이동이 보내도 되는 폼
        agreed: dict[str, tuple[float, bytes | None]] = {}
        meant: dict[str, tuple[float, bytes | None]] = {}
        # 지금의 이동을 눌러서 시작한 프레임과, 눌러서 한 새로 고침이 아직 폼을 보내지 않은 프레임의 누른 때
        by_press: set[str] = set()
        unsent: dict[str, float] = {}
        # 페이지의 지금 이동이 보낸 폼
        going: set[bytes] = set()

        def on_resized(_: Any) -> None:
            nonlocal resized
            resized = time.monotonic()

        def gone(*frames: str) -> None:
            for frame in frames:
                if frame in asking:
                    asking.pop(frame).set_result(None)

        def on_opened(event: dict[str, Any]) -> None:
            frame = event["frame"]
            opened[frame["id"]] = time.monotonic()
            gone(*([frame["id"]] if "parentId" in frame else list(asking)))
            if "parentId" in frame:
                self.stale.get(page, set()).discard(frame["id"])
                return
            self.stale.pop(page, None)
            if self.sends_again is None and (self.opening is page or frame["id"] in by_press):
                # 되풀이하던 화면은 없어졌다. 열 때마다 스크립트가 같은 폼을 보내 로그인을 확인하는 사이트가 있다. 누르거나 주소를
                # 연 때에 잊으면, 화면이 그대로인데(파일을 받거나 아무 일도 없는 버튼) 옛 화면이 주문을 다시 보낸다.
                self.reopened[page] = set(going)
            if self.opening is page:
                self.opening = None

        def on_leaving(event: dict[str, Any]) -> None:
            frame, kind = event["frameId"], event["navigationType"]
            if kind in ("sameDocument", "historySameDocument"):
                return
            unused = unsent.pop(frame, -math.inf)
            if kind.startswith("reload") and self.sends_again is not None:
                # 누른 순간 페이지도 스스로 새로 고치면, 누른 것을 쓴 새로 고침이 보내기 전에 다음 것으로 바뀐다. 그러면 아직 쓰지 않은 것이다.
                self.pressed_at = max(self.pressed_at, unused)
            began, pressed = opened.get(frame, -math.inf), self.pressed_at
            asked = self._asked_since(max(resized, began + SETTLED_SECONDS))
            if asked and kind.startswith("reload"):
                unsent[frame] = pressed
            again.pop(frame, None)
            by_press.discard(frame)
            if frame == target["targetId"]:
                going.clear()
            # 답으로 시작한 이동이 보내기 전에 다른 이동으로 바뀌었으면, 그 답은 아직 쓰지 않은 것이다.
            answered, form = agreed.pop(frame, meant.pop(frame, (-math.inf, None)))
            if time.monotonic() - answered < RELOAD_SECONDS:
                meant[frame] = answered, form
                by_press.add(frame)
                return
            # 비서는 두 번 누르지 않으므로 막 열린 화면을 눌러도 누른 것이다.
            if asked or (self.sends_again is None and began < pressed and time.monotonic() - pressed < RELOAD_SECONDS):
                by_press.add(frame)
            if kind.startswith(("history", "restore")):
                again[frame] = "back", began
            elif kind.startswith("reload") and (self.lent or resized > began) and not asked:
                again[frame] = "reload", began

        async def entry_now() -> int | None:
            """방문 기록의 지금 항목. 뒤로나 앞으로 가는 요청이 멈춰 있으면 가려는 항목이다."""
            with suppress(PlaywrightError):
                history = await cdp.send("Page.getNavigationHistory")
                return history["entries"][history["currentIndex"]]["id"]
            return None

        async def resend(frame: str, how: str, began: float, to: int | None, url: str, form: bytes | None) -> None:
            """끊은 이동을 사용자가 그래도 하겠다고 하면 한 번 한다. to 는 뒤로나 앞으로 가려던 항목이다."""
            if how == "back":
                # 끊은 뒤에도 잠깐은 가려던 항목을 지금 항목이라고 답한다. 계속 그러면 어디로 가려던 것인지 모르므로 묻지 않는다.
                for _ in range(20):
                    if await entry_now() != to:
                        break
                    await asyncio.sleep(0.05)
                else:
                    return
                if to is None:
                    return
            # 끊거나 묻는 사이 새 페이지가 열렸으면 앞의 페이지를 두고 묻지 않는다.
            if opened.get(frame, -math.inf) != began:
                return
            leaves = asking.setdefault(frame, asyncio.get_running_loop().create_future())
            if not await self.sends_again(leaves) or opened.get(frame, -math.inf) != began:
                return
            agreed[frame] = time.monotonic(), form
            if how == "reload":
                world = await cdp.send("Page.createIsolatedWorld", {"frameId": frame})
                script = {"expression": "location.reload()", "contextId": world["executionContextId"]}
                await cdp.send("Runtime.evaluate", script)
                return
            self.backs -= 1
            if frame == target["targetId"]:
                self.opened = url
            await cdp.send("Page.navigateToHistoryEntry", {"entryId": to})

        async def on_paused(event: dict[str, Any]) -> None:
            request = event["request"]
            answer = {"requestId": event["requestId"]}
            form, frame = _form(request), event["frameId"]
            unsent.pop(frame, None)
            how, began = again.pop(frame, ("", -math.inf))
            # 답한 것과 다른 폼이면 묻지 않고 끊는다.
            other = meant.pop(frame, (0, form))[1] != form
            how = "back" if other else how
            redirected = event.get("redirectedRequestId")
            # 돌려받은 뒤에는 새로 고치지 않고 스크립트로 같은 폼을 보내는 것도 끊는다. 결제사가 가게로 넘기는 폼은 처음 보내는 것이라 지나간다.
            alone = self.lent and self.sends_again is None and frame not in by_press
            if alone and not (how or redirected) and form in self.reopened.get(page, self.sent):
                how = "reload"
            with suppress(PlaywrightError):
                if how and request["method"] != "GET":
                    # 주소로 찾으면, 주소 하나로 단계를 넘기는 가게에서 주문서 대신 결제를 다시 보낸다.
                    to = await entry_now()
                    if how == "back":
                        self.backs += 1
                    else:
                        self.stale.setdefault(page, set()).add(frame)
                    await cdp.send("Fetch.failRequest", {**answer, "errorReason": "Aborted"})
                    if self.sends_again is not None and not other:
                        await resend(frame, how, began, to, request["url"], form)
                    return
                if redirected and frame == target["targetId"]:
                    if self.sites and not self.leaving:
                        await self.learn_domains()
                    if not self.allows(
                        request["url"], request["method"], redirected=True, targets=[target["targetId"]]
                    ):
                        await cdp.send("Fetch.failRequest", {**answer, "errorReason": "Aborted"})
                        return
                if form is not None:
                    self.sent.add(form)
                    if page in self.reopened:
                        self.reopened[page].add(form)
                    if frame == target["targetId"]:
                        going.add(form)
                await cdp.send("Fetch.continueRequest", answer)

        cdp.on("Page.frameResized", on_resized)
        cdp.on("Page.frameNavigated", on_opened)
        cdp.on("Page.frameDetached", lambda event: event["reason"] == "remove" and gone(event["frameId"]))
        page.once("close", lambda _: gone(*list(asking)))
        cdp.on("Page.frameStartedNavigating", on_leaving)
        cdp.on("Fetch.requestPaused", on_paused)
        await cdp.send("Fetch.enable", {"patterns": [{"resourceType": "Document"}]})
        # 막 열린 빈 창은 바로 답하지 않는다. 기다리면 그 창을 둘지 정하기 전에 첫 이동이 지나간다.
        enabling = asyncio.ensure_future(cdp.send("Page.enable"))
        enabling.add_done_callback(lambda done: done.cancelled() or done.exception())
        return cdp, target

    async def _on_route(self, route: Any) -> None:
        from playwright.async_api import Error as PlaywrightError

        allowed = not route.request.is_navigation_request()
        with suppress(PlaywrightError):
            allowed = allowed or await self._allows_navigation(route.request)
        with suppress(PlaywrightError):
            await (route.continue_() if allowed else route.abort("aborted"))

    async def _allows_navigation(self, request: Any) -> bool:
        from playwright.async_api import Error as PlaywrightError

        try:
            frame = request.frame
        except PlaywrightError:
            # 새 창의 첫 요청은 Playwright 가 그 창을 알기 전에 온다.
            page = None
        else:
            if frame.parent_frame is not None:
                return True
            page = frame.page
        opened = await self._opened(page)
        if self.strangers:
            await asyncio.gather(*map(self.watch, self.context.pages), return_exceptions=True)
        await self.learn_domains()
        body = None if request.method == "GET" else request.post_data_buffer or b""
        allowed = self.allows(
            request.url,
            request.method,
            referer=request.headers.get("referer", ""),
            popup=page is None or bool(opened),
            by_page=self._by_page(opened),
            targets=[t["targetId"] for t in opened] if page is None else [self._target(page)],
            leaving=Departure(request.url, body, request.headers.get("content-type", "")),
        )
        if not allowed:
            self.refused.update(target["targetId"] for target in opened)
        return allowed

    async def _opened(self, page: Any) -> list[dict[str, Any]]:
        """page 가 아직 아무 데도 가지 않은 새 창이면 그 창의 정보. Playwright 가 모르는 창이면 그런 창 모두."""
        if page is not None:
            by_script = _blank(page) and page is not self.opened_in
            target = (await self.watch(page))[1] if by_script else {}
            return [target] if target.get("openerId") else []
        known: dict[Any, tuple[Any, dict[str, Any]]] = {}
        # 기다리는 사이 열린 창도 센다. 빠뜨리면 모르는 창으로 보아 함께 끊는다.
        while more := {p: watched for p, watched in self.watching.items() if p not in known and not p.is_closed()}:
            for opened, watched in more.items():
                known[opened] = await watched
        if not known:
            return []
        cdp, here = next(iter(known.values()))
        ids = {target["targetId"] for _, target in known.values()}
        return [
            target
            for target in (await cdp.send("Target.getTargets"))["targetInfos"]
            if target.get("browserContextId") == here["browserContextId"]
            and target.get("openerId")
            and target["targetId"] not in ids
        ]

    def allows(
        self,
        url: str,
        method: str,
        *,
        redirected: bool = False,
        referer: str = "",
        popup: bool = False,
        by_page: bool = False,
        targets: Sequence[str] = (),
        leaving: Departure | None = None,
    ) -> bool:
        """맨 위 페이지의 문서 요청을 보내도 되는지. by_page 는 우리가 둔 페이지가 연 새 창인지다.

        targets 는 옮겨 갈 창이다. leaving 은 끊었을 때 로그인하지 않은 창에서 이어 갈 이동이다. 없으면 GET 만 이어 간다.
        """
        if not self.sites:
            return True
        if self.leaving:
            return False
        host = _host(url)
        pages = [page.url.partition("#")[0] for page in self._own_pages()]
        if redirected:
            if any(not self.same_site(self.strangers.get(t, host), host) for t in targets):
                return False
        else:
            by_us = not self.strangers or self._target(self.opened_in) in targets
            open_now = {_address(page) for page in (*pages, *([self.opened] if by_us else []))}
            if not popup and _address(url) in open_now:
                return True
            led = self._led_by_page(referer, pages)
            if led:
                for target in targets:
                    self.strangers.pop(target, None)
            elif self.strangers and self.approved:
                its_own = popup or all(target in self.strangers for target in targets)
                if not self._stranger_may_go(host, referer, its_own, popup and not by_page):
                    return False
                self.strangers.update(dict.fromkeys(targets, host))
                return True
            if popup:
                return self.reaches(host) and (by_page or led)
            if not led and (referer or self.carries(host)):
                return False
        if self.connecting and _is_account_site(url):
            self.approved = True
        going_on = self.reaches(host) or self.same_site(host, _host(self.opened))
        if not going_on:
            self.left = leaving or Departure(url, taken=method != "GET")
        return going_on

    def _own_pages(self) -> list[Any]:
        return [page for page in self.context.pages if self._target(page) not in self.strangers]

    def _stranger_may_go(self, host: str, referer: str, its_own: bool, by_frame: bool) -> bool:
        """로그인하기 전에 열려 있던 다른 사이트의 페이지가 일으켰거나, 일으켰을지 모르는 이동을 둘지.

        자기 창에서 자기 사이트로만 간다. 누가 일으켰는지 모르면 로그인이 실리지 않는 곳에만 간다.
        """
        if not referer:
            return not (by_frame or self.carries(host))
        return its_own and any(
            self.same_site(site, _host(referer)) and self.same_site(site, host)
            for site in self.strangers.values()
        )

    def _led_by_page(self, referer: str, pages: list[str]) -> bool:
        """맨 위 페이지나 누른 프레임이 일으킨 이동인지. 승인 전에는 비서가 연 사이트의 페이지만 친다."""
        pages = [*pages, *self.closed]
        every = {host for page in pages if (host := _host(page))}
        tops = {h for h in every if self.approved or self.same_site(h, _host(self.opened))}
        source = _host(referer)
        if not source:
            return not self.strangers and (self.frames | (every - tops)) <= self.pressed
        if any(self.same_site(source, top) for top in tops):
            # 다른 사이트가 이 사이트의 페이지를 프레임에 넣어 대신 옮기게 할 수 있다. 승인받은 뒤에는 숨은 프레임으로
            # 주문 결과를 받아 맨 위 페이지를 옮기는 가게가 많아 막지 않는다.
            return self.approved or referer in pages or urlsplit(referer).path in ("", "/")
        return source in self.pressed
