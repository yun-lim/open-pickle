"""페이지가 나중에 불러오는 내용까지 읽는다 (#47 P0-3)."""
from __future__ import annotations

import os
import time

import pytest

from app.tools.browser_worker import WebPageReader

from .test_browser_egress import connect_public_to_local, public_resolver, serve  # noqa: F401

PAGE = """<body>메뉴<p id=now></p><script>
now.textContent = Intl.DateTimeFormat().resolvedOptions().timeZone
onload = () => setTimeout(async () => document.body.append(await (await fetch('/data')).text()), 100)
</script>"""


pytestmark = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)


async def read(port, host="page.site"):
    reader = WebPageReader(resolver=public_resolver, connect=connect_public_to_local)
    try:
        return (await reader.read(f"http://{host}:{port}/")).to_dict()
    finally:
        await reader.close()


async def test_reader_waits_for_data_loaded_after_the_page(serve):  # noqa: F811
    def respond(host, path):
        if path == "/data":
            time.sleep(0.5)
            return "text/plain; charset=utf-8", "현재 기온 -3도"
        return "text/html; charset=utf-8", PAGE

    web, _ = serve(respond)
    text = (await read(web))["text"]
    assert "현재 기온 -3도" in text
    assert "Asia/Seoul" in text


async def test_reader_unfolds_hours_only_on_place_pages(serve):  # noqa: F811
    folded = (
        "<body><a href='#' role=button aria-expanded=false onclick=\"this.textContent="
        "'월 09:00 - 20:00 13:00 - 14:00 휴게시간'\">오늘 휴무 펼쳐보기</a></body>"
    )
    web, _ = serve(lambda host, path: ("text/html; charset=utf-8", folded))
    assert "13:00 - 14:00 휴게시간" in (await read(web, "pcmap.place.naver.com"))["text"]
    assert (await read(web))["text"] == "오늘 휴무 펼쳐보기"


async def test_reader_includes_large_frames_but_not_small_or_hidden_ones(serve):  # noqa: F811
    frames = {
        "/list": "<a href='/cafe/1'>첫째 카페 · 영업 중 · 리뷰 120</a>",
        "/ad": "광고",
        "/captcha": "숨은 글",
    }
    page = (
        "<body>지도 메뉴 <a href='/home'>홈</a>"
        "<iframe src='http://list.site:PORT/list' width=400 height=600></iframe>"
        "<iframe src='/ad' width=300 height=100></iframe>"
        "<iframe src='/captcha' width=400 height=600 style='visibility:hidden'></iframe></body>"
    )
    ports = []

    def respond(host, path):
        body = frames.get(path) or page.replace("PORT", str(ports[0]))
        return "text/html; charset=utf-8", body

    web, _ = serve(respond)
    ports.append(web)
    result = await read(web)
    assert result["text"].startswith("지도 메뉴") and "첫째 카페 · 영업 중" in result["text"]
    assert "광고" not in result["text"] and "숨은 글" not in result["text"]
    assert [link["url"] for link in result["links"]] == [
        f"http://list.site:{web}/cafe/1",
        f"http://page.site:{web}/home",
    ]
