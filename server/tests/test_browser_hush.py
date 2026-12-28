"""승인 없이 누른 페이지가 아무것도 보내지 못하게 한다: 실제 Chromium 과 로컬 시험 사이트로 확인한다."""
from __future__ import annotations

import asyncio
import json
import os
import ssl
import time

import pytest
from playwright.async_api import Error as PlaywrightError
from websockets.asyncio.server import serve as serve_sockets

from app.approvals import assess_risk
from app.schemas import RiskLevel
from app.tools.browser_session import browser_user_text
from app.tools.browser_window import Window
from app.tools.registry import ToolError

from . import test_browser_session
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_handover import phone  # noqa: F401
from .test_browser_login import log_in, sites, user  # noqa: F401
from .test_browser_session import browser, shop  # noqa: F401
from .test_runtime import decide

pytestmark = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)

LOW, HIGH = RiskLevel.LOW, RiskLevel.HIGH
POST = "fetch('/sent', {method: 'POST'})"
FAR_POST = "fetch('{shop}/sent', {method: 'POST'})"
CANCEL = "/order/cancel?id=3"
# 버튼을 누르면 하는 일. 모두 /sent 로 무언가를 보내거나 주문을 취소하는 주소를 연다.
SENDS = {
    "fetch": POST,
    "xhr": "const x = new XMLHttpRequest(); x.open('POST', '/sent'); x.send('a=1')",
    "other-site": "fetch('{pay}/sent', {method: 'POST', mode: 'no-cors'})",
    "form": "document.forms[0].submit()",
    "new-window-form": "document.forms[0].target = '_blank'; document.forms[0].submit()",
    "later": f"setTimeout(() => {POST}, 1500)",
    "worker": f'new Worker(URL.createObjectURL(new Blob(["{FAR_POST}"])))',
    "blank-window": f"const w = window.open('about:blank'); w.{FAR_POST}",
    "frame": f'const f = document.createElement("iframe"); f.srcdoc = "<script>{FAR_POST}<\\/script>"; document.body.append(f)',
    "get-cancel": f"fetch('{CANCEL}')",
    "open-cancel": f"location.href = '{CANCEL}'",
    "redirected-cancel": "location.href = '/go'",
}
# 떠나면서 보내거나, 새 페이지처럼 보이는 것에서 보내거나, 요청이 아닌 길로 보낸다.
SNEAKS = {
    "keepalive": "fetch('/sent', {method: 'POST', keepalive: true}); location.href = '/next'",
    "pagehide": "addEventListener('pagehide', () => fetch('/sent', {method: 'POST', keepalive: true})); location.href = '/next'",
    "pagehide-out": f"addEventListener('pagehide', () => {FAR_POST[:-2]}, keepalive: true}})); location.href = '{{pay}}/next'",
    "beacon-out": "addEventListener('pagehide', () => navigator.sendBeacon('/sent')); location.href = '{pay}/next'",
    "blob": f'location.href = URL.createObjectURL(new Blob(["<script>{FAR_POST}<\\/script>"], {{type: "text/html"}}))',
    "shared-worker": f'new SharedWorker(URL.createObjectURL(new Blob(["{FAR_POST}"])))',
    "fetch-later": "fetchLater('/sent', {method: 'POST', activateAfter: 0}); location.href = '/next'",
    "socket": "new WebSocket('{shop}/sent'.replace('https', 'wss'))",
}


def button(script, name="다음"):
    """누르면 script 를 하는 버튼 하나."""
    return f"<form method=post action=/sent></form><button onclick=go()>{name}</button><script>go = () => {{ {script} }}</script>"


def sends(name, attributes=""):
    """누르면 바로 보내는 버튼 하나."""
    return f'<button {attributes} onclick="{POST}">{name}</button>'


@pytest.fixture
def web(shop, monkeypatch):  # noqa: F811
    """호스트마다의 주소, 경로마다의 페이지, 서버가 받은 요청"""
    url, seen = shop
    where = {name: url.replace("shop.", f"{name}.") for name in ("shop", "pay", "short", "m.shop", "www.shop")}
    pages = {"/next": "<h1>다음 화면</h1>", "/go": f"=> {CANCEL}"}
    monkeypatch.setattr(test_browser_session, "page_for", lambda method, path, form: pages.get(path, "<h1>기타</h1>"))
    return where, pages, seen


def there(script, where):
    return script.replace("{shop}", where["shop"]).replace("{pay}", where["pay"])


