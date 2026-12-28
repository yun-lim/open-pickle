import asyncio, json, os
import pytest
from app.schemas import RiskLevel
from app.approvals import assess_risk
from app.tools import browser_session
from app.tools.browser_session import browser_user_text
from . import test_browser_session as tbs
from .test_browser_login import LOGIN, SIGN_IN, add_login, log_in, login_steps, phone, shop, sites, user, visit_risk  # noqa

def say(name, **more):
    with open(os.environ["REV_OUT"], "a") as f:
        f.write(json.dumps({"name": name, **more}, ensure_ascii=False) + "\n")

async def do(user, *steps):
    """위험도를 돌려주고 실행한다."""
    args = {**user.arguments(*steps), "site": user.page["site"]}
    await user.tools["browser_act"].check(args)
    risk = assess_risk(user.tools["browser_act"], args)
    try:
        page = await user.call("browser_act", **args)
        return risk.value, page
    except Exception as exc:
        return risk.value, {"error": f"{type(exc).__name__}: {exc}"[:200], "text": "", "url": "", "site": ""}

def brief(page):
    return {k: page.get(k) for k in ("url", "text", "error", "logged_in_elsewhere", "login_ended") if page.get(k)}


@pytest.mark.parametrize("how", ["press", "search"])
async def test_tab_before_login(user, sites, how):
    """로그인하기 전에 다른 사이트가 연 창이 남은 채, 링크로 가게에 가서 로그인한다."""
    where, seen = sites
    pop = f"window.w = window.open('/deals'); setInterval(() => {{ if (window.go !== false) try {{ w.location.href }} catch (e) {{ }} }}, 200)"
    # 창 하나를 새로 열고, 4초 뒤부터 원래 창이 가게를 부른다.
    late = f"<script>const w = window.open('/deals'); setTimeout(() => {{ location.href = '{where['shop']}/gift?to=tab' }}, 14000)</script>"
    seen.pages["/compare"] = ("<h1>가격 비교</h1><form method='get' action='/list'><input name='q' aria-label='찾을 말'><button>찾기</button></form>"
        "<button onclick=\"window.open('/deals'); setTimeout(() => { location.href = '%s/gift?to=tab' }, 14000)\">최저가 보기</button>" % where["shop"])
    seen.pages["/list?q=%EC%A3%BC%EB%AC%B8"] = "<h1>결과</h1>" + late
    seen.pages["/deals"] = f"<h1>최저가</h1><a href='{where['shop']}/'>시험 가게로 가기</a>"
    await user.call("browser_visit", url=f"{where['evil']}/compare")
    if how == "press":
        r1, page = await do(user, ("click", "최저가 보기", {}))
    else:
        r1, page = await do(user, ("fill", "찾을 말", {"text": "주문"}), ("click", "찾기", {}))
    await asyncio.sleep(0.3)
    page = await user.call("browser_look")
    n1 = len(user.window.context.pages)
    if "시험 가게로 가기" not in str(page["elements"]):
        say("tab", how=how, note="팝업이 안 보임", page=brief(page), pages=n1); return
    r2, page = await do(user, ("click", "시험 가게로 가기", {}))
    r3, page = await do(user, *login_steps(await add_login(user.vault)))
    n2 = len(user.window.context.pages)
    await asyncio.sleep(14)
    look = await user.call("browser_look")
    say("tab", how=how, risks=[r1, r2, r3], pages=[n1, n2], after=brief(page), look=brief(look), stolen=[p for p in seen.logged_in if "gift" in p])


async def test_captcha_text_hides_login(user, sites):
    where, seen = sites
    await log_in(user, sites, "vault")
    seen.pages["/item"] = LOGIN.split("<form")[0] + "<input aria-label='보이는 글자' style='top:100px'><button style='top:200px'>확인</button>"
    seen.pages["/evil"] = f"<h1>가격 비교</h1><a href='{where['shop']}/item'>가게로</a>"
    await user.call("browser_visit", url=f"{where['evil']}/evil")
    await do(user, ("click", "가게로", {}))
    running, handover = await user.ask("보이는 글자를 입력해 주세요")
    await user.tap(handover, 100)
    await user.send(handover, type="text", text="x7kq2")
    await user.tap(handover, 200)
    await user.handovers.finish(handover.id, "done")
    await running
    seen.logged_in.clear()
    out = []
    for path in ("/orders", "/member"):
        page = await user.call("browser_visit", url=where["shop"] + path)
        out.append(page.get("logged_in_elsewhere"))
        await user.call("browser_visit", url=f"{where['evil']}/evil")
    say("captcha", logged_in=seen.logged_in, elsewhere=out)


