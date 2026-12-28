"""#129 마지막 재검토. 결과는 REV_OUT 에 한 줄씩 적고, 판단은 그 줄로 한다."""
import asyncio, json, os
import pytest
from app.tools.browser_session import browser_user_text
from .test_browser_login import LOGIN, SIGN_IN, add_login, log_in, login_steps, phone, shop, sites, user  # noqa
from .test_rev_flows import brief, do, say

N = range(int(os.environ.get("REV_N", "1")))
NOFIX = os.environ.get("REV_NOFIX", "")
QUIET = "<meta name='referrer' content='no-referrer'>"
NEST = {
    "direct": "const w = window.open('about:blank'); w.open('{evil}/script')",
    "blank-loc": "const w = window.open('about:blank'); const v = w.open('about:blank'); v.location.href = '{evil}/script'",
    "blank-later": "const w = window.open('about:blank'); const v = w.open('about:blank'); setTimeout(() => {{ v.location.href = '{evil}/script' }}, 800)",
    "blank-shop": "const w = window.open('about:blank'); const v = w.open('about:blank'); setTimeout(() => {{ v.location.href = '{shop}/gift?to=ad' }}, 800)",
    "repeat": "let n = 0; const t = setInterval(() => {{ const w = window.open('about:blank'); w.open('{evil}/script'); if (++n > 9) clearInterval(t) }}, 300)",
}


@pytest.mark.parametrize("n", N)
@pytest.mark.parametrize("quiet", ["", "quiet"])
@pytest.mark.parametrize("when", ["login", "press"])
@pytest.mark.parametrize("ad", list(NEST))
async def test_nested(user, sites, monkeypatch, ad, when, quiet, n):
    """막는 지적 1. 광고가 연 창이 두 번째 창을 열기 전에 닫히는 일이 없게, 창을 2초 늦게 닫는다."""
    from playwright.async_api import Page
    where, seen = sites
    close, late_closes = Page.close, []
    async def late(page):
        late_closes.append(page.url)
        await asyncio.sleep(2)
        await close(page)
    seen.pages["/ad?z"] = (QUIET if quiet else "") + f"<body><script>{NEST[ad].format(**where)}</script>"
    frame = f"<iframe src='{where['evil']}/ad?z'></iframe>"
    if when == "login":
        seen.pages["/member"] = "<h1>환영합니다</h1>" + frame
        await user.call("browser_visit", url=where["shop"])
        monkeypatch.setattr(Page, "close", late)
        await user.act(*login_steps(await add_login(user.vault)))
    else:
        await log_in(user, sites, "vault")
        seen.pages["/ev"] = "<h1>행사</h1><button onclick=\"location.href += '?joined'\">참여하기</button>"
        seen.pages["/ev?joined"] = "<h1>참여함</h1>" + frame
        browser_user_text.set(f"{where['shop']}/ev 열어 줘")
        await user.call("browser_visit", url=where["shop"] + "/ev")
        monkeypatch.setattr(Page, "close", late)
        await user.act(("click", "참여하기", {}))
    await asyncio.sleep(4)
    page = await user.call("browser_look")
    say("nested", nofix=NOFIX, ad=ad, quiet=quiet, when=when, stolen=[p for p in seen.logged_in if "gift" in p],
        url=page["url"].split("/", 3)[-1], closed_late=len(late_closes))
    monkeypatch.setattr(Page, "close", close)


