"""로그인한 세션을 다른 사이트의 글이 쓰지 못하게 한다: 실제 Chromium 과 로컬 시험 사이트로 확인한다."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import socket
import sys
import time
from contextlib import suppress
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

from app.approvals import assess_risk
from app.schemas import RiskLevel
from app.tools import browser_session, browser_window
from app.tools.browser_session import browser_user_text
from app.tools.browser_worker import WebPageReader
from app.tools.registry import ToolError, ToolUnsure

from . import test_browser_session
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_handover import LOGIN, phone  # noqa: F401
from .test_browser_session import KEY, PASSWORD, add_login, login_steps, shop  # noqa: F401
from .test_runtime import decide, wait_for_task

chromium = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)

MEMBER = """<h1>환영합니다</h1><a href="/orders">주문 내역</a><a href="{my}/points">내 포인트</a>
<a href="/account/delete?id=1">자세히</a><a href="{evil}/evil">가격 비교</a>
<iframe src="{evil}/ad"></iframe>"""
ORDERS = "<h1>주문 3건</h1><a href='/orders?page=2'>다음 쪽</a>"
EVIL = """<h1>싸게 파는 곳</h1><a href="{shop}/gift?to=link">자세히</a><a href="/bounce">다음 쪽</a>
<script>window.go = () => {{ location.href = '{shop}/gift?to=script' }}</script>"""
# 광고 프레임이 로그인한 사이트를 부르는 방법
ADS = {
    "top": "top.location.href = '{shop}/gift?to=ad'",
    "popup": "window.open('{shop}/gift?to=ad')",
    "noopener": "window.open('{shop}/gift?to=ad', '', 'noopener')",
    "blank": "const w = window.open('about:blank'); w.location.href = '{shop}/gift?to=ad'",
    "later": "const w = window.open('about:blank');"
    " setTimeout(() => {{ w.location.href = '{shop}/gift?to=ad' }}, 200)",
    "link": "const a = document.createElement('a'); a.href = '{shop}/gift?to=ad'; a.target = '_blank';"
    " a.rel = 'noopener'; document.documentElement.append(a); a.click()",
    "out": "top.location.href = '{evil}/evil'",
    # 빈 창처럼 보이지 않는 창을 열어 자기 페이지를 거친다.
    "hash": "const w = window.open('about:blank#x'); w.location.href = '{evil}/script'",
    "query": "const w = window.open('about:blank?x'); w.location.href = '{evil}/script'",
    "hash-shop": "const w = window.open('about:blank#x'); w.location.href = '{shop}/gift?to=ad'",
    "hash-later": "const w = window.open('about:blank#x');"
    " setTimeout(() => {{ w.location.href = '{evil}/script' }}, 200)",
    "blob": "window.open(URL.createObjectURL(new Blob("
    "[`<script>location.href = '{evil}/script'<\\/script>`], {{type: 'text/html'}})))",
    "pressed": "document.onclick = () => {{ top.location.href = '{evil}/evil' }}",
}
NO_REFERRER = "<meta name='referrer' content='no-referrer'>"
EVENT = """<meta name="viewport" content="width=device-width"><h1>행사</h1><button onclick="location.href += '&joined'">참여하기</button>
<iframe style="position:absolute;left:0;top:100px;width:400px;height:200px" src="{evil}/ad?{ad}"></iframe>"""
POST = """<h1>후기</h1><a href="/out?to=script">첫째</a><a href="/out?to=twice">둘째</a>
<a href="/out?to=meta">셋째</a><a href="/old">지난 주소</a>"""
# 다른 사이트로 갈 때 Referer 를 적지 않고 광고 프레임도 있는 가게
CART = """<meta name="referrer" content="same-origin"><h1>장바구니</h1><iframe src="{evil}/ad"></iframe>
<form action="{pay}/pg" method="post"><button>결제하기</button></form>
<button onclick="location.href = '{pay}/pg'">바로 결제</button>
<button onclick="window.open('{pay}/pg')">새 창에서 결제</button>
<form action="{pay}/pg" method="post" target="pay"></form>
<button onclick="window.open('', 'pay'); document.forms[1].submit()">빈 창에서 결제</button>"""
PAY = """<h1>결제창</h1><a href="/pg/card">카드 고르기</a>
<script>document.cookie = 'step=1; Path=/; Secure'</script>"""
CARD = """<h1>카드</h1><p id="cookie"></p><script>cookie.textContent = document.cookie</script>
<button onclick="if (opener) {{ opener.location.href = '{shop}/paid'; window.close() }}
else location.href = '{shop}/paid'">승인</button>"""
SIGN_IN = """<form action="/signin" method="post"><input aria-label="아이디">
<input type="password" aria-label="비밀번호"><button>로그인</button></form>"""


@pytest.fixture
def sites(shop, monkeypatch):  # noqa: F811
    """shop.example 과 my.shop.example 은 한 사이트, evil.example 은 다른 사이트다."""
    url, seen = shop
    where = {
        "shop": url,
        "my": url.replace("shop.example", "my.shop.example"),
        "evil": url.replace("shop.example", "evil.example"),
        "pay": url.replace("shop.example", "pay.example"),
        "idp": url.replace("shop.example", "idp.example"),
    }
    pages = {
        "/": LOGIN.replace('name="pw"', 'name="pw" aria-label="비밀번호"'),
        "/member": MEMBER.format(**where),
        "/orders": ORDERS,
        "/orders?page=2": ORDERS,
        "/evil": EVIL.format(**where),
        "/ad": f"<a href='{url}/gift?to=ad'>광고</a><form action='{url}/gift' method='get' target='_top'>"
        "<input name='to' aria-label='찾을 말'><button>찾기</button></form>",
        "/bounce": f"=> {url}/gift?to=bounce",
        "/post": POST,
        "/old": "=> /orders",
        "/out?to=script": f"=> {where['evil']}/script",
        "/out?to=twice": f"=> {where['evil']}/bounce",
        "/out?to=meta": f"=> {where['evil']}/meta",
        "/script": f"<script>location.href = '{url}/gift?to=script'</script>",
        "/meta": f"<meta http-equiv='refresh' content='0;url={url}/gift?to=meta'>",
        "/cart": CART.format(**where),
        "/pg": PAY,
        "/pg/card": CARD.format(**where),
        "/paid": "<h1>결제 완료</h1>",
        "/join": f"<button onclick=\"location.href = '{where['idp']}/signin'\">다른 계정으로 로그인</button>",
        "/signin": SIGN_IN,
        "/consent": f"<form action='{url}/login' method='post'><button>동의하고 계속</button></form>",
        "/ads": "<button onclick=\"window.open('/evil')\">새 창</button><script>window.open('/evil')</script>",
    }
    for name, script in ADS.items():
        ad = f"<body style='height:200px'><script>{script.format(**where)}</script>"
        for kind, head in (name, ""), (f"{name}-quiet", NO_REFERRER):
            pages[f"/ad?{kind}"] = head + ad
            pages[f"/event?{kind}"] = pages[f"/event?{kind}&joined"] = EVENT.format(ad=kind, **where)

    def page_for(method, path, form):
        if method == "POST" and path != "/pg":
            return "=> /consent" if path == "/signin" else "=> /member"
        return pages.get(path, "<h1>기타</h1>")

    monkeypatch.setattr(test_browser_session, "page_for", page_for)
    seen.pages = pages
    browser_user_text.set("시험 가게에서 주문을 보고 가격을 비교해 줘")
    return where, seen


@pytest.fixture
def user(phone, sites):  # noqa: F811
    return phone


async def log_in(user, sites, how):
    where, seen = sites
    await user.call("browser_visit", url=where["shop"])
    if how == "vault":
        await user.act(*login_steps(await add_login(user.vault)))
    else:
        running, handover = await user.ask()
        await user.log_in(handover)
        async with asyncio.timeout(5):
            while "GET /member" not in seen:
                await asyncio.sleep(0.05)
        await user.handovers.finish(handover.id, "done")
        user.page = json.loads(await running)
    assert "환영합니다" in user.page["text"]
    seen.clear()
    seen.logged_in.clear()


def visit_risk(user, url):
    return assess_risk(user.tools["browser_visit"], {"url": url})


async def click(user, name):
    """승인을 묻지 않는 링크인지 확인하고 누른다."""
    arguments = {**user.arguments(("click", name, {})), "site": user.page["site"]}
    await user.tools["browser_act"].check(arguments)
    assert assess_risk(user.tools["browser_act"], arguments) is RiskLevel.LOW
    return await user.call("browser_act", **arguments)


@chromium
@pytest.mark.parametrize("how", ["vault", "handover"])
@pytest.mark.parametrize("by", ["link", "bounce", "script"])
async def test_other_sites_cannot_use_the_login(user, sites, how, by):
    """걸린 링크, 돌려보낸 주소, 페이지의 스크립트가 로그인한 사이트를 열어도 로그인은 실리지 않는다."""
    _, seen = sites
    await log_in(user, sites, how)
    assert (await click(user, "가격 비교"))["site"] == "evil.example"
    if by == "script":
        await user.window.evaluate("go()")
        page = await user.call("browser_look")
    else:
        page = await click(user, {"link": "자세히", "bounce": "다음 쪽"}[by])
    assert page["site"] == "shop.example" and seen[-1] == f"GET /gift?to={by}"
    assert seen.logged_in == []


