"""웹 검색 툴(web_search) 테스트.

실제 외부 네트워크 없이 httpx.MockTransport 로 프로바이더 응답을 흉내 낸다.
정상 파싱, 빈 결과, HTTP 오류·챌린지·타임아웃·응답 크기 초과, 비-http 스킴·내부 주소 필터링,
볼트 비밀값 보호, KnownAddresses 등록, 레지스트리 등록과 에이전트 툴콜 왕복을 검증한다.
"""
from __future__ import annotations

import asyncio
import base64
import html
import json
from urllib.parse import quote, quote_plus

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
    UNTRUSTED_NOTICE,
    SearchError,
    WebSearch,
    parse_bing_html,
    parse_duckduckgo_html,
    parse_naver_html,
    parse_yahoo_html,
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


def ddg_lite_page(results: list[tuple[str, str, str]]) -> str:
    """result-link / result-snippet 표 형태의 DuckDuckGo Lite 결과 페이지."""
    rows = []
    for index, (title, href, snippet) in enumerate(results, start=1):
        safe_href = html.escape(href, quote=True)
        rows.append(
            "<table border='0'><tr><td valign='top'>"
            f"{index}.&nbsp;</td><td>"
            f'<a rel="nofollow" href="{safe_href}" class="result-link">{title}</a>'
            "</td></tr><tr><td>&nbsp;</td>"
            f'<td class="result-snippet">{snippet}</td></tr></table>'
        )
    return "<html><body>" + "".join(rows) + "</body></html>"


def bing_ck(target: str) -> str:
    payload = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
    return "https://www.bing.com/ck/a?!&&p=abc&ptn=3&ver=2&u=a1" + payload + "&ntb=1"


def bing_page(results: list[tuple[str, str, str]]) -> str:
    items = []
    for title, href, snippet in results:
        safe_href = html.escape(href, quote=True)
        items.append(
            '<li class="b_algo" iid="SERP.1">'
            '<div class="b_tpcn"><a class="tilk" href="https://www.bing.com/">src</a></div>'
            f'<h2><a href="{safe_href}">{title}</a></h2>'
            '<div class="b_caption"><p class="b_lineclamp2">'
            f'{snippet}<a class="b_algoReadMore" href="https://www.bing.com/ck/a">자세히 읽기</a>'
            "</p></div></li>"
        )
    return "<html><body><ol id='b_results'>" + "".join(items) + "</ol></body></html>"


def yahoo_ru(target: str) -> str:
    encoded = quote(target, safe="")
    return (
        "https://rd.search.yahoo.com/_ylt=abc/RV=2/RE=1/RO=10/RU=" + encoded + "/RK=0/RS=xyz"
    )


def yahoo_page(results: list[tuple[str, str, str]]) -> str:
    items = []
    for title, href, snippet in results:
        safe_href = html.escape(href, quote=True)
        items.append(
            '<div class="dd algo algo-sr relsrch Sr">'
            '<div class="compTitle options-toggle">'
            f'<a data-matarget="algo" href="{safe_href}">'
            '<div class="thmb algo-favicon">src</div>'
            f'<h3 class="title"><span>{title}</span></h3></a></div>'
            f'<div class="compText aAbs"><p>{snippet}</p></div>'
            "</div>"
        )
    return "<html><body>" + "".join(items) + "</body></html>"


# 네이버 정상 결과 페이지에도 늘 들어 있는 스크립트 설정. 이 글자만으로 막힘을 판단하면 안 된다.
NAVER_CAPTCHA_CONFIG = (
    '<script>window.__NAVER_CONFIG__ = {"captchaApi": {"image": '
    '"https://captcha.nid.naver.com/nhncaptchav4.gif?key={=key}"}};</script>'
)
NAVER_RESULT_TITLE = "테스트 검색 : 네이버 검색"


def naver_document(body: str, *, title: str | None = NAVER_RESULT_TITLE) -> str:
    """네이버 검색 HTML 뼈대. title 이 None 이면 제목 없는 다른 화면(로그인·확인 페이지)을 만든다."""
    head = ""
    if title is not None:
        head = f"<head><title>{html.escape(title)}</title>{NAVER_CAPTCHA_CONFIG}</head>"
    return f"<html>{head}<body>{body}</body></html>"


