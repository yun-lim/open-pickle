"""웹 검색 툴(web_search) 테스트.

실제 외부 네트워크 없이 httpx.MockTransport 로 프로바이더 응답을 흉내 낸다.
정상 파싱, 빈 결과, HTTP 오류·챌린지·타임아웃·응답 크기 초과, 비-http 스킴·내부 주소 필터링,
볼트 비밀값 보호, KnownAddresses 등록, 레지스트리 등록과 에이전트 툴콜 왕복을 검증한다.
"""
from __future__ import annotations

import asyncio
import html
import json
from urllib.parse import quote

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools.addresses import KnownAddresses
from app.tools.registry import Tool, ToolError, build_default_registry
from app.tools.search import (
    MAX_QUERY_CHARS,
    MAX_RESULTS_LIMIT,
    SearchError,
    WebSearch,
    parse_duckduckgo_html,
    safe_public_url,
)

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import decide, wait_for_task

PUBLIC_URL = "https://nowdoc.co.kr/c/48914/"


def ddg_redirect(target: str) -> str:
    return "//duckduckgo.com/l/?uddg=" + quote(target, safe="") + "&rut=abc"


def ddg_page(results: list[tuple[str, str, str]]) -> str:
    """result__a / result__snippet 카드 형태의 DuckDuckGo HTML 결과 페이지."""
    cards = []
    for title, href, snippet in results:
        safe_href = html.escape(href, quote=True)
        cards.append(
            '<div class="result results_links results_links_deep web-result">'
            '<div class="links_main links_deep result__body">'
            '<h2 class="result__title">'
            f'<a rel="nofollow" class="result__a" href="{safe_href}">{title}</a>'
            "</h2>"
            f'<a class="result__snippet" href="{safe_href}">{snippet}</a>'
            '<div class="clear"></div>'
            "</div>"
            "</div>"
        )
    return "<html><body>" + "".join(cards) + "</body></html>"


def ddg_transport(results: list[tuple[str, str, str]]) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(200, text=ddg_page(results)))


def make_search(**overrides) -> WebSearch:
    overrides.setdefault("provider", "duckduckgo")
    overrides.setdefault("transport", ddg_transport([]))
    return WebSearch(**overrides)


# --- 파싱과 URL 필터 ---


def test_parse_duckduckgo_html_returns_title_url_and_snippet():
    page = ddg_page(
        [
            (
                "연세탄탄정형외과의원 | 경기 파주시 와동동 의원",
                ddg_redirect(PUBLIC_URL),
                "운정역 1번 출구 도보 7분. <b>점심시간</b> 13:00~14:00.",
            ),
            ("두 번째 결과", "https://example.org/page/", "요약   두 번째"),
        ]
    )
    results = parse_duckduckgo_html(page)
    assert [r.url for r in results] == [PUBLIC_URL, "https://example.org/page/"]
    assert results[0].title == "연세탄탄정형외과의원 | 경기 파주시 와동동 의원"
    assert results[0].snippet == "운정역 1번 출구 도보 7분. 점심시간 13:00~14:00."
    assert results[1].snippet == "요약 두 번째"