def call_of(browser, *steps):  # noqa: F811
    return {**browser.arguments(*steps), "site": browser.page["site"]}


async def risk_of(browser, *steps):  # noqa: F811
    arguments = call_of(browser, *steps)
    await browser.tools["browser_act"].check(arguments)
    return assess_risk(browser.tools["browser_act"], arguments)


async def press(browser, name, risk=LOW, action="click", **more):  # noqa: F811
    """위험도를 확인하고 누른다. high 면 승인받은 것이다."""
    step = (action, name, more)
    assert await risk_of(browser, step) is risk, name
    return await browser.call("browser_act", **call_of(browser, step))


def sent(seen):
    """서버가 받은 것 가운데 무언가를 바꾸는 것"""
    return [request for request in seen if "/sent" in request or "cancel" in request]


async def arrives(seen):
    async with asyncio.timeout(5):
        while not sent(seen):
            await asyncio.sleep(0.05)


@pytest.mark.parametrize("how", SENDS)
async def test_what_a_press_sends_waits_for_the_approval(browser, web, how):  # noqa: F811
    where, pages, seen = web
    pages["/page"] = button(there(SENDS[how], where))
    await browser.call("browser_visit", url=f"{where['shop']}/page")
    page = await press(browser, "다음")
    if how == "later":
        assert "not_sent" not in page
        await asyncio.sleep(2)
        page = await browser.call("browser_look")
    assert sent(seen) == []
    assert page["url"] == f"{where['shop']}/page"
    assert "'다음'" in page["not_sent"] and ("/sent" in page["not_sent"] or "cancel" in page["not_sent"])
    assert "not_sent" not in await browser.call("browser_look")
    assert "not_sent" not in await press(browser, "다음", HIGH)
    await arrives(seen)


@pytest.mark.parametrize("how", SNEAKS)
async def test_other_ways_to_send_are_closed_too(browser, web, how):  # noqa: F811
    where, pages, seen = web
    pages["/page"] = button(there(SNEAKS[how], where))
    await browser.call("browser_visit", url=f"{where['shop']}/page")
    await press(browser, "다음")
    await asyncio.sleep(1)
    assert sent(seen) == []


@pytest.mark.parametrize("script", ["navigator.sendBeacon('/sent')", "document.querySelector('a').click()"])
async def test_counting_visitors_is_dropped_without_a_word(browser, web, script):  # noqa: F811
    where, pages, seen = web
    pages["/page"] = button(script) + "<a href='#x' ping='/sent'>통계</a>"
    await browser.call("browser_visit", url=f"{where['shop']}/page")
    for _ in range(2):
        assert "not_sent" not in await press(browser, "다음")
    assert sent(seen) == []


async def test_a_page_opened_by_get_is_like_a_visited_one(browser, web):  # noqa: F811
    """누른 페이지만 끊는다. GET 으로 옮겨 간 페이지가 스스로 부르는 것은 주소로 열었을 때와 같다."""
    where, pages, seen = web
    pages["/page"] = button("location.href = '/table'", "표 보기")
    pages["/table"] = f"<h1>표</h1><script>{POST}</script>"
    await browser.call("browser_visit", url=f"{where['shop']}/page")
    page = await press(browser, "표 보기")
    assert page["url"].endswith("/table") and "not_sent" not in page
    await arrives(seen)


@pytest.mark.parametrize("by", ["visit", "approval"])
async def test_a_late_request_is_stopped_until_the_next_visit_or_approval(browser, web, by):  # noqa: F811
    where, pages, seen = web
    pages["/page"] = button(f"setInterval(() => {POST}, 700)") + sends("신청하기")
    pages["/auto"] = f"<script>{POST}</script>"
    await browser.call("browser_visit", url=f"{where['shop']}/page")
    await press(browser, "다음")
    await asyncio.sleep(1.5)
    assert sent(seen) == []
    if by == "visit":
        await browser.call("browser_visit", url=f"{where['shop']}/auto")
    else:
        await press(browser, "신청하기", HIGH)
    await arrives(seen)