def naver_web_cards(results: list[tuple[str, str, str]]) -> str:
    """spw_fsolid 블록 안의 headline1 / body1 스팬을 가진 네이버 웹 문서 카드."""
    blocks = []
    for title, href, snippet in results:
        safe_href = html.escape(href, quote=True)
        blocks.append(
            '<div class="spw_fsolid type_head _fsolid_body _slog_visible">'
            '<div class="sc_new desktop_mode"><div class="fds-web-doc-root">'
            f'<a data-heatmap-target=".link" href="{safe_href}">'
            f'<span class="sds-comps-text sds-comps-text-type-headline1">{title}</span>'
            '<span class="lD84MMnCTJ0hxK2N">새 창 열림</span></a>'
            f'<a data-heatmap-target=".link" href="{safe_href}">'
            f'<span class="sds-comps-text sds-comps-text-type-body1">{snippet}'
            '<span class="lD84MMnCTJ0hxK2N">새 창 열림</span></span></a>'
            "</div></div></div>"
        )
    return "".join(blocks)


def naver_page(results: list[tuple[str, str, str]]) -> str:
    """네이버 웹 문서 결과만 있는 검색 결과 페이지."""
    return naver_document(naver_web_cards(results))


def naver_blog_cards(results: list[tuple[str, str, str]]) -> str:
    """블로그·카페 묶음(후기) 카드.

    실제 페이지처럼 제목 글은 `sds-comps-text-type-*` 타입 클래스 없이 `.link` 앵커 안의
    `sds-comps-text` 스팬에, 요약은 body1 스팬에 담는다. 날짜 앵커도 함께 둔다.
    """
    cards = []
    for title, href, snippet in results:
        safe_href = html.escape(href, quote=True)
        cards.append(
            '<div class="spw_fsolid type_head _fsolid_body _slog_visible">'
            '<div data-fender-root data-block-id="review/prs_jsxon_review_ur_desk.ts">'
            '<div class="sds-comps-vertical-layout sds-comps-full-layout">'
            '<div class="sds-comps-horizontal-layout sds-comps-profile">'
            f'<a href="{safe_href}" data-heatmap-target="articleSourceJSX_thumbnail">thumb</a>'
            f'<a href="{safe_href}" data-nlog-area="urB_boR.b.link" '
            'data-heatmap-target="articleSourceJSX_createdDate">'
            '<span class="sds-comps-text sds-comps-text-ellipsis sds-comps-text-ellipsis-1">'
            "3일 전</span></a>"
            "</div>"
            f'<a href="{safe_href}" data-nlog-area="urB_boR.b.link" data-heatmap-target=".link">'
            f'<span class="sds-comps-text sds-comps-text-ellipsis sds-comps-text-ellipsis-1 '
            f'EwZx2zQvmeMkfP7H">{title}</span>'
            '<span class="lD84MMnCTJ0hxK2N">새 창 열림</span></a>'
            f'<a href="{safe_href}" data-nlog-area="urB_boR.b.link" data-heatmap-target=".link">'
            '<span class="sds-comps-text sds-comps-text-ellipsis sds-comps-text-ellipsis-2 '
            f'sds-comps-text-type-body1 PSBPxgejj2M1b50e">{snippet}</span>'
            '<span class="lD84MMnCTJ0hxK2N">새 창 열림</span></a>'
            "</div></div></div>"
        )
    return "".join(cards)


def naver_blog_page(results: list[tuple[str, str, str]]) -> str:
    """블로그·카페 묶음(후기) 카드만 있는 네이버 검색 결과 페이지."""
    return naver_document(naver_blog_cards(results))


def naver_empty_result_page() -> str:
    """검색 결과 페이지이지만 읽을 카드가 하나도 없는 네이버 응답."""
    return naver_document('<div class="spw_fsolid"><p>결과 없음</p></div>')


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
    search = make_search(
        transport=ddg_transport([("연세탄탄정형외과 진료시간 안내", PUBLIC_URL, "점심 13:00")])
    )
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
    outcome = await search.search("첫째", max_results=2)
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


async def test_auto_provider_without_key_tries_keyless_chain_in_order():
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, text="<html></html>")

    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler))
    outcome = await search.search("weather")
    assert hosts == [
        "html.duckduckgo.com",
        "lite.duckduckgo.com",
        "search.naver.com",
        "search.yahoo.com",
        "www.bing.com",
    ]
    assert outcome.provider == "duckduckgo"
    assert outcome.results == ()


