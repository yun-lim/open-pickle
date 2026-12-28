"""#129 cdcb5c7 (5490904): 결제창의 링크로 가게에 돌아오기와, 그 때문에 넓어진 것이 없는지."""
import asyncio, json, os
import pytest
from app.tools.browser_session import browser_user_text
from .test_browser_login import LOGIN, SIGN_IN, add_login, log_in, login_steps, phone, shop, sites, user  # noqa
from .test_rev_flows import brief, do, say

CODE = os.environ.get("REV_CODE", "")
QUIET = "<meta name='referrer' content='no-referrer'>"


def pay_buttons(where):
    return (f"<button onclick=\"location.href = '{where['pay']}/pg'\">바로 결제</button>"
        f"<button onclick=\"window.open('{where['pay']}/pg')\">새 창에서 결제</button>"
        f"<form action='{where['pay']}/pg' method='post' target='pay'></form>"
        "<button onclick=\"window.open('', 'pay'); document.forms[0].submit()\">빈 창에서 결제</button>")


async def start(user, sites, pg, button, frame=""):
    where, seen = sites
    seen.pages["/item"] = f"<h1>상품</h1>{pay_buttons(where)}{frame}"
    seen.pages["/pg"] = pg
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/item 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/item")
    r, page = await do(user, ("click", button, {}))
    return r, page


def stolen(seen):
    return [p for p in seen.logged_in if "gift" in p]


OPENS = ["바로 결제", "새 창에서 결제", "빈 창에서 결제"]


@pytest.mark.parametrize("quiet", ["", "quiet"])
@pytest.mark.parametrize("ad", ["", "ad"])
@pytest.mark.parametrize("button", OPENS)
async def test_back(user, sites, button, ad, quiet):
    where, seen = sites
    frame = f"<iframe src='{where['evil']}/ad'></iframe>" if ad else ""
    r, page = await start(user, sites, (QUIET if quiet else "") + f"<h1>결제창</h1><a href='{where['shop']}/paid'>가게로 돌아가기</a>{frame}", button, frame)
    at = page.get("site")
    r, page = await do(user, ("click", "가게로 돌아가기", {}))
    say("back", code=CODE, button=button, ad=ad, quiet=quiet, at=at, risk=r, end=page.get("text"), logged_in=[p for p in seen.logged_in if "paid" in p])


