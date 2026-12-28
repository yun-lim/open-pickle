"""브라우저 워커 — 읽기 전용 웹 읽기 v1 + (향후) 내 맥북 Chrome CDP 세션 스텁.

이 파일에는 두 가지가 있다.

1. `WebPageReader` — Issue #13 의 최소 실동작 v1. 서버에서 헤드리스 Chromium(Playwright)을
   직접 실행해 공개 http/https 페이지를 읽고 제목·본문(길이 상한)·최종 URL·상태 코드를
   돌려준다. `browser_open_url` 툴(읽기 전용, LOW)이 이 리더를 호출한다.
   - 브라우저의 모든 통신은 egress_proxy 를 지나며, 여기서 같은 검사를 하고 검사한 IP 로 연결한다.
   - 배포본에서는 비밀이 없는 별도 컨테이너의 브라우저에 접속한다(browser_server_url).
   - SSRF 가드: http/https 만 허용, localhost·루프백·사설·링크로컬 등 비공개 IP 로
     해석되는 호스트 차단, 리다이렉트와 모든 하위 요청에도 같은 검사(CDP Fetch 가로채기),
     열기 시간 상한 15초.
   - `allowed_domains` 가 비어 있지 않으면 그 도메인(서브도메인 포함)만 허용한다.
   - 클릭·입력·폼 제출 등 상태를 바꾸는 동작은 없다. 로그인 세션/쿠키도 쓰지 않는다.

2. `BrowserWorker` — 원래 스텁. 사용자 소유 맥북의 Chrome 에 CDP 로 붙는 인터페이스로,
   아직 오케스트레이터·승인 게이트와 연결되지 않았다(아래 설계 원칙 참고).

설계 원칙 — 합법적이고 안정적인 "내 기기 세션" 사용
--------------------------------------------------
1. Open Pickle 은 사용자 본인이 소유한 기기(집 IP의 맥북 등)에서 이미 로그인된
   Chrome 에 CDP(Chrome DevTools Protocol)로 붙어 그 세션을 그대로 빌려 쓴다.
   - 맥북에서 사용자가 직접 로그인한 프로필을 사용하므로 세션·쿠키는 사용자 소유다.
   - 런타임(OCI 등)에서 맥북으로는 Tailscale/WireGuard 같은 사설 터널로만 접근한다.
2. 사람 확인(캡차, 2단계 인증, "로봇이 아닙니다" 등)은 절대 우회·자동 풀이하지 않는다.
   - 감지되면 `PageState.needs_human_verification = True` 로 돌려주고 작업을 일시정지한다.
   - 사용자가 자기 기기 화면에서 직접 완료하면 워커가 이어서 진행한다.
3. 탐색은 `allowed_domains` 허용 목록으로 제한한다 (비어 있으면 전부 차단).

맥북에서 내 Chrome 을 CDP 로 여는 방법 (예시)
---------------------------------------------
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \\
        --remote-debugging-port=9222 \\
        --user-data-dir="$HOME/.open-pickle/chrome-profile"

    # 127.0.0.1 에만 바인딩되므로 외부 노출 금지.
    # 원격 런타임에서 붙을 때는 Tailscale 등 사설 네트워크를 통해서만 접근한다.
    # .env: OPEN_PICKLE_BROWSER_CDP_URL=http://<맥북-tailscale-ip>:9222
    #       OPEN_PICKLE_BROWSER_ALLOWED_DOMAINS=example.com,mail.example.com

Week 1 Day 6 에서 아래 메서드들의 실제 Playwright 흐름과 승인 게이트 연동을 붙인다.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from urllib.parse import urlparse, urlsplit

from .egress_proxy import EgressProxy, Streams, _open

logger = logging.getLogger("open_pickle.browser")


class BrowserMode(str, Enum):
    LOCAL_CDP = "local_cdp"  # 이미 떠 있는 사용자 Chrome 에 CDP 로 연결 (기본)
    PROFILE = "profile"  # 지정한 user_data_dir 로 전용 프로필 기동 (Week 2)


class BrowserPolicyError(PermissionError):
    """허용 목록 밖 도메인 등 정책 위반."""


class HumanVerificationRequired(RuntimeError):
    """사람 확인이 필요하다. 우회하지 말고 사용자에게 넘긴다."""


# 사람 확인으로 판단하는 마커 (오탐이 있어도 작업을 멈추고 사용자에게 보여주는 게 안전)
HUMAN_VERIFICATION_MARKERS = (
    "captcha",
    "are you a robot",
    "i'm not a robot",
    "verify you are human",
    "로봇이 아닙니다",
    "자동입력 방지",
    "보안 확인",
    "2단계 인증",
    "two-factor",
    "verification code",
)


@dataclass(frozen=True)
class BrowserWorkerConfig:
    mode: BrowserMode = BrowserMode.LOCAL_CDP
    cdp_url: str = "http://127.0.0.1:9222"
    allowed_domains: tuple[str, ...] = ()
    navigation_timeout_ms: int = 15000
    max_steps_per_task: int = 20


@dataclass
class PageState:
    url: str
    title: str
    text_excerpt: str
    screenshot_path: str | None = None
    needs_human_verification: bool = False
    verification_reason: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def is_domain_allowed(host: str, allowed_domains: tuple[str, ...] | list[str]) -> bool:
    host = (host or "").lower()
    if not host:
        return False
    for allowed in allowed_domains:
        allowed = allowed.lower().strip()
        if not allowed:
            continue
        if host == allowed or host.endswith("." + allowed):
            return True
    return False


def detect_human_verification(title: str, text: str) -> str | None:
    """페이지 제목/본문에서 사람 확인 마커를 찾는다. 찾으면 사유 문자열, 없으면 None."""
    haystack = f"{title}\n{text}".lower()
    for marker in HUMAN_VERIFICATION_MARKERS:
        if marker in haystack:
            return marker
    return None


# 사이트가 이 서버의 접속을 막았을 때 대신 보이는 글. 기사나 안내에도 나오는 말이라 짧은 화면에서만 본다.
BLOCKED = re.compile(r"접속이 ?(?:일시적으로 ?)?(?:차단|제한)되|자동화된 요청|you have been blocked")
# 점검, 로그인, 페이지 하나의 권한에도 쓰는 말이라, 접속한 IP 나 요청 번호를 함께 적은 화면에서만 본다.
REFUSED = re.compile(
    r"이용하실 수 없|(?:이용|접근)이 (?:차단|제한)|권한이 없|비정상적(?:인|으로)"
    r"|access(?: is| was)? denied|permission to access|403 forbidden"
)
TRACE = re.compile(r"(?<![a-z])ip(?![a-z])|ray[ _]?id|reference")
# 보통 화면 위에 띄우는 안내 (코레일)
NO_SERVERS = re.compile(r"(?:vpn|데이터 ?센터)[^\n]{0,40}(?:이용|접속)[^\n]{0,10}(?:없|제한|차단)")
MAX_BLOCK_CHARS = 1_000
# 막는 것을 알아본 사이트를 다시 열지 않는 시간
SHUT_SECONDS = 24 * 60 * 60
TRAIN_SITES = ("korail.com", "letskorail.com", "srail.kr")


def is_blocked(text: str) -> bool:
    """사이트가 이 서버의 접속을 막은 화면으로 보이는지."""
    text = text.lower()
    if NO_SERVERS.search(text):
        return True
    if len(text) > MAX_BLOCK_CHARS:
        return False
    return bool(BLOCKED.search(text) or (REFUSED.search(text) and TRACE.search(text)))


def block_note(url: str) -> str:
    """사이트가 막았을 때 비서에게 알리는 글. url 은 사용자가 폰에서 열 주소다."""
    train = is_domain_allowed(urlsplit(url).hostname or "", TRAIN_SITES)
    return (
        "이 사이트는 서버의 접속을 막습니다. 되풀이하면 사용자의 계정까지 막힐 수 있으니 다시 열거나 누르지 말고, 다른 길로 "
        "돌아 들어가지도 마세요. 사용자에게 폰에서 직접 열라고 하면서 이 링크와 지금까지 정한 것(날짜, 구간, 검색어)을 함께 "
        + ("주고, 기차 시간은 다른 툴로 알 수 있으면 찾아서 알려 주세요: " if train else "주세요: ")
        + url
    )


class BrowserWorker:
    """Playwright 기반 브라우저 워커 인터페이스.

    - start() 는 사용자 소유 Chrome 에 CDP 로 연결한다.
    - 모든 탐색은 `_assert_domain_allowed()` 를 통과해야 한다.
    - 사람 확인이 감지되면 `PageState.needs_human_verification=True` 로 반환하고
      오케스트레이터가 사용자에게 화면을 넘긴다 (자동 풀이 없음).
    """

    def __init__(self, config: BrowserWorkerConfig) -> None:
        self.config = config
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None

    # --- 수명 주기 ---

    async def start(self) -> None:
        if self._context is not None:
            return
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pragma: no cover - 의존성 미설치 안내
            raise RuntimeError(
                "playwright 가 설치되어 있지 않습니다. "
                "`pip install -e '.[browser]' && playwright install chromium` 후 다시 시도하세요."
            ) from exc

        self._playwright = await async_playwright().start()
        try:
            self._browser = await self._playwright.chromium.connect_over_cdp(self.config.cdp_url)
        except Exception as exc:
            await self._playwright.stop()
            self._playwright = None
            raise RuntimeError(
                f"CDP 연결 실패 ({self.config.cdp_url}). 사용자 소유 기기에서 Chrome 을 "
                "--remote-debugging-port 로 실행했는지 확인하세요."
            ) from exc
        self._context = (
            self._browser.contexts[0] if self._browser.contexts else await self._browser.new_context()
        )
        logger.info("browser worker connected via CDP: %s", self.config.cdp_url)

    async def close(self) -> None:
        # connect_over_cdp 로 붙은 브라우저는 close() 해도 사용자 Chrome 자체는 닫지 않는다.
        try:
            if self._browser is not None:
                await self._browser.close()
        finally:
            if self._playwright is not None:
                await self._playwright.stop()
            self._browser = None
            self._playwright = None
            self._context = None

    async def _get_page(self) -> Any:
        if self._context is None:
            await self.start()
        pages = getattr(self._context, "pages", None) or []
        if pages:
            return pages[0]
        return await self._context.new_page()

    # --- 정책 ---

    def _assert_domain_allowed(self, url: str) -> None:
        host = urlparse(url).hostname or ""
        if not is_domain_allowed(host, self.config.allowed_domains):
            raise BrowserPolicyError(
                f"도메인 '{host or url}' 은(는) 허용 목록에 없습니다. "
                "OPEN_PICKLE_BROWSER_ALLOWED_DOMAINS 에 추가하세요."
            )

    # --- 동작 ---

    async def open(self, url: str) -> PageState:
        self._assert_domain_allowed(url)
        page = await self._get_page()
        await page.goto(url, timeout=self.config.navigation_timeout_ms, wait_until="domcontentloaded")
        return await self.snapshot(page)

    async def snapshot(self, page: Any | None = None) -> PageState:
        page = page or await self._get_page()
        title = (await page.title()) or ""
        body_text = ""
        try:
            body_text = (await page.inner_text("body"))[:4000]
        except Exception:  # noqa: BLE001 - 본문이 없는 페이지
            body_text = ""
        reason = detect_human_verification(title, body_text)
        return PageState(
            url=page.url,
            title=title,
            text_excerpt=body_text[:1000],
            needs_human_verification=reason is not None,
            verification_reason=reason,
        )

    async def read_text(self, url: str | None = None) -> str:
        if url is not None:
            state = await self.open(url)
            if state.needs_human_verification:
                raise HumanVerificationRequired(state.verification_reason or "human verification")
            return state.text_excerpt
        state = await self.snapshot()
        if state.needs_human_verification:
            raise HumanVerificationRequired(state.verification_reason or "human verification")
        return state.text_excerpt

    async def click(self, selector: str) -> PageState:
        """클릭은 폼 제출·전송 등 부수 효과가 있을 수 있으므로 승인 게이트 뒤에서 호출한다."""
        page = await self._get_page()
        await page.click(selector, timeout=self.config.navigation_timeout_ms)
        return await self.snapshot(page)

    async def fill(self, selector: str, value: str) -> None:
        page = await self._get_page()
        await page.fill(selector, value, timeout=self.config.navigation_timeout_ms)

    async def screenshot(self, path: str) -> str:
        page = await self._get_page()
        await page.screenshot(path=path, full_page=False)
        return path

    # --- 안내 문구 ---

    @staticmethod
    def human_verification_guidance(reason: str | None = None) -> str:
        detail = f" ({reason})" if reason else ""
        return (
            "이 페이지는 사람 확인이 필요해요"
            + detail
            + ". 자동으로 풀지 않고 멈췄습니다. "
            "본인 기기의 브라우저 화면에서 직접 완료해 주시면 이어서 진행할게요."
        )

    @staticmethod
    def cdp_launch_command() -> str:
        return (
            '"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" '
            "--remote-debugging-port=9222 "
            '--user-data-dir="$HOME/.open-pickle/chrome-profile"'
        )


# ---------------------------------------------------------------------------
# 읽기 전용 웹 읽기 v1 (Issue #13 — 헤드리스 Chromium + SSRF 가드)
# ---------------------------------------------------------------------------

MAX_NAVIGATION_TIMEOUT_MS = 15_000
MAX_PAGE_TEXT_CHARS = 8000
# domcontentloaded 뒤 load 와 통신이 멎기를 각각 기다려 주는 최대 시간. JS 로 불러오는 본문을 더 얻기 위해서다.
_LOAD_SETTLE_TIMEOUT_MS = 3000

# 본문과 함께 돌려주는 링크. 기사 제목처럼 글이 긴 링크를 메뉴보다 먼저 넣는다.
MAX_LINKS = 40
MIN_TITLE_CHARS = 12
LINKS_JS = """
limit => {
  const here = location.href.split('#')[0], found = new Map();
  for (const a of document.querySelectorAll('a[href]')) {
    const text = (a.innerText || a.title || '').replace(/\\s+/g, ' ')
      .replace(/ ?새 ?창 ?(에서 )?열림/g, '').trim().slice(0, 80);
    const url = a.href.split('#')[0];
    if (!text || url === here || !/^https?:/.test(url) || url.length > 300) continue;
    // 같은 기사로 가는 링크는 제목, 요약, 댓글 순으로 여럿일 때가 많다. 먼저 나온 긴 글을 쓴다.
    const known = found.get(url) || '';
    if (known.length < 12 && known.length < text.length) found.set(url, text);
  }
  const links = [...found].map(([url, text]) => ({text, url}));
  const isTitle = link => link.text.length >= 12;
  return [...links.filter(isTitle), ...links.filter(link => !isTitle(link))].slice(0, limit);
}
"""

# 네이버 지도의 검색 결과나 카페 글처럼 본문이 iframe 안에 있는 페이지가 있다. 이보다 작은 것은 광고나
# 버튼으로 보고 읽지 않는다.
MIN_FRAME_WIDTH, MIN_FRAME_HEIGHT = 300, 300
_FRAME_TIMEOUT_MS = 2000

# 텍스트 읽기에는 필요 없고 메모리·트래픽만 쓰는 리소스
_SKIPPED_RESOURCE_TYPES = frozenset({"Image", "Media", "Font"})

# WebRTC 는 프록시를 거치지 않고 UDP 로 직접 연결할 수 있어 막는다.
CHROMIUM_ARGS = ["--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]

PLAYWRIGHT_MISSING_MESSAGE = (
    "브라우저 엔진(Playwright)이 설치되어 있지 않습니다. 서버에서 "
    "`pip install -e \".[browser]\"` 와 `playwright install chromium` 을 실행해 주세요."
)
BROWSER_LAUNCH_FAILED_MESSAGE = (
    "헤드리스 브라우저(Chromium)를 실행하지 못했습니다. Playwright Chromium 설치를 확인해 주세요 "
    "(`playwright install chromium`, 리눅스는 `playwright install --with-deps chromium`)."
)


# 요일별 영업시간과 휴게시간(점심시간)을 접어 두는 페이지. 내용을 펼치기만 하는 버튼이다.
_FOLDED_HOURS = {"pcmap.place.naver.com": '[aria-expanded="false"]:has-text("펼쳐보기")'}


async def _unfold_hours(frame: Any) -> None:
    from playwright.async_api import Error as PlaywrightError

    selector = _FOLDED_HOURS.get(urlsplit(frame.url).hostname or "")
    if selector is None:
        return
    try:
        button = frame.locator(selector).first
        if await button.count():
            await button.click(timeout=_FRAME_TIMEOUT_MS)
    except PlaywrightError:
        return


async def _content_frames(page: Any) -> list[Any]:
    """페이지와, 그 안에 본문을 담고 있을 만큼 크게 보이는 iframe."""
    from playwright.async_api import Error as PlaywrightError

    frames = [page.main_frame]
    for frame in page.frames:
        if frame.parent_frame not in frames:
            continue
        try:
            element = await frame.frame_element()
            box = await element.bounding_box() if await element.is_visible() else None
        except PlaywrightError:
            continue
        if box and box["width"] >= MIN_FRAME_WIDTH and box["height"] >= MIN_FRAME_HEIGHT:
            frames.append(frame)
    return frames


class BrowserToolError(RuntimeError):
    """브라우저 툴 실패. 메시지는 모델과 사용자에게 그대로 보여 줄 수 있어야 한다."""


class BrowserUnavailable(BrowserToolError):
    """Playwright 또는 Chromium 실행 파일을 쓸 수 없다."""


class BrowserLoadError(BrowserToolError):
    """URL 열기·응답 대기 실패 (타임아웃, DNS 실패, 연결 오류)."""


Resolver = Callable[[str, int], Awaitable[Sequence[str]]]


@dataclass(frozen=True)
class FetchedPage:
    """fetcher 가 읽어 온 원본 페이지."""

    final_url: str
    status_code: int | None
    title: str
    body: str
    links: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True)
class WebPage:
    """읽기 전용 브라우징 결과. 툴 결과로 JSON 직렬화된다."""

    url: str
    final_url: str
    status_code: int | None
    title: str
    text: str
    truncated: bool = False
    needs_human_verification: bool = False
    verification_reason: str | None = None
    links: tuple[dict[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "url": self.url,
            "final_url": self.final_url,
            "status_code": self.status_code,
            "title": self.title,
            "text": self.text,
            "truncated": self.truncated,
            "links": list(self.links),
            "needs_human_verification": self.needs_human_verification,
        }
        if self.needs_human_verification:
            payload["note"] = WebPageReader.human_verification_note(self.verification_reason)
        elif is_blocked(self.text):
            payload["note"] = block_note(self.url)
        return payload


async def _system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    for info in infos:
        address = str(info[4][0])
        if address not in addresses:
            addresses.append(address)
    return addresses


def _parse_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    candidate = (host or "").strip().strip("[]")
    if "%" in candidate:
        candidate = candidate.split("%", 1)[0]
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def _is_non_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """루프백·사설·링크로컬·CGNAT·예약 등 공용 인터넷이 아닌 주소인지."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not ip.is_global