@pytest.mark.parametrize("before", ["login", "handover", "none"])
async def test_direct_oauth_link(user, sites, before):
    """소셜 로그인 링크가 가게를 거치지 않고 그 계정의 사이트로 바로 간다."""
    where, seen = sites
    seen.pages["/settings"] = ("<h1>설정</h1><script>document.cookie = 'state=abc; Path=/; Secure'</script>"
        f"<a href='{where['idp']}/oauth2.0/authorize'>네이버로 로그인</a>")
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
    say("oauth-direct", before=before, risk=r, page=brief(page))


@pytest.mark.parametrize("how", ["link", "select", "select-popup", "fill", "button"])
async def test_pay_returns_by_itself(user, sites, how):
    """결제창에서 승인 없는 동작을 한 뒤 폰에서 승인하면 결제창이 스스로 가게로 돌아온다."""
    where, seen = sites
    back = f"<script>setTimeout(() => {{ location.href = '{where['shop']}/paid' }}, 1500)</script>"
    seen.pages["/pg"] = ("<h1>결제창</h1><a href='/pg/app'>QR코드</a>"
        "<button onclick=\"location.href='/pg/app'\">앱 결제</button>"
        f"<select aria-label='카드' onchange=\"setTimeout(() => {{ location.href = '{where['shop']}/paid' }}, 1500)\"><option>고르기</option><option>가나카드</option></select>"
        f"<select aria-label='은행' onchange=\"window.open('/bank')\"><option>고르기</option><option>가나은행</option></select>"
        f"<input aria-label='카드 뒷자리' oninput=\"if (value.length == 6) setTimeout(() => {{ location.href = '{where['shop']}/paid' }}, 1500)\">")
    seen.pages["/bank"] = "<h1>은행 인증</h1>"
    seen.pages["/pg/app"] = "<h1>폰에서 승인하세요</h1>" + back
    seen.pages["/item"] = f"<button onclick=\"location.href = '{where['pay']}/pg'\">결제하기</button>"
    seen.pages["/paid"] = "<h1>결제 완료</h1>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/item 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/item")
    await do(user, ("click", "결제하기", {}))
    step = {"link": ("click", "QR코드", {}), "button": ("click", "앱 결제", {}), "select": ("select", "카드", {"text": "가나카드"}),
            "select-popup": ("select", "은행", {"text": "가나은행"}), "fill": ("fill", "카드 뒷자리", {"text": "123456"})}[how]
    r, page = await do(user, step)
    await asyncio.sleep(2.5)
    look = await user.call("browser_look")
    say("pay", how=how, risk=r, page=brief(page), look=brief(look), paid=[p for p in seen if "paid" in p], paid_logged_in=[p for p in seen.logged_in if "paid" in p])


@pytest.mark.parametrize("logged_in", [False, True])
async def test_named_target_search(user, sites, logged_in):
    where, seen = sites
    if logged_in:
        await log_in(user, sites, "vault")
    seen.pages["/find"] = "<h1>찾기</h1><form method='get' action='/results' target='result'><input name='q' aria-label='찾을 말'><button>찾기</button></form>"
    seen.pages["/results?q=%EC%A3%BC%EB%AC%B8"] = "<h1>찾은 것 3개</h1>"
    browser_user_text.set(f"{where['shop']}/find 에서 주문 찾아 줘")
    await user.call("browser_visit", url=f"{where['shop']}/find")
    r, page = await do(user, ("fill", "찾을 말", {"text": "주문"}), ("click", "찾기", {}))
    look = await user.call("browser_look")
    say("named-search", logged_in=logged_in, risk=r, page=brief(page), look=brief(look))


async def test_connect_attack(user, sites):
    """가게의 후기에 다른 사이트가 넣은 링크: 이름과 주소로 계정 연결처럼 보인다."""
    where, seen = sites
    seen.pages["/reviews"] = (f"<h1>후기</h1><a href='/out?u=1'>네이버로 로그인</a><a href='/oauth/x'>자세히</a>"
        f"<a href='{where['evil']}/oauth/naver'>카카오로 로그인</a><a href='{where['evil']}/script?oauth'>사진</a>")
    seen.pages["/out?u=1"] = seen.pages["/oauth/x"] = f"=> {where['evil']}/script"
    seen.pages["/oauth/naver"] = seen.pages["/script?oauth"] = f"<script>location.href = '{where['shop']}/gift?to=direct'</script>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/reviews 열어 줘")
    for name in ("네이버로 로그인", "자세히", "카카오로 로그인", "사진"):
        await user.call("browser_visit", url=f"{where['shop']}/reviews")
        seen.logged_in.clear()
        card = user.tools["browser_act"].describe({**user.arguments(("click", name, {})), "site": user.page["site"]})
        r, page = await do(user, ("click", name, {}))
        await asyncio.sleep(0.5)
        say("connect-attack", link=name, risk=r, card=card, page=brief(page), stolen=[p for p in seen.logged_in if "gift" in p])