@pytest.mark.parametrize("case", ["qr", "my", "bank", "relogin-page", "handover-card", "handover-pays", "then-orders", "redirect-in-shop", "checkout-302-link", "direct-pay-link", "closer", "closer-ad", "js-next", "verify-bounce", "result-window"])
async def test_back_more(user, sites, case):
    """돌아오기 전에 여러 가지를 한 때. then-orders 는 돌아온 뒤 가게를 계속 쓰는 것, 뒤의 둘은 버튼이 아니라 링크로 시작한 결제다."""
    where, seen = sites
    back = f"<a href='{where['my'] if case == 'my' else where['shop']}/paid'>가게로 돌아가기</a>"
    pg = f"<h1>결제창</h1>{back}<a href='/pg/qr'>QR코드</a><button onclick=\"window.open('{where['idp']}/bank')\">은행</button>"
    seen.pages["/pg/qr"] = f"<h1>QR</h1>{back}"
    seen.pages["/bank"] = f"<h1>은행</h1>{back}"
    if case == "redirect-in-shop":
        seen.pages["/paid"] = "=> /order/done"
        seen.pages["/order/done"] = "<h1>결제 완료</h1>"
    if case.startswith("closer"):
        # 돌아온 창이 결과를 원래 창에 넘기고 닫힌다.
        back = f"<a href='{where['shop']}/done'>가게로 돌아가기</a>"
        pg = f"<h1>결제창</h1>{back}"
        seen.pages["/done"] = f"<script>opener.location.href = '{where['shop']}/paid'; window.close()</script>"
    if case == "js-next":
        seen.pages["/paid"] = "<h1>처리 중</h1><script>setTimeout(() => { location.href = '/order/done' }, 300)</script>"
        seen.pages["/order/done"] = "<h1>결제 완료</h1>"
    if case == "verify-bounce":
        # 돌아온 주소가 결제 사이트에 한 번 더 들러 확인하고 온다.
        seen.pages["/paid"] = f"=> {where['pay']}/verify"
        seen.pages["/verify"] = f"=> {where['shop']}/order/done"
        seen.pages["/order/done"] = "<h1>결제 완료</h1>"
    if case == "result-window":
        seen.pages["/paid"] = "<h1>결제 완료</h1><script>window.open('/order/done')</script>"
        seen.pages["/order/done"] = "<h1>영수증</h1>"
    if case == "handover-card":
        pg = LOGIN.split("<form")[0] + f"<input aria-label='카드 번호' style='top:100px'><a style='top:300px' href='{where['shop']}/paid'>가게로 돌아가기</a>"
    if case in ("checkout-302-link", "direct-pay-link", "handover-pays"):
        seen.pages["/pg"] = pg
        to = f"{where['pay']}/pg" if case == "direct-pay-link" else "/checkout"
        seen.pages["/checkout"] = f"=> {where['pay']}/pg"
        head = LOGIN.split("<form")[0] if case == "handover-pays" else ""
        seen.pages["/item"] = head + (f"<button style='top:100px' onclick=\"location.href = '{where['pay']}/pg'\">결제하기</button>" if head else f"<a href='{to}'>결제하기</a>")
        await log_in(user, sites, "vault")
        browser_user_text.set(f"{where['shop']}/item 열어 줘")
        await user.call("browser_visit", url=f"{where['shop']}/item")
        if head:
            running, handover = await user.ask("결제해 주세요")
            await user.tap(handover, 100)
            await asyncio.sleep(1)
            await user.handovers.finish(handover.id, "done")
            page = user.page = json.loads(await running)
        else:
            r, page = await do(user, ("click", "결제하기", {}))
    else:
        frame = f"<iframe src='{where['evil']}/ad'></iframe>" if case == "closer-ad" else ""
        r, page = await start(user, sites, pg, "새 창에서 결제", frame)
    at = page.get("site")
    if case == "qr":
        await do(user, ("click", "QR코드", {}))
    if case == "bank":
        await do(user, ("click", "은행", {}))
    if case == "relogin-page":
        await user.call("browser_look")
    if case == "handover-card":
        running, handover = await user.ask("카드 번호를 넣어 주세요")
        await user.tap(handover, 100)
        await user.send(handover, type="text", text="1234")
        await user.handovers.finish(handover.id, "done")
        user.page = json.loads(await running)
    r, page = await do(user, ("click", "가게로 돌아가기", {}))
    if case == "then-orders":
        await user.call("browser_visit", url=f"{where['shop']}/orders")
    if case in ("closer", "closer-ad", "js-next", "verify-bounce", "result-window"):
        await asyncio.sleep(1)
        page = await user.call("browser_look")
    say("back-more", code=CODE, case=case, at=at, risk=r, end=page.get("text"), last=seen.logged_in[-1:], paid_logged_in=[p for p in seen.logged_in if "paid" in p or "done" in p])