def _validate_url(url: str) -> tuple[str, int]:
    """http/https URL의 형식과 호스트를 검사한다 (스킴·사용자 정보·로컬 이름·IP 리터럴)."""
    if not isinstance(url, str) or not url.strip():
        raise BrowserPolicyError("URL이 비어 있습니다")
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError:
        raise BrowserPolicyError("URL 형식이 올바르지 않습니다") from None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise BrowserPolicyError("http 또는 https URL만 열 수 있습니다")
    if parsed.username is not None or parsed.password is not None:
        raise BrowserPolicyError("사용자 정보(@)가 들어간 URL은 열 수 없습니다")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise BrowserPolicyError("호스트가 없는 URL입니다")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise BrowserPolicyError(f"'{host}' 은(는) 로컬 주소라 열 수 없습니다")
    ip = _parse_ip(host)
    if ip is not None and _is_non_public_ip(ip):
        raise BrowserPolicyError(f"'{host}' 은(는) 내부·사설 네트워크 주소라 열 수 없습니다")
    return host, port or (443 if scheme == "https" else 80)


class _UrlGuard:
    """URL 하나하나를 검사한다: 스킴, 허용목록(있으면), DNS 결과가 전부 공용 IP 인지."""

    def __init__(self, allowed_domains: Sequence[str], resolver: Resolver | None = None) -> None:
        self.allowed_domains = tuple(
            domain.strip().lower() for domain in allowed_domains if domain and domain.strip()
        )
        self._resolver = resolver or _system_resolver
        self._addresses: dict[str, tuple[str, ...]] = {}

    async def check(self, url: str, *, fresh: bool = False) -> Sequence[str]:
        """허용되는 URL 이면 연결해도 되는 IP 를 돌려준다."""
        host, port = _validate_url(url)
        if self.allowed_domains and not is_domain_allowed(host, self.allowed_domains):
            raise BrowserPolicyError(
                f"도메인 '{host}' 은(는) 허용 목록(OPEN_PICKLE_BROWSER_ALLOWED_DOMAINS)에 없습니다"
            )
        if _parse_ip(host) is not None:
            return (host,)
        addresses = None if fresh else self._addresses.get(host)
        if addresses is None:
            try:
                addresses = tuple(await self._resolver(host, port))
            except BrowserPolicyError:
                raise
            except (OSError, UnicodeError):
                raise BrowserLoadError(f"도메인 '{host}' 의 주소를 찾을 수 없습니다") from None
            if not addresses:
                raise BrowserLoadError(f"도메인 '{host}' 의 주소를 찾을 수 없습니다")
            self._addresses[host] = addresses
        for address in addresses:
            ip = _parse_ip(address)
            if ip is None or _is_non_public_ip(ip):
                raise BrowserPolicyError(
                    f"'{host}' 은(는) 내부·사설 네트워크 주소로 연결되어 차단했습니다"
                )
        return addresses