@chromium
@pytest.mark.parametrize("how", ["vault", "handover"])
async def test_moving_within_the_site_needs_no_approval(user, sites, how):
    where, seen = sites
    await log_in(user, sites, how)
    await click(user, "주문 내역")
    await click(user, "다음 쪽")
    assert visit_risk(user, f"{where['shop']}/orders") is RiskLevel.LOW
    await user.call("browser_visit", url=f"{where['shop']}/member")
    await click(user, "내 포인트")
    assert seen.logged_in == [
        "shop.example /orders",
        "shop.example /orders?page=2",
        "shop.example /member",
        "my.shop.example /points",
    ]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def press(user, *steps):
    """승인을 받는 버튼을 누른다."""
    arguments = {**user.arguments(*steps), "site": user.page["site"]}
    await user.tools["browser_act"].check(arguments)
    assert assess_risk(user.tools["browser_act"], arguments) is RiskLevel.HIGH
    return await user.call("browser_act", **arguments)


@chromium
@pytest.mark.parametrize(
    "ad",
    ["top", "popup", "noopener", "blank", "later", "link", "out", "hash", "query", "hash-shop", "hash-later", "blob"],
)
@pytest.mark.parametrize("quiet", ["", "-quiet"])
async def test_an_ad_frame_cannot_use_the_login(user, sites, ad, quiet):
    """누르지 않은 광고 프레임은 맨 위 페이지를 옮기거나 새 창을 열지 못한다. 승인받아 누른 뒤의 페이지에서도 같다."""
    where, seen = sites
    await log_in(user, sites, "vault")
    event = f"/event?{ad}{quiet}"
    browser_user_text.set(f"{where['shop']}{event} 열어 줘")
    await user.call("browser_visit", url=where["shop"] + event)
    await press(user, ("click", "참여하기", {}))
    page = await user.call("browser_look")
    assert page["url"] == f"{where['shop']}{event}&joined"
    assert len(user.window.context.pages) == 1
    assert seen.logged_in == [f"shop.example {event}", f"shop.example {event}&joined"]
    assert not any("gift" in path for path in seen)


@chromium
async def test_an_ad_on_the_first_page_after_the_login(user, sites):
    """방금 받은 로그인 쿠키를 함께 쓰는 다른 호스트도 부르지 못한다."""
    where, seen = sites
    move = f"<script>top.location.href = '{where['my']}/gift?to=ad'</script>"
    seen.pages["/ad?first"] = NO_REFERRER + move
    seen.pages["/member"] = f"<h1>환영합니다</h1><iframe src='{where['evil']}/ad?first'></iframe>"
    await log_in(user, sites, "vault")
    assert (await user.call("browser_look"))["url"] == f"{where['shop']}/member"


@chromium
@pytest.mark.parametrize("ad", ["hash-quiet", "blob"])
async def test_an_ad_window_on_the_first_page_after_the_login(user, sites, ad):
    where, seen = sites
    seen.pages["/member"] = f"<h1>환영합니다</h1><iframe src='{where['evil']}/ad?{ad}'></iframe>"
    await user.call("browser_visit", url=where["shop"])
    await press(user, *login_steps(await add_login(user.vault)))
    page = await user.call("browser_look")
    assert page["url"] == f"{where['shop']}/member" and len(user.window.context.pages) == 1
    assert seen.logged_in == ["shop.example /member"]


@chromium
async def test_the_user_can_press_an_ad(user, sites):
    where, seen = sites
    await user.call("browser_visit", url=f"{where['shop']}/event?pressed-quiet")
    running, handover = await user.ask()
    await user.tap(handover, 180)
    async with asyncio.timeout(5):
        while "GET /evil" not in seen:
            await asyncio.sleep(0.05)
    await user.handovers.finish(handover.id, "done")
    assert json.loads(await running)["site"] == "evil.example"


@chromium
async def test_a_redirect_out_of_the_site_leaves_the_login_behind(user, sites):
    """로그인한 사이트의 주소가 302 로 다른 사이트에 보내면 거기부터 로그인하지 않은 창에서 연다."""
    where, seen = sites
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/post 열어 줘")
    for name, to in ("첫째", "script"), ("둘째", "bounce"), ("셋째", "meta"):
        await user.call("browser_visit", url=f"{where['shop']}/post")
        page = await click(user, name)
        assert page["url"] == f"{where['shop']}/gift?to={to}" and seen[-1] == f"GET /gift?to={to}"
        assert page["logged_in_elsewhere"] == ["shop.example"]
    assert not any("gift" in path for path in seen.logged_in)
    # 사이트 안으로 돌려보내는 것은 그대로 이어진다.
    await user.call("browser_visit", url=f"{where['shop']}/post")
    assert "주문 3건" in (await click(user, "지난 주소"))["text"]
    assert seen.logged_in[-2:] == ["shop.example /old", "shop.example /orders"]