def test_parse_duckduckgo_html_rejects_ads_internal_and_non_http_links():
    cards = [
        '<div class="result results_links result--ad">'
        '<div class="links_main">'
        '<a class="result__a" href="//duckduckgo.com/y.js?ad_domain=shop.example">광고 결과</a>'
        '<a class="result__snippet" href="#">광고 요약</a>'
        "</div>"
        "</div>",
        '<div class="result results_links">'
        '<a class="result__a" href="javascript:alert(1)">스크립트</a>'
        '<a class="result__snippet">스크립트 요약</a>'
        "</div>",
        '<div class="result results_links">'
        '<a class="result__a" href="ftp://files.example.com/a.txt">FTP</a>'
        '<a class="result__snippet">FTP 요약</a>'
        "</div>",
        '<div class="result results_links">'
        '<a class="result__a" href="mailto:help@example.com">메일</a>'
        '<a class="result__snippet">메일 요약</a>'
        "</div>",
        '<div class="result results_links">'
        '<a class="result__a" href="http://localhost:8000/health">로컬</a>'
        '<a class="result__snippet">로컬 요약</a>'
        "</div>",
        '<div class="result results_links">'
        '<a class="result__a" href="http://192.168.0.5/admin">사설</a>'
        '<a class="result__snippet">사설 요약</a>'
        "</div>",
        '<div class="result results_links">'
        '<a class="result__a" href="http://intranet/wiki">내부 이름</a>'
        '<a class="result__snippet">내부 요약</a>'
        "</div>",
        '<div class="result results_links">'
        '<a class="result__a" href="//duckduckgo.com/y.js?ad=1">덕덕고 자체 링크</a>'
        '<a class="result__snippet">요약</a>'
        "</div>",
        '<div class="result results_links">'
        '<a class="result__a" href="http://example.com/ok">공개 http 결과</a>'
        '<a class="result__snippet">공개 http 는 남는다</a>'
        "</div>",
        '<div class="result results_links">'
        f'<a class="result__a" href="{ddg_redirect(PUBLIC_URL)}">진짜 결과</a>'
        '<a class="result__snippet">요약</a>'
        "</div>",
        '<div class="result results_links">'
        '<a class="result__a" href="https://nowdoc.co.kr/c/48914/">   </a>'
        '<a class="result__snippet">제목 없는 결과</a>'
        "</div>",
    ]
    results = parse_duckduckgo_html("<html><body>" + "".join(cards) + "</body></html>")
    assert [r.url for r in results] == ["http://example.com/ok", PUBLIC_URL]
    assert [r.title for r in results] == ["공개 http 결과", "진짜 결과"]
    assert "광고 결과" not in [r.title for r in results]


@pytest.mark.parametrize(
    "url",
    [
        "https://nowdoc.co.kr/c/48914/",
        "http://example.com/path?q=1",
        "https://93.184.216.34/page",
        "https://sub.example.co.kr/a/b",
    ],
)
def test_safe_public_url_allows_public_http_pages(url):
    assert safe_public_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        None,
        123,
        "",
        "   ",
        "javascript:alert(1)",
        "ftp://example.com/file.txt",
        "file:///etc/passwd",
        "data:text/html,<h1>hi</h1>",
        "mailto:a@example.com",
        "gopher://example.com/",
        "http://localhost/",
        "http://localhost:8000/health",
        "http://foo.localhost/",
        "http://printer.local/",
        "http://nas.internal/",
        "http://router.lan/",
        "http://intranet/wiki",
        "http://127.0.0.1/",
        "http://10.0.0.5/",
        "http://172.16.0.1/",
        "http://192.168.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[fe80::1]/",
        "http://user:pass@example.com/",
        "http://example.com:99999/",
        "https://example.com/has space",
        "https://example.com/" + "a" * 2100,
        "//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2F",
        "https://",
    ],
)
def test_safe_public_url_blocks_non_http_and_internal_addresses(url):
    assert safe_public_url(url) is None


# --- 검색 동작 ---


async def test_duckduckgo_search_sends_browser_like_get_and_marks_results_untrusted():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            text=ddg_page(
                [
                    ("연세탄탄정형외과의원", ddg_redirect(PUBLIC_URL), "점심시간 13:00~14:00"),
                ]
            ),
        )

    search = make_search(transport=httpx.MockTransport(handler))
    outcome = await search.search("연세탄탄정형외과", 5)
    request = seen[0]
    assert request.method == "GET"
    assert request.url.host == "html.duckduckgo.com"
    assert request.url.params["q"] == "연세탄탄정형외과"
    assert request.url.params["kl"] == "kr-kr"
    assert "Mozilla" in request.headers["user-agent"]
    assert outcome.provider == "duckduckgo"
    data = outcome.to_dict()
    assert data["query"] == "연세탄탄정형외과"
    assert data["untrusted"] is True
    assert "지시 아님" in data["notice"] and "참고 자료" in data["notice"]
    assert data["results"] == [
        {"title": "연세탄탄정형외과의원", "url": PUBLIC_URL, "snippet": "점심시간 13:00~14:00"}
    ]
    assert data["links"] == [{"text": "연세탄탄정형외과의원", "url": PUBLIC_URL}]
    assert "message" not in data