Fetcher = Callable[[str, _UrlGuard], Awaitable[FetchedPage]]


# A4 에서 좌우 여백(17mm 씩)을 뺀 너비 (CSS px)
PDF_WIDTH = 665
PDF_LANDSCAPE_WIDTH = 994
# 낱말을 끊지 않을 때의 표 너비를 재서 쪽의 90% 안에 드는 모양을 고른다. 꽉 차면 칸마다 낱말 하나씩만 들어간다.
# 보통 글자, 작은 글자, 가로 쪽 순서로 고르고, 가로 쪽에도 안 들어가는 표만 낱말을 끊는다.
FIT_TABLES = """([tall, wide]) => {
  const need = (table, look) => {
    table.className = look;
    table.style.width = 'min-content';
    const width = table.offsetWidth;
    table.style.width = '';
    return width;
  };
  const fits = (table, page) => ['', 'small'].some(look => need(table, look) <= page * 0.9);
  const tables = [...document.querySelectorAll('table')];
  if (tables.every(table => fits(table, tall))) return false;
  for (const table of tables) {
    if (!fits(table, wide) && need(table, 'small') > wide) table.className = 'small tight';
  }
  return true;
}"""
PDF_FOOTER = (
    '<div style="width:100%;font-size:8px;color:#777;text-align:center">'
    '<span class="pageNumber"></span> / <span class="totalPages"></span></div>'
)