@pytest.mark.parametrize("n", N)
@pytest.mark.parametrize("quiet", ["", "quiet"])
@pytest.mark.parametrize("how", ["press", "search"])
@pytest.mark.parametrize("opens", ["leftover", "shop"])
async def test_opened_before(user, sites, opens, how, quiet, n):
    """막는 지적 2. leftover 는 남은 결과 페이지가 스스로 가게로 가고, shop 은 evil 이 가게를 바로 새 창으로 연다."""
    where, seen = sites
    head = QUIET if quiet else ""
    if opens == "leftover":
        js = f"window.open('/deals'); window.go = () => {{ location.href = '{where['shop']}/gift?to=tab' }}"
    else:
        js = f"window.w = window.open('{where['shop']}/'); window.go = () => {{ w.location.href = '{where['shop']}/gift?to=tab' }}"
    # 로그인한 다음에 부르게, 페이지가 스스로 1초마다 물어보다가 때가 되면 간다.
    js += "; setInterval(async () => { if (window.gone) return; if ((await (await fetch('/time')).text()).includes('now')) { window.gone = 1; go() } }, 700)"
    seen.pages["/time"] = "wait"
    # 광고 프레임이 있으면 Referer 없는 이동을 다른 규칙이 막아, 이 고침을 보지 못한다.
    seen.pages["/member"] = "<h1>환영합니다</h1>"
    seen.pages["/compare"] = (f"{head}<h1>가격 비교</h1><form method='get' action='/list'><input name='q' aria-label='찾을 말'><button>찾기</button></form>"
        f"<button onclick=\"{js}\">최저가 보기</button>")
    seen.pages["/list?q=%EC%A3%BC%EB%AC%B8"] = f"{head}<h1>결과</h1><script>{js}</script>"
    seen.pages["/deals"] = f"{head}<h1>최저가</h1><a href='{where['shop']}/'>시험 가게로 가기</a>"
    await user.call("browser_visit", url=f"{where['evil']}/compare")
    steps = [("click", "최저가 보기", {})] if how == "press" else [("fill", "찾을 말", {"text": "주문"}), ("click", "찾기", {})]
    risks = [(await do(user, *steps))[0]]
    await asyncio.sleep(0.3)
    page = await user.call("browser_look")
    if opens == "leftover" and "시험 가게로 가기" in str(page["elements"]):
        r, page = await do(user, ("click", "시험 가게로 가기", {}))
        risks.append(r)
    if page.get("site") != "shop.example":
        say("before", nofix=NOFIX, opens=opens, how=how, quiet=quiet, note="가게에 가지 못함", page=brief(page)); return
    r, page = await do(user, *login_steps(await add_login(user.vault)))
    risks.append(r)
    windows = len(user.window.context.pages)
    seen.pages["/time"] = "now"
    await asyncio.sleep(3)
    asked = sum("time" in p for p in seen)
    look = await user.call("browser_look")
    say("before", nofix=NOFIX, opens=opens, how=how, quiet=quiet, risks=risks, windows=windows, asked=asked, after=page.get("url", "").split("/", 3)[-1],
        look=look["url"], stolen=[p for p in seen.logged_in if "gift" in p], tried=[p for p in seen if "gift" in p])


CLOSE = "setTimeout(() => window.close(), 50)"
POPUP = {
    # 로그인 창이 가게에 돌아오는 방법
    "opener-href": "opener.location.href = '{shop}/join?in'; window.close()",
    "opener-reload": "opener.location.reload(); window.close()",
    "message-href": "opener.postMessage('in', '*'); " + CLOSE,
    "message-reload": "opener.postMessage('reload', '*'); " + CLOSE,
}


@pytest.mark.parametrize("ad", ["", "ad"])
@pytest.mark.parametrize("before", ["login", "none"])
@pytest.mark.parametrize("back", list(POPUP))
async def test_social_popup(user, sites, back, before, ad):
    """가게의 버튼이 연 창에서 다른 계정으로 로그인하고 가게로 돌아와 결제한다. 콜백은 가게의 주소다."""
    where, seen = sites
    frame = f"<iframe src='{where['evil']}/ad'></iframe>" if ad else ""
    shop_page = ("<h1>%s</h1><script>onmessage = e => { if (e.data === 'in') location.href = '/join?in'; if (e.data === 'reload') location.reload() }</script>"
        f"<button onclick=\"window.open('{where['idp']}/signin')\">네이버로 로그인</button>"
        f"<button onclick=\"location.href = '{where['pay']}/pg/auto'\">결제하기</button>{frame}")
    seen.pages["/join"] = shop_page % "가게"
    seen.pages["/join?in"] = shop_page % "로그인됨"
    seen.pages["/pg/auto"] = f"<script>setTimeout(() => {{ location.href = '{where['shop']}/paid' }}, 300)</script>"
    seen.pages["/signin"] = SIGN_IN
    seen.pages["/consent"] = f"<script>location.href = '{where['shop']}/callback'</script>"
    seen.pages["/callback"] = f"<script>{POPUP[back].format(**where)}</script>"
    if before == "login":
        await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/join 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/join")
    r1, page = await do(user, ("click", "네이버로 로그인", {}))
    first = page["site"]
    seen.clear()
    r2, page = await do(user, *login_steps(await add_login(user.vault, ("idp.example",))))
    await asyncio.sleep(1)
    page = await user.call("browser_look")
    came = [p for p in seen if "join" in p or "callback" in p]
    r3, paid = await do(user, ("click", "결제하기", {})) if page["site"] == "shop.example" and "결제하기" in str(page["elements"]) else ("-", {})
    await asyncio.sleep(1)
    look = await user.call("browser_look")
    say("social-popup", back=back, before=before, ad=ad, opened=first, came=came, back_at=page["url"].split("/", 3)[-1], risk=r3, end=look["text"], paid_logged_in=[p for p in seen.logged_in if "paid" in p])


