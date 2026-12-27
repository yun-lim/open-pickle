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


@pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)
async def test_reader_waits_for_data_loaded_after_the_page(serve):  # noqa: F811
    def respond(host, path):
        if path == "/data":
            time.sleep(0.5)
            return "text/plain; charset=utf-8", "현재 기온 -3도"
        return "text/html; charset=utf-8", PAGE

    web, _ = serve(respond)
    reader = WebPageReader(resolver=public_resolver, connect=connect_public_to_local)
    try:
        page = await reader.read(f"http://weather.site:{web}/")
    finally:
        await reader.close()
    text = page.to_dict()["text"]
    assert "현재 기온 -3도" in text
    assert "Asia/Seoul" in text