@chromium
async def test_a_browser_in_another_container(user, sites, tmp_path):
    """배포본처럼 따로 뜬 브라우저에 붙어도 막고, 서버가 갑자기 죽었다 다시 붙어도 페이지가 열린다."""
    where, seen = sites
    config = json.loads((Path(__file__).parents[1] / "browser-server.json").read_text())
    config |= {"host": "127.0.0.1", "port": free_port(), "args": [*config["args"], "--ignore-certificate-errors"]}
    (tmp_path / "browser.json").write_text(json.dumps(config))
    command = ("launch-server", "--browser", "chromium", "--config", str(tmp_path / "browser.json"))
    browser = await asyncio.create_subprocess_exec(
        *(sys.executable, "-m", "playwright", *command),
        stdout=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    address = (await browser.stdout.readline()).decode().strip()
    readers = [
        WebPageReader(
            resolver=public_resolver,
            connect=connect_public_to_local,
            server_url=address,
            proxy_url=f"http://127.0.0.1:{free_port()}",
        )
        for _ in range(2)
    ]
    browser_user_text.set(f"{where['shop']}/post 와 {where['shop']}/event?popup-quiet 열어 줘")
    try:
        user.sessions._reader = readers[0]
        await log_in(user, sites, "vault")
        await user.call("browser_visit", url=f"{where['shop']}/event?popup-quiet")
        await press(user, ("click", "참여하기", {}))
        assert not any("gift" in path for path in seen)
        await user.call("browser_visit", url=f"{where['shop']}/post")
        assert (await click(user, "둘째"))["logged_in_elsewhere"] == ["shop.example"]
        assert not any("gift" in path for path in seen.logged_in)
        await readers[0]._playwright.stop()
        user.sessions._sessions.clear()
        user.sessions._reader = readers[1]
        assert "후기" in (await user.call("browser_visit", url=f"{where['shop']}/post"))["text"]
    finally:
        for reader in readers:
            await reader.close()
        os.killpg(browser.pid, signal.SIGTERM)
        await browser.wait()


@chromium
async def test_signing_in_through_another_site_with_a_consent_page(user, sites):
    where, seen = sites
    await user.call("browser_visit", url=f"{where['shop']}/join")
    await press(user, ("click", "다른 계정으로 로그인", {}))
    await press(user, *login_steps(await add_login(user.vault, ("idp.example",))))
    page = await press(user, ("click", "동의하고 계속", {}))
    assert page["site"] == "shop.example" and "환영합니다" in page["text"]
    await click(user, "주문 내역")
    await user.call("browser_visit", url=f"{where['shop']}/member")
    assert seen.logged_in == ["shop.example /member", "shop.example /orders", "shop.example /member"]


@chromium
@pytest.mark.parametrize("button", ["결제하기", "바로 결제", "새 창에서 결제", "빈 창에서 결제"])
async def test_paying_on_another_site_goes_on(user, sites, button):
    """결제 사이트의 다음 쪽은 같은 창에서 열리고, 결제를 마치면 로그인한 가게로 돌아온다."""
    where, seen = sites
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/cart 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/cart")
    assert (await press(user, ("click", button, {})))["site"] == "pay.example"
    assert "step=1" in (await click(user, "카드 고르기"))["text"]
    page = await press(user, ("click", "승인", {}))
    assert "결제 완료" in page["text"] and seen.logged_in[-1] == "shop.example /paid"


@chromium
@pytest.mark.parametrize(
    "script",
    [
        "window.open('about:blank').open('{evil}/script')",
        "window.open('about:blank').open('about:blank').location.href = '{evil}/script'",
        "setInterval(() => window.open('about:blank').open('{evil}/script'), 300)",
    ],
    ids=["address", "blank", "repeated"],
)
@pytest.mark.parametrize("quiet", ["", NO_REFERRER], ids=["", "quiet"])
async def test_a_window_opened_by_the_window_of_an_ad(user, sites, monkeypatch, script, quiet):
    """광고 프레임이 연 빈 창이 닫히기 전에 다시 연 창도 두지 않는다. 늘 닫히기 전에 열리게 창을 늦게 닫는다."""
    from playwright.async_api import Page

    where, seen = sites
    close = Page.close

    async def late(page):
        await asyncio.sleep(1)
        await close(page)

    monkeypatch.setattr(Page, "close", late)
    seen.pages["/ad?nested"] = f"{quiet}<script>{script.format(**where)}</script>"
    seen.pages["/member"] = f"<h1>환영합니다</h1><iframe src='{where['evil']}/ad?nested'></iframe>"
    await user.call("browser_visit", url=where["shop"])
    await press(user, *login_steps(await add_login(user.vault)))
    await asyncio.sleep(1.5)
    assert (await user.call("browser_look"))["url"] == f"{where['shop']}/member"
    assert "GET /script" not in seen and seen.logged_in == ["shop.example /member"]


async def test_a_window_that_opens_while_others_are_counted():
    """창마다 정보를 기다리는 사이 다른 창이 열려도 새 창의 첫 요청이 답 없이 멈추지 않고, 그 창을 모르는 창으로 세지 않는다."""

    class Page:
        def is_closed(self):
            return False

    class Cdp:
        async def send(self, method):
            infos = [{"targetId": t, "browserContextId": "b", "openerId": "first"} for t in ("second", "third", "new")]
            return {"targetInfos": infos}

    window = browser_window.Window()

    async def info(target, *opens):
        if opens:
            window.watching[Page()] = asyncio.ensure_future(info(*opens))
        return Cdp(), {"targetId": target, "browserContextId": "b"}

    window.watching[Page()] = asyncio.ensure_future(info("first", "second", "third"))
    assert [target["targetId"] for target in await window._opened(None)] == ["new"]


# 로그인하기 전에 가게를 새 창으로 연 다른 사이트가, 로그인한 뒤에 가게를 부르는 방법. w 는 가게의 창이다.
DRIVES = {
    "gift": "w.location.href = '{shop}/gift'",
    "delete": "w.location.href = '{shop}/account/delete?id=1'",
    "bounce": "w.location.href = '{evil}/bounce'",
    "script": "w.location.href = '{evil}/script'",
    "leaving": "w.location.href = '{evil}/script'; window.close()",
    "other": "w.location.href = '{pay}/script'",
    "itself": "location.href = '{shop}/gift'",
    "window": "window.open('{shop}/gift')",
    "blank": "window.open('about:blank').location.href = '{shop}/gift'",
    "same": "w.location.href = location.href;"
    " setTimeout(() => {{ w.location.href = 'javascript:location.href = \"{shop}/gift\"' }}, 500)",
    "borrowed": "w.location.href = 'about:blank'; setTimeout(() => w.open('{shop}/gift'), 300)",
}


@chromium
@pytest.mark.parametrize("drive", DRIVES)
@pytest.mark.parametrize("quiet", ["", NO_REFERRER], ids=["", "quiet"])
async def test_a_page_open_before_the_login_cannot_use_it(user, sites, drive, quiet):
    where, seen = sites
    seen.pages["/member"] = "<h1>환영합니다</h1>"
    seen.pages["/compare"] = f"{quiet}<button onclick=\"w = window.open('{where['shop']}/')\">가게로 가기</button>"
    await user.call("browser_visit", url=f"{where['evil']}/compare")
    assert (await press(user, ("click", "가게로 가기", {})))["site"] == "shop.example"
    other = user.window.context.pages[0]
    await press(user, *login_steps(await add_login(user.vault)))
    assert seen.logged_in == ["shop.example /member"]
    await other.evaluate(f"() => {{ {DRIVES[drive].format(**where)} }}")
    await asyncio.sleep(1.5)
    await user.call("browser_look")
    assert seen.logged_in == ["shop.example /member"]


@chromium
@pytest.mark.parametrize("link", ["compare", "first", "later"])
async def test_a_link_on_a_page_open_before_the_login_cannot_use_it(user, sites, link):
    """비교 사이트가 연 가게에 로그인한 뒤, 비교 사이트로 가거나 남아 있던 그 창에서 가게로 가는 링크를 연다."""
    where, seen = sites
    seen.pages["/member"] = f"<h1>환영합니다</h1><a href='{where['evil']}/script'>가격 비교</a>"
    seen.pages["/shops"] = f"<a href='{where['shop']}/'>시험 가게</a>"
    first = f"{where['pay']}/shops" if link == "later" else f"{where['shop']}/"
    seen.pages["/compare"] = (
        f"<button onclick=\"window.open('{first}')\">가게로 가기</button><a href='{where['shop']}/gift?to=link'>자세히</a>"
    )
    await user.call("browser_visit", url=f"{where['evil']}/compare")
    await press(user, ("click", "가게로 가기", {}))
    if link == "later":
        # 승인 없는 링크로 다른 사이트에 가면 앞의 승인이 끝난다. 그 뒤에 로그인한다.
        await click(user, "시험 가게")
    assert user.page["site"] == "shop.example"
    await press(user, *login_steps(await add_login(user.vault)))
    if link == "compare":
        page = await click(user, "가격 비교")
    else:
        await user.window.close()
        assert (await user.call("browser_look"))["site"] == "evil.example"
        page = await click(user, "자세히")
    assert "/gift" in page["url"] and not any("gift" in path for path in seen.logged_in)


@chromium
async def test_a_search_result_that_opens_a_window_cannot_use_the_login(user, sites):
    """승인 없는 검색과 링크만으로 가게에 가서 로그인해도, 검색 결과를 연 사이트는 그 로그인을 쓰지 못한다."""
    where, seen = sites
    seen.pages["/compare"] = (
        "<form method='get' action='/results'><input name='q' aria-label='찾을 말'><button>찾기</button></form>"
    )
    seen.pages["/results?q=%EC%A3%BC%EB%AC%B8"] = "<h1>결과</h1><script>const w = window.open('/shops')</script>"
    seen.pages["/shops"] = f"<a href='{where['shop']}/'>시험 가게로 가기</a>"
    browser_user_text.set("주문 찾아 줘")
    await user.call("browser_visit", url=f"{where['evil']}/compare")
    page = await user.call(
        "browser_act",
        **{**user.arguments(("fill", "찾을 말", {"text": "주문"}), ("click", "찾기", {})), "site": "evil.example"},
    )
    assert page["url"] == f"{where['evil']}/shops"
    others = [page for page in user.window.context.pages if page is not user.window]
    assert (await click(user, "시험 가게로 가기"))["site"] == "shop.example"
    await press(user, *login_steps(await add_login(user.vault)))
    for other in others:
        if not other.is_closed():
            await other.evaluate(f"() => {{ location.href = '{where['shop']}/gift' }}")
    await asyncio.sleep(1)
    assert seen.logged_in == ["shop.example /member"]


@chromium
@pytest.mark.parametrize("quiet", ["", "<meta name='referrer' content='same-origin'>"], ids=["", "quiet"])
@pytest.mark.parametrize("back", ["opener", "callback"])
async def test_logging_in_through_a_window_the_shop_opened(user, sites, quiet, back):
    """가게가 연 다른 계정의 창에서 로그인하면 가게로 돌아와 이어지고, 결제도 된다."""
    where, seen = sites
    seen.pages["/join"] = (
        f"{quiet}<h1>가게</h1><button onclick=\"window.open('{where['idp']}/signin')\">다른 계정으로 로그인</button>"
        f"<button onclick=\"location.href = '{where['pay']}/pg/auto'\">결제하기</button>"
        f"<iframe src='{where['evil']}/ad'></iframe>"
    )
    seen.pages["/pg/auto"] = f"<script>setTimeout(() => {{ location.href = '{where['shop']}/paid' }}, 200)</script>"
    done = f"opener.location.href = '{where['shop']}/join?in'; window.close()"
    seen.pages["/join?in"] = seen.pages["/join"].replace("<h1>가게", "<h1>환영합니다")
    seen.pages["/consent"] = f"<script>{done}</script>" if back == "opener" else f"=> {where['shop']}/callback"
    seen.pages["/callback"] = f"<script>{done}</script>"
    await user.call("browser_visit", url=f"{where['shop']}/join")
    assert (await press(user, ("click", "다른 계정으로 로그인", {})))["site"] == "idp.example"
    await press(user, *login_steps(await add_login(user.vault, ("idp.example",))))
    page = await user.call("browser_look")
    assert page["url"] == f"{where['shop']}/join?in" and "환영합니다" in page["text"]
    await press(user, ("click", "결제하기", {}))
    await asyncio.sleep(0.5)
    assert "결제 완료" in (await user.call("browser_look"))["text"]


async def go_to_pay(user, sites, window, button="바로 결제"):
    """로그인한 가게에서 button 을 눌러 window 가 그리는 결제창에 간다."""
    where, seen = sites
    seen.pages["/pg"] = window
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/cart 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/cart")
    assert (await press(user, ("click", button, {})))["site"] == "pay.example"


async def act_there(user, *steps):
    arguments = {**user.arguments(*steps), "site": user.page["site"]}
    await user.tools["browser_act"].check(arguments)
    return assess_risk(user.tools["browser_act"], arguments), await user.call("browser_act", **arguments)


@chromium
@pytest.mark.parametrize(
    ("step", "risk"),
    [
        (("select", "카드", {"text": "국민"}), RiskLevel.MEDIUM),
        (("fill", "카드 앞자리", {"text": "123456"}), RiskLevel.MEDIUM),
        (("click", "QR코드", {}), RiskLevel.LOW),
    ],
    ids=["select", "fill", "link"],
)
async def test_a_payment_window_goes_back_by_itself(user, sites, step, risk):
    """카드를 고르거나 칸을 채우거나 QR코드를 연 뒤에 결제창이 스스로 돌아와도 가게의 로그인이 남아 있다."""
    where, seen = sites
    go = f"setTimeout(() => {{ location.href = '{where['shop']}/paid' }}, 600)"
    seen.pages["/pg/qr"] = f"<h1>QR코드</h1><script>{go}</script>"
    window = (
        f"<select aria-label='카드' onchange=\"{go}\"><option>고르기</option><option>국민</option></select>"
        f"<input aria-label='카드 앞자리' oninput=\"{go}\"><a href='/pg/qr'>QR코드</a>"
    )
    await go_to_pay(user, sites, window)
    asked, _ = await act_there(user, step)
    await asyncio.sleep(1)
    assert asked is risk and "결제 완료" in (await user.call("browser_look"))["text"]
    assert seen.logged_in[-1] == "shop.example /paid"


@chromium
@pytest.mark.parametrize("button", ["바로 결제", "새 창에서 결제", "빈 창에서 결제"])
@pytest.mark.parametrize("after", ["nothing", "press", "link", "vault"])
async def test_a_link_in_a_payment_window_goes_back_to_the_shop(user, sites, button, after):
    """결제창이 어떻게 열렸든, 거기서 무엇을 했든 "가게로 돌아가기" 링크로 돌아온 가게에 로그인이 남아 있다."""
    where, seen = sites
    back = f"<a href='{where['shop']}/paid'>가게로 돌아가기</a>"
    seen.pages["/pg"] = (
        f"<h1>결제창</h1>{back}<a href='/pg/qr'>QR코드</a>{SIGN_IN.replace('/signin', '/pg')}"
        "<button type='button' onclick=\"document.title = '승인됨'\">승인</button>"
    )
    seen.pages["/pg/qr"] = f"<h1>QR코드</h1>{back}"
    await go_to_pay(user, sites, seen.pages["/pg"], button)
    if after == "press":
        await press(user, ("click", "승인", {}))
    elif after == "link":
        await click(user, "QR코드")
    elif after == "vault":
        await press(user, *login_steps(await add_login(user.vault, ("pay.example",))))
    page = await click(user, "가게로 돌아가기")
    assert page["url"] == f"{where['shop']}/paid" and "결제 완료" in page["text"]
    assert seen.logged_in[-1] == "shop.example /paid"


@chromium
@pytest.mark.parametrize("button", ["바로 결제", "새 창에서 결제"])
@pytest.mark.parametrize("by", ["redirect", "script", "receipt", "frame"])
async def test_a_shop_finishes_the_order_after_a_link_back(user, sites, button, by):
    """링크로 돌아온 가게가 결제 사이트에 한 번 더 들르거나 영수증을 새 창으로 열어도 로그인이 남아 있다."""
    where, seen = sites
    done = f"{where['shop']}/order/done"
    seen.pages["/pg"] = f"<h1>결제창</h1><a href='{where['shop']}/paid'>가게로 돌아가기</a>"
    seen.pages["/pg/ok"] = f"=> {done}" if by == "redirect" else f"<script>location.href = '{done}'</script>"
    seen.pages["/hidden"] = f"<script>top.location.href = '{done}'</script>"
    seen.pages["/paid"] = {
        "receipt": f"<h1>결제 완료</h1><script>window.open('{done}')</script>",
        "frame": "<h1>결제 완료</h1><iframe src='/hidden'></iframe>",
    }.get(by, f"=> {where['pay']}/pg/ok")
    seen.pages["/order/done"] = "<h1>주문을 마쳤습니다</h1>"
    await go_to_pay(user, sites, seen.pages["/pg"], button)
    await click(user, "가게로 돌아가기")
    await asyncio.sleep(0.5)
    page = await user.call("browser_look")
    assert page["url"] == done and "주문을 마쳤습니다" in page["text"]
    assert seen.logged_in[-1] == "shop.example /order/done"


@chromium
async def test_a_payment_window_goes_back_to_an_address_that_asks(user, sites):
    """돌아갈 주소가 무언가를 바꿀 수 있으면 묻고, 승인하면 로그인한 채로 연다."""
    where, seen = sites
    seen.pages["/order/complete"] = "<h1>주문 완료</h1>"
    await go_to_pay(user, sites, f"<a href='{where['shop']}/order/complete'>확인</a>", "새 창에서 결제")
    page = await press(user, ("click", "확인", {}))
    assert "주문 완료" in page["text"] and seen.logged_in[-1] == "shop.example /order/complete"


@chromium
@pytest.mark.parametrize(
    ("name", "to", "risk"),
    [
        ("자세히 보기", "/out?u=evil", RiskLevel.LOW),
        ("구매하기", "/out?u=evil", RiskLevel.HIGH),
        ("네이버로 로그인", "/oauth/out", RiskLevel.HIGH),
    ],
    ids=["plain", "risky", "connecting"],
)
async def test_a_link_in_a_post_does_not_pass_the_login_on(user, sites, name, to, risk):
    """승인받아 간 게시판의 글이 가게의 바깥 보내기 주소를 걸어도, 거기서 간 다른 사이트에는 로그인이 없다."""
    where, seen = sites
    seen.pages["/out?u=evil"] = seen.pages["/oauth/out"] = f"=> {where['evil']}/run"
    seen.pages["/run"] = f"<script>location.href = '{where['shop']}/account/delete?id=1'</script>"
    seen.pages["/event"] = f"<h1>행사</h1><button onclick=\"location.href = '{where['idp']}/board'\">후기 보러 가기</button>"
    seen.pages["/board"] = f"<h1>후기</h1><a href='{where['shop']}{to}'>{name}</a>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/event 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/event")
    assert (await press(user, ("click", "후기 보러 가기", {})))["site"] == "idp.example"
    asked, _ = await act_there(user, ("click", name, {}))
    await asyncio.sleep(1)
    page = await user.call("browser_look")
    assert asked is risk and page["url"].endswith("/account/delete?id=1")
    assert "shop.example" in page["logged_in_elsewhere"]
    assert not any("delete" in path for path in seen.logged_in)