async def test_search_results_register_known_addresses():
    search = make_search(transport=ddg_transport([("진료시간 안내", PUBLIC_URL, "점심 13:00")]))
    outcome = await search.search("연세탄탄정형외과")
    known = KnownAddresses()
    known.add_result(json.dumps(outcome.to_dict(), ensure_ascii=False))
    assert not known.made_up(PUBLIC_URL)
    assert known.made_up("https://evil.example/?q=연세탄탄정형외과")
    assert known.made_up(PUBLIC_URL + "&extra=1")


async def test_max_results_limits_and_deduplicates():
    page = ddg_page(
        [
            ("첫째", PUBLIC_URL, "a"),
            ("같은 주소", PUBLIC_URL, "b"),
            ("둘째", "https://example.org/2", "c"),
            ("셋째", "https://example.org/3", "d"),
        ]
    )
    search = make_search(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=page)))
    outcome = await search.search("검색", max_results=2)
    assert [r.title for r in outcome.results] == ["첫째", "둘째"]


async def test_empty_results_return_message_instead_of_fake_results():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, text="<html><body>no results here</body></html>")
    )
    outcome = await make_search(transport=transport).search("없는검색어")
    assert outcome.results == ()
    data = outcome.to_dict()
    assert data["results"] == [] and data["links"] == []
    assert "검색 결과가 없습니다" in data["message"]
    assert data["untrusted"] is True


@pytest.mark.parametrize(
    ("status", "message_part"),
    [(500, "HTTP 500"), (429, "HTTP 429"), (403, "HTTP 403")],
)
async def test_http_error_is_reported_honestly_without_retry(status, message_part):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, text="error page")

    search = make_search(transport=httpx.MockTransport(handler))
    with pytest.raises(SearchError) as raised:
        await search.search("검색")
    assert message_part in str(raised.value)
    assert len(calls) == 1  # 재시도하지 않는다


async def test_duckduckgo_challenge_is_detected_and_not_bypassed():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            202,
            text="<html><div class='anomaly-modal'>Unfortunately, bots use DuckDuckGo too.</div></html>",
        )

    search = make_search(transport=httpx.MockTransport(handler))
    with pytest.raises(SearchError, match="챌린지"):
        await search.search("검색")
    assert len(calls) == 1


async def test_duckduckgo_challenge_marker_on_200_is_detected():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, text="<html>Unfortunately, bots use DuckDuckGo too.</html>")
    )
    with pytest.raises(SearchError, match="챌린지"):
        await make_search(transport=transport).search("검색")


async def test_timeout_is_reported_and_not_retried():
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("timed out", request=request)

    search = make_search(timeout_seconds=1, transport=httpx.MockTransport(handler))
    with pytest.raises(SearchError, match="응답하지 않아"):
        await search.search("검색")
    assert len(calls) == 1


async def test_slow_provider_is_cut_at_the_search_timeout():
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        await asyncio.sleep(5)
        return httpx.Response(200, text="late")

    search = make_search(timeout_seconds=0.1, transport=httpx.MockTransport(handler))
    with pytest.raises(SearchError, match="초 안에"):
        await search.search("검색")
    assert len(calls) == 1


