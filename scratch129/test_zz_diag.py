"""#129 의 returns_through 실패를 가리는 재현. 커밋하지 않는다."""
import asyncio

import pytest

from app.approvals import assess_risk
from app.tools.registry import ToolError, ToolUnsure

from .test_browser_login import (  # noqa: F401
    act_there, browser_user_text, chromium, go_to_pay, log_in, phone, press, shop, sites, user,
)

HAND = (
    "<p>돌아온 창</p><script>document.write(opener ? 'opener 있음' : 'opener 없음');"
    "if (opener) {{ opener.location.href = '{shop}/paid'; window.close() }}</script>"
)


async def step(user, name):
    arguments = {**user.arguments(("click", name, {})), "site": user.page["site"]}
    risk = assess_risk(user.tools["browser_act"], arguments)
    try:
        await user.call("browser_act", **arguments)
    except (ToolError, ToolUnsure) as exc:
        return f"{risk} {type(exc).__name__}"
    return f"{risk} ok"


async def told(user, seen, case):
    await asyncio.sleep(1)
    page = await user.call("browser_look")
    text = " ".join(page["text"].split())[:60]
    print("\nDIAG", case, "|", page["url"].split("/", 3)[-1], "|", text, "|", seen.logged_in[-1], "|", list(seen)[-3:])


@chromium
@pytest.mark.parametrize("at", ["shop", "pay"])
async def test_link(user, sites, at):  # noqa: F811
    where, seen = sites
    seen.pages["/hand"] = HAND.format(**where)
    await go_to_pay(user, sites, f"<h1>결제창</h1><a href='{where[at]}/hand'>다음으로</a>", "새 창에서 결제")
    risk = await step(user, "다음으로")
    await told(user, seen, f"결제창의 링크 -> {at} {risk}")


@chromium
@pytest.mark.parametrize("name", ["다음으로", "결제하기"])
async def test_own_popup(user, sites, name):  # noqa: F811
    """가게가 연 가게의 새 창에서 링크를 누르면 원래 창을 옮기고 닫힌다."""
    where, seen = sites
    seen.pages["/hand"] = HAND.format(**where)
    seen.pages["/coupon"] = f"<h1>쿠폰</h1><a href='/hand'>{name}</a>"
    seen.pages["/basket"] = f"<h1>장바구니</h1><button onclick=\"window.open('{where['shop']}/coupon')\">쿠폰 고르기</button>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/basket 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/basket")
    page = await press(user, ("click", "쿠폰 고르기", {}))
    assert page["url"].endswith("/coupon")
    risk = await step(user, name)
    await told(user, seen, f"가게 창의 링크 {risk}")


@chromium
async def test_itself(user, sites):  # noqa: F811
    """결제창이 누르지 않아도 스스로 원래 창을 옮기고 닫힌다."""
    where, seen = sites
    go = f"opener.location.href = '{where['shop']}/paid'; window.close()"
    await go_to_pay(user, sites, f"<h1>결제창</h1><script>setTimeout(() => {{ {go} }}, 5000)</script>", "새 창에서 결제")
    await asyncio.sleep(5)
    await told(user, seen, "결제창이 스스로")