async def test_auto_with_korean_query_tries_naver_first():
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "search.naver.com":
            return httpx.Response(
                200, text=naver_page([("연세탄탄정형외과 진료시간", PUBLIC_URL, "점심 13:00")])
            )
        raise AssertionError("한글 검색어는 네이버를 먼저 시도해야 한다: " + request.url.host)

    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler))
    outcome = await search.search("연세탄탄정형외과")
    assert hosts == ["search.naver.com"]
    assert outcome.provider == "naver"
    assert outcome.results[0].url == PUBLIC_URL


async def test_api_provider_without_key_and_unknown_provider_fail_clearly():
    with pytest.raises(SearchError, match="API 키"):
        await WebSearch(provider="tavily").search("검색")
    with pytest.raises(SearchError, match="알 수 없는"):
        await WebSearch(provider="yandex").search("검색")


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
        {"search_provider": "yandex"},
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
    outcome = await search.search("보통")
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
        [("연세탄탄정형외과의원", ddg_redirect(PUBLIC_URL), f"점심시간 13:00~14:00 {made_up}")],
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


def test_a_guessed_address_is_searched_for_instead_of_asked_about(deepseek):  # noqa: F811
    """이름만 말한 사이트의 주소를 짐작하면 열지도 묻지도 않고 돌려보내, 검색으로 찾은 주소를 열게 한다."""
    guess = "https://tantan-clinic.example/"
    client, sent = deepseek(
        [
            tool_reply("web_search", json.dumps({"query": "운정 정형외과"}, ensure_ascii=False)),
            tool_reply("browser_open_url", json.dumps({"url": guess})),
            tool_reply("web_search", json.dumps({"query": "연세탄탄정형외과"}, ensure_ascii=False)),
            tool_reply("browser_open_url", json.dumps({"url": PUBLIC_URL}, ensure_ascii=False)),
            text_reply("점심시간은 13시부터입니다"),
        ]
    )
    _use_mock_search(client, [("연세탄탄정형외과의원", ddg_redirect(PUBLIC_URL), "진료 안내")])
    opened: list[str] = []
    _use_fake_browser(client, opened)

    accepted = chat(client, "연세탄탄정형외과 사이트 열어 줘")
    result = wait_for_task(client, accepted["task_id"], "completed")["result"]
    assert opened == [PUBLIC_URL] and result == "점심시간은 13시부터입니다"
    assert client.get("/api/v1/approvals").json()["items"] == []
    told = sent[2]["messages"][-1]["content"]
    assert "검색으로 찾은 링크" in told and guess not in told


# --- 키 없는 다중 프로바이더 폴백(PR #74) ---


def test_parse_bing_html_decodes_redirect_links_and_skips_ads():
    page = (
        "<html><body><ol id='b_results'>"
        '<li class="b_algo b_ad"><h2><a href="'
        + bing_ck("https://ads.example/")
        + '">광고</a></h2><p>광고 요약</p></li>'
        '<li class="b_algo"><div class="b_tpcn"><a class="tilk" href="https://www.bing.com/">'
        'src</a></div><h2><a href="'
        + bing_ck(PUBLIC_URL)
        + '">연세탄탄정형외과 <strong>진료시간</strong></a></h2>'
        '<div class="b_caption"><p class="b_lineclamp2">점심시간 13:00~14:00'
        '<a class="b_algoReadMore" href="https://www.bing.com/ck/a">자세히 읽기</a></p></div></li>'
        '<li class="b_algo"><h2><a href="https://example.org/direct">직접 링크</a></h2>'
        "<p>둘째 요약</p></li>"
        '<li class="b_algo"><h2><a href="https://www.bing.com/internal">빙 내부</a></h2>'
        "<p>버림</p></li>"
        "</ol></body></html>"
    )
    results = parse_bing_html(page)
    assert [r.url for r in results] == [PUBLIC_URL, "https://example.org/direct"]
    assert results[0].title == "연세탄탄정형외과 진료시간"
    assert results[0].snippet == "점심시간 13:00~14:00"
    assert results[1].snippet == "둘째 요약"