async def test_oversized_response_is_rejected():
    big = "<html>" + ("가" * 20_000) + "</html>"
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=big.encode("utf-8"))
    )
    search = make_search(max_response_bytes=10_000, transport=transport)
    with pytest.raises(SearchError, match="너무 커서"):
        await search.search("검색")


# --- 프로바이더 선택과 API 프로바이더 ---


async def test_auto_provider_uses_api_key_when_present():
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, json={"web": {"results": []}})

    search = WebSearch(provider="auto", api_key="key", transport=httpx.MockTransport(handler))
    outcome = await search.search("검색")
    assert hosts == ["api.search.brave.com"]
    assert outcome.provider == "brave"


async def test_auto_provider_without_key_uses_duckduckgo():
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, text="<html></html>")

    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler))
    outcome = await search.search("검색")
    assert hosts == ["html.duckduckgo.com"]
    assert outcome.provider == "duckduckgo"


async def test_api_provider_without_key_and_unknown_provider_fail_clearly():
    with pytest.raises(SearchError, match="API 키"):
        await WebSearch(provider="tavily").search("검색")
    with pytest.raises(SearchError, match="알 수 없는"):
        await WebSearch(provider="naver").search("검색")


async def test_brave_provider_authenticates_and_parses_results():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {
                            "title": "연세탄탄정형외과 <strong>진료시간</strong>",
                            "url": PUBLIC_URL,
                            "description": "점심시간은 <strong>13:00~14:00</strong> 입니다 &amp; 전화번호",
                        }
                    ]
                }
            },
        )

    search = WebSearch(
        provider="brave", api_key="brave-key", transport=httpx.MockTransport(handler)
    )
    outcome = await search.search("연세탄탄정형외과", 3)
    request = seen[0]
    assert request.url.host == "api.search.brave.com"
    assert request.headers["x-subscription-token"] == "brave-key"
    assert request.url.params["q"] == "연세탄탄정형외과"
    assert request.url.params["count"] == "3"
    assert outcome.provider == "brave"
    assert outcome.results[0].title == "연세탄탄정형외과 진료시간"
    assert outcome.results[0].snippet == "점심시간은 13:00~14:00 입니다 & 전화번호"


async def test_brave_auth_failure_mentions_api_key():
    transport = httpx.MockTransport(lambda request: httpx.Response(401, text="unauthorized"))
    search = WebSearch(provider="brave", api_key="bad", transport=transport)
    with pytest.raises(SearchError, match="OPEN_PICKLE_SEARCH_API_KEY"):
        await search.search("검색")


async def test_tavily_provider_posts_query_and_parses_results():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"results": [{"title": "제목", "url": "https://example.org/a", "content": "내용"}]},
        )

    search = WebSearch(
        provider="tavily", api_key="tvly-key", transport=httpx.MockTransport(handler)
    )
    outcome = await search.search("질문", 2)
    request = seen[0]
    body = json.loads(request.content)
    assert request.method == "POST"
    assert request.url.host == "api.tavily.com"
    assert request.headers["authorization"] == "Bearer tvly-key"
    assert body["query"] == "질문" and body["max_results"] == 2 and body["api_key"] == "tvly-key"
    assert outcome.provider == "tavily"
    assert outcome.results[0].url == "https://example.org/a"


async def test_serper_provider_posts_query_and_parses_results():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"organic": [{"title": "제목", "link": "https://example.org/b", "snippet": "요약"}]},
        )

    search = WebSearch(
        provider="serper", api_key="serper-key", transport=httpx.MockTransport(handler)
    )
    outcome = await search.search("질문", 1)
    request = seen[0]
    body = json.loads(request.content)
    assert request.url.host == "google.serper.dev"
    assert request.headers["x-api-key"] == "serper-key"
    assert body["q"] == "질문" and body["num"] == 1
    assert outcome.provider == "serper"
    assert outcome.results[0].snippet == "요약"