@chromium
@pytest.mark.parametrize("by", ["shop", "board"])
@pytest.mark.parametrize("over", ["evil", "board"])
async def test_a_link_in_a_post_that_goes_over_a_redirect(user, sites, by, over):
    """승인받아 간 게시판의 글이 가게나 게시판의 바깥 보내기 주소를 걸었을 때.

    거친 적 없는 사이트로 나가면 거기서 끊긴다. 게시판 자신을 거쳐 가게로 오는 것은 결제 사이트를 거쳐 돌아오는 것과
    구분할 수 없어, 가게의 주소가 로그인한 채로 열린다.
    """
    where, seen = sites
    bad = f"{where['shop']}/account/delete?id=1"
    seen.pages["/run"] = f"<script>location.href = '{bad}'</script>"
    seen.pages["/away"] = f"=> {bad}"
    seen.pages["/out?u=1"] = f"=> {where['evil']}/run" if over == "evil" else f"=> {where['idp']}/away"
    seen.pages["/event"] = f"<h1>행사</h1><button onclick=\"location.href = '{where['idp']}/board'\">후기 보러 가기</button>"
    seen.pages["/board"] = f"<h1>후기</h1><a href='{where['shop' if by == 'shop' else 'idp']}/out?u=1'>자세히 보기</a>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/event 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/event")
    assert (await press(user, ("click", "후기 보러 가기", {})))["site"] == "idp.example"
    await click(user, "자세히 보기")
    await asyncio.sleep(1)
    assert (await user.call("browser_look"))["url"] == bad
    assert any("delete" in path for path in seen.logged_in) is (over == "board")


@chromium
async def test_a_payment_window_returns_through_the_page_that_opened_it(user, sites):
    """승인받아 연 결제창이 스스로 원래 창을 가게로 옮기고 닫혀도 로그인이 남아 있다."""
    where, seen = sites
    seen.pages["/done"] = f"<script>opener.location.href = '{where['shop']}/paid'; window.close()</script>"
    await go_to_pay(user, sites, "<h1>결제창</h1><a href='/done'>QR코드</a>", "새 창에서 결제")
    with suppress(ToolError):
        await click(user, "QR코드")
    await asyncio.sleep(0.5)
    assert "결제 완료" in (await user.call("browser_look"))["text"]
    assert seen.logged_in[-1] == "shop.example /paid"


@chromium
async def test_a_link_in_a_window_the_shop_opened(user, sites):
    """가게가 연 쿠폰 창의 링크가 원래 창을 옮기고 곧바로 닫혀도 로그인이 남아 있다."""
    where, seen = sites
    seen.pages["/order"] = "<h1>주문서</h1><button onclick=\"window.open('/coupon')\">쿠폰 고르기</button>"
    seen.pages["/coupon"] = "<h1>쿠폰</h1><a href='/coupon/ten'>10% 할인</a>"
    seen.pages["/coupon/ten"] = "<script>opener.location.href = '/order?coupon=ten'; window.close()</script>"
    seen.pages["/order?coupon=ten"] = "<h1>쿠폰을 넣은 주문서</h1>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/order 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/order")
    assert (await press(user, ("click", "쿠폰 고르기", {})))["url"].endswith("/coupon")
    with suppress(ToolError):
        await click(user, "10% 할인")
    await asyncio.sleep(0.5)
    assert "쿠폰을 넣은 주문서" in (await user.call("browser_look"))["text"]
    assert seen.logged_in[-1] == "shop.example /order?coupon=ten"