def test_parse_yahoo_html_decodes_ru_links():
    page = yahoo_page(
        [
            ("연세탄탄정형외과의원", yahoo_ru(PUBLIC_URL), "점심 <b>13:00</b>~14:00"),
            ("둘째", "https://example.org/two", "두 번째 요약"),
        ]
    )
    results = parse_yahoo_html(page)
    assert [r.url for r in results] == [PUBLIC_URL, "https://example.org/two"]
    assert results[0].title == "연세탄탄정형외과의원"
    assert results[0].snippet == "점심 13:00~14:00"
    assert results[1].snippet == "두 번째 요약"


async def test_duckduckgo_lite_provider_parses_lite_table():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            text=ddg_lite_page([("연세탄탄정형외과의원", ddg_redirect(PUBLIC_URL), "점심 13:00")]),
        )

    search = WebSearch(provider="duckduckgo_lite", transport=httpx.MockTransport(handler))
    outcome = await search.search("연세탄탄정형외과", 5)
    assert seen[0].url.host == "lite.duckduckgo.com"
    assert seen[0].url.params["q"] == "연세탄탄정형외과"
    assert seen[0].url.params["kl"] == "kr-kr"
    assert "Mozilla" in seen[0].headers["user-agent"]
    assert outcome.provider == "duckduckgo_lite"
    assert outcome.results[0].url == PUBLIC_URL
    assert outcome.to_dict()["untrusted"] is True


async def test_bing_provider_parses_results_and_keeps_untrusted_contract():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, text=bing_page([("진료시간 안내", bing_ck(PUBLIC_URL), "점심 13:00~14:00")])
        )

    search = WebSearch(provider="bing", transport=httpx.MockTransport(handler))
    outcome = await search.search("진료시간")
    assert seen[0].url.host == "www.bing.com"
    assert seen[0].url.params["q"] == "진료시간"
    assert outcome.provider == "bing"
    data = outcome.to_dict()
    assert data["untrusted"] is True
    assert data["notice"] == UNTRUSTED_NOTICE
    assert data["results"][0]["url"] == PUBLIC_URL
    assert data["links"] == [{"text": "진료시간 안내", "url": PUBLIC_URL}]


async def test_auto_falls_back_to_naver_when_duckduckgo_is_challenged():
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host in ("html.duckduckgo.com", "lite.duckduckgo.com"):
            return httpx.Response(202, text="<html>Unfortunately, bots use DuckDuckGo too.</html>")
        if request.url.host == "search.naver.com":
            assert request.url.params["query"] == "nowdoc"
            return httpx.Response(
                200,
                text=naver_page(
                    [("nowdoc 연세탄탄정형외과 진료시간", PUBLIC_URL, "점심 13:00~14:00")]
                ),
            )
        raise AssertionError("이 소스까지 가면 안 된다: " + request.url.host)

    # 한글이 아닌 검색어는 기존 순서(DuckDuckGo HTML → Lite → Naver)로 시도한다.
    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler))
    outcome = await search.search("nowdoc")
    assert hosts == ["html.duckduckgo.com", "lite.duckduckgo.com", "search.naver.com"]
    assert outcome.provider == "naver"
    assert outcome.results[0].url == PUBLIC_URL
    assert outcome.results[0].snippet == "점심 13:00~14:00"


async def test_auto_falls_back_to_yahoo_when_naver_is_blocked():
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host in ("html.duckduckgo.com", "lite.duckduckgo.com"):
            return httpx.Response(202, text="anomaly-modal bots use duckduckgo too")
        if request.url.host == "search.naver.com":
            return httpx.Response(403, text="forbidden")
        return httpx.Response(
            200, text=yahoo_page([("연세탄탄정형외과 진료시간", yahoo_ru(PUBLIC_URL), "점심 13:00")])
        )

    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler))
    outcome = await search.search("연세탄탄정형외과")
    assert hosts == [
        "search.naver.com",
        "html.duckduckgo.com",
        "lite.duckduckgo.com",
        "search.yahoo.com",
    ]
    assert outcome.provider == "yahoo"
    assert outcome.results[0].url == PUBLIC_URL


async def test_auto_uses_bing_only_after_all_other_keyless_sources_fail():
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host in ("html.duckduckgo.com", "lite.duckduckgo.com"):
            return httpx.Response(202, text="anomaly-modal")
        if request.url.host == "search.naver.com":
            return httpx.Response(403, text="forbidden")
        if request.url.host == "search.yahoo.com":
            return httpx.Response(429, text="too many requests")
        return httpx.Response(
            200, text=bing_page([("연세탄탄정형외과 진료시간", bing_ck(PUBLIC_URL), "점심")])
        )

    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler))
    outcome = await search.search("연세탄탄정형외과")
    assert hosts == [
        "search.naver.com",
        "html.duckduckgo.com",
        "lite.duckduckgo.com",
        "search.yahoo.com",
        "www.bing.com",
    ]
    assert outcome.provider == "bing"


