"""결제 화면에서 띄우는 카드 저장 카드(browser_ask_card)와, 사이트마다 다른 칸에 카드의 값을 넣는 일.

실제 Chromium 과 로컬 시험 사이트로 확인한다. 외부 인터넷은 쓰지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

import pytest

from app import schemas as s
from app.agent import IMPROVE
from app.approvals import assess_risk
from app.schemas import RiskLevel, VaultItemCreate
from app.tools import browser_login
from app.tools.browser_login import LoginError
from app.tools.browser_photo import _patterns
from app.tools.browser_session import browser_in_chat
from app.tools.registry import ToolError
from app.vault import REDACTED

from . import test_browser_session
from .conftest import TOKEN
from .test_agent import chat, deepseek, receive_until, text_reply, tool_reply  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_session import KEY, shop  # noqa: F401
from .test_look_around import asks_every_time, click, looks, press
from .test_runtime import wait_for_task
from .test_save_login import CARDS, client, desk, needs_chromium, saved_values, values  # noqa: F401
from .test_vault import URL as ITEMS
from .test_vault import add, inject

NUMBER = "4111111111111111"
CARD = {"number": "4111-1111 1111 1111", "exp_month": "8", "exp_year": "39", "holder": "KIM MINJUN"}
OPTIONS = "".join(f"<option>{n:02}월</option>" for n in range(1, 13)), "".join(f"<option>{y}년</option>" for y in range(2026, 2046))
PAY = f"""<h1>주문서</h1><form action="/paid" method="post">
<input name="number" aria-label="카드번호"><select name="month" aria-label="월"><option>선택</option>{OPTIONS[0]}</select>
<select name="year" aria-label="년"><option>선택</option>{OPTIONS[1]}</select><input name="holder" aria-label="명의">
<input name="cvc" type="password" aria-label="CVC"><button>결제하기</button></form>"""


@pytest.fixture
def pay(shop, monkeypatch):  # noqa: F811
    """/pay 는 asks 의 화면이고, /paid 는 받은 값을 다시 보여 준다."""

    class Site:
        url, seen = shop
        asks = PAY

    def page_for(method, path, form):
        if path == "/paid":
            return "<h1>결제 완료</h1>" + "".join(f"<p>{name} {value}</p>" for name, (value, *_) in form.items())
        return Site.asks if path.startswith("/pay") else "<h1>기타</h1>"

    monkeypatch.setattr(test_browser_session, "page_for", page_for)
    return Site


def fills(desk, **names):  # noqa: F811
    return [{"action": "fill_vault", "ref": desk.ref(name), "name": name, "field": field} for field, name in names.items()]


async def ask(desk, pay, **names):  # noqa: F811
    await desk.call("browser_visit", url=f"{pay.url}/pay")
    names = names or {"number": "카드번호", "exp_month": "월", "exp_year": "년", "holder": "명의"}
    return await desk.ask("browser_ask_card", steps=fills(desk, **names))


async def written(desk):  # noqa: F811
    page = desk.sessions._sessions["conv_test"].page
    return await page.evaluate("[...document.querySelectorAll('input, select')].map(el => el.value)")


@needs_chromium
async def test_the_user_writes_the_card_and_presses_the_last_button(desk, pay):  # noqa: F811
    running, card = await ask(desk, pay)
    assert (card.kind, card.site, card.host) == ("card", "shop.example", "shop.example")
    assert card.action == "'카드번호', '월', '년', '명의' 칸에 넣습니다. 버튼은 누르지 않습니다"
    await desk.logins.save(card.id, s.LoginValues(**CARD, log_in=True))
    result = await running
    page = json.loads(result)
    (item,) = await desk.vault.list()
    assert (item.kind, item.label, item.domains) == ("card", "shop.example 카드", ["shop.example"])
    assert item.fields == ["exp_month", "exp_year", "holder", "number"]
    assert page["card"] == browser_login.CARD_FILLED and page["item_id"] == item.id
    # 버튼은 누르지 않고 CVC 는 비워 둔다.
    assert await written(desk) == [NUMBER, "08월", "2039년", "KIM MINJUN", ""] and pay.seen == ["GET /pay"]
    for text in (result, str(desk.announced), repr(desk.logins._logins), repr(desk.sessions._sessions)):
        assert NUMBER not in text and "MINJUN" not in text
    # 고른 달과 해는 선택지에만 있고 무엇을 골랐는지는 알리지 않는다.
    chosen = [line for line in page["elements"] if "'월'" in line or "'년'" in line]
    assert len(chosen) == 2 and all("채워져 있음" in line and line.count("2039") <= 1 for line in chosen), chosen
    # 결제한 뒤 사이트가 다시 보여 줘도 가린다. 사진에서도 그렇다.
    session = desk.sessions._sessions["conv_test"]
    await session.page.evaluate("document.body.innerHTML = '<p>4111 1111 1111 1111</p><p>유효기간 08 / 39, 8/2039</p><p>2039-08-01</p>'")
    seen = desk.vault.redact(json.dumps(await desk.call("browser_look"), ensure_ascii=False))
    assert f"{REDACTED}\\n유효기간 {REDACTED}, {REDACTED}\\n2039-08-01" in seen
    assert all(any(p.search(shown) for p in _patterns(session)) for shown in ("4111-1111-1111-1111", "08/39"))

    # 저장한 카드는 다시 묻지 않고, 넣기 전에 승인을 받는다.
    await desk.call("browser_visit", url=f"{pay.url}/pay")
    with pytest.raises(ToolError, match="저장한 카드가 있습니다"):
        await desk.tools["browser_ask_card"].handler({"steps": fills(desk, number="카드번호")})
    step = ("fill_vault", "카드번호", {"item_id": item.id, "item_label": item.label, "field": "number"})
    assert await desk.risk(step) is RiskLevel.HIGH


SPLIT = '<form>' + '<input maxlength="4" aria-label="카드번호">' + '<input maxlength="4" type="password">' * 2 + """<input maxlength="4">
<input maxlength="2" aria-label="MM"><input maxlength="2" aria-label="YY"><input maxlength="3" aria-label="CVC"></form>"""
NAMES = '<input aria-label="Card number"><select aria-label="Month">' + "".join(
    f'<option value="{n}">{name}</option>' for n, name in enumerate(["January", "February", "March", "April", "May", "June", "July", "August"])
) + '</select><input aria-label="Year (YYYY)">'
ONE = '<input aria-label="카드번호"><input aria-label="유효기간" placeholder="MM/YY">'


@needs_chromium
@pytest.mark.parametrize(
    ("asks", "names", "expected"),
    [
        (SPLIT, {"number": "카드번호", "exp_month": "MM", "exp_year": "YY"}, ["4111", "1111", "1111", "1111", "08", "39", ""]),
        # 선택지의 값은 0부터 세기도 한다.
        (NAMES, {"number": "Card number", "exp_month": "Month", "exp_year": "Year (YYYY)"}, [NUMBER, "7", "2039"]),
        (ONE, {"number": "카드번호", "expiry": "유효기간"}, [NUMBER, "08/39"]),
        (ONE.replace("MM/YY", "MM/YYYY"), {"number": "카드번호", "expiry": "유효기간"}, [NUMBER, "08/2039"]),
        (ONE.replace("placeholder", 'maxlength="4" title'), {"number": "카드번호", "expiry": "유효기간"}, [NUMBER, "0839"]),
    ],
    ids=["split", "names", "one", "one_long", "one_short"],
)
async def test_the_card_goes_into_fields_of_every_shape(desk, pay, asks, names, expected):  # noqa: F811
    pay.asks = asks
    running, card = await ask(desk, pay, **names)
    # 명의는 비워도 된다.
    await desk.logins.save(card.id, s.LoginValues(**{**CARD, "holder": None}, log_in=True))
    assert json.loads(await running)["card"] == browser_login.CARD_FILLED
    assert await written(desk) == expected


FOUR = "".join(f'<input maxlength="4" aria-label="번호{n}">' for n in range(1, 5)) + \
    '<input maxlength="4" aria-label="MMYY"><input maxlength="3" aria-label="CVC">'
APART = "4539148803436467"
WHOLE = ["4539", "1488", "0343", "6467"]


async def saved(desk, number=APART):  # noqa: F811
    """볼트의 카드로 이 칸들에 번호를 넣는 단계들을 만든다."""
    fields = {"number": number, "exp_month": "08", "exp_year": "2039"}
    item = await desk.vault.add(VaultItemCreate(kind="card", label="내 카드", domains=["shop.example"], fields=fields))
    more = {"item_id": item.id, "item_label": item.label}
    return lambda *names, field="number": [("fill_vault", name, {**more, "field": field}) for name in names]


@needs_chromium
async def test_a_number_written_box_by_box_is_whole(desk, pay):  # noqa: F811
    """모델이 나뉜 번호 칸마다 한 단계씩 적어도, 한 칸씩 따로 넣어도 번호가 온전하다."""
    pay.asks = f"<form>{FOUR}</form>"
    await desk.call("browser_visit", url=f"{pay.url}/pay")
    boxes = [{"action": "fill_vault", "ref": desk.ref(f"번호{n}"), "name": f"번호{n}", "field": "number"} for n in range(1, 5)]
    running, card = await desk.ask("browser_ask_card", steps=[*boxes, *fills(desk, expiry="MMYY")])
    await desk.logins.save(card.id, s.LoginValues(**{**CARD, "number": APART}, log_in=True))
    page = json.loads(await running)
    assert page["card"] == browser_login.CARD_FILLED and await written(desk) == [*WHOLE, "0839", ""]
    told = json.dumps({**page, "item_id": ""}, ensure_ascii=False).replace(pay.url, "")
    assert not any(part in told for part in WHOLE)

    await desk.call("browser_visit", url=f"{pay.url}/pay")
    more = {"item_id": page["item_id"], "item_label": page["item_label"], "field": "number"}
    for n in range(1, 5):
        await desk.act(("fill_vault", f"번호{n}", more))
        assert await written(desk) == [*WHOLE, "", ""]


@needs_chromium
@pytest.mark.parametrize(
    ("asks", "names", "left"),
    [
        # 첫 칸을 건너뛰면 유효기간 칸까지 번호로 채우게 된다.
        (FOUR, ["번호2"], [""] * 6),
        ('<input maxlength="4" aria-label="번호">', ["번호"], [""]),
        # 글자 수를 적지 않고 스크립트로 자르는 칸
        ('<input aria-label="번호" oninput="this.value = this.value.slice(0, 4)">', ["번호"], ["4539"]),
        ('<input aria-label="번호"><input aria-label="뒷번호">', ["번호", "뒷번호"], [APART, ""]),
    ],
    ids=["second", "short", "cut", "twice"],
)
async def test_a_number_that_would_be_wrong_is_not_called_filled(desk, pay, asks, names, left):  # noqa: F811
    pay.asks = f"<form>{asks}</form>"
    await desk.call("browser_visit", url=f"{pay.url}/pay")
    steps = await saved(desk)
    with pytest.raises(ToolError, match="온전히 들어가지 않아") as told:
        await desk.act(*steps(*names))
    assert "browser_ask_user" in str(told.value) and "4539" not in str(told.value)
    assert await written(desk) == left


@needs_chromium
async def test_a_card_the_page_does_not_take_is_not_written_again(desk, pay):  # noqa: F811
    pay.asks = '<input maxlength="4" aria-label="번호">'
    running, card = await ask(desk, pay, number="번호")
    await desk.logins.save(card.id, s.LoginValues(**CARD, log_in=True))
    page = json.loads(await running)
    assert page["card"] == browser_login.CARD_NOT_TAKEN and "다시 넣지 말고 browser_ask_user" in page["card"]


@needs_chromium
@pytest.mark.parametrize("then", ["filled", "stopped", "only_saved"])
async def test_a_card_in_the_page_ends_looking_around(desk, pay, then):  # noqa: F811
    """'이 사이트에서 찾아보기' 로 묻지 않고 누르던 창도, 카드가 칸에 들어가면 그 뒤로는 누를 때마다 묻는다."""
    cuts = '<input aria-label="카드번호" oninput="this.value = this.value.slice(0, 4)">'
    pay.asks = "<button>다음</button>" + (cuts if then == "stopped" else PAY)
    browser_in_chat.set(True)
    # 주소가 /pay 이면 결제 화면이라 처음부터 누를 때마다 묻는다.
    await desk.call("browser_visit", url=f"{pay.url}/pays")
    assert await looks(desk, "다음") and await press(desk, click("다음")) is None
    running, card = await desk.ask("browser_ask_card", steps=fills(desk, number="카드번호"))
    await desk.logins.save(card.id, s.LoginValues(**CARD, log_in=then != "only_saved"))
    desk.page = json.loads(await running)
    assert (await written(desk))[0] == {"filled": NUMBER, "stopped": NUMBER[:4], "only_saved": ""}[then]
    if then == "only_saved":
        assert await press(desk, click("다음")) is None
        return
    assert await asks_every_time(desk, "다음")
    await desk.call("browser_visit", url=f"{pay.url}/pays")
    assert await asks_every_time(desk, "다음")


@needs_chromium
async def test_the_boxes_before_the_number_are_left_alone(desk, pay):  # noqa: F811
    """번호 칸 앞에 네 자리 전화번호 칸이 있어도 번호의 첫 칸부터 적고, 15자리 카드는 4-6-5 로 나눈다."""
    pay.asks = f'<form><input maxlength="4" aria-label="전화">{FOUR}</form>'
    await desk.call("browser_visit", url=f"{pay.url}/pay")
    await desk.act(("fill", "전화", {"text": "1234"}), *(await saved(desk))("번호1"))
    assert await written(desk) == ["1234", *WHOLE, "", ""]
    pay.asks = "<form>" + "".join(f'<input maxlength="{size}" aria-label="번호{size}">' for size in (4, 6, 5)) + "</form>"
    await desk.call("browser_visit", url=f"{pay.url}/pay")
    await desk.act(*(await saved(desk, "378282246310005"))("번호4", "번호6", "번호5"))
    assert await written(desk) == ["3782", "822463", "10005"]


@needs_chromium
async def test_a_number_shown_in_pieces_is_hidden(desk, pay):  # noqa: F811
    """번호를 네 자리씩 다른 줄이나 표의 칸에 다시 보여 주는 화면에서도 모델에 번호를 남기지 않는다."""
    pay.asks = f"<form>{FOUR}</form>"
    await desk.call("browser_visit", url=f"{pay.url}/pay")
    await desk.act(*(await saved(desk))("번호1"))
    session = desk.sessions._sessions["conv_test"]
    rows = "".join(f"<tr><th>{n}번째 네 자리</th><td>{part}</td></tr>" for n, part in enumerate(WHOLE, 1))
    for shown in (
        "".join(f"<p>{part}</p>" for part in WHOLE),
        "<div>" + "</div><div>".join(WHOLE) + "</div>",
        "<table><tr><td>" + "</td><td>".join(WHOLE) + "</td></tr></table>",
        f"<table>{rows}</table>",
        "".join(f"<button>{part}</button>" for part in WHOLE),
        " / ".join(WHOLE),
    ):
        await session.page.evaluate("html => document.body.innerHTML = html + '<p>주문 1488번, 끝자리 6467</p>'", shown)
        # 툴 결과는 저장하거나 모델에 보내기 전에 가린다(run_agent).
        seen = desk.vault.redact(json.dumps(await desk.call("browser_look"), ensure_ascii=False))
        # 시험 서버의 포트가 44539 처럼 번호의 한 묶음과 겹치기도 한다.
        seen = seen.replace(pay.url, "")
        assert REDACTED in seen and "4539" not in seen and "0343" not in seen, seen
        assert "주문 1488번, 끝자리 6467" in seen


@needs_chromium
async def test_a_field_that_does_not_take_the_card_is_told(desk, pay):  # noqa: F811
    pay.asks = PAY.replace("2039년", "없음")
    running, card = await ask(desk, pay)
    await desk.logins.save(card.id, s.LoginValues(**CARD, log_in=True))
    result = await running
    assert json.loads(result)["card"] == browser_login.CARD_STOPPED and NUMBER not in desk.vault.redact(result)


@needs_chromium
async def test_an_empty_holder_is_left_empty(desk, pay):  # noqa: F811
    running, card = await ask(desk, pay)
    await desk.logins.save(card.id, s.LoginValues(**{**CARD, "holder": None}, log_in=True))
    assert json.loads(await running)["card"] == browser_login.CARD_FILLED
    assert await written(desk) == [NUMBER, "08월", "2039년", "", ""]


@needs_chromium
@pytest.mark.parametrize(
    ("wrong", "why"),
    [
        ({"number": "4111 1111"}, "카드 번호를"),
        ({"number": "카드"}, "카드 번호를"),
        ({"number": None}, "번호와 유효기간을"),
        ({"exp_month": "13"}, "만료 월을"),
        ({"exp_year": "9"}, "만료 연도를"),
        ({"exp_year": "2020"}, "유효기간이 지난"),
        ({"password": "Pa55-비밀"}, "저장할 수 없는"),
    ],
)
async def test_a_card_written_wrong_is_told_and_not_saved(desk, pay, wrong, why):  # noqa: F811
    running, card = await ask(desk, pay)
    with pytest.raises(LoginError, match=why) as refused:
        await desk.logins.save(card.id, s.LoginValues(**{**CARD, **wrong}, log_in=True))
    assert refused.value.status == 422 and NUMBER not in str(refused.value)
    assert await desk.vault.list() == [] and desk.logins.waiting() == [card]
    await desk.logins.finish(card.id, "canceled")
    with pytest.raises(ToolError, match="카드를 저장하지 않겠다고"):
        await running


@needs_chromium
async def test_a_new_card_replaces_only_what_was_written(desk, pay):  # noqa: F811
    fields = {"number": NUMBER, "exp_month": "08", "exp_year": "2030", "holder": "KIM MINJUN"}
    item = await desk.vault.add(VaultItemCreate(kind="card", label="내 카드", domains=["shop.example"], fields=fields))
    await desk.call("browser_visit", url=f"{pay.url}/pay")
    steps = fills(desk, number="카드번호", exp_month="월", exp_year="년", holder="명의")
    running, card = await desk.ask("browser_ask_card", steps=steps, item_id=item.id)
    assert card.item_label == "내 카드"
    await desk.logins.save(card.id, s.LoginValues(exp_month="9", exp_year="2041", log_in=True))
    await running
    assert await written(desk) == [NUMBER, "09월", "2041년", "KIM MINJUN", ""]
    assert await desk.vault.list() == [item]


@needs_chromium
async def test_a_login_card_takes_no_card_number(desk, shop):  # noqa: F811
    await desk.call("browser_visit", url=shop[0])
    running, card = await desk.ask()
    for wrong in (s.LoginValues(**CARD), s.LoginValues(username="lee")):
        with pytest.raises(LoginError) as refused:
            await desk.logins.save(card.id, wrong)
        assert refused.value.status == 422
    await desk.logins.save(card.id, values())
    await running
    assert len(await saved_values(desk.vault)) == 2


@needs_chromium
@pytest.mark.parametrize("wrong", ["button", "cvc", "no_number", "frame"])
async def test_the_card_takes_only_the_fields_of_this_site(desk, pay, monkeypatch, wrong):  # noqa: F811
    if wrong == "frame":
        other = pay.url.replace("shop.example", "pay.other.example")
        pay.asks = f'<h1>가게</h1><iframe src="{other}/frame" width="400" height="300"></iframe>'
        original = test_browser_session.page_for
        monkeypatch.setattr(
            test_browser_session, "page_for", lambda m, path, form: PAY if path == "/frame" else original(m, path, form)
        )
    await desk.call("browser_visit", url=f"{pay.url}/pay")
    if wrong == "frame":
        name = next(re.search(r"'(카드번호[^']*)'", line)[1] for line in desk.page["elements"] if "카드번호" in line)
        steps = fills(desk, number=name)
    elif wrong == "no_number":
        steps = fills(desk, exp_month="월")
    elif wrong == "cvc":
        steps = [*fills(desk, number="카드번호"), {"action": "fill_vault", "ref": desk.ref("CVC"), "name": "CVC", "field": "cvc"}]
    else:
        steps = [*fills(desk, number="카드번호"), {"action": "click", "ref": desk.ref("결제하기"), "name": "결제하기"}]
    with pytest.raises(ToolError, match="browser_ask_user"):
        await desk.tools["browser_ask_card"].handler({"steps": steps})
    assert desk.announced == [] and pay.seen[0] == "GET /pay"


@needs_chromium
@pytest.mark.parametrize("old_app", [False, True])
async def test_the_user_can_pay_without_saving_the_card(desk, pay, old_app):  # noqa: F811
    if old_app:
        desk.app.clear()
        await desk.call("browser_visit", url=f"{pay.url}/pay")
        running, screen = await desk.ask("browser_ask_card", steps=fills(desk, number="카드번호"))
    else:
        running, card = await ask(desk, pay)
        await desk.logins.finish(card.id, "direct")
        while not desk.handovers.waiting():
            await asyncio.sleep(0.02)
        (screen,) = desk.handovers.waiting()
    assert screen.reason == browser_login.CARD_DIRECT
    await desk.handovers.finish(screen.id, "done")
    told = json.loads(await running)["handover"]
    assert "저장하지 않았습니다" in told and "결제됐는지 확인" in told and await desk.vault.list() == []


def test_the_tool_asks_the_user_and_needs_no_approval(desk):  # noqa: F811
    tool = desk.tools["browser_ask_card"]
    assert assess_risk(tool, {"steps": []}) is RiskLevel.LOW and tool.waits_for_user


# --- 앱이 부르는 API ---


def paying(deepseek, pay):  # noqa: F811
    """모델이 결제 화면을 열고 카드를 저장하게 하는 앱과, 모델에 보낸 것."""
    steps = [
        {"action": "fill_vault", "ref": ref, "name": name, "field": field}
        for ref, name, field in ((1, "카드번호", "number"), (2, "월", "exp_month"), (3, "년", "exp_year"), (4, "명의", "holder"))
    ]
    app, sent = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": f"{pay.url}/pay"})),
            tool_reply("browser_ask_card", json.dumps({"steps": steps}, ensure_ascii=False)),
            text_reply("카드를 넣었습니다. CVC 를 적고 결제해 주세요"),
        ],
        vault_key=KEY,
    )
    runtime = app.app.state.runtime
    runtime.browser_reader._resolver, runtime.browser_reader._connect = public_resolver, connect_public_to_local
    return app, sent


@needs_chromium
def test_an_app_that_draws_only_the_login_card_gets_the_page(deepseek, pay):  # noqa: F811
    """로그인 카드만 아는 옛 앱에는 결제 카드를 저장하는 카드를 띄우지 않고 화면을 넘긴다."""
    app, sent = paying(deepseek, pay)
    with app.websocket_connect(f"/ws/chat?token={TOKEN}", headers={"X-App-Cards": "login"}) as ws:
        accepted = chat(app, "이 주문 결제해 줘")
        events = receive_until(ws, "browser.handover.requested")
        handover = events[-1]["data"]["handover"]
        assert handover["reason"] == browser_login.CARD_DIRECT
        assert "vault.login.requested" not in [event["type"] for event in events] and app.get(CARDS).json() == {"items": []}
        app.post(f"/api/v1/browser/handovers/{handover['id']}/finish", json={"result": "done"})
    wait_for_task(app, accepted["task_id"], "completed")
    assert app.get(ITEMS).json() == {"items": []} and "카드 저장 카드는 띄우지 않았습니다" in json.dumps(sent, ensure_ascii=False)


@needs_chromium
def test_the_card_stays_out_of_everything_but_the_vault(deepseek, pay, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    app, sent = paying(deepseek, pay)
    runtime = app.app.state.runtime
    with app.websocket_connect(f"/ws/chat?token={TOKEN}", headers={"X-App-Cards": "login,card"}) as ws:
        accepted = chat(app, "이 주문 결제해 줘")
        card = receive_until(ws, "vault.login.requested")[-1]["data"]["login"]
        assert app.get(CARDS).json() == {"items": [card]} and card["kind"] == "card"
        one = f"{CARDS}/{card['id']}/save"
        refused = app.post(one, json={**CARD, "number": "4111 1111"})
        assert refused.status_code == 422 and refused.json()["error"]["message"] == "카드 번호를 숫자로 모두 적어 주세요"
        # CVC 를 보내도 저장하지 않는다.
        saved = app.post(one, json={**CARD, "cvc": "737", "log_in": True})
        assert saved.status_code == 200 and saved.json()["status"] == "saved"
    wait_for_task(app, accepted["task_id"], "completed")
    (item,) = app.get(ITEMS).json()["items"]
    assert item["kind"] == "card" and "cvc" not in item["fields"]
    outbox = app.get("/api/v1/devices/phone/notifications/outbox").json()["items"]
    notice = next(n for n in outbox if n["kind"] == "vault_login")
    assert notice["title"] == "카드 정보가 필요해요" and notice["payload"]["login_id"] == card["id"]
    stored = app.get("/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}).text
    audit = str(app.portal.call(runtime.store.list_audit))
    assert "'field': 'number'" in audit
    for text in (json.dumps(sent, ensure_ascii=False), stored, audit, str(outbox), caplog.text, refused.text, saved.text):
        assert NUMBER not in text and "4111 1111" not in text and "MINJUN" not in text and not re.search(r"(?<![\w.])737(?!\w)", text)
    # 공개 저장소에 올리는 개선 요청에도 적지 못한다.
    improve = runtime.tools.get(IMPROVE).handler
    for shown in ("4111 1111 1111 1111", "KIM MINJUN", "08/39"):
        with pytest.raises(ToolError, match="볼트 값이나") as told:
            app.portal.call(improve, {"kind": "화면", "title": "결제 카드", "body": f"결제 화면에 {shown} 이 보인다"})
        assert shown not in str(told.value)


def test_what_was_not_rewritten_stays(client):  # noqa: F811
    """카드 번호와 유효기간을 모두 다시 적어도, 적지 않은 명의는 남는다."""
    fields = {"number": NUMBER, "exp_month": "8", "exp_year": "2029", "holder": "KIM MINJUN"}
    item = add(client, kind="card", fields=fields)
    new = {"number": "5555555555554444", "exp_month": "9", "exp_year": "2030"}
    assert client.patch(f"{ITEMS}/{item['id']}", json={"fields": new}).json() == item
    assert inject(client, item["id"], "holder") == ["KIM MINJUN"] and inject(client, item["id"], "number") == [new["number"]]
    assert inject(client, item["id"], "expiry") == ["09/30"]