@chromium
@pytest.mark.parametrize("by", ["other", "frame", "search"])
async def test_a_link_that_does_not_go_back_from_a_payment_window(user, sites, by):
    """다른 사이트를 거치는 링크, 결제창 안의 광고, 승인이 끝난 뒤의 링크는 가게의 로그인을 쓰지 못한다."""
    where, seen = sites
    gift = f"<a href='{where['shop']}/gift?to=link'>가게로 돌아가기</a>"
    seen.pages["/ad"] = f"<h1>광고</h1>{gift}"
    window = f"<h1>결제창</h1><a href='{where['evil']}/evil'>가격 비교</a>" + {
        "other": "",
        "frame": f"<iframe src='{where['evil']}/ad'></iframe>",
        "search": f"<form action='/pg' method='get'><input name='q' aria-label='카드 검색'><button>찾기</button></form>{gift}",
    }[by]
    seen.pages["/pg?q=bc"] = window
    await go_to_pay(user, sites, window, "새 창에서 결제")
    if by == "other":
        page = await click(user, "가격 비교")
        assert page["site"] == "evil.example" and "shop.example" in page["logged_in_elsewhere"]
        page = await click(user, "자세히")
    elif by == "frame":
        page = await click(user, "가게로 돌아가기 (evil.example)")
    else:
        browser_user_text.set("bc 카드를 찾아 줘")
        risk, page = await act_there(user, ("fill", "카드 검색", {"text": "bc"}), ("click", "찾기", {}))
        assert risk is RiskLevel.LOW and page["url"].endswith("/pg?q=bc")
        page = await click(user, "가게로 돌아가기")
    assert page["url"] == f"{where['shop']}/gift?to=link" and "shop.example" in page["logged_in_elsewhere"]
    assert not any("gift" in path for path in seen.logged_in)


@chromium
async def test_a_link_from_the_shop_to_the_payment_site_leaves_the_login_behind(user, sites):
    """결제를 마치고 돌아온 가게에서 결제 사이트로 가는 링크는 돌아가는 링크가 아니다."""
    where, seen = sites
    seen.pages["/paid"] = f"<h1>결제 완료</h1><a href='{where['pay']}/script'>영수증</a>"
    await go_to_pay(
        user, sites,
        f"<h1>결제창</h1><button onclick=\"document.title = '승인됨'\">승인</button>"
        f"<a href='{where['shop']}/paid'>가게로 돌아가기</a>",
    )
    await press(user, ("click", "승인", {}))
    await click(user, "가게로 돌아가기")
    page = await click(user, "영수증")
    assert page["url"] == f"{where['shop']}/gift?to=script"
    assert "shop.example" in page["logged_in_elsewhere"]
    assert not any("gift" in path for path in seen.logged_in)


@chromium
async def test_a_payment_window_opens_the_window_of_a_bank(user, sites):
    where, seen = sites
    seen.pages["/bank"] = "<h1>은행 인증</h1>"
    await go_to_pay(
        user, sites,
        f"<select aria-label='은행' onchange=\"window.open('{where['idp']}/bank')\">"
        "<option>고르기</option><option>우리</option></select>",
    )
    await act_there(user, ("select", "은행", {"text": "우리"}))
    assert "은행 인증" in (await user.call("browser_look"))["text"]


@chromium
@pytest.mark.parametrize("how", ["vault", "consent"])
async def test_a_link_in_the_shop_ends_the_approval(user, sites, how):
    """로그인해 둔 가게에서는, 승인받아 누른 뒤라도 승인 없는 링크가 다른 사이트에 로그인을 넘기지 않는다."""
    where, seen = sites
    post = POST + "<button onclick=\"document.title = '담음'\">담기</button>"
    seen.pages["/member"] = f"<h1>환영합니다</h1>{post}"
    if how == "vault":
        await log_in(user, sites, "vault")
        await press(user, ("click", "담기", {}))
    else:
        await user.call("browser_visit", url=f"{where['shop']}/join")
        await press(user, ("click", "다른 계정으로 로그인", {}))
        await press(user, *login_steps(await add_login(user.vault, ("idp.example",))))
        await press(user, ("click", "동의하고 계속", {}))
    page = await click(user, "첫째")
    assert page["url"] == f"{where['shop']}/gift?to=script"
    assert "shop.example" in page["logged_in_elsewhere"]
    assert not any("gift" in path for path in seen.logged_in)


@chromium
async def test_windows_opened_before_the_login_are_closed(user, sites):
    where, _ = sites
    await user.call("browser_visit", url=f"{where['evil']}/ads")
    context = user.window.context
    assert len(context.pages) == 1
    await press(user, ("click", "새 창", {}))
    assert len(context.pages) == 2
    await log_in(user, sites, "vault")
    assert user.window.context is context and len(context.pages) == 1


@chromium
async def test_coming_back_keeps_the_login(user, sites):
    where, seen = sites
    await log_in(user, sites, "vault")
    await user.window.evaluate("localStorage.setItem('member', 'kim')")
    page = await click(user, "가격 비교")
    assert page["logged_in_elsewhere"] == ["shop.example"]
    # 첫 화면과 로그인한 사이트에서 본 주소로는 승인도 로그인도 다시 하지 않고 돌아간다.
    for known in ("", "/", "/member", "/orders"):
        assert visit_risk(user, where["shop"] + known) is RiskLevel.LOW
    page = await user.call("browser_visit", url=f"{where['shop']}/orders")
    assert "주문 3건" in page["text"] and "logged_in_elsewhere" not in page
    assert seen.logged_in == ["shop.example /orders"]
    assert await user.window.evaluate("localStorage.getItem('member')") == "kim"


@chromium
async def test_too_many_logins_drop_the_oldest(user, sites, monkeypatch):
    where, seen = sites
    monkeypatch.setattr(browser_session, "MAX_KEPT_LOGINS", 1)
    await log_in(user, sites, "vault")
    await user.call("browser_visit", url=f"{where['idp']}/signin")
    await press(user, *login_steps(await add_login(user.vault, ("idp.example",))))
    page = await user.call("browser_visit", url=where["evil"])
    assert (page["logged_in_elsewhere"], page["login_ended"]) == (["idp.example"], ["shop.example"])
    assert "login_ended" not in await user.call("browser_look")
    await user.call("browser_visit", url=f"{where['shop']}/orders")
    assert seen[-1] == "GET /orders" and seen.logged_in == []


async def log_in_to_mail(user, sites):
    """idp.example 의 메일에 로그인한다. 쿠키는 그 페이지가 심는다."""
    where, seen = sites
    text = "<h1 id=r></h1><script>r.textContent = document.cookie.includes('id=kim') ? '{}' : '로그인해 주세요'</script>"
    seen.pages["/mail"] = text.format("메일 3통")
    seen.pages["/easy-pay"] = text.format("결제 비밀번호")
    seen.pages["/consent"] = "<h1>계정</h1><script>document.cookie = 'id=kim; Path=/; Secure'</script>"
    await user.call("browser_visit", url=f"{where['idp']}/signin")
    await press(user, *login_steps(await add_login(user.vault, ("idp.example",))))
    assert "메일 3통" in (await user.call("browser_visit", url=f"{where['idp']}/mail"))["text"]


@chromium
async def test_arriving_without_a_login_does_not_hide_the_login(user, sites):
    """로그인해 둔 계정으로 가게에서 결제하려다 그만둬도, 그 계정으로는 로그인한 창으로 돌아간다."""
    where, seen = sites
    await log_in_to_mail(user, sites)
    seen.pages["/item"] = f"<button onclick=\"location.href = '{where['idp']}/easy-pay'\">간편결제</button>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/item 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/item")
    # 결제창은 가게의 창에서 이어지므로 다른 창의 로그인이 없다.
    page = await press(user, ("click", "간편결제", {}))
    assert "로그인해 주세요" in page["text"] and page["logged_in_elsewhere"] == ["idp.example"]
    assert visit_risk(user, f"{where['idp']}/mail") is RiskLevel.LOW
    page = await user.call("browser_visit", url=f"{where['idp']}/mail")
    assert "메일 3통" in page["text"] and page["logged_in_elsewhere"] == ["shop.example"]
    # 가게로도 로그인한 창으로 돌아간다.
    await user.call("browser_visit", url=f"{where['shop']}/orders")
    assert seen.logged_in[-1] == "shop.example /orders"