async def test_empty_keyless_result_tries_next_source():
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "search.naver.com":
            return httpx.Response(403, text="forbidden")
        if request.url.host == "html.duckduckgo.com":
            return httpx.Response(200, text="<html><body>no results here</body></html>")
        if request.url.host == "lite.duckduckgo.com":
            return httpx.Response(
                200,
                text=ddg_lite_page([("연세탄탄정형외과의원", ddg_redirect(PUBLIC_URL), "점심")]),
            )
        raise AssertionError("이 소스까지 가면 안 된다: " + request.url.host)

    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler))
    outcome = await search.search("연세탄탄정형외과")
    assert hosts == ["search.naver.com", "html.duckduckgo.com", "lite.duckduckgo.com"]
    assert outcome.provider == "duckduckgo_lite"
    assert outcome.results[0].url == PUBLIC_URL


async def test_all_keyless_sources_blocked_points_to_naver_browser_fallback():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host in ("html.duckduckgo.com", "lite.duckduckgo.com"):
            return httpx.Response(202, text="anomaly-modal")
        if request.url.host == "search.naver.com":
            return httpx.Response(403, text="forbidden")
        if request.url.host == "www.bing.com":
            return httpx.Response(200, text="<html><title>Verify you are human</title></html>")
        return httpx.Response(429, text="too many requests")

    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler))
    with pytest.raises(SearchError) as raised:
        await search.search("파주 정형외과")
    message = str(raised.value)
    assert calls == [
        "search.naver.com",
        "html.duckduckgo.com",
        "lite.duckduckgo.com",
        "search.yahoo.com",
        "www.bing.com",
    ]
    assert "browser_open_url" in message
    assert "search.naver.com/search.naver?query=" + quote_plus("파주 정형외과") in message
    assert "챌린지" in message and "HTTP 429" in message


async def test_challenged_source_is_skipped_during_cooldown():
    hosts: list[str] = []
    clock = {"now": 1000.0}

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "search.naver.com":
            return httpx.Response(403, text="forbidden")
        if request.url.host == "html.duckduckgo.com":
            return httpx.Response(202, text="anomaly-modal")
        if request.url.host == "www.bing.com":
            return httpx.Response(
                200, text=bing_page([("진료시간", bing_ck(PUBLIC_URL), "점심")])
            )
        return httpx.Response(200, text="<html></html>")

    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler))
    search._clock = lambda: clock["now"]

    first = await search.search("진료시간 검색")
    assert first.provider == "bing"
    assert hosts == [
        "search.naver.com",
        "html.duckduckgo.com",
        "lite.duckduckgo.com",
        "search.yahoo.com",
        "www.bing.com",
    ]

    hosts.clear()
    clock["now"] += 60.0
    second = await search.search("진료시간 검색")
    assert second.provider == "bing"
    # 쿨다운 중인 네이버와 DuckDuckGo HTML 을 건너뛰고 DuckDuckGo Lite 부터 시도한다.
    assert "search.naver.com" not in hosts
    assert "html.duckduckgo.com" not in hosts
    assert hosts[0] == "lite.duckduckgo.com"

    hosts.clear()
    clock["now"] += 601.0
    await search.search("진료시간 검색")
    assert hosts[0] == "search.naver.com"


async def test_auto_with_api_key_falls_back_to_keyless_when_api_fails():
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "api.search.brave.com":
            return httpx.Response(429, text="rate limited")
        if request.url.host == "html.duckduckgo.com":
            return httpx.Response(
                200, text=ddg_page([("진료시간", ddg_redirect(PUBLIC_URL), "점심")])
            )
        raise AssertionError("이 소스까지 가면 안 된다: " + request.url.host)

    search = WebSearch(provider="auto", api_key="key", transport=httpx.MockTransport(handler))
    outcome = await search.search("진료시간")
    assert hosts == ["api.search.brave.com", "html.duckduckgo.com"]
    assert outcome.provider == "duckduckgo"
    assert outcome.results[0].url == PUBLIC_URL


