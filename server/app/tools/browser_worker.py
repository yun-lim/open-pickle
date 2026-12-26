"""브라우저 워커 (Playwright 연동 인터페이스 스텁).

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

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from urllib.parse import urlparse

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
        except Exception as exc:  # noqa: BLE001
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