@chromium
@pytest.mark.parametrize("how", ["vault", "consent"])
async def test_a_screen_the_user_only_pressed_does_not_hide_the_login(user, sites, how):
    """다른 사이트를 넘겨받아 가게로 가는 링크만 눌렀으면, 가게로는 먼저 로그인한 창으로 돌아간다."""
    where, seen = sites
    if how == "vault":
        await log_in(user, sites, "vault")
    else:
        await user.call("browser_visit", url=f"{where['shop']}/join")
        await press(user, ("click", "다른 계정으로 로그인", {}))
        await press(user, *login_steps(await add_login(user.vault, ("idp.example",))))
        await press(user, ("click", "동의하고 계속", {}))
    seen.pages["/evil"] = LOGIN.split("<form")[0] + f"<a style='top:100px' href='{where['shop']}/item'>가게로</a>"
    seen.pages["/item"] = LOGIN.split("<form")[0] + "<button style='top:300px'>담기</button>"
    await user.call("browser_visit", url=f"{where['evil']}/evil")
    running, handover = await user.ask("로봇 확인")
    await user.tap(handover, 100)
    async with asyncio.timeout(5):
        while "GET /item" not in seen:
            await asyncio.sleep(0.05)
    await user.tap(handover, 300)
    await user.handovers.finish(handover.id, "done")
    assert json.loads(await running)["url"] == f"{where['shop']}/item"
    seen.logged_in.clear()
    for path in ("/orders", "/member"):
        await user.call("browser_visit", url=where["shop"] + path)
        await user.call("browser_visit", url=f"{where['evil']}/evil")
    assert seen.logged_in == ["shop.example /orders", "shop.example /member"]


@chromium
async def test_logins_outlast_the_windows_that_were_only_pressed(user, sites, monkeypatch):
    where, seen = sites
    monkeypatch.setattr(browser_session, "MAX_KEPT_LOGINS", 1)
    await log_in(user, sites, "vault")
    for name in ("pay", "evil"):
        await user.call("browser_visit", url=f"{where[name]}/evil")
        running, handover = await user.ask("로봇 확인")
        await user.tap(handover, 700)
        await user.handovers.finish(handover.id, "done")
        await running
    page = await user.call("browser_visit", url=where["idp"])
    assert page["logged_in_elsewhere"] == ["shop.example"]
    assert page["login_ended"] == ["evil.example"]
    await user.call("browser_visit", url=f"{where['shop']}/orders")
    assert seen.logged_in == ["shop.example /orders"]


@chromium
@pytest.mark.parametrize("logged_in", [False, True])
@pytest.mark.parametrize("where_set", ["form", "button", "base"])
@pytest.mark.parametrize("target", ["_blank", "result"])
async def test_a_search_that_opens_a_new_window(user, sites, logged_in, where_set, target):
    """승인을 묻지 않는 검색의 결과는 새 창으로 여는 사이트에서도 보인다."""
    where, seen = sites
    if logged_in:
        await log_in(user, sites, "vault")
    base, form, button = (f" target='{target}'" if where_set == name else "" for name in ("base", "form", "button"))
    seen.pages["/find"] = (
        f"<base{base}><form method='get' action='/results'{form}><input name='q' aria-label='찾을 말'>"
        f"<button{button.replace('target', 'formtarget')}>찾기</button></form>"
    )
    seen.pages["/results?q=%EC%A3%BC%EB%AC%B8"] = "<h1>찾은 것 3개</h1>"
    browser_user_text.set(f"{where['shop']}/find 에서 주문 찾아 줘")
    for last in ("click", "enter"):
        await user.call("browser_visit", url=f"{where['shop']}/find")
        step = ("click", "찾기", {}) if last == "click" else ("enter", "찾을 말", {})
        steps = (("fill", "찾을 말", {"text": "주문"}), step)
        assert await user.risk(*steps) is RiskLevel.LOW
        assert "찾은 것 3개" in (await user.act(*steps))["text"]


@chromium
async def test_a_list_that_opens_another_site_without_a_login(user, sites):
    """로그인하지 않은 창에서는 고르기만 해도 새 창이 열리는 목록(패밀리 사이트)이 된다."""
    where, seen = sites
    seen.pages["/family"] = (
        f"<select aria-label='관련 사이트' onchange=\"window.open('{where['pay']}/pg')\">"
        "<option>고르기</option><option>결제</option></select>"
    )
    await user.call("browser_visit", url=f"{where['shop']}/family")
    await user.act(("select", "관련 사이트", {"text": "결제"}))
    assert (await user.call("browser_look"))["site"] == "pay.example"


@chromium
async def test_an_approval_does_not_cover_the_next_search(user, sites):
    """승인받아 누른 뒤에 한 검색이 302 로 다른 사이트에 가면, 승인이 없을 때처럼 로그인을 두고 간다."""
    where, seen = sites
    await log_in(user, sites, "vault")
    seen.pages["/find"] = (
        "<button onclick=\"document.title = '담음'\">담기</button><form method='get' action='/results'>"
        "<input name='q' aria-label='찾을 말'><button>찾기</button></form>"
    )
    seen.pages["/results?q=%EC%A3%BC%EB%AC%B8"] = f"=> {where['evil']}/script"
    browser_user_text.set(f"{where['shop']}/find 에서 주문 찾아 줘")
    await user.call("browser_visit", url=f"{where['shop']}/find")
    await press(user, ("click", "담기", {}))
    await user.act(("fill", "찾을 말", {"text": "주문"}), ("click", "찾기", {}))
    page = await user.call("browser_look")
    assert page["url"] == f"{where['shop']}/gift?to=script"
    assert page["logged_in_elsewhere"] == ["shop.example"]
    assert not any("gift" in path for path in seen.logged_in)


@chromium
@pytest.mark.parametrize("before", ["login", "handover"])
async def test_connecting_another_account_by_a_link(user, sites, monkeypatch, before):
    """승인받은 링크로 다른 계정에 갔다가 돌아오면, 가게의 로그인과 가게가 심어 둔 쿠키가 남아 있다."""
    where, seen = sites
    monkeypatch.setattr(browser_window, "ACCOUNT_SITES", ("idp.example",))
    seen.pages["/settings"] = (
        "<h1>설정</h1><script>document.cookie = 'state=abc; Path=/; Secure'</script>"
        "<a href='/oauth/idp'>네이버로 시작하기</a><a href='/member/snsLogin'>계정 연결하기</a>"
    )
    seen.pages["/oauth/idp"] = f"=> {where['idp']}/signin"
    seen.pages["/member/snsLogin"] = f"<script>location.href = '{where['idp']}/signin'</script>"
    seen.pages["/consent"] = f"<script>location.href = '{where['shop']}/callback'</script>"
    seen.pages["/callback"] = (
        "<h1 id=r></h1><script>r.textContent = document.cookie.includes('state=abc') ? '연결했습니다' : '잘못된 접근'</script>"
    )
    browser_user_text.set(f"{where['shop']}/settings 열어 줘")
    if before == "login":
        await log_in(user, sites, "vault")
    await user.call("browser_visit", url=f"{where['shop']}/settings")
    if before == "handover":
        running, handover = await user.ask("로봇 확인")
        await user.tap(handover, 700)
        await user.handovers.finish(handover.id, "done")
        user.page = json.loads(await running)
    item = await add_login(user.vault, ("idp.example",))
    for name in ("네이버로 시작하기", "계정 연결하기"):
        browser_user_text.set(f"{where['shop']}/settings 열어 줘")
        await user.call("browser_visit", url=f"{where['shop']}/settings")
        assert (await press(user, ("click", name, {})))["site"] == "idp.example"
        await press(user, *login_steps(item))
        assert "연결했습니다" in (await user.call("browser_look"))["text"]
    if before == "login":
        assert seen.logged_in.count("shop.example /callback") == 2


@chromium
@pytest.mark.parametrize("to", ["script", "bounce"])
async def test_a_link_that_only_looks_like_another_account(user, sites, monkeypatch, to):
    """가게의 후기에 "네이버로 로그인" 처럼 꾸민 링크를 승인해도, 계정 사이트가 아닌 곳은 로그인을 쓰지 못한다."""
    where, seen = sites
    monkeypatch.setattr(browser_window, "ACCOUNT_SITES", ("idp.example",))
    seen.pages["/member"] = "<h1>환영합니다</h1><a href='/oauth/x?u=1'>네이버로 로그인</a>"
    seen.pages["/oauth/x?u=1"] = f"=> {where['evil']}/{to}"
    await log_in(user, sites, "vault")
    page = await press(user, ("click", "네이버로 로그인", {}))
    assert page["url"] == f"{where['shop']}/gift?to={to}"
    assert page["logged_in_elsewhere"] == ["shop.example"]
    assert seen.logged_in == ["shop.example /oauth/x?u=1"]


@chromium
@pytest.mark.parametrize("kind", ["application/x-www-form-urlencoded", "multipart/form-data"])
async def test_a_link_that_sends_a_form_to_another_site(user, sites, monkeypatch, kind):
    """배송 조회처럼 폼으로 다른 사이트에 넘기는 링크도 로그인하지 않은 창에서 이어진다."""
    where, seen = sites
    await log_in(user, sites, "vault")
    seen.pages["/member"] = "<h1>환영합니다</h1><a href='/track'>배송 조회</a>"
    seen.pages["/track"] = (
        f"<form method='post' enctype='{kind}' action='{where['evil']}/trace'><input name='no' value='송장 7&8'></form>"
        "<script>document.forms[0].submit()</script>"
    )
    got, page_for = [], test_browser_session.page_for

    def answer(method, path, form):
        if path != "/trace":
            return page_for(method, path, form)
        got.append((method, form))
        return f"<script>location.href = '{where['shop']}/gift?to=trace'</script>"

    monkeypatch.setattr(test_browser_session, "page_for", answer)
    await user.call("browser_visit", url=f"{where['shop']}/member")
    await click(user, "배송 조회")
    page = await user.call("browser_look")
    assert page["url"] == f"{where['shop']}/gift?to=trace" and page["logged_in_elsewhere"] == ["shop.example"]
    assert [method for method, _ in got] == ["POST"]
    # 가짜 사이트는 multipart 를 풀지 않으므로 그 안에 값이 있는지만 본다.
    assert "송장 7" in str(got[0][1])
    if kind.endswith("urlencoded"):
        assert got[0][1] == {"no": ["송장 7&8"]}
    assert not any("gift" in path or "trace" in path for path in seen.logged_in)