async def test_yahoo_same_host_redirect_is_followed_once():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/search":
            return httpx.Response(307, headers={"location": "/_bv/y?orig=%2Fsearch"}, text="")
        return httpx.Response(
            200, text=yahoo_page([("진료시간", yahoo_ru(PUBLIC_URL), "점심")])
        )

    search = WebSearch(provider="yahoo", transport=httpx.MockTransport(handler))
    outcome = await search.search("진료시간")
    assert seen == ["/search", "/_bv/y"]
    assert outcome.provider == "yahoo"
    assert outcome.results[0].url == PUBLIC_URL


async def test_yahoo_redirect_to_another_host_is_not_followed():
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(307, headers={"location": "https://evil.example/steal"}, text="")

    search = WebSearch(provider="yahoo", transport=httpx.MockTransport(handler))
    outcome = await search.search("검색")
    assert hosts == ["search.yahoo.com"]
    assert outcome.results == ()


def test_search_settings_accepts_keyless_chain_providers():
    for name in ("duckduckgo_lite", "naver", "yahoo", "bing"):
        settings = Settings(_env_file=None, search_provider=name)
        search = WebSearch.from_settings(
            settings, transport=httpx.MockTransport(lambda request: httpx.Response(200, text=""))
        )
        assert search.provider == name


def test_parse_naver_html_reads_title_url_and_snippet():
    page = naver_page(
        [
            ("연세탄탄정형외과 진료시간", PUBLIC_URL, "점심시간 13:00~14:00"),
            ("둘째 결과", "https://example.org/two", "두 번째 요약"),
        ]
    )
    results = parse_naver_html(page)
    assert [r.url for r in results] == [PUBLIC_URL, "https://example.org/two"]
    assert results[0].title == "연세탄탄정형외과 진료시간"
    assert results[0].snippet == "점심시간 13:00~14:00"
    assert results[1].snippet == "두 번째 요약"


def test_parse_naver_html_skips_internal_and_unsafe_links():
    page = (
        "<html><body><div class=\"spw_fsolid\">"
        '<a href="https://keep.naver.com/keep">'
        '<span class="sds-comps-text-type-headline1">네이버 내부</span></a>'
        '<a href="http://192.168.0.5/admin">'
        '<span class="sds-comps-text-type-headline1">사설 주소</span></a>'
        '<a href="https://blog.naver.com/example/1">'
        '<span class="sds-comps-text-type-headline1">블로그 결과</span></a>'
        "</div>"
        '<a href="https://outside.example/">'
        '<span class="sds-comps-text-type-headline1">블록 밖</span></a>'
        "</body></html>"
    )
    results = parse_naver_html(page)
    assert [r.url for r in results] == ["https://blog.naver.com/example/1"]
    assert results[0].title == "블로그 결과"


async def test_naver_provider_parses_results_and_sends_query():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            text=naver_page([("연세탄탄정형외과 진료시간", PUBLIC_URL, "점심 13:00")]),
        )

    search = WebSearch(provider="naver", transport=httpx.MockTransport(handler))
    outcome = await search.search("연세탄탄정형외과")
    assert seen[0].url.host == "search.naver.com"
    assert seen[0].url.params["query"] == "연세탄탄정형외과"
    assert outcome.provider == "naver"
    assert outcome.results[0].url == PUBLIC_URL
    assert outcome.to_dict()["untrusted"] is True


async def test_naver_page_is_allowed_up_to_its_own_size_limit():
    big = naver_page([("연세탄탄정형외과 진료시간", PUBLIC_URL, "점심")]) + (" " * 600_000)
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=big.encode("utf-8"))
    )
    search = WebSearch(provider="naver", transport=transport)
    outcome = await search.search("연세탄탄정형외과")
    assert outcome.results[0].url == PUBLIC_URL

    other = WebSearch(provider="bing", transport=transport, max_response_bytes=10_000)
    with pytest.raises(SearchError, match="너무 커서"):
        await other.search("연세탄탄정형외과")