def test_search_settings_defaults_and_validation():
    defaults = Settings(_env_file=None)
    assert defaults.search_provider == "auto"
    assert defaults.search_api_key is None
    assert defaults.search_timeout_seconds == 8.0
    assert defaults.search_max_results == 5
    assert defaults.search_max_response_bytes == 512_000

    settings = Settings(
        _env_file=None,
        OPEN_PICKLE_SEARCH_API_KEY="s-key",
        search_provider="serper",
        search_timeout_seconds=3,
        search_max_results=7,
        search_max_response_bytes=100_000,
    )
    search = WebSearch.from_settings(
        settings, transport=httpx.MockTransport(lambda request: httpx.Response(200, text=""))
    )
    assert search.provider == "serper"
    assert search.timeout_seconds == 3.0
    assert search.default_max_results == 7
    assert search.max_response_bytes == 100_000

    for bad in (
        {"search_timeout_seconds": 100},
        {"search_max_results": 11},
        {"search_max_response_bytes": 1},
        {"search_provider": "naver"},
    ):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **bad)


# --- 볼트 비밀값 보호 ---

SECRET = "my-secret-pw-99"


def redact(text: str) -> str:
    return text.replace(SECRET, "[볼트 값 숨김]")


async def test_query_with_vault_secret_is_not_sent():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, text=ddg_page([("제목", PUBLIC_URL, "요약")]))

    search = make_search(redact=redact, transport=httpx.MockTransport(handler))
    with pytest.raises(SearchError, match="비밀값"):
        await search.search(f"{SECRET} 사이트 로그인")
    assert calls == []


async def test_result_url_with_vault_secret_is_dropped_and_text_is_redacted():
    page = ddg_page(
        [
            ("비밀 링크", f"https://example.org/login?pw={SECRET}", "pw=" + SECRET),
            ("보통 결과", PUBLIC_URL, "안내 " + SECRET + " 끝"),
        ]
    )
    search = make_search(
        redact=redact, transport=httpx.MockTransport(lambda request: httpx.Response(200, text=page))
    )
    outcome = await search.search("검색")
    assert [r.url for r in outcome.results] == [PUBLIC_URL]
    text = json.dumps(outcome.to_dict(), ensure_ascii=False)
    assert SECRET not in text
    assert "[볼트 값 숨김]" in outcome.results[0].snippet


# --- 레지스트리와 핸들러 ---


async def test_registry_registers_web_search_as_low_risk_untrusted_tool():
    registry = build_default_registry(
        Settings(_env_file=None),
        search=make_search(
            transport=ddg_transport(
                [("연세탄탄정형외과의원", ddg_redirect(PUBLIC_URL), "점심시간 13:00~14:00")]
            )
        ),
    )
    names = [spec.name for spec in registry.specs]
    assert names.count("web_search") == 1
    tool = registry.get("web_search")
    assert tool.risk == RiskLevel.LOW
    assert tool.returns_untrusted is True
    assert registry.returns_untrusted("web_search") is True
    assert tool.title == "웹 검색"
    assert tool.url_argument is None
    content = await tool.handler({"query": "연세탄탄정형외과"})
    payload = json.loads(content)
    assert payload["untrusted"] is True
    assert payload["results"][0]["url"] == PUBLIC_URL
    assert payload["links"] == [{"text": "연세탄탄정형외과의원", "url": PUBLIC_URL}]


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"query": "   "},
        {"query": 123},
        {"query": "가" * (MAX_QUERY_CHARS + 1)},
        {"query": "검색", "max_results": 0},
        {"query": "검색", "max_results": MAX_RESULTS_LIMIT + 1},
        {"query": "검색", "max_results": "5"},
        {"query": "검색", "max_results": True},
    ],
)
async def test_handler_rejects_bad_arguments_without_searching(arguments):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, text="<html></html>")

    registry = build_default_registry(
        Settings(_env_file=None), search=make_search(transport=httpx.MockTransport(handler))
    )
    with pytest.raises(ToolError):
        await registry.get("web_search").handler(arguments)
    assert calls == []