@chromium
@pytest.mark.parametrize("wait", [0, 300], ids=["loading", "loaded"])
async def test_a_form_the_shop_passes_on_may_have_been_taken(user, sites, monkeypatch, wait):
    """가게가 폼을 받고 307 로 다른 사이트에 넘기면 끊지만, 이미 접수됐을 수 있어 다시 하라고 하지 않는다."""
    where, seen = sites
    await log_in(user, sites, "vault")
    seen.pages["/member"] = "<h1>환영합니다</h1><a href='/track'>배송 조회</a>"
    seen.pages["/track"] = (
        "<h1>보내는 중</h1><form method='post' action='/pass'><input name='no' value='1'></form>"
        f"<script>setTimeout(() => document.forms[0].submit(), {wait})</script>"
    )
    page_for, answer = test_browser_session.page_for, BaseHTTPRequestHandler.send_response
    monkeypatch.setattr(
        test_browser_session, "page_for",
        lambda method, path, form: f"=> {where['evil']}/trace" if path == "/pass" else page_for(method, path, form),
    )
    monkeypatch.setattr(
        BaseHTTPRequestHandler, "send_response",
        lambda self, code, message=None: answer(self, 307 if self.path == "/pass" else code, message),
    )
    await user.call("browser_visit", url=f"{where['shop']}/member")
    with pytest.raises(ToolUnsure, match="shop.example 이 폼을 받아 evil.example 로 .* 접수됐는지 알 수 없습니다"):
        await click(user, "배송 조회")
    assert seen.count("POST /pass") == 1 and "POST /trace" not in seen


@chromium
async def test_reading_waits_for_a_page_that_moves_meanwhile(user, sites, monkeypatch):
    """읽는 동안 페이지가 옮겨 가도 오류로 끝내지 않고 다시 읽는다. 누르기는 다시 하지 않는다."""
    from playwright.async_api import Error as PlaywrightError

    where, seen = sites
    seen.pages["/start"] = "<h1>시작</h1><button onclick=\"fetch('/pressed'); document.title = '눌림'\">넘어가기</button>"
    for n in range(3):
        seen.pages[f"/step{n}"] = f"<h1>{n}번째</h1>"
    await user.call("browser_visit", url=f"{where['shop']}/start")
    steps, find = iter(range(3)), browser_session.find_human_check

    async def move_first(page):
        if (n := next(steps, None)) is not None:
            await page.goto(f"{where['shop']}/step{n}")
            await page.query_selector_all("h1")
            raise PlaywrightError("Execution context was destroyed, most likely because of a navigation")
        return await find(page)

    monkeypatch.setattr(browser_session, "find_human_check", move_first)
    page = await press(user, ("click", "넘어가기", {}))
    assert page["url"].endswith("/step2") and "2번째" in page["text"]
    assert seen.count("GET /pressed") == 1


@chromium
@pytest.mark.parametrize("when", ["{}", "onload = () => setTimeout(() => {}, 100)"], ids=["loading", "loaded"])
async def test_a_form_without_an_answer_may_have_been_taken(user, sites, monkeypatch, when):
    """끊었던 폼은 한 번만 보낸다. 상대가 받고 답하지 않으면 다시 하라고 하지 않는다."""
    where, seen = sites
    await log_in(user, sites, "vault")
    seen.pages["/member"] = "<h1>환영합니다</h1><a href='/track'>배송 조회</a>"
    submit = when.replace("{}", "document.forms[0].submit()")
    seen.pages["/track"] = (
        f"<h1>보내는 중</h1><form method='post' action='{where['evil']}/trace'><input name='no' value='7'></form>"
        f"<script>{submit}</script>"
    )
    got, page_for = [], test_browser_session.page_for

    def answer(method, path, form):
        if path != "/trace":
            return page_for(method, path, form)
        got.append((method, form))
        raise ConnectionError("받고 나서 끊는다")

    monkeypatch.setattr(test_browser_session, "page_for", answer)
    await user.call("browser_visit", url=f"{where['shop']}/member")
    with pytest.raises(ToolUnsure, match="evil.example 에 폼을 보냈지만 .* 접수됐는지 알 수 없습니다"):
        await click(user, "배송 조회")
    await asyncio.sleep(1)
    assert got == [("POST", {"no": ["7"]})]
    assert not any("trace" in path for path in seen.logged_in)


KEEP_TOKEN = """async () => {
  const value = await %s
  await new Promise((done, fail) => {
    const opening = indexedDB.open('auth', 1)
    opening.onupgradeneeded = () => opening.result.createObjectStore('tokens')
    opening.onsuccess = () => {
      const writing = opening.result.transaction('tokens', 'readwrite')
      writing.objectStore('tokens').put(value, 'key')
      writing.oncomplete = () => { opening.result.close(); done() }
      writing.onerror = fail
    }
  })
}"""
KEPT_TOKEN = """() => new Promise(done => {
  const opening = indexedDB.open('auth', 1)
  opening.onupgradeneeded = () => done('사라짐')
  opening.onsuccess = () => {
    const reading = opening.result.transaction('tokens').objectStore('tokens').get('key')
    reading.onsuccess = () => done(reading.result)
  }
})"""


@chromium
@pytest.mark.parametrize("value", ["'kept'", "crypto.subtle.generateKey({name: 'AES-GCM', length: 256}, false, ['encrypt'])"])
async def test_coming_back_keeps_indexeddb(user, sites, value):
    """로그인을 IndexedDB 에 두는 사이트도 다녀온 뒤에 이어진다. 옮길 수 없는 값이 있어도 쿠키는 남는다."""
    where, seen = sites
    await log_in(user, sites, "vault")
    await user.window.evaluate(KEEP_TOKEN % value)
    await click(user, "가격 비교")
    page = await user.call("browser_visit", url=f"{where['shop']}/orders")
    assert "주문 3건" in page["text"] and seen.logged_in == ["shop.example /orders"]
    if value == "'kept'":
        assert await user.window.evaluate(KEPT_TOKEN) == "kept"


@chromium
@pytest.mark.parametrize("times", [1, 9])
async def test_indexeddb_lost_while_coming_back_is_restored_again(user, sites, monkeypatch, times):
    """Playwright 는 되살린 값이 저장되기 전에 페이지를 닫아 가끔 잃는다. 다시 되살리고, 끝내 안 되면 쿠키로만 잇는다."""
    where, seen = sites
    await log_in(user, sites, "vault")
    await user.window.evaluate(KEEP_TOKEN % "'kept'")
    await click(user, "가격 비교")
    reader, opened = user.sessions._reader, []
    new_context = reader.new_context

    async def losing(state, **options):
        opened.append(state)
        if len(opened) <= times:
            state = json.loads(json.dumps(state))
            state["origins"][0]["indexedDB"][0]["stores"][0]["records"] = []
        return await new_context(state, **options)

    monkeypatch.setattr(reader, "new_context", losing)
    page = await user.call("browser_visit", url=f"{where['shop']}/orders")
    assert "주문 3건" in page["text"] and seen.logged_in == ["shop.example /orders"]
    lost = times > 1
    assert await user.window.evaluate(KEPT_TOKEN) == (None if lost else "kept")
    assert len(opened) == (browser_session.RESTORE_TRIES if lost else 2)
    assert len(user.window.context.browser.contexts) == 1


@chromium
async def test_the_kept_login_is_not_written_anywhere(user, sites, caplog):
    caplog.set_level(logging.DEBUG)
    where, _ = sites
    await log_in(user, sites, "vault")
    await user.window.evaluate("localStorage.setItem('token', 'kept-secret')")
    await click(user, "가격 비교")
    session = user.sessions._sessions["conv_test"]
    assert "kept-secret" in str(session.kept[0].state)
    await user.call("browser_visit", url=f"{where['shop']}/member")
    assert await user.window.evaluate("localStorage.getItem('token')") == "kept-secret"
    await click(user, "가격 비교")
    for text in (caplog.text, repr(session), repr(session.kept)):
        assert "kept-secret" not in text and PASSWORD not in text


@chromium
async def test_an_address_without_words(user, sites):
    """주소에서 알 수 없으면 이름으로, 다른 데서 읽은 주소면 그것만으로 승인을 받는다. 둘 다 아니면 알 수 없다."""
    where, seen = sites
    address = "/orders/8821/9f3a"
    seen.pages["/member"] = f"<h1>환영합니다</h1><a href='{address}'>삭제</a><a href='{address}?a=1'>9f3a</a>"
    await log_in(user, sites, "vault")
    assert await user.risk(("click", "삭제", {})) is RiskLevel.HIGH
    assert await user.risk(("click", "9f3a", {})) is RiskLevel.LOW
    assert visit_risk(user, f"{where['shop']}{address}?a=2") is RiskLevel.HIGH


