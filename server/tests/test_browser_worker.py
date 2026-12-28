"""읽기 전용 브라우저 툴(browser_open_url) 테스트 (Issue #13 v1).

Playwright/Chromium 없이(가짜 resolver·fetcher) 실행한다.
SSRF 가드, 도메인 허용목록, 본문 길이 상한, 툴 레지스트리 등록, 에이전트 툴콜 왕복(모킹된 모델),
비정상 응답·타임아웃·엔진 미설치 폴백을 검증한다.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import time

import httpx
import pytest
from pydantic import ValidationError

from app.answer_check import UNSEEN
from app.config import Settings
from app.router import build_default_router
from app.schemas import RiskLevel
from app.tools import browser_worker
from app.tools.browser_worker import (
    MAX_NAVIGATION_TIMEOUT_MS,
    MAX_PAGE_TEXT_CHARS,
    BrowserLoadError,
    BrowserPolicyError,
    BrowserToolError,
    BrowserUnavailable,
    FetchedPage,
    WebPageReader,
)
from app.tools.registry import ToolError, build_default_registry

from .conftest import TOKEN
from .test_runtime import receive_until, wait_for_task

PUBLIC_IP = "93.184.216.34"
KEY = "test-key-value"


# --- 가짜 resolver / fetcher ---


def make_resolver(addresses: tuple[str, ...] = (PUBLIC_IP,)):
    calls: list[tuple[str, int]] = []

    async def resolver(host: str, port: int) -> list[str]:
        calls.append((host, port))
        return list(addresses)

    return resolver, calls


def make_fetcher(
    page: FetchedPage | None = None,
    *,
    delay: float = 0.0,
    error: BaseException | None = None,
):
    calls: list[str] = []

    async def fetcher(url: str, guard) -> FetchedPage:
        calls.append(url)
        if delay:
            await asyncio.sleep(delay)
        if error is not None:
            raise error
        return page or FetchedPage(
            final_url=url, status_code=200, title="테스트 페이지", body="본문입니다"
        )

    return fetcher, calls


def make_reader(**kwargs) -> WebPageReader:
    kwargs.setdefault("resolver", make_resolver()[0])
    kwargs.setdefault("fetcher", make_fetcher()[0])
    return WebPageReader(**kwargs)


# --- SSRF · 스킴 가드 ---


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "javascript:alert(1)",
        "ftp://example.com/file.txt",
        "gopher://example.com/",
        "data:text/html,<h1>hi</h1>",
        "http://localhost/",
        "http://localhost:8000/health",
        "http://foo.localhost/",
        "http://printer.local/",
        "http://127.0.0.1/",
        "http://127.0.0.1:9222/json",
        "http://[::1]/",
        "http://0.0.0.0/",
        "http://10.0.0.5/",
        "http://172.16.0.1/",
        "http://172.31.255.255/",
        "http://192.168.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/",
        "http://[::ffff:127.0.0.1]/",
        "http://[fe80::1]/",
        "http://user:pass@example.com/",
        "http://example.com:99999/",
        "http:///no-host",
        "https://",
        "",
        "not a url",
    ],
)
async def test_ssrf_and_scheme_guard_blocks_before_fetch(url):
    resolver, resolved = make_resolver()
    fetcher, fetched = make_fetcher()
    reader = WebPageReader(resolver=resolver, fetcher=fetcher)

    with pytest.raises(BrowserPolicyError):
        await reader.read(url)
    assert fetched == []
    assert resolved == []


@pytest.mark.parametrize(
    "addresses",
    [
        ("10.1.2.3",),
        ("93.184.216.34", "192.168.1.10"),
        ("::1",),
        ("fe80::1",),
        ("fd00::1",),
        ("::ffff:10.0.0.1",),
    ],
)
async def test_host_resolving_to_private_address_is_blocked(addresses):
    resolver, _ = make_resolver(addresses)
    fetcher, fetched = make_fetcher()
    reader = WebPageReader(resolver=resolver, fetcher=fetcher)

    with pytest.raises(BrowserPolicyError) as excinfo:
        await reader.read("https://intranet.example.test/page")
    assert "내부·사설 네트워크" in str(excinfo.value)
    assert fetched == []


async def test_dns_failure_is_reported_as_load_error():
    async def resolver(host: str, port: int):
        raise socket.gaierror(-2, "Name or service not known")

    fetcher, fetched = make_fetcher()
    reader = WebPageReader(resolver=resolver, fetcher=fetcher)
    with pytest.raises(BrowserLoadError) as excinfo:
        await reader.read("https://no-such-host.invalid/")
    assert "주소를 찾을 수 없습니다" in str(excinfo.value)
    assert fetched == []


# --- 공개 URL · 도메인 허용목록 ---


async def test_public_url_is_read_when_allowlist_is_empty():
    resolver, resolved = make_resolver()
    page = FetchedPage(
        final_url="https://example.com/",
        status_code=200,
        title="Example Domain",
        body="  예시 문서 본문입니다.  ",
    )
    fetcher, fetched = make_fetcher(page)
    reader = WebPageReader(resolver=resolver, fetcher=fetcher)

    result = await reader.read("https://example.com/")
    assert fetched == ["https://example.com/"]
    # 시작 URL 검사 + 최종 URL 재검사(DNS 리바인딩·리다이렉트 대비)로 두 번 확인한다.
    assert resolved == [("example.com", 443), ("example.com", 443)]
    assert result.url == "https://example.com/"
    assert result.final_url == "https://example.com/"
    assert result.status_code == 200
    assert result.title == "Example Domain"
    assert result.text == "예시 문서 본문입니다."
    assert result.truncated is False
    assert result.needs_human_verification is False


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://example.com/article", True),
        ("https://news.example.com/article", True),
        ("https://notexample.com/article", False),
        ("https://example.com.evil.test/article", False),
    ],
)
async def test_domain_allowlist_applies_when_configured(url, allowed):
    resolver, _ = make_resolver()
    fetcher, fetched = make_fetcher()
    reader = WebPageReader(
        allowed_domains=("example.com",), resolver=resolver, fetcher=fetcher
    )

    if allowed:
        page = await reader.read(url)
        assert page.status_code == 200
        assert fetched == [url]
    else:
        with pytest.raises(BrowserPolicyError) as excinfo:
            await reader.read(url)
        assert "허용 목록" in str(excinfo.value)
        assert fetched == []


async def test_allowlist_never_bypasses_ssrf_guard():
    resolver, _ = make_resolver(("127.0.0.1",))
    fetcher, fetched = make_fetcher()
    reader = WebPageReader(
        allowed_domains=("localhost", "example.com"), resolver=resolver, fetcher=fetcher
    )

    with pytest.raises(BrowserPolicyError):
        await reader.read("http://localhost/")
    with pytest.raises(BrowserPolicyError):
        await reader.read("https://example.com/")
    assert fetched == []


async def test_redirect_to_private_address_is_blocked():
    resolver, _ = make_resolver()
    page = FetchedPage(
        final_url="http://169.254.169.254/latest/meta-data/",
        status_code=200,
        title="",
        body="secret",
    )
    fetcher, _ = make_fetcher(page)
    reader = WebPageReader(resolver=resolver, fetcher=fetcher)

    with pytest.raises(BrowserPolicyError):
        await reader.read("https://example.com/redirect")


async def test_redirect_outside_allowlist_is_blocked():
    resolver, _ = make_resolver()
    page = FetchedPage(
        final_url="https://other.example.org/landing",
        status_code=200,
        title="",
        body="text",
    )
    fetcher, _ = make_fetcher(page)
    reader = WebPageReader(
        allowed_domains=("example.com",), resolver=resolver, fetcher=fetcher
    )

    with pytest.raises(BrowserPolicyError) as excinfo:
        await reader.read("https://example.com/start")
    assert "other.example.org" in str(excinfo.value)


# --- 본문 길이 상한 ---


async def test_page_text_is_truncated_to_max_chars():
    body = "가" * (MAX_PAGE_TEXT_CHARS + 4000)
    fetcher, _ = make_fetcher(
        FetchedPage(final_url="https://example.com/", status_code=200, title="긴 글", body=body)
    )
    reader = make_reader(fetcher=fetcher)

    result = await reader.read("https://example.com/")
    assert MAX_PAGE_TEXT_CHARS == 8000
    assert len(result.text) == MAX_PAGE_TEXT_CHARS
    assert result.truncated is True
    assert result.to_dict()["truncated"] is True


async def test_text_shorter_than_cap_is_not_truncated():
    fetcher, _ = make_fetcher(
        FetchedPage(final_url="https://example.com/", status_code=200, title="짧은 글", body="짧다")
    )
    reader = make_reader(fetcher=fetcher, max_text_chars=500)

    result = await reader.read("https://example.com/")
    assert result.text == "짧다"
    assert result.truncated is False


# --- 비정상 응답 · 타임아웃 · 사람 확인 ---


async def test_http_error_status_is_returned_with_page_content():
    page = FetchedPage(
        final_url="https://example.com/missing",
        status_code=404,
        title="Not Found",
        body="페이지를 찾을 수 없습니다",
    )
    fetcher, _ = make_fetcher(page)
    reader = make_reader(fetcher=fetcher)

    result = await reader.read("https://example.com/missing")
    assert result.status_code == 404
    assert result.text == "페이지를 찾을 수 없습니다"
    assert result.to_dict()["status_code"] == 404


async def test_slow_page_is_stopped_by_timeout():
    fetcher, _ = make_fetcher(delay=5)
    reader = make_reader(fetcher=fetcher, timeout_ms=50)

    with pytest.raises(BrowserLoadError) as excinfo:
        await reader.read("https://example.com/")
    assert "초" in str(excinfo.value)


def test_reader_clamps_timeout_to_maximum():
    reader = WebPageReader(timeout_ms=10**9)
    assert reader.timeout_ms == MAX_NAVIGATION_TIMEOUT_MS == 15_000

    with pytest.raises(ValidationError):
        Settings(_env_file=None, browser_navigation_timeout_ms=15_001)


async def test_unexpected_fetcher_error_is_not_swallowed():
    fetcher, _ = make_fetcher(error=RuntimeError("boom"))
    reader = make_reader(fetcher=fetcher)

    with pytest.raises(RuntimeError, match="boom"):
        await reader.read("https://example.com/")


async def test_human_verification_page_is_flagged_not_solved():
    page = FetchedPage(
        final_url="https://example.com/verify",
        status_code=200,
        title="보안 확인",
        body="로봇이 아닙니다. 확인을 완료해 주세요.",
    )
    fetcher, _ = make_fetcher(page)
    reader = make_reader(fetcher=fetcher)

    result = await reader.read("https://example.com/verify")
    assert result.needs_human_verification is True
    assert result.verification_reason is not None
    payload = result.to_dict()
    assert payload["needs_human_verification"] is True
    assert "사람 확인" in payload["note"]


# --- Playwright 미설치 폴백 ---


async def test_missing_playwright_gives_install_hint_instead_of_crashing(monkeypatch):
    reader = WebPageReader(resolver=make_resolver()[0])
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.async_api", None)

    with pytest.raises(BrowserUnavailable) as excinfo:
        await reader.read("https://example.com/")
    message = str(excinfo.value)
    assert "pip install" in message
    assert "playwright install chromium" in message


# --- 툴 레지스트리 · 설정 연결 ---


def test_default_registry_registers_read_only_browser_tool():
    settings = Settings(_env_file=None, force_stub_models=True)
    registry = build_default_registry(settings)

    names = [spec.name for spec in registry.specs]
    assert names.count("browser_open_url") == 1
    assert "get_current_time" in names

    tool = registry.get("browser_open_url")
    assert tool is not None
    assert tool.risk is RiskLevel.LOW
    assert tool.spec.parameters["required"] == ["url"]
    assert "url" in tool.spec.parameters["properties"]

    # 클릭·입력·폼 제출 같은 쓰기 동작은 이번 PR 에서 등록하지 않는다.
    for forbidden in ("browser_click", "browser_fill", "browser_submit"):
        assert registry.get(forbidden) is None


def test_runtime_wires_browser_settings_into_reader_and_registry(make_client):
    client = make_client(
        browser_allowed_domains="Example.com, news.example.org",
        browser_navigation_timeout_ms=5000,
        browser_max_text_chars=2000,
    )
    runtime = client.app.state.runtime
    assert runtime.browser_reader is not None
    assert runtime.browser_reader.allowed_domains == ("example.com", "news.example.org")
    assert runtime.browser_reader.timeout_ms == 5000
    assert runtime.browser_reader.max_text_chars == 2000

    tool = runtime.tools.get("browser_open_url")
    assert tool is not None
    assert tool.risk is RiskLevel.LOW
    assert "2,000자" in tool.spec.description


async def test_tool_handler_returns_page_json():
    page = FetchedPage(
        final_url="https://example.com/final",
        status_code=200,
        title="제목",
        body="본문",
    )
    registry = build_default_registry(
        Settings(_env_file=None, force_stub_models=True),
        browser_reader=make_reader(fetcher=make_fetcher(page)[0]),
    )
    handler = registry.get("browser_open_url").handler

    output = await handler({"url": "https://example.com/"})
    data = json.loads(output)
    assert data == {
        "url": "https://example.com/",
        "final_url": "https://example.com/final",
        "status_code": 200,
        "title": "제목",
        "text": "본문",
        "truncated": False,
        "links": [],
        "needs_human_verification": False,
    }


@pytest.mark.parametrize(
    ("text", "blocked"),
    [
        ("비정상적으로 CGV에 접속한 것이\n확인되어 이용이 제한되었어요.\nCLIENT_IP\n203.0.113.7", True),
        ("이 페이지에 접근할 수 있는 권한이 없습니다.\nReference : 18.8d02\nClient IP : 203.0.113.7", True),
        ("서비스 접속이 차단되었습니다.\n현재 접속하신 단말에서는 접속이 불가능합니다.", True),
        ("일시적으로 서비스를 이용하실 수 없습니다.\nIP\t203.0.113.7\nRayID\ta70d", True),
        ("Sorry, you have been blocked\nYou are unable to access example.com", True),
        ("해당 IP는 비정상적인 접근이 감지되어,\n접속이 일시적으로 제한되었습니다.", True),
        ("메뉴\n" * 500 + "VPN 또는 데이터센터를 통해서는 서비스를 이용할 수 없습니다.", True),
        ("일시적으로 서비스를 이용하실 수 없습니다. 점검 시간 02:00 ~ 04:00", False),
        ("이 게시판을 볼 권한이 없습니다. 로그인해 주세요.", False),
        ("비정상적인 접근입니다. 처음부터 다시 시도해 주세요.", False),
        ("403 Forbidden\nnginx", False),
        ("뉴스\n" * 500 + "정부는 해외에서의 접속이 차단되었다고 밝혔다.", False),
        ("VPN 을 쓰면 집 밖에서도 안전하게 접속할 수 있습니다.", False),
    ],
)
async def test_a_page_that_shut_the_server_out_says_to_open_it_on_the_phone(text, blocked):
    url = "https://example.com/search?q=%EC%9A%B0%EC%9C%A0"
    page = FetchedPage(final_url="https://example.com/denied", status_code=403, title="", body=text)
    payload = (await make_reader(fetcher=make_fetcher(page)[0]).read(url)).to_dict()
    assert ("note" in payload) is blocked
    if blocked:
        assert "폰에서 직접" in payload["note"] and payload["note"].endswith(url)


async def test_a_site_known_to_shut_servers_out_is_not_opened():
    settings = Settings(_env_file=None, force_stub_models=True)
    fetcher, calls = make_fetcher()

    def tool(**changes):
        sites = settings.model_copy(update=changes).blocked_sites
        reader = make_reader(fetcher=fetcher, blocked_sites=sites)
        return build_default_registry(settings, browser_reader=reader).get("browser_open_url")

    for url in ("https://etk.srail.kr/", "https://korail.com/ticket", "https://m.coupang.com/np/search?q=%EC%9A%B0%EC%9C%A0"):
        with pytest.raises(ToolError, match="폰에서 직접") as refused:
            await tool().check({"url": url})
        assert str(refused.value).endswith(url) and ("기차 시간" in str(refused.value)) is ("coupang" not in url)
    for url in ("https://info.korail.com/", "https://notcoupang.com/", "https://www.airkorea.or.kr/"):
        await tool().check({"url": url})
    # 집 컴퓨터에서 돌리는 사람은 목록을 비운다.
    await tool(browser_blocked_sites="").check({"url": "https://etk.srail.kr/"})
    assert calls == []


async def test_a_site_that_shut_the_server_out_is_not_opened_again_that_day(monkeypatch):
    text = "비정상적으로 접속한 것이 확인되어 이용이 제한되었어요.\nCLIENT_IP\n203.0.113.7"
    page = FetchedPage(final_url="https://www.example.com/", status_code=403, title="", body=text)
    reader = make_reader(fetcher=make_fetcher(page)[0])
    reader.refuse_blocked("https://www.example.com/a")
    await reader.read("https://short.example.net/x")
    for url in ("https://www.example.com/a", "https://example.com/"):
        with pytest.raises(BrowserToolError, match="폰에서 직접"):
            reader.refuse_blocked(url)
    # 거쳐 간 짧은 주소까지 닫지 않는다.
    reader.refuse_blocked("https://short.example.net/y")
    later = time.monotonic() + browser_worker.SHUT_SECONDS + 1
    monkeypatch.setattr(browser_worker.time, "monotonic", lambda: later)
    reader.refuse_blocked("https://www.example.com/a")


async def test_tool_handler_maps_policy_error_to_tool_error():
    registry = build_default_registry(
        Settings(_env_file=None, force_stub_models=True), browser_reader=make_reader()
    )
    handler = registry.get("browser_open_url").handler

    with pytest.raises(ToolError) as excinfo:
        await handler({"url": "http://127.0.0.1:9222/json"})
    assert "열 수 없습니다" in str(excinfo.value)

    for bad_arguments in ({}, {"url": 123}, {"url": "   "}):
        with pytest.raises(ToolError):
            await handler(bad_arguments)


async def test_tool_handler_maps_load_error_to_tool_error():
    fetcher, _ = make_fetcher(error=BrowserLoadError("페이지 응답이 15초 안에 오지 않아 중단했습니다"))
    registry = build_default_registry(
        Settings(_env_file=None, force_stub_models=True),
        browser_reader=make_reader(fetcher=fetcher),
    )
    handler = registry.get("browser_open_url").handler

    with pytest.raises(ToolError, match="15초"):
        await handler({"url": "https://example.com/"})


# --- 실제 Chromium 실측 (기본 건너뜀: OPEN_PICKLE_TEST_REAL_BROWSER=1 + Playwright Chromium + 이터넷 필요) ---


@pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_REAL_BROWSER") != "1",
    reason="실제 Chromium·공개 인터넷이 필요한 실측 테스트 (OPEN_PICKLE_TEST_REAL_BROWSER=1)",
)
async def test_real_headless_chromium_reads_public_page():
    reader = WebPageReader()
    try:
        page = await reader.read("https://example.com/")
    finally:
        await reader.close()
    assert page.status_code == 200
    assert page.final_url.startswith("https://example.com")
    assert "Example Domain" in page.title
    assert page.text
    assert len(page.text) <= MAX_PAGE_TEXT_CHARS


# --- 에이전트 툴콜 왕복 (모킹된 모델 + 가짜 브라우저) ---


def sse(*events):
    lines = [f"data: {json.dumps(e)}\n\n" for e in events]
    return httpx.Response(200, text=": keep-alive\n\n" + "".join(lines) + "data: [DONE]\n\n")


def text_reply(*parts, tokens=10):
    return sse(
        *({"choices": [{"delta": {"content": p}}]} for p in parts),
        {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": tokens, "completion_tokens": 0}},
    )


def tool_reply(name, arguments="{}", tokens=10):
    half = len(arguments) // 2
    first = {"index": 0, "id": "call_1", "function": {"name": name, "arguments": arguments[:half]}}
    second = {"index": 0, "function": {"arguments": arguments[half:]}}
    return sse(
        {"choices": [{"delta": {"tool_calls": [first]}}]},
        {"choices": [{"delta": {"tool_calls": [second]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": tokens, "completion_tokens": 0}},
    )


@pytest.fixture
def deepseek(make_client):
    def start(replies, **overrides):
        sent = []
        replies = list(replies)

        def handle(request):
            assert request.headers["authorization"] == f"Bearer {KEY}"
            sent.append(json.loads(request.content))
            reply = replies.pop(0) if len(replies) > 1 else replies[0]
            return httpx.Response(reply.status_code, content=reply.content)

        client = make_client(force_stub_models=False, DEEPSEEK_API_KEY=KEY, **overrides)
        runtime = client.app.state.runtime
        runtime.router = build_default_router(runtime.settings, httpx.MockTransport(handle))
        return client, sent

    return start


def chat(client, text, conversation_id=None):
    body = {"text": text, "conversation_id": conversation_id}
    return client.post("/api/v1/chat/messages", json=body).json()


def test_agent_calls_browser_open_url_and_answers_with_page_content(deepseek):
    client, sent = deepseek(
        [
            tool_reply("browser_open_url", '{"url": "https://example.com/"}'),
            text_reply("예시 페이지를 읽었습니다."),
        ]
    )
    page = FetchedPage(
        final_url="https://example.com/",
        status_code=200,
        title="Example Domain",
        body="이 페이지는 문서 예시용입니다. " * 100,
    )
    fetcher, fetched = make_fetcher(page)
    runtime = client.app.state.runtime
    runtime.tools = build_default_registry(
        runtime.settings,
        browser_reader=WebPageReader(resolver=make_resolver()[0], fetcher=fetcher),
    )

    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client, "https://example.com/ 페이지 요약해 줘")
        events = receive_until(ws, "chat.completed")

    assert events[-1]["data"]["text"] == "예시 페이지를 읽었습니다."
    wait_for_task(client, accepted["task_id"], "completed")
    assert fetched == ["https://example.com/"]

    # 모델 요청에 browser_open_url 툴 스펙이 실렸다
    tool_names = [t["function"]["name"] for t in sent[0]["tools"]]
    assert "browser_open_url" in tool_names

    # 모델이 받은 툴 결과(JSON)
    tool_message = sent[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    result = json.loads(tool_message["content"])
    assert result["title"] == "Example Domain"
    assert result["final_url"] == "https://example.com/"
    assert result["status_code"] == 200
    assert result["text"].startswith("이 페이지는 문서 예시용입니다.")
    assert result["truncated"] is False
    assert len(result["text"]) <= MAX_PAGE_TEXT_CHARS

    # 대화 로그와 감사 로그에 남는다
    messages = client.get(
        "/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}
    ).json()["items"]
    assert [m["role"] for m in messages] == ["user", "tool", "assistant"]
    assert messages[1]["text"].startswith("browser_open_url: ")
    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    assert {"tool_name": "browser_open_url", "ok": True} in [e["detail"] for e in audit]


@pytest.mark.parametrize(("paths", "status"), [("abcd", "completed"), ("aaaa", "failed")])
def test_slow_pages_stop_the_answer_only_when_it_is_the_same_page(deepseek, paths, status):
    urls = [f"https://example.com/{path}" for path in paths]
    opened = [tool_reply("browser_open_url", json.dumps({"url": url})) for url in urls]
    client, _ = deepseek([*opened, text_reply("열지 못했습니다.")])
    fetcher, _ = make_fetcher(error=BrowserLoadError("페이지를 여는 데 15초가 넘어 중단했습니다"))
    runtime = client.app.state.runtime
    runtime.tools = build_default_registry(
        runtime.settings, browser_reader=make_reader(fetcher=fetcher)
    )
    wait_for_task(client, chat(client, f"{' '.join(urls)} 읽어 줘")["task_id"], status)


def test_a_page_that_did_not_open_is_not_a_page_the_answer_saw(deepseek):
    """모델이 지어낸 주소를 열다가 실패했어도, 답에 적으면 열어 보지 못했다고 표시한다."""
    url = "https://example.com/hotel/123"
    client, sent = deepseek(
        [
            tool_reply("browser_open_url", json.dumps({"url": url})),
            text_reply(f"A 호텔은 10만원입니다: {url}"),
            text_reply("확인"),
            text_reply(f"네, {url} 입니다"),
            text_reply("확인"),
        ]
    )
    fetcher, _ = make_fetcher(error=BrowserLoadError("페이지를 여는 데 15초가 넘어 중단했습니다"))
    runtime = client.app.state.runtime
    runtime.tools = build_default_registry(
        runtime.settings, browser_reader=make_reader(fetcher=fetcher)
    )
    first = chat(client, "A 호텔 얼마야?")
    task = wait_for_task(client, first["task_id"], "completed")
    assert task["result"].startswith(f"A 호텔은 10만원입니다: {url} {UNSEEN}")
    # 툴 기록으로 남은 실패도 다음 말의 답에서 본 주소가 되지 않는다.
    again = chat(client, "진짜야?", first["conversation_id"])
    assert UNSEEN in wait_for_task(client, again["task_id"], "completed")["result"]


def test_agent_receives_tool_error_for_blocked_url(deepseek):
    client, sent = deepseek(
        [
            tool_reply("browser_open_url", '{"url": "http://169.254.169.254/latest/meta-data/"}'),
            text_reply("그 주소는 열 수 없다고 합니다."),
        ]
    )
    fetcher, fetched = make_fetcher()
    runtime = client.app.state.runtime
    runtime.tools = build_default_registry(
        runtime.settings,
        browser_reader=WebPageReader(resolver=make_resolver()[0], fetcher=fetcher),
    )

    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client, "저 주소 읽어 줘")
        events = receive_until(ws, "chat.completed")

    # 실패한 툴 호출은 승인 게이트의 '[실행 기록]' 으로도 붙는다.
    final_text = events[-1]["data"]["text"]
    assert final_text.startswith("그 주소는 열 수 없다고 합니다.")
    assert final_text.endswith("[실행 기록]\n⚠️ 웹페이지 읽기: 하지 못함")
    wait_for_task(client, accepted["task_id"], "completed")
    assert fetched == []
    tool_message = sent[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert "열 수 없습니다" in tool_message["content"]
    assert "169.254.169.254" in tool_message["content"]