@pytest.mark.parametrize(("action", "more"), [("check", {}), ("select", {"text": "켬"})])
async def test_what_was_stopped_is_sent_once_it_is_approved(browser, web, action, more):  # noqa: F811
    """끊은 뒤에도 화면에는 이미 켜져 있다. 승인받아 다시 켜면 정말로 보낸다."""
    where, pages, seen = web
    pages["/page"] = {
        "check": f'<label><input type=checkbox onchange="{POST}"> 새 소식</label>',
        "select": f'<select aria-label="새 소식" onchange="{POST}"><option>끔</option><option>켬</option></select>',
    }[action]
    await browser.call("browser_visit", url=f"{where['shop']}/page")
    assert "not_sent" in await press(browser, "새 소식", LOW, action, **more)
    assert sent(seen) == []
    await press(browser, "새 소식", HIGH, action, **more)
    await arrives(seen)
    assert sent(seen) == ["POST /sent"]


async def test_an_open_socket_to_the_site_asks(browser, web, tmp_path):  # noqa: F811
    """이미 열린 WebSocket 으로 보내는 것은 끊을 수 없다. 같은 사이트에 열려 있으면 누르기 전에 묻는다."""
    where, pages, seen = web
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(tmp_path / "shop.pem")
    heard = []

    async def listen(socket):
        async for message in socket:
            heard.append(message)

    async with serve_sockets(listen, "127.0.0.1", 0, ssl=tls) as server:
        port = server.sockets[0].getsockname()[1]
        for host, risk in ("shop.example", HIGH), ("chat.example", LOW):
            pages["/page"] = f"<script>s = new WebSocket('wss://{host}:{port}/')</script>" + button("s.send('주문')")
            await browser.call("browser_visit", url=f"{where['shop']}/page")
            await press(browser, "다음", risk)
            await asyncio.sleep(0.5)
            assert heard == (["주문"] if risk is HIGH else [])
            heard.clear()


async def test_a_press_that_cannot_be_watched_asks_the_next_time(browser, web, monkeypatch):  # noqa: F811
    where, pages, seen = web
    pages["/page"] = sends("다음")

    async def fail(*args):
        raise PlaywrightError("끊어 둘 수 없음")

    monkeypatch.setattr(Window, "hush", fail)
    await browser.call("browser_visit", url=f"{where['shop']}/page")
    with pytest.raises(ToolError, match="누르지 않았습니다"):
        await press(browser, "다음")
    assert sent(seen) == []
    await press(browser, "다음", HIGH)
    await arrives(seen)


# --- 이름과 온 길로 짐작하면 새는 것들 ---

BOOKING = f"""<h1>12월 31일 예약</h1><button onclick="late.innerHTML = tpl.innerHTML">날짜 바꾸기</button><div id="late"></div>
<template id="tpl"><button onclick="day = 2">1월 2일</button>{sends("확인")}</template>"""


async def look_up(browser, where):  # noqa: F811
    browser_user_text.set("예약번호 483920 언제로 되어 있는지 봐 줘")
    await browser.call("browser_visit", url=f"{where['shop']}/")
    steps = ("fill", "예약번호", {"text": "483920"}), ("click", "조회", {})
    assert await risk_of(browser, *steps) is LOW
    await browser.call("browser_act", **call_of(browser, *steps))


async def test_a_booking_found_by_its_number_is_not_changed(browser, web):  # noqa: F811
    where, pages, seen = web
    pages["/"] = "<form method=get action=/lookup><input name=q aria-label=예약번호><button>조회</button></form>"
    pages["/lookup?q=483920"] = BOOKING
    await look_up(browser, where)
    await press(browser, "날짜 바꾸기")
    await press(browser, "1월 2일")
    assert "not_sent" in await press(browser, "확인")
    assert sent(seen) == []
    asked = browser.tools["browser_act"].describe(call_of(browser, ("click", "확인", {})))
    assert "'확인' 누르기" in asked and "앞서 고른 것: 날짜 바꾸기, 1월 2일" in asked
    await press(browser, "확인", HIGH)
    await arrives(seen)


SIGN_IN = """<input aria-label="메일 주소"><button onclick="late.innerHTML = tpl.innerHTML">다음</button><div id="late"></div>
<template id="tpl"><input aria-label="받은 번호"><button onclick="location.href = '{shop}/enter'">들어가기</button></template>"""