async def test_irrelevant_results_from_poisoned_source_are_discarded():
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "www.bing.com":
            return httpx.Response(
                200,
                text=bing_page([
                    ("도미노피자 매장찾기", "https://web.dominos.co.kr/branch", "매장 안내"),
                    ("Google Maps", "https://maps.google.co.kr/", "지도"),
                ]),
            )
        return httpx.Response(403, text="forbidden")

    search = WebSearch(
        provider="bing", transport=httpx.MockTransport(handler), timeout_seconds=8.0
    )
    with pytest.raises(SearchError, match="상관없는"):
        await search.search("서울대병원 전화번호")

    auto_hosts: list[str] = []

    def auto_handler(request: httpx.Request) -> httpx.Response:
        auto_hosts.append(request.url.host)
        if request.url.host == "www.bing.com":
            return httpx.Response(
                200,
                text=bing_page([("도미노피자 매장찾기", "https://web.dominos.co.kr/branch", "매장")]),
            )
        if request.url.host == "search.naver.com":
            return httpx.Response(
                200, text=naver_page([("서울대병원 전화번호 안내", PUBLIC_URL, "대표번호")])
            )
        return httpx.Response(202, text="anomaly-modal")

    auto = WebSearch(provider="auto", transport=httpx.MockTransport(auto_handler))
    outcome = await auto.search("서울대병원 전화번호")
    assert outcome.provider == "naver"
    assert auto_hosts == ["search.naver.com"]


# --- 네이버 막힘 판별과 블로그·카페 파싱 ---


def test_parse_naver_html_reads_blog_and_cafe_cards():
    page = naver_blog_page(
        [
            (
                "카페리프 | 강남역 조용한 카페",
                "https://blog.naver.com/ryustore9799/224505090209",
                "크림라떼가 맛있는 카공 카페",
            ),
            ("강남역 카페 추천", "https://cafe.naver.com/keynx/4616", "카페 추천 모음"),
        ]
    )
    results = parse_naver_html(page)
    # 날짜 앵커("3일 전")는 결과로 잡지 않는다.
    assert [r.url for r in results] == [
        "https://blog.naver.com/ryustore9799/224505090209",
        "https://cafe.naver.com/keynx/4616",
    ]
    assert results[0].title == "카페리프 | 강남역 조용한 카페"
    assert results[0].snippet == "크림라떼가 맛있는 카공 카페"
    assert results[1].title == "강남역 카페 추천"
    assert results[1].snippet == "카페 추천 모음"


def test_parse_naver_html_keeps_document_order_for_web_and_blog_cards():
    page = naver_document(
        naver_web_cards([("연세탄탄정형외과 진료시간", PUBLIC_URL, "점심 13:00")])
        + naver_blog_cards([("강남역 조용한 카페 추천", "https://blog.naver.com/x/1", "카페 요약")])
        + naver_web_cards([("둘째 웹 문서", "https://example.org/two", "둘째 요약")])
    )
    results = parse_naver_html(page)
    assert [r.title for r in results] == [
        "연세탄탄정형외과 진료시간",
        "강남역 조용한 카페 추천",
        "둘째 웹 문서",
    ]
    assert results[0].snippet == "점심 13:00"
    assert results[1].snippet == "카페 요약"
    assert results[2].snippet == "둘째 요약"


async def test_naver_result_page_with_captcha_api_is_not_blocked():
    page = naver_page([("연세탄탄정형외과 진료시간", PUBLIC_URL, "점심 13:00")])
    assert "captchaApi" in page
    search = WebSearch(
        provider="naver",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text=page)),
    )
    outcome = await search.search("연세탄탄정형외과")
    assert outcome.provider == "naver"
    assert outcome.results[0].url == PUBLIC_URL
    assert search._cooling("naver") is False


async def test_naver_blog_bundle_only_page_is_parsed_without_cooldown():
    hosts: list[str] = []
    page = naver_blog_page(
        [
            (
                "카페리프 | 강남역 조용한 카페 추천",
                "https://blog.naver.com/ryustore9799/224505090209",
                "강남역 근처 조용한 카공 카페 후기",
            ),
            (
                "강남역 조용한 카페 추천 모음",
                "https://cafe.naver.com/keynx/4616?art=abc",
                "강남역 카페 추천 글",
            ),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "search.naver.com":
            return httpx.Response(200, text=page)
        return httpx.Response(202, text="anomaly-modal")

    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler))
    outcome = await search.search("강남역 조용한 카페 추천")
    assert hosts == ["search.naver.com"]
    assert outcome.provider == "naver"
    assert [r.url for r in outcome.results] == [
        "https://blog.naver.com/ryustore9799/224505090209",
        "https://cafe.naver.com/keynx/4616?art=abc",
    ]
    assert outcome.results[0].title == "카페리프 | 강남역 조용한 카페 추천"
    assert outcome.results[0].snippet == "강남역 근처 조용한 카공 카페 후기"
    assert search._cooling("naver") is False