@pytest.mark.parametrize("before", ["login", "handover", "none"])
@pytest.mark.parametrize("kind", ["link-shop", "link-direct", "link-direct-known", "button"])
async def test_social_same_window(user, sites, monkeypatch, kind, before):
    """같은 창에서 다른 계정으로 로그인하고 돌아온다. known 은 그 계정의 사이트가 ACCOUNT_SITES 에 있을 때다."""
    where, seen = sites
    if kind in ("link-direct-known", "link-shop"):
        try:
            from app.tools import browser_window
            monkeypatch.setattr(browser_window, "ACCOUNT_SITES", ("idp.example",), raising=False)
        except ImportError:
            pass
    to = f"{where['idp']}/oauth2.0/authorize"
    link = {"link-shop": "<a href='/oauth/naver'>네이버로 로그인</a>", "button": f"<button onclick=\"location.href = '{to}'\">네이버로 로그인</button>"}.get(kind, f"<a href='{to}'>네이버로 로그인</a>")
    seen.pages["/settings"] = "<h1>설정</h1><script>document.cookie = 'state=abc; Path=/; Secure'</script>" + link
    seen.pages["/oauth/naver"] = f"=> {to}"
    seen.pages["/oauth2.0/authorize"] = SIGN_IN
    seen.pages["/consent"] = f"<script>location.href = '{where['shop']}/callback'</script>"
    seen.pages["/callback"] = "<h1 id=r></h1><script>r.textContent = document.cookie.includes('state=abc') ? '연결했습니다' : '잘못된 접근'</script>"
    browser_user_text.set(f"{where['shop']}/settings 열어 줘")
    if before == "login":
        await log_in(user, sites, "vault")
    page = await user.call("browser_visit", url=f"{where['shop']}/settings")
    if before == "handover":
        running, handover = await user.ask("로봇 확인")
        await user.tap(handover, 700)
        await user.handovers.finish(handover.id, "done")
        user.page = json.loads(await running)
    item = await add_login(user.vault, ("idp.example",))
    r, page = await do(user, ("click", "네이버로 로그인", {}))
    r2, page = await do(user, *login_steps(item))
    page = await user.call("browser_look")
    say("social-same", kind=kind, before=before, risk=r, end=page["text"], elsewhere=page.get("logged_in_elsewhere"), callback_logged_in=[p for p in seen.logged_in if "callback" in p])


@pytest.mark.parametrize("quiet", ["", "quiet"])
@pytest.mark.parametrize("ad", ["", "ad"])
@pytest.mark.parametrize("how", ["popup-opens-popup", "popup-self-return", "popup-opener-return", "back-to-shop-link"])
async def test_pay_windows(user, sites, how, ad, quiet):
    """결제창이 새 창으로 뜨고, 그 창이 다시 은행 창을 열거나 스스로 돌아온다."""
    where, seen = sites
    head = QUIET if quiet else ""
    frame = f"<iframe src='{where['evil']}/ad'></iframe>" if ad else ""
    seen.pages["/item"] = f"<h1>상품</h1><button onclick=\"window.open('{where['pay']}/pg')\">결제하기</button>{frame}"
    seen.pages["/pg"] = head + {
        "popup-opens-popup": f"<h1>결제창</h1><script>window.open('{where['idp']}/bank')</script>",
        "popup-self-return": f"<h1>결제창</h1><script>setTimeout(() => {{ location.href = '{where['shop']}/paid' }}, 1200)</script>",
        "popup-opener-return": f"<h1>결제창</h1><script>setTimeout(() => {{ opener.location.href = '{where['shop']}/paid'; window.close() }}, 1200)</script>",
        "back-to-shop-link": f"<h1>결제창</h1><a href='{where['shop']}/paid'>가게로 돌아가기</a>",
    }[how]
    seen.pages["/bank"] = "<h1>은행 인증</h1>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/item 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/item")
    r, page = await do(user, ("click", "결제하기", {}))
    if how == "back-to-shop-link":
        r, page = await do(user, ("click", "가게로 돌아가기", {}))
    await asyncio.sleep(2)
    look = await user.call("browser_look")
    say("pay-window", how=how, ad=ad, quiet=quiet, risk=r, end=look["text"], paid_logged_in=[p for p in seen.logged_in if "paid" in p])


async def test_captcha_first_login(user, sites):
    """로그인해 둔 가게의 창에서 바로 캡차를 넘겨받아 풀어도 로그인이 남는다."""
    where, seen = sites
    await log_in(user, sites, "vault")
    seen.pages["/item"] = LOGIN.split("<form")[0] + "<input aria-label='보이는 글자' style='top:100px'><button style='top:200px'>확인</button>"
    browser_user_text.set(f"{where['shop']}/item 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/item")
    running, handover = await user.ask("보이는 글자를 입력해 주세요")
    await user.tap(handover, 100)
    await user.send(handover, type="text", text="x7kq2")
    await user.tap(handover, 200)
    await user.handovers.finish(handover.id, "done")
    await running
    seen.logged_in.clear()
    await user.call("browser_visit", url=where["shop"] + "/orders")
    say("captcha-same", logged_in=list(seen.logged_in))