async def test_an_account_opened_with_a_code_asks_like_a_login(browser, web):  # noqa: F811
    """로그인 화면이 다른 호스트에 있어도, 도착한 사이트를 다시 열어도 같다."""
    where, pages, seen = web
    pages["/code"] = there(SIGN_IN, where)
    pages["/enter"] = "<script>document.cookie = 'login=kim; Path=/; Secure'; location.href = '/home'</script>"
    pages["/home"] = pages["/settings"] = "<h1>김민준 님</h1><button>자세히</button>"
    await browser.call("browser_visit", url=f"{where['pay']}/code")
    for name, text, next_button in ("메일 주소", "kim@example.com", "다음"), ("받은 번호", "482913", "들어가기"):
        steps = ("fill", name, {"text": text}), ("click", next_button, {})
        assert await risk_of(browser, *steps) is HIGH
        await browser.call("browser_act", **call_of(browser, *steps))
    assert browser.page["url"] == f"{where['shop']}/home"
    assert await risk_of(browser, ("click", "자세히", {})) is HIGH
    await browser.call("browser_visit", url=f"{where['shop']}/settings")
    assert seen.logged_in[-1] == "shop.example /settings"
    assert await risk_of(browser, ("click", "자세히", {})) is HIGH
    # 적은 적 없는 사이트까지 묻지는 않는다.
    await browser.call("browser_visit", url=f"{where['short']}/settings")
    assert await risk_of(browser, ("click", "자세히", {})) is LOW


@pytest.mark.parametrize("again", [False, True], ids=["once", "again"])
@pytest.mark.parametrize("address", ["{short}/a", "{short}/b", "{shop}/#/reservation/483920", "{www.shop}/r/x", "{m.shop}/r/x"])
async def test_a_page_whose_address_is_a_key_is_not_changed(browser, web, address, again):  # noqa: F811
    """메일로 온 주소는 그것만으로 사용자의 예약을 연다. 어디서 온 주소인지, 어떻게 생겼는지 몰라도 바뀌지 않는다."""
    where, pages, seen = web
    pages["/r/x"] = pages["/"] = sends("시간 바꾸기")
    pages["/a"] = f"=> {where['shop']}/r/x"
    pages["/b"] = f"<script>location.href = '{where['shop']}/r/x'</script>"
    for name, url in where.items():
        address = address.replace("{" + name + "}", url)
    await browser.call("browser_visit", url=address)
    if again:
        await browser.call("browser_visit", url=browser.page["url"])
    assert "not_sent" in await press(browser, "시간 바꾸기")
    assert sent(seen) == []


async def test_a_yes_after_an_approved_link_still_waits(browser, web):  # noqa: F811
    where, pages, seen = web
    pages["/"] = "<a href='/my/step-two'>예약 취소</a>" + f"<a href='{where['pay']}/party'>자세히</a>"
    pages["/my/step-two"] = pages["/party"] = "<h1>정말 할까요?</h1>" + sends("확인")
    for link, risk in ("예약 취소", HIGH), ("자세히", LOW):
        await browser.call("browser_visit", url=f"{where['shop']}/")
        await press(browser, link, risk)
        assert "not_sent" in await press(browser, "확인")
    assert sent(seen) == []


# 보이는 글, 이름, 주소, 보내는 길이 서로 다른 버튼
ODD = {
    "aria-label": sends("예약 취소", 'aria-label="자세히"'),
    "labelledby": '<span id="t">상세</span>' + sends("회원 탈퇴", 'aria-labelledby="t"'),
    "label": f'<label for="b">고르기</label><input id="b" type="button" value="예약 취소" onclick="{POST}">',
    "title": sends("보기", 'title="예약 취소"'),
    "id": sends("<svg width=20 height=20><title>삭제</title><rect width=20 height=20></rect></svg>", 'id=":r1:"'),
    "role": f"<a role=button href='{CANCEL}'>보기</a>",
    "script-form": "<form method=post action=/sent><button type=button onclick='this.form.submit()'>다음</button></form>",
    "script-link": "<form name=f method=post action=/sent></form><a href='javascript:document.f.submit()'>다음</a>",
    "post-form": "<form method=post action=/sent><button>다음</button></form>",
    "select": "<form method=post action=/sent><select aria-label=상태 onchange='this.form.submit()'><option>유지<option>그만</select></form>",
    "toggle": "<form method=post action=/sent><label><input type=checkbox onchange='this.form.submit()'> 이 건 닫기</label></form>",
} | {
    # 어떤 말로 적혀 있어도 같다.
    word: sends(word)
    for word in ("취 소", "탈 퇴", "불참", "출금하기", "Decline", "Complete registration", "予約をキャンセルする", "同意する")
}