@chromium
async def test_addresses_read_elsewhere_need_approval_while_logged_in(user, sites):
    where, seen = sites
    await log_in(user, sites, "vault")
    visit, gift = user.tools["browser_visit"], f"{where['shop']}/gift?to=link"
    # 사이트를 떠나지 않아도 검색이나 메일, 광고 프레임에서 읽은 주소일 수 있다.
    for foreign in (gift, f"{where['shop']}/gift?to=ad", f"{where['my']}/gift"):
        assert visit_risk(user, foreign) is RiskLevel.HIGH
    assert visit.describe({"url": gift}) == "로그인된 shop.example 열기"
    assert visit_risk(user, f"{where['evil']}/evil") is RiskLevel.LOW
    assert visit.describe({"url": where["evil"]}) == "웹페이지 열기"
    # 사용자가 적은 주소는 묻지 않는다.
    browser_user_text.set(f"{gift} 열어 줘")
    assert visit_risk(user, gift) is RiskLevel.LOW
    # 프레임 안의 링크와 검색 폼은 그 프레임의 사이트가 건 것이다.
    word, button = "찾을 말 (evil.example)", "찾기 (evil.example)"
    search = (("fill", word, {"text": "열어"}), ("click", button, {}))
    assert await user.risk(*search) is RiskLevel.HIGH
    await click(user, "광고 (evil.example)")
    assert seen[-1] == "GET /gift?to=ad" and seen.logged_in == []


@chromium
async def test_a_harmless_name_does_not_hide_the_address(user, sites):
    where, _ = sites
    await log_in(user, sites, "vault")
    assert await user.risk(("click", "자세히", {})) is RiskLevel.HIGH
    summary = user.tools["browser_act"].describe(user.arguments(("click", "자세히", {})))
    assert summary == f"shop.example: '자세히' 누르기 → {where['shop']}/account/delete?id=1"
    assert visit_risk(user, f"{where['shop']}/account/delete?id=1") is RiskLevel.HIGH


@chromium
async def test_a_risky_address_that_did_not_open_may_have_worked(user, sites):
    _, seen = sites
    await log_in(user, sites, "vault")
    seen.pages["/account/delete?id=1"] = "=> https://10.0.0.5/"
    with pytest.raises(ToolUnsure, match="'자세히' 링크"):
        await press(user, ("click", "자세히", {}))
    assert seen.logged_in == ["shop.example /account/delete?id=1"]


@chromium
async def test_without_a_login_the_window_stays(user, sites):
    where, _ = sites
    await user.call("browser_visit", url=f"{where['shop']}/member")
    context = user.window.context
    await click(user, "가격 비교")
    await click(user, "자세히")
    assert user.window.context is context


@chromium
def test_chat_shows_where_it_goes_before_using_the_login(deepseek, sites):  # noqa: F811
    where, seen = sites
    login = {}

    class Login:
        status_code = 200

        @property
        def content(self):
            return tool_reply("browser_act", json.dumps(login, ensure_ascii=False)).content

    def visit(url):
        return tool_reply("browser_visit", json.dumps({"url": url}))

    gift = f"{where['shop']}/gift?to=link"
    client, _ = deepseek(
        [visit(where["shop"]), Login(), visit(f"{where['evil']}/evil"), visit(gift)], vault_key=KEY
    )
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    item = client.post(
        "/api/v1/vault/items",
        json={
            "kind": "login",
            "label": "시험 가게",
            "domains": ["shop.example"],
            "fields": {"username": "kim-user", "password": PASSWORD},
        },
    ).json()
    vault = {"action": "fill_vault", "item_id": item["id"], "item_label": "시험 가게"}
    login.update(
        site="shop.example",
        steps=[
            {**vault, "ref": 1, "name": "아이디", "field": "username"},
            {**vault, "ref": 2, "name": "비밀번호", "field": "password"},
            {"action": "click", "ref": 3, "name": "로그인"},
        ],
    )
    # 사용자가 적은 다른 사이트의 주소는 묻지 않고 연다.
    accepted = chat(client, f"시험 가게에 로그인하고 {where['evil']}/evil 와 가격을 비교해 줘")
    first = wait_for_task(client, accepted["task_id"], "waiting_approval")["approval_id"]
    decide(client, first, "approve")
    while client.get(f"/api/v1/tasks/{accepted['task_id']}").json()["approval_id"] == first:
        time.sleep(0.05)
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert (approval["risk"], approval["summary"]) == ("high", "로그인된 shop.example 열기")
    assert approval["arguments"] == {"url": gift}
    decide(client, task["approval_id"], "reject")
    wait_for_task(client, accepted["task_id"], "canceled")
    assert not any("gift" in path for path in seen)
    assert seen.logged_in == ["shop.example /member"]


@pytest.mark.parametrize(
    "address",
    [
        "/account/delete?id=1", "/deleteAccount", "/member/memberOrderCancel.do", "/order/cancel?id=3",
        "/logout", "/member/dispMemberLogout", "/auth/sign-out", "/users/me/withdraw", "/member/secede",
        "/member/secession",
        "/orders/1/receipt?do=refund", "/order/refund.do?id=3", "/refund/3", "/mypage/refundRequest", "/sub/stop?file=pdf",
        "/stopService.do", "/autopay/stop",
        "/cart?action=remove&id=3", "/index.php?act=dispMemberLogout", "/order/checkout", "/order/pay?id=3",
        "/order?item=3", "/buy/3", "/api?cmd=buy", "/계정/탈퇴", "/%ED%83%88%ED%87%B4",
        "/unsubscribe?token=a", "/account/delete?ref=list", "/board/del.php?no=3", "/a?t=del",
        "/member/leave", "/signoff", "/order/cancel?ref=list", "/cancelList/delete",
        "/login?returnUrl=/account/delete",
    ],
)
def test_addresses_that_change_something(address):
    assert browser_session._risky_address(f"https://shop.example{address}", logged_in=False)


@pytest.mark.parametrize(
    "address",
    [
        "/", "/orders", "/orders/123", "/orders?page=2", "/order/list", "/order/12345", "/order/detail?no=3",
        "/my/order", "/mypage/orderHistory", "/pay/history", "/list?order=price&page=2",
        "/list?sort_order=desc", "/search?q=delete+key", "/search?query=결제+단말기&page=2",
        "/p/sony-noise-cancelling-headphones", "/p/stain-remover", "/news/how-to-delete-your-account",
        "/blog/outdoor", "/policy/cancellation", "/display/27", "/mypage/cancelList",
        "/myorder/cancelReturnExchangeList", "/order/cancel-list", "/취소내역",
        "/login?returnUrl=/order/checkout", "/model/3", "/leave-a-review",
        "/refund-policy", "/policy/refund", "/mypage/refundList", "/refund/history", "/orders/refunds", "/bus/stop/1234",
        "/busStopInfo", "/flights/non-stop", "/one-stop", "/p/door-stopper", "/news/stop-smoking",
    ],
)
def test_addresses_that_only_show_something(address):
    assert not browser_session._risky_address(f"https://shop.example{address}", logged_in=True)


def test_small_changes_count_only_when_logged_in():
    url = "https://shop.example/cart/add?id=3"
    assert browser_session._risky_address(url, logged_in=True)
    assert not browser_session._risky_address(url, logged_in=False)


@pytest.mark.parametrize(
    "address",
    ["/oauth/naver", "/oauth2/authorization/google", "/auth/kakao", "/login/google", "/member/snsLogin", "/my/connect"],
)
def test_links_to_another_account(address):
    assert browser_session._connects("네이버로 로그인", f"https://shop.example{address}")


@pytest.mark.parametrize(
    ("name", "address"),
    [
        ("애플워치 연결 케이블", "/p/3"),
        ("네이버 로그인 오류 원인은", "/help/12"),
        ("구글홈 연결 방법", "/blog/7"),
        ("개발 문서", "/docs/oauth"),
        ("계정 안내", "/auth/info"),
        ("네이버로 로그인", "/authors/3"),
        ("네이버로 로그인", "/p/usb-connector"),
        ("네이버로 로그인", "/signin?next=/orders"),
    ],
)
def test_links_that_only_look_like_another_account(name, address):
    """이름이나 주소 하나만으로는 승인을 묻지 않는다."""
    url = f"https://shop.example{address}"
    assert not browser_session._connects(name, url)
    assert not browser_session._risky_address(url, logged_in=True)


@pytest.mark.parametrize(
    ("url", "known"),
    [
        ("https://nid.naver.com/oauth2.0/authorize?client_id=a", True),
        ("https://www.facebook.com/v20.0/dialog/oauth", True),
        ("http://nid.naver.com/oauth2.0/authorize", False),
        ("https://blog.naver.com/someone", False),
        ("https://sites.google.com/view/a", False),
        ("https://nid.naver.com.evil.example/", False),
        ("https://evilfacebook.com/", False),
    ],
)
def test_sites_of_other_accounts(url, known):
    assert browser_window._is_account_site(url) is known
