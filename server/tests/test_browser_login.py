"""로그인한 세션을 다른 사이트의 글이 쓰지 못하게 한다: 실제 Chromium 과 로컬 시험 사이트로 확인한다."""
from __future__ import annotations

import asyncio
import json
import os
import time

import pytest

from app.approvals import assess_risk
from app.schemas import RiskLevel
from app.tools import browser_session
from app.tools.browser_session import browser_user_text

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


@pytest.fixture
def sites(shop, monkeypatch):  # noqa: F811
    """shop.example 과 my.shop.example 은 한 사이트, evil.example 은 다른 사이트다."""
    url, seen = shop
    where = {
        "shop": url,
        "my": url.replace("shop.example", "my.shop.example"),
        "evil": url.replace("shop.example", "evil.example"),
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
    }

    def page_for(method, path, form):
        return "=> /member" if method == "POST" else pages.get(path, "<h1>기타</h1>")

    monkeypatch.setattr(test_browser_session, "page_for", page_for)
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
        "/cart?action=remove&id=3", "/index.php?act=dispMemberLogout", "/order/checkout", "/order/pay?id=3",
        "/order?item=3", "/buy/3", "/api?cmd=buy", "/계정/탈퇴", "/%ED%83%88%ED%87%B4",
        "/unsubscribe?token=a", "/account/delete?ref=list",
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
        "/blog/outdoor", "/policy/cancellation", "/display/27",
    ],
)
def test_addresses_that_only_show_something(address):
    assert not browser_session._risky_address(f"https://shop.example{address}", logged_in=True)


def test_small_changes_count_only_when_logged_in():
    url = "https://shop.example/cart/add?id=3"
    assert browser_session._risky_address(url, logged_in=True)
    assert not browser_session._risky_address(url, logged_in=False)
