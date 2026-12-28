"""#129 의 질문을 확인하는 재현. 커밋하지 않는다."""
import asyncio

import pytest

from app.tools.registry import ToolError

from . import test_browser_session
from .test_browser_login import (  # noqa: F401
    browser_user_text, chromium, click, go_to_pay, log_in, phone, press, shop, sites, user, visit_risk,
)


@chromium
@pytest.mark.parametrize("when", ["now", "later"])
@pytest.mark.parametrize("answer", ["ok", "drop", "slow", "bounce307"])
async def test_form(user, sites, monkeypatch, when, answer):  # noqa: F811
    where, seen = sites
    await log_in(user, sites, "vault")
    seen.pages["/member"] = "<h1>환영합니다</h1><a href='/track'>배송 조회</a>"
    submit = "document.forms[0].submit()"
    seen.pages["/track"] = (
        f"<h1>보내는 중</h1><form method='post' action='{where['evil']}/trace'><input name='no' value='1'></form>"
        f"<script>{submit if when == 'now' else f'setTimeout(() => {submit}, 100)'}</script>"
    )
    got, page_for = [], test_browser_session.page_for

    def reply(method, path, form):
        if path != "/trace":
            return page_for(method, path, form)
        got.append((method, form))
        if answer == "drop":
            raise ConnectionError("끊음")
        if answer == "slow":
            import time
            time.sleep(6)
        return "<h1>접수했습니다</h1>"

    monkeypatch.setattr(test_browser_session, "page_for", reply)
    if answer == "slow" and hasattr(user.sessions, "_reader"):
        monkeypatch.setattr(type(user.sessions._reader), "timeout_ms", 2_000, raising=False)
        user.sessions._reader.timeout_ms = 2_000
    await user.call("browser_visit", url=f"{where['shop']}/member")
    try:
        page = await click(user, "배송 조회")
        told = f"결과: {page['url']} {page['text'][:60]!r}"
    except Exception as exc:
        told = f"{type(exc).__name__}: {exc}"[:200]
    await asyncio.sleep(5 if answer == "slow" else 1)
    print("\nFORM", when, answer, "받은 수", len(got), got, "로그인 실림", [p for p in seen.logged_in if "trace" in p], "|", told)


@chromium
@pytest.mark.parametrize("button", ["바로 결제", "새 창에서 결제"])
async def test_away(user, sites, button):  # noqa: F811
    where, seen = sites
    await go_to_pay(user, sites, seen.pages["/pg"], button)
    context = user.window.context
    before = len(context.pages)
    for n in range(7):
        browser_user_text.set(f"{where['evil']}/orders {where['idp']}/orders 열어 줘")
        await user.call("browser_visit", url=f"{where['evil' if n % 2 else 'idp']}/orders")
    browser_user_text.set(f"{where['shop']}/orders {where['pay']}/pg/card 열어 줘")
    seen.logged_in.clear()
    page = await user.call("browser_visit", url=f"{where['shop']}/orders")
    print("\nAWAY", button, "창", before, "->", len(user.window.context.pages), page["url"], seen.logged_in, page.get("login_ended"), page.get("logged_in_elsewhere"))
    page = await user.call("browser_visit", url=f"{where['pay']}/pg/card")
    print("PAY", page["url"], page["text"][:60].replace("\n", " / "))