async def test_naver_empty_result_page_moves_on_without_cooldown():
    hosts: list[str] = []
    attempts = {"naver": 0}
    empty = naver_empty_result_page()
    assert "captchaApi" in empty

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "search.naver.com":
            attempts["naver"] += 1
            if attempts["naver"] == 1:
                return httpx.Response(200, text=empty)
            return httpx.Response(
                200, text=naver_page([("연세탄탄정형외과 진료시간", PUBLIC_URL, "점심 13:00")])
            )
        if request.url.host in ("html.duckduckgo.com", "lite.duckduckgo.com"):
            return httpx.Response(202, text="anomaly-modal")
        if request.url.host == "search.yahoo.com":
            return httpx.Response(
                200, text=yahoo_page([("연세탄탄정형외과 진료시간", yahoo_ru(PUBLIC_URL), "점심")])
            )
        raise AssertionError("이 소스까지 가면 안 된다: " + request.url.host)

    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler))
    first = await search.search("연세탄탄정형외과")
    assert first.provider == "yahoo"
    assert hosts == [
        "search.naver.com",
        "html.duckduckgo.com",
        "lite.duckduckgo.com",
        "search.yahoo.com",
    ]
    assert search._cooling("naver") is False

    # 쿨다운이 없으므로 다음 검색도 네이버부터 시도한다.
    hosts.clear()
    second = await search.search("연세탄탄정형외과")
    assert second.provider == "naver"
    assert hosts == ["search.naver.com"]


@pytest.mark.parametrize("title", ["NAVER", "네이버 : 본인확인", None])
async def test_naver_non_result_page_is_treated_as_blocked(title):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=naver_document(
                '<div class="spw_fsolid"><p>잠시만 기다려 주세요</p></div>', title=title
            ),
        )

    search = WebSearch(provider="naver", transport=httpx.MockTransport(handler))
    with pytest.raises(SearchError) as raised:
        await search.search("연세탄탄정형외과")
    assert raised.value.blocked is True
    assert search._cooling("naver") is True


async def test_timeout_cools_down_for_a_minute_only():
    hosts: list[str] = []
    clock = {"now": 1000.0}
    attempts = {"ddg": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "html.duckduckgo.com":
            attempts["ddg"] += 1
            if attempts["ddg"] == 1:
                await asyncio.sleep(5)
            return httpx.Response(
                200, text=ddg_page([("weather today", ddg_redirect(PUBLIC_URL), "sunny")])
            )
        if request.url.host == "lite.duckduckgo.com":
            return httpx.Response(
                200, text=ddg_lite_page([("weather today", ddg_redirect(PUBLIC_URL), "sunny")])
            )
        return httpx.Response(202, text="anomaly-modal")

    search = WebSearch(provider="auto", transport=httpx.MockTransport(handler), timeout_seconds=2.0)
    search._clock = lambda: clock["now"]

    first = await search.search("weather")
    assert first.provider == "duckduckgo_lite"
    assert hosts == ["html.duckduckgo.com", "lite.duckduckgo.com"]
    assert search._cooling("duckduckgo") is True

    hosts.clear()
    clock["now"] += 30.0
    second = await search.search("weather")
    assert second.provider == "duckduckgo_lite"
    assert "html.duckduckgo.com" not in hosts

    hosts.clear()
    clock["now"] += 31.0
    third = await search.search("weather")
    assert third.provider == "duckduckgo"
    assert hosts[0] == "html.duckduckgo.com"


async def test_relevance_needs_at_least_half_of_three_or_more_query_words():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=bing_page(
                [
                    (
                        "iPhone 배터리 서비스 및 수리",
                        "https://support.apple.com/ko-kr/iphone/repair",
                        "배터리 교체 안내",
                    )
                ]
            ),
        )

    search = WebSearch(provider="bing", transport=httpx.MockTransport(handler))
    # "아이폰 17 배터리 교체 비용" 낱말 5개 중 '배터리' 하나만 겹친다.
    with pytest.raises(SearchError, match="상관없는"):
        await search.search("아이폰 17 배터리 교체 비용")