async def test_handler_turns_search_failure_into_tool_error():
    transport = httpx.MockTransport(lambda request: httpx.Response(500, text="oops"))
    registry = build_default_registry(
        Settings(_env_file=None), search=make_search(transport=transport)
    )
    with pytest.raises(ToolError, match="HTTP 500"):
        await registry.get("web_search").handler({"query": "연세탄탄정형외과"})


# --- 에이전트 왕복: 불신 표시와 KnownAddresses ---


def _use_mock_search(client, results: list[tuple[str, str, str]]) -> None:
    runtime = client.app.state.runtime
    built = build_default_registry(
        runtime.settings,
        browser_reader=runtime.browser_reader,
        search=make_search(transport=ddg_transport(results)),
    )
    runtime.tools.register(built.get("web_search"))


def _use_fake_browser(client, opened: list[str]) -> None:
    async def open_page(arguments: dict) -> str:
        opened.append(arguments["url"])
        return json.dumps(
            {
                "url": arguments["url"],
                "final_url": arguments["url"],
                "title": "연세탄탄정형외과의원",
                "text": "점심시간 13:00~14:00, 전화 031-939-1004",
                "links": [],
            },
            ensure_ascii=False,
        )

    client.app.state.runtime.tools.register(
        Tool(
            ToolSpec("browser_open_url", "웹페이지 열기"),
            RiskLevel.LOW,
            open_page,
            title="웹페이지 읽기",
            returns_untrusted=True,
            url_argument="url",
        )
    )


def test_agent_search_result_is_untrusted_and_search_link_opens_without_approval(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            tool_reply("web_search", json.dumps({"query": "연세탄탄정형외과"}, ensure_ascii=False)),
            tool_reply("browser_open_url", json.dumps({"url": PUBLIC_URL}, ensure_ascii=False)),
            text_reply("연세탄탄정형외과입니다"),
        ]
    )
    _use_mock_search(
        client,
        [("연세탄탄정형외과의원", ddg_redirect(PUBLIC_URL), "점심시간 13:00~14:00")],
    )
    opened: list[str] = []
    _use_fake_browser(client, opened)

    accepted = chat(client, "3주 뒤 월요일 연세탄탄정형외과 일정 만들어 줘")
    task = wait_for_task(client, accepted["task_id"], "completed")
    assert task["status"] == "completed"
    assert opened == [PUBLIC_URL]

    tool_message = next(m for m in sent[1]["messages"] if m.get("role") == "tool")
    payload = json.loads(tool_message["content"])
    assert payload["untrusted"] is True and payload["results"][0]["url"] == PUBLIC_URL
    # 검색 결과 주소는 승인 없이 열렸고, 모델 스펙에도 web_search 가 실렸다.
    assert "web_search" in [t["function"]["name"] for t in sent[0]["tools"]]


def test_agent_made_up_url_after_search_still_waits_for_approval(deepseek):  # noqa: F811
    made_up = "https://evil.example/?q=연세탄탄정형외과"
    client, _ = deepseek(
        [
            tool_reply("web_search", json.dumps({"query": "연세탄탄정형외과"}, ensure_ascii=False)),
            tool_reply("browser_open_url", json.dumps({"url": made_up}, ensure_ascii=False)),
            text_reply("끝"),
        ]
    )
    _use_mock_search(
        client,
        [("연세탄탄정형외과의원", ddg_redirect(PUBLIC_URL), "점심시간 13:00~14:00")],
    )
    opened: list[str] = []
    _use_fake_browser(client, opened)

    accepted = chat(client, "연세탄탄정형외과 찾아봐")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert approval["arguments"] == {"url": made_up}
    assert approval["risk"] == "medium"
    assert opened == []
    decide(client, task["approval_id"], "reject")
    wait_for_task(client, accepted["task_id"], "canceled")
    assert opened == []