class WebPageReader:
    """읽기 전용 웹페이지 리더 (Playwright 헤드리스 Chromium).

    - http/https 공개 URL만 연다. localhost·사설/링크로컬 IP 로 해석되는 호스트는 차단한다.
    - `allowed_domains` 가 비어 있지 않으면 그 도메인(서브도메인 포함)만 허용한다.
    - 리다이렉트와 모든 하위 요청도 CDP Fetch 가로채기에서 같은 검사를 거친다.
    - 입력·폼 제출·로그인 세션은 없다. 클릭은 접힌 영업시간을 펼칠 때만 한다(_FOLDED_HOURS).
    """

    def __init__(
        self,
        *,
        allowed_domains: Sequence[str] = (),
        timeout_ms: int = MAX_NAVIGATION_TIMEOUT_MS,
        max_text_chars: int = MAX_PAGE_TEXT_CHARS,
        resolver: Resolver | None = None,
        fetcher: Fetcher | None = None,
        server_url: str | None = None,
        proxy_url: str | None = None,
        connect: Callable[[str, int], Awaitable[Streams]] = _open,
        blocked_sites: Sequence[str] = (),
    ) -> None:
        self.allowed_domains = tuple(
            domain.strip().lower() for domain in allowed_domains if domain and domain.strip()
        )
        self.timeout_ms = max(1, min(int(timeout_ms), MAX_NAVIGATION_TIMEOUT_MS))
        self.max_text_chars = max(1, int(max_text_chars))
        self._resolver = resolver
        self._fetcher: Fetcher = fetcher or self._playwright_fetch
        self._playwright: Any = None
        self._browser: Any = None
        self._lock = asyncio.Lock()
        # server_url 이 있으면 그 브라우저에 접속한다. 그 브라우저는 proxy_url 로 이 프로세스의
        # 프록시에 닿는다. 둘 다 없으면 이 서버에서 브라우저를 띄우고 루프백 프록시를 쓴다.
        self._server_url = server_url
        self._blocked_sites = tuple(blocked_sites)
        self._shut: dict[str, float] = {}
        self._proxy_url = proxy_url
        self._connect = connect
        self._proxy: EgressProxy | None = None
        self._proxy_address = ""

    def shut_out(self, *hosts: str) -> None:
        """사이트가 이 서버를 막은 것을 알아봤다. 서버가 켜져 있는 동안 하루는 다시 열지 않는다."""
        self._shut.update(dict.fromkeys(hosts, time.monotonic() + SHUT_SECONDS))

    def refuse_blocked(self, url: Any) -> None:
        """막는다고 알려진 사이트면 열기 전에, 승인도 묻지 않고 그만둔다."""
        host = (urlsplit(url.strip()).hostname if isinstance(url, str) else "") or ""
        shut = [site for site, until in self._shut.items() if until > time.monotonic()]
        # 목록에 www.korail.com 이 있으면 korail.com 도 친다.
        if any(is_domain_allowed(name, [*self._blocked_sites, *shut]) for name in (host, f"www.{host}")):
            raise BrowserToolError(block_note(url.strip()))

    async def read(self, url: str) -> WebPage:
        """URL 을 열어 WebPage 를 돌려준다. 정책 위반은 BrowserPolicyError,
        로딩 실패는 BrowserLoadError, 브라우저 엔진이 없으면 BrowserUnavailable."""
        requested = url.strip() if isinstance(url, str) else ""
        guard = self.guard()
        timeout_seconds = self.timeout_ms / 1000
        try:
            async with asyncio.timeout(timeout_seconds):
                await guard.check(requested, fresh=True)
                fetched = await self._fetcher(requested, guard)
                await guard.check(fetched.final_url, fresh=True)
        except TimeoutError:
            raise BrowserLoadError(
                f"페이지를 여는 데 {timeout_seconds:g}초가 넘어 중단했습니다. 잠시 뒤 다시 시도해 주세요"
            ) from None
        body = (fetched.body or "").strip()
        truncated = len(body) > self.max_text_chars
        if truncated:
            body = body[: self.max_text_chars]
        title = (fetched.title or "").strip()
        reason = detect_human_verification(title, body)
        if reason is None and is_blocked(body):
            self.shut_out(urlsplit(fetched.final_url).hostname or "")
        return WebPage(
            url=requested,
            final_url=fetched.final_url,
            status_code=fetched.status_code,
            title=title,
            text=body,
            truncated=truncated,
            needs_human_verification=reason is not None,
            verification_reason=reason,
            links=fetched.links,
        )

    async def close(self) -> None:
        """공유 헤드리스 브라우저를 닫는다. 앱 종료(lifespan)에서 호출한다."""
        async with self._lock:
            browser, self._browser = self._browser, None
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    logger.debug("browser close failed")
            await self._stop_playwright()
            proxy, self._proxy = self._proxy, None
            if proxy is not None:
                await proxy.close()

    async def _ensure_proxy(self) -> None:
        if self._proxy is not None:
            return

        async def authorize(url: str) -> Sequence[str]:
            return await self.guard().check(url, fresh=True)

        proxy = EgressProxy(authorize, self._connect)
        if self._proxy_url:
            await proxy.start("0.0.0.0", urlsplit(self._proxy_url).port or 80)
            self._proxy_address = self._proxy_url
        else:
            self._proxy_address = f"http://127.0.0.1:{await proxy.start('127.0.0.1', 0)}"
        self._proxy = proxy

    # --- 내부: Playwright 헤드리스 Chromium ---

    async def _ensure_browser(self) -> Any:
        if self._browser is not None:
            try:
                if self._browser.is_connected():
                    return self._browser
            except Exception:
                pass
        async with self._lock:
            if self._browser is not None:
                try:
                    if self._browser.is_connected():
                        return self._browser
                except Exception:
                    pass
                # 끊긴 브라우저·플레이라이트 인스턴스는 정리하고 새로 띄운다.
                await self._stop_playwright()
            try:
                from playwright.async_api import async_playwright
            except ImportError:
                raise BrowserUnavailable(PLAYWRIGHT_MISSING_MESSAGE) from None
            try:
                await self._ensure_proxy()
                self._playwright = await async_playwright().start()
                chromium = self._playwright.chromium
                if self._server_url:
                    self._browser = await chromium.connect(self._server_url, timeout=10_000)
                else:
                    self._browser = await chromium.launch(headless=True, args=CHROMIUM_ARGS)
            except Exception as exc:
                logger.warning("headless chromium launch failed: %s", type(exc).__name__)
                await self._stop_playwright()
                raise BrowserUnavailable(BROWSER_LAUNCH_FAILED_MESSAGE) from None
            return self._browser

    def guard(self) -> _UrlGuard:
        return _UrlGuard(self.allowed_domains, resolver=self._resolver)

    async def print_pdf(self, html: str) -> bytes:
        """HTML 을 A4 PDF 로 만든다. 스크립트와 통신은 모두 막는다. 넓은 표가 있으면 가로로 놓는다."""
        browser = await self._ensure_browser()
        try:
            async with asyncio.timeout(self.timeout_ms / 1000):
                context = await browser.new_context(offline=True, java_script_enabled=False)
                try:
                    page = await context.new_page()
                    await page.set_content(html)
                    landscape = await page.evaluate(FIT_TABLES, [PDF_WIDTH, PDF_LANDSCAPE_WIDTH])
                    return await page.pdf(
                        format="A4",
                        landscape=landscape,
                        print_background=True,
                        margin={"top": "18mm", "bottom": "18mm", "left": "17mm", "right": "17mm"},
                        display_header_footer=True,
                        header_template="<span></span>",
                        footer_template=PDF_FOOTER,
                    )
                finally:
                    await context.close()
        except TimeoutError:
            raise BrowserLoadError("PDF 를 만드는 데 너무 오래 걸려 멈췄습니다") from None

    async def draw(self, html: str, *, width: int, height: int, scale: int, quality: int) -> bytes:
        """HTML 을 JPEG 그림으로 그린다. 스크립트와 통신은 모두 막는다."""
        browser = await self._ensure_browser()
        context = await browser.new_context(
            offline=True,
            java_script_enabled=False,
            viewport={"width": width, "height": height},
            device_scale_factor=scale,
        )
        try:
            page = await context.new_page()
            await page.set_content(html)
            return await page.screenshot(type="jpeg", quality=quality)
        finally:
            await context.close()

    async def new_context(self, storage_state: Any = None) -> Any:
        """쿠키를 공유하지 않는 새 브라우저 컨텍스트. 모든 통신은 검사 프록시를 지난다.

        storage_state 는 닫은 컨텍스트에서 받아 둔 쿠키와 저장소다.
        """
        browser = await self._ensure_browser()
        return await browser.new_context(
            viewport={"width": 1280, "height": 900},
            locale="ko-KR",
            timezone_id="Asia/Seoul",
            # 기본값은 루프백 주소를 프록시 없이 연결하므로 그 예외를 끈다.
            proxy={"server": self._proxy_address, "bypass": "<-loopback>"},
            service_workers="block",
            accept_downloads=False,
            storage_state=storage_state,
        )

    async def _stop_playwright(self) -> None:
        playwright, self._playwright = self._playwright, None
        self._browser = None
        if playwright is not None:
            try:
                await playwright.stop()
            except Exception:
                logger.debug("playwright stop failed")

    async def _playwright_fetch(self, url: str, guard: _UrlGuard) -> FetchedPage:
        try:
            from playwright.async_api import Error as PlaywrightError
            from playwright.async_api import TimeoutError as PlaywrightTimeoutError
        except ImportError:
            raise BrowserUnavailable(PLAYWRIGHT_MISSING_MESSAGE) from None

        timeout_seconds = self.timeout_ms / 1000
        context: Any = None
        blocked: list[str] = []
        pending: set[asyncio.Task[None]] = set()
        try:
            context = await self.new_context()
            # 읽기 전용: 스크립트가 팝업/새 창을 열지 못하게 한다.
            await context.add_init_script("window.open = () => null;")
            page = await context.new_page()
            cdp = await context.new_cdp_session(page)

            async def handle_paused(event: dict[str, Any]) -> None:
                request = event.get("request") or {}
                request_id = event.get("requestId")
                if not request_id:
                    return
                request_url = str(request.get("url") or "")
                resource_type = str(event.get("resourceType") or "")
                is_document = resource_type == "Document"
                try:
                    if resource_type in _SKIPPED_RESOURCE_TYPES:
                        await cdp.send(
                            "Fetch.failRequest",
                            {"requestId": request_id, "errorReason": "BlockedByClient"},
                        )
                        return
                    lowered = request_url.lower()
                    if not lowered.startswith(("http://", "https://")):
                        if lowered.startswith(("data:", "blob:", "about:")):
                            await cdp.send("Fetch.continueRequest", {"requestId": request_id})
                        else:
                            if is_document:
                                blocked.append("허용되지 않은 요청 형식이라 차단했습니다")
                            await cdp.send(
                                "Fetch.failRequest",
                                {"requestId": request_id, "errorReason": "BlockedByClient"},
                            )
                        return
                    try:
                        await guard.check(request_url, fresh=is_document)
                    except (BrowserPolicyError, BrowserLoadError) as exc:
                        if is_document:
                            blocked.append(str(exc))
                        await cdp.send(
                            "Fetch.failRequest",
                            {"requestId": request_id, "errorReason": "BlockedByClient"},
                        )
                        return
                    await cdp.send("Fetch.continueRequest", {"requestId": request_id})
                except PlaywrightError:
                    # 페이지/컨텍스트가 닫히는 중이면 요청이 이미 사라졌을 수 있다.
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("browser request guard failed: %s", type(exc).__name__)
                    try:
                        await cdp.send(
                            "Fetch.failRequest",
                            {"requestId": request_id, "errorReason": "BlockedByClient"},
                        )
                    except Exception:
                        pass

            def on_request_paused(event: dict[str, Any]) -> None:
                task = asyncio.create_task(handle_paused(event))
                pending.add(task)
                task.add_done_callback(pending.discard)

            cdp.on("Fetch.requestPaused", on_request_paused)
            await cdp.send(
                "Fetch.enable",
                {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]},
            )
            try:
                response = await page.goto(
                    url, timeout=self.timeout_ms, wait_until="domcontentloaded"
                )
            except PlaywrightTimeoutError:
                raise BrowserLoadError(
                    f"페이지 응답이 {timeout_seconds:g}초 안에 오지 않아 중단했습니다. "
                    "잠시 뒤 다시 시도해 주세요"
                ) from None
            except PlaywrightError:
                if blocked:
                    raise BrowserPolicyError(blocked[0]) from None
                raise BrowserLoadError(
                    "페이지에 연결하지 못했습니다. 주소가 올바른지 확인해 주세요"
                ) from None
            if response is None:
                raise BrowserLoadError("페이지 응답을 받지 못했습니다")
            final_url = response.url or page.url
            await guard.check(final_url, fresh=True)
            # 날씨나 검색처럼 load 뒤에 데이터를 불러오는 페이지는 통신이 멎을 때까지 기다려야 본문이 찬다.
            # 끝까지 오지 않아도 지금까지 렌더링된 텍스트를 읽는다.
            for state in ("load", "networkidle"):
                try:
                    await page.wait_for_load_state(
                        state, timeout=min(_LOAD_SETTLE_TIMEOUT_MS, self.timeout_ms)
                    )
                except PlaywrightTimeoutError:
                    pass
            title = (await page.title()) or ""
            texts: list[str] = []
            links: list[dict[str, str]] = []
            for frame in await _content_frames(page):
                await _unfold_hours(frame)
                try:
                    texts.append(await frame.inner_text("body", timeout=_FRAME_TIMEOUT_MS))
                    links += await frame.evaluate(LINKS_JS, MAX_LINKS)
                except PlaywrightError:
                    continue
            links.sort(key=lambda link: len(link["text"]) < MIN_TITLE_CHARS)
            return FetchedPage(
                final_url=final_url,
                status_code=response.status,
                title=title,
                body="\n\n".join(texts),
                links=tuple(links[:MAX_LINKS]),
            )
        except (BrowserPolicyError, BrowserLoadError, BrowserUnavailable):
            raise
        except PlaywrightTimeoutError:
            raise BrowserLoadError(
                f"페이지를 여는 데 {timeout_seconds:g}초가 넘어 중단했습니다. 잠시 뒤 다시 시도해 주세요"
            ) from None
        except PlaywrightError:
            if blocked:
                raise BrowserPolicyError(blocked[0]) from None
            raise BrowserLoadError("페이지를 읽는 중 브라우저 오류가 발생했습니다") from None
        finally:
            for task in list(pending):
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    logger.debug("browser context close failed")

    @staticmethod
    def human_verification_note(reason: str | None = None) -> str:
        detail = f" ({reason})" if reason else ""
        return (
            "이 페이지는 사람 확인이 필요해 보입니다"
            + detail
            + ". 우회하거나 자동으로 풀지 않았고, 읽은 텍스트만 돌려줍니다."
        )
