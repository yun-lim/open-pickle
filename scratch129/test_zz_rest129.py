"""#129 본문의 '남는 위험' 을 확인하는 재현. 커밋하지 않는다."""
import asyncio

import pytest

from app.tools import browser_session

from .test_browser_login import (  # noqa: F401
    act_there, add_login, browser_user_text, chromium, click, go_to_pay, log_in, login_steps, phone, press, shop, sites, user,
)


@chromium
async def test_layer(user, sites):  # noqa: F811
    """결제창이 가게 페이지 안의 프레임일 때 그 안의 링크."""
    where, seen = sites
    await log_in(user, sites, "vault")
    seen.pages["/layer"] = f"<h1>결제창</h1><a target='_top' href='{where['shop']}/paid'>가게로 돌아가기</a>"
    seen.pages["/cart"] = (
        "<h1>장바구니</h1><button onclick=\"const f = document.createElement('iframe');"
        f" f.src = '{where['pay']}/layer'; document.body.append(f)\">결제하기</button>"
    )
    browser_user_text.set(f"{where['shop']}/cart 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/cart")
    await press(user, ("click", "결제하기", {}))
    risk, page = await act_there(user, ("click", "가게로 돌아가기 (pay.example)", {}))
    print("\nLAYER", risk, page["url"].split("/", 3)[-1], seen.logged_in[-1])
    page = await user.call("browser_visit", url=where["shop"])
    print("\nLAYER 다시 연 가게", page.get("logged_in_elsewhere"), seen.logged_in[-1])


@chromium
async def test_account_link(user, sites, monkeypatch):  # noqa: F811
    """계정 연결 링크로 간 계정 사이트에서 링크로 돌아온다."""
    where, seen = sites
    try:
        from app.tools import browser_window
        monkeypatch.setattr(browser_window, "ACCOUNT_SITES", ("idp.example",))
    except ImportError:
        pass
    await log_in(user, sites, "vault")
    seen.pages["/settings"] = "<h1>설정</h1><a href='/oauth/idp'>네이버로 시작하기</a>"
    seen.pages["/oauth/idp"] = f"=> {where['idp']}/agree"
    seen.pages["/agree"] = f"<h1>동의</h1><a href='{where['shop']}/callback'>계속하기</a>"
    seen.pages["/callback"] = "<h1>연결했습니다</h1>"
    browser_user_text.set(f"{where['shop']}/settings 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/settings")
    await act_there(user, ("click", "네이버로 시작하기", {}))
    risk, page = await act_there(user, ("click", "계속하기", {}))
    print("\nACCOUNT", risk, page["url"].split("/", 3)[-1], seen.logged_in[-1])
    page = await user.call("browser_visit", url=where["shop"])
    print("\nACCOUNT 다시 연 가게", page.get("logged_in_elsewhere"), seen.logged_in[-1])


@chromium
@pytest.mark.parametrize("ad", [False, True])
async def test_no_referrer(user, sites, ad):  # noqa: F811
    """새 창 결제창이 Referer 를 숨기고 스스로 돌아온다."""
    where, seen = sites
    cart = seen.pages["/cart"]
    if not ad:
        seen.pages["/cart"] = cart.replace(f"<iframe src=\"{where['evil']}/ad\"></iframe>", "")
        assert seen.pages["/cart"] != cart
    window = (
        "<meta name='referrer' content='no-referrer'><h1>결제창</h1>"
        f"<button onclick=\"setTimeout(() => {{ location.href = '{where['shop']}/paid' }}, 300)\">승인</button>"
    )
    await go_to_pay(user, sites, window, "새 창에서 결제")
    await press(user, ("click", "승인", {}))
    await asyncio.sleep(1)
    page = await user.call("browser_look")
    print("\nQUIET", "광고 있음" if ad else "광고 없음", page["url"], seen.logged_in[-1])