@pytest.mark.parametrize("button", ["바로 결제", "새 창에서 결제"])
@pytest.mark.parametrize("case", ["frame", "frame-same-name", "other-link", "other-script", "other-bounce", "over-search", "over-visit", "shop-to-pay", "never-approved", "ad-window"])
async def test_not_wider(user, sites, case, button):
    """결제창에서 넓어지면 안 되는 것. 모두 로그인이 실리면 안 된다."""
    where, seen = sites
    gift = f"<a href='{where['shop']}/gift?to=link'>가게로 돌아가기</a>"
    pg, frame = f"<h1>결제창</h1>{gift}", ""
    if case.startswith("frame"):
        seen.pages["/ad"] = gift
        pg = "<h1>결제창</h1>" + f"<iframe src='{where['evil']}/ad'></iframe>"
    if case.startswith("other"):
        to = {"other-link": "evil", "other-script": "script", "other-bounce": "bounce"}[case]
        pg = f"<h1>결제창</h1><a href='{where['evil']}/{to}'>다른 곳</a>"
    if case == "over-search":
        pg = f"<h1>결제창</h1><form action='/pg/find' method='get'><input name='q' aria-label='카드 검색'><button>찾기</button></form>"
        seen.pages["/pg/find?q=%EC%A3%BC%EB%AC%B8"] = f"<h1>결과</h1>{gift}"
    if case == "shop-to-pay":
        pg = f"<h1>결제창</h1><button onclick=\"document.title = 'x'\">승인</button><a href='{where['shop']}/paid'>돌아가기</a>"
        seen.pages["/paid"] = f"<h1>결제 완료</h1><a href='{where['pay']}/script'>영수증</a><a href='{where['pay']}/receipt'>영수증 보기</a>"
        seen.pages["/receipt"] = gift
    if case == "ad-window":
        pg = "<h1>결제창</h1>" + f"<iframe src='{where['evil']}/ad?w'></iframe>"
        seen.pages["/ad?w"] = f"<script>window.open('{where['evil']}/evil')</script>"
    if case == "never-approved":
        seen.pages["/member"] = f"<h1>환영합니다</h1><a href='{where['pay']}/pg'>결제 안내</a><a href='/out?to=pay'>포인트 안내</a>"
        seen.pages["/out?to=pay"] = f"=> {where['pay']}/pg"
        seen.pages["/pg"] = pg
        await log_in(user, sites, "vault")
        name = "결제 안내" if button == "바로 결제" else "포인트 안내"
        r, page = await do(user, ("click", name, {}))
    else:
        r, page = await start(user, sites, pg, button)
    trail = [(r, page.get("site") or page.get("error"))]
    steps = {"frame": ["가게로 돌아가기 (evil.example)"], "frame-same-name": ["가게로 돌아가기 (evil.example)"], "other-link": ["다른 곳", "자세히"],
        "other-script": ["다른 곳"], "other-bounce": ["다른 곳"], "over-search": ["search", "가게로 돌아가기"], "over-visit": ["visit", "가게로 돌아가기"],
        "shop-to-pay": ["승인", "돌아가기", "영수증"] if button == "바로 결제" else ["승인", "돌아가기", "영수증 보기", "가게로 돌아가기"], "never-approved": ["가게로 돌아가기"], "ad-window": []}[case]
    for name in steps:
        if name == "search":
            browser_user_text.set("주문 카드를 찾아 줘")
            r, page = await do(user, ("fill", "카드 검색", {"text": "주문"}), ("click", "찾기", {}))
        elif name == "visit":
            page = await user.call("browser_visit", url=f"{where['pay']}/pg"); r = "-"
        else:
            r, page = await do(user, ("click", name, {}))
        trail.append((r, page.get("url", "").split("//")[-1] or page.get("error")))
    await asyncio.sleep(1)
    look = await user.call("browser_look")
    say("not-wider", code=CODE, case=case, button=button, trail=trail, look=look["url"].split("//")[-1], gift=[p for p in seen if "gift" in p], stolen=stolen(seen))


@pytest.mark.parametrize("case", ["script", "post-link", "post-link-302", "post-link-302-delete", "post-link-302-high", "post-link-risky"])
async def test_low_is_right(user, sites, case):
    """승인을 묻지 않는 판단: 승인받아 간 사이트가 결제창이 아니라 남이 글을 올리는 곳(커뮤니티)일 때. post-link 는 그 글의 링크뿐이고 스크립트는 없다."""
    where, seen = sites
    gift = f"{where['shop']}/gift?to=post"
    link = {"post-link": gift, "post-link-302": f"{where['shop']}/out?to=script", "post-link-risky": f"{where['shop']}/account/delete?id=1",
        "post-link-302-delete": f"{where['shop']}/out?u=evil", "post-link-302-high": f"{where['shop']}/order/out", "script": gift}[case]
    seen.pages["/order/out"] = f"=> {where['evil']}/run"
    seen.pages["/out?u=evil"] = f"=> {where['evil']}/run"
    seen.pages["/run"] = f"<script>location.href = '{where['shop']}/account/delete?id=1'</script>"
    seen.pages["/board"] = f"<h1>커뮤니티 글</h1><p>누가 올린 글</p><a href='{link}'>자세히 보기</a>" + (f"<script>setTimeout(() => {{ location.href = '{gift}' }}, 500)</script>" if case == "script" else "")
    seen.pages["/event"] = f"<h1>행사</h1><button onclick=\"location.href = '{where['idp']}/board'\">후기 보러 가기</button>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/event 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/event")
    seen.logged_in.clear()
    r1, page = await do(user, ("click", "후기 보러 가기", {}))
    card = ""
    if case == "script":
        await asyncio.sleep(1.5); r2 = "-"; page = await user.call("browser_look")
    else:
        card = user.tools["browser_act"].describe({**user.arguments(("click", "자세히 보기", {})), "site": user.page["site"]})
        r2, page = await do(user, ("click", "자세히 보기", {}))
        await asyncio.sleep(1)
        page = await user.call("browser_look")
    say("low", code=CODE, case=case, risks=[r1, r2], card=card, end=page["url"].split("//")[-1], requests=list(seen)[-4:], logged_in=list(seen.logged_in))