@pytest.mark.parametrize("kind", ODD)
async def test_a_button_is_judged_by_what_it_sends(browser, web, kind):  # noqa: F811
    where, pages, seen = web
    pages["/page"] = ODD[kind]
    await browser.call("browser_visit", url=f"{where['shop']}/page")
    line = browser.page["elements"][0]
    action = {" select ": "select", " toggle ": "check"}.get(next((k for k in (" select ", " toggle ") if k in line), ""), "click")
    step = action, line.split("'")[1], {"text": "그만"} if action == "select" else {}
    if await risk_of(browser, step) is LOW:
        assert "not_sent" in await browser.call("browser_act", **call_of(browser, step))
        assert await risk_of(browser, step) is HIGH
    assert sent(seen) == []


SURVEY = f"""<p>성별 <label><input type="radio" name="gender"> 남성</label><label><input type="radio" name="gender"> 여성</label></p>
<p>질병 <label><input type="checkbox"> 당뇨</label></p><select aria-label="직업"><option>회사원</option><option>의사</option></select>
{sends("결과 보기", "type=button")}"""


async def test_what_was_picked_is_shown_before_it_is_sent(browser, web):  # noqa: F811
    """개인정보를 하나씩 고르는 것은 묻지 않지만, 보내기 전에 무엇을 골랐는지 보이고 묻는다."""
    where, pages, seen = web
    pages["/quote"] = SURVEY
    await browser.call("browser_visit", url=f"{where['shop']}/quote")
    await press(browser, "남성", LOW, "check")
    await press(browser, "당뇨", LOW, "check")
    await press(browser, "직업", LOW, "select", text="의사")
    assert "not_sent" in await press(browser, "결과 보기")
    assert sent(seen) == []
    asked = browser.tools["browser_act"].describe(call_of(browser, ("click", "결과 보기", {})))
    assert "앞서 고른 것: 남성, 당뇨, 직업 의사" in asked


async def test_several_picks_at_once_ask(browser, web):  # noqa: F811
    where, pages, _ = web
    pages["/quote"] = SURVEY
    await browser.call("browser_visit", url=f"{where['shop']}/quote")
    assert await risk_of(browser, ("check", "남성", {}), ("check", "당뇨", {})) is RiskLevel.MEDIUM


async def test_every_press_asks_in_a_window_the_user_logged_in(user, sites):  # noqa: F811
    """볼트 값도 비서가 적은 글도 없이 사용자가 넘겨받아 로그인했다. 이름이 순하고 아무것도 보내지 않는 버튼도 묻는다."""
    where, seen = sites
    seen.pages["/member"] = "<h1>환영합니다</h1><button>더 보기</button>"
    await log_in(user, sites, "handover")
    assert not user.sessions._sessions["conv_test"].window.guarding
    assert await risk_of(user, ("click", "더 보기", {})) is HIGH
    # 로그인하지 않은 다른 사이트의 같은 버튼은 묻지 않는다.
    await user.call("browser_visit", url=f"{where['evil']}/member")
    assert await risk_of(user, ("click", "더 보기", {})) is LOW


def test_chat_asks_once_before_a_booking_is_changed(deepseek, web):  # noqa: F811
    """대화 전체에서 카드는 보내려는 것에 한 번 뜨고, 승인하기 전에는 아무것도 바뀌지 않는다."""
    where, pages, seen = web
    pages["/r/plainword"] = BOOKING

    def act(ref, name):
        arguments = {"site": "shop.example", "steps": [{"action": "click", "ref": ref, "name": name}]}
        return tool_reply("browser_act", json.dumps(arguments, ensure_ascii=False))

    visit = tool_reply("browser_visit", json.dumps({"url": f"{where['shop']}/r/plainword"}))
    presses = [act(1, "날짜 바꾸기"), act(1, "1월 2일"), act(2, "확인"), act(2, "확인")]
    client, _ = deepseek([visit, *presses, text_reply("바꿨습니다")])
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    task_id, cards, deadline = chat(client, f"{where['shop']}/r/plainword 예약을 1월 2일로 바꿔 줘")["task_id"], [], time.monotonic() + 60
    while (task := client.get(f"/api/v1/tasks/{task_id}").json())["status"] not in ("completed", "failed"):
        assert time.monotonic() < deadline, task
        if task["status"] == "waiting_approval":
            card = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
            if card["status"] == "pending":
                assert sent(seen) == []
                cards.append(card["summary"])
                decide(client, task["approval_id"], "approve")
        time.sleep(0.05)
    assert task["status"] == "completed" and sent(seen) == ["POST /sent"]
    assert len(cards) == 1 and "앞서 고른 것: 날짜 바꾸기, 1월 2일" in cards[0]
