"""로그인 화면에서 띄우는 저장 카드(browser_ask_login)와 저장한 로그인 고치기.

실제 Chromium 과 로컬 시험 사이트로 확인한다. 외부 인터넷은 쓰지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import traceback

import pytest

from app import main
from app import schemas as s
from app.approvals import assess_risk
from app.schemas import RiskLevel
from app.store import InMemoryStore
from app.tools import browser_login
from app.tools.addresses import KnownAddresses
from app.tools.browser_handover import BrowserHandovers
from app.tools.browser_login import LoginError, LoginRequests
from app.tools.browser_session import BrowserSessions, browser_conversation_id, browser_task_id
from app.tools.registry import ToolError, ToolUnsure
from app.tools.sites import caution, registrable, typed_site
from app.vault import REDACTED, Vault

from . import test_browser_session
from .conftest import TOKEN, build_client, needs_postgres
from .test_agent import chat, deepseek, receive_until, text_reply, tool_reply  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_session import KEY, Browser, add_login, login_steps, make_reader, shop  # noqa: F401
from .test_resume import restart
from .test_runtime import wait_for_task
from .test_stop import last_said, stop
from .test_vault import URL as ITEMS
from .test_vault import add, inject, restarted_vault

needs_chromium = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1", reason="OPEN_PICKLE_TEST_CHROMIUM=1 이 필요하다"
)
CARDS = "/api/v1/vault/logins"
APP = {"url": f"/ws/chat?token={TOKEN}", "headers": {"X-App-Cards": "login"}}
USER_ID, PASSWORD, NEW = "lee-user", "Pa55-처음 것", "Pa55-바꾼 것"
FORM = '<form action="/login" method="post"><input name="id" aria-label="아이디">' \
    '<input name="pw" type="password" aria-label="비밀번호"><button>로그인</button></form>'
# 시험 가게의 첫 화면(test_browser_session.HOME)에 나오는 번호
STEPS = [
    {"action": "fill_vault", "ref": 1, "name": "아이디", "field": "username"},
    {"action": "fill_vault", "ref": 2, "name": "비밀번호", "field": "password"},
    {"action": "click", "ref": 5, "name": "로그인"},
]


def values(password=PASSWORD, username=USER_ID, log_in=False):
    return s.LoginValues(username=username, password=password, log_in=log_in)


# --- 사이트의 주인과 비슷한 주소 ---


@pytest.mark.parametrize(
    ("host", "site"),
    [
        ("nid.naver.com", "naver.com"),
        ("www.shop.co.kr", "shop.co.kr"),
        ("co.kr", None),
        ("naver.com.login-check.kr", "login-check.kr"),
        # 하위 도메인마다 주인이 다른 곳은 그 주인의 주소까지다.
        ("www.kim.github.io", "kim.github.io"),
        ("m.kim.cafe24.com", "kim.cafe24.com"),
        # 나눠 쓰는 주소 자체에 저장하면 모든 가게에 넣을 수 있다.
        ("cafe24.com", None),
        ("github.io", None),
        ("127.0.0.1", None),
        ("localhost", None),
        ("", None),
    ],
)
def test_a_login_belongs_to_whoever_registered_the_domain(host, site):
    assert registrable(host) == site


@pytest.mark.parametrize(
    ("host", "told"),
    [
        ("nid.naver.com", None),
        ("signin.aws.amazon.com", None),
        ("www.korail.com", None),
        ("naver.com.login-check.kr", "naver.com 이 있지만 이 사이트의 주인은 login-check.kr"),
        ("www.mybank.co.kr.evil.net", "mybank.co.kr 이 있지만 이 사이트의 주인은 evil.net"),
        ("nid.naver-login.com", "naver.com 과 이름이 비슷하지만"),
        ("g00gle.com", "google.com 과 이름이 비슷하지만"),
        # 저장해 둔 사이트와도 견준다.
        ("mybonk.co.kr", "mybank.co.kr 과 이름이 비슷하지만"),
        ("xn--nver-63d.com", "(nvаer.com)"),
    ],
)
def test_an_address_made_to_look_like_another_is_pointed_out(host, told):
    said = caution(host, registrable(host), ["login.mybank.co.kr"])
    assert said is None if told is None else told in said


@pytest.mark.parametrize(
    ("typed", "site"),
    [
        ("github.com", "github.com"),
        (" https://GitHub.com/login?next=/ ", "github.com"),
        ("nid.naver.com:443", "naver.com"),
        ("m.kim.cafe24.com", "kim.cafe24.com"),
        ("한글.kr", "xn--bj0bj06e.kr"),
        # 이름이나 이메일을 적은 것을 사이트로 저장하지 않는다.
        ("깃허브", None),
        ("github", None),
        ("me@naver.com", None),
        ("co.kr", None),
        ("https://tistory.com/login", None),
        ("127.0.0.1", None),
        ("http://[", None),
        ("a..b", None),
        ("", None),
    ],
)
def test_the_site_can_be_typed_as_any_address_of_it(typed, site):
    assert typed_site(typed) == site


@pytest.mark.parametrize(
    ("url", "asks"),
    [
        ("https://github.com/login", False),
        ("https://www.github.com/", False),
        ("https://nid.naver.com/nidlogin.login", False),
        # 대화 내용을 실어 보내거나 다른 사이트로 가게 만들 수 있는 주소는 전처럼 승인을 받는다.
        ("https://github.com/login?return_to=https://evil.kr", True),
        ("https://github.com/login#비밀", True),
        ("https://github.com/evil/비밀", True),
        ("https://github.com.evil.kr/login", True),
        ("https://github.com@evil.kr/login", True),
        ("https://github.com:8443/login", True),
        ("https://login.evil.kr/login", True),
    ],
)
def test_after_outside_text_only_known_login_pages_open_without_asking(url, asks):
    assert KnownAddresses().made_up(url) is asks


# --- 카드 ---


class Desk(Browser):
    def __init__(self, sessions, vault, handovers, logins, announced, app):
        super().__init__(sessions, vault)
        self.tools |= {tool.spec.name: tool for tool in (*handovers.tools(), *logins.tools())}
        self.handovers, self.logins, self.announced, self.app = handovers, logins, announced, app

    def steps_of(self, username, password):
        return [
            {"action": "fill_vault", "ref": self.ref(name), "name": name, "field": field}
            for name, field in ((username, "username"), (password, "password"))
        ]

    def steps(self):
        return [*self.steps_of("아이디", "비밀번호"), {"action": "click", "ref": self.ref("로그인"), "name": "로그인"}]

    async def ask(self, tool="browser_ask_login", **arguments):
        """카드를 띄우고 기다리는 툴 실행과 그 카드를 돌려준다."""
        seen = len(self.announced)
        if tool == "browser_ask_login" and "steps" not in arguments:
            arguments["steps"] = self.steps()
        running = asyncio.ensure_future(self.tools[tool].handler(arguments))
        while len(self.announced) == seen:
            await asyncio.sleep(0.02)
            if running.done():
                await running
        return running, self.announced[-1]


@pytest.fixture
async def desk(shop):  # noqa: F811
    vault = Vault(InMemoryStore(), bytes.fromhex(KEY))
    reader = make_reader()
    sessions = BrowserSessions(reader, vault)
    announced = []

    async def announce(info, moved=False):
        announced.append(info)

    browser_conversation_id.set("conv_test")
    browser_task_id.set("task_1")
    handovers = BrowserHandovers(sessions, reader, announce)
    app = {"login"}

    async def waits(task_id, waits):
        pass

    async def app_draws():
        return "login" in app

    logins = LoginRequests(sessions, handovers, vault, announce, app_draws=app_draws, waits=waits)
    yield Desk(sessions, vault, handovers, logins, announced, app)
    await sessions.close()
    await reader.close()


@needs_chromium
async def test_the_user_writes_only_the_login_and_the_model_goes_on(desk, shop):  # noqa: F811
    url, seen = shop
    await desk.call("browser_visit", url=url)
    # 모델이 적은 사이트나 글은 카드에 들어가지 않는다.
    running, card = await desk.ask(site="naver.com", reason="네이버에 로그인하세요", label="네이버")
    assert (card.site, card.host, card.caution, card.item_label) == ("shop.example", "shop.example", None, None)
    assert card.action == "'아이디', '비밀번호' 칸에 넣고 '로그인' 을(를) 누릅니다"
    assert "naver" not in card.model_dump_json() and "네이버" not in card.model_dump_json()
    assert desk.logins.waiting() == [card] and card.status == "waiting"
    with pytest.raises(ToolError, match="사용자가 지금"):
        await desk.tools["browser_look"].handler({})

    saved = await desk.logins.save(card.id, values(log_in=True))
    # 답을 잃고 다시 보내도 한 번만 저장하고 한 번만 누른다.
    assert await desk.logins.save(card.id, values(password=NEW, log_in=True)) == saved and saved.status == "saved"
    result = await running
    assert await saved_values(desk.vault) == [USER_ID, PASSWORD]
    page = json.loads(result)
    (item,) = await desk.vault.list()
    assert (page["item_id"], page["item_label"]) == (item.id, item.label) == (item.id, "shop.example")
    assert (item.domains, item.login_host) == (["shop.example"], "shop.example")
    assert page["login"] == browser_login.LOGGED_IN and "환영합니다" in page["text"]
    assert seen.count("POST /login") == 1 and desk.logins.waiting() == []
    # 사이트가 넣은 값을 다시 보여 주면 모델에 보내기 전에 가린다(run_agent).
    for text in (desk.vault.redact(result), str(desk.announced), repr(desk.logins._logins)):
        assert PASSWORD not in text and USER_ID not in text


async def saved_values(vault):
    (item,) = await vault.list()
    written = []

    async def write(value):
        written.append(value)

    for name in ("username", "password"):
        await vault.inject(item.id, name, url=f"https://{item.domains[0]}/", write=write)
    return written


@needs_chromium
async def test_a_failure_with_the_login_in_it_is_not_repeated(desk, shop, monkeypatch, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)

    async def fail(arguments):
        raise RuntimeError(f"fill({USER_ID}, {PASSWORD})")

    await desk.call("browser_visit", url=shop[0])
    running, card = await desk.ask()
    monkeypatch.setattr(desk.sessions, "act", fail)
    await desk.logins.save(card.id, values(log_in=True))
    with pytest.raises(ToolUnsure, match="됐는지 알 수 없습니다") as raised:
        await running
    told = "".join(traceback.format_exception(raised.value)) + caplog.text
    assert "RuntimeError" in caplog.text and PASSWORD not in told and USER_ID not in told


async def test_the_user_also_writes_the_site_when_none_was_talked_about(desk):
    # 모델이 적은 사이트는 카드에 들어가지 않는다.
    running, card = await desk.ask("vault_ask_login", site="naver.com")
    assert (card.site, card.host, card.action, card.caution, card.item_label) == (None,) * 5
    login = values(log_in=True)
    for typed, told in ((None, "주소로 적어"), ("깃허브", "주소로 적어"), ("cafe24.com", "가게 주소까지 적어")):
        with pytest.raises(LoginError, match=told) as raised:
            await desk.logins.save(card.id, login.model_copy(update={"site": typed}))
        assert raised.value.status == 422
    with pytest.raises(LoginError, match="화면이 없습니다"):
        await desk.logins.finish(card.id, "direct")
    assert desk.logins.waiting() == [card] and await desk.vault.list() == []

    saved = await desk.logins.save(card.id, login.model_copy(update={"site": "https://github.com/login"}))
    # 열린 화면이 없으니 저장만 한다.
    assert (saved.site, saved.status, saved.log_in) == ("github.com", "saved", False)
    result = json.loads(await running)
    (item,) = await desk.vault.list()
    assert result == {"login": browser_login.SAVED_ANY, "item_id": item.id, "item_label": "github.com"}
    assert (item.domains, item.login_host) == (["github.com"], None)
    assert await saved_values(desk.vault) == [USER_ID, PASSWORD]

    # 같은 사이트를 또 적으면 어느 것이 맞는지 알 수 없게 되므로 고치게 한다.
    running, card = await desk.ask("vault_ask_login")
    with pytest.raises(LoginError, match="이미 저장돼 있습니다"):
        await desk.logins.save(card.id, login.model_copy(update={"site": "www.github.com"}))
    await desk.logins.finish(card.id, "canceled")
    with pytest.raises(ToolError, match="저장하지 않겠다고"):
        await running
    # 닫은 답에서는 다시 띄우지 않고, 다음 말에는 띄운다.
    with pytest.raises(ToolError, match="저장하지 않겠다고"):
        await desk.tools["vault_ask_login"].handler({})
    browser_task_id.set("task_2")
    running, card = await desk.ask("vault_ask_login")
    await desk.logins.save(card.id, login.model_copy(update={"site": "naver.com"}))
    await running
    assert [item.label for item in await desk.vault.list()] == ["github.com", "naver.com"]


@needs_chromium
async def test_a_login_asked_on_two_pages_is_approved_again_for_the_second(desk, shop, monkeypatch):  # noqa: F811
    """아이디를 넣고 다음으로 넘어가야 비밀번호 칸이 나오는 곳. 카드에 적지 않은 칸에는 다시 승인을 받아 넣는다."""
    pages = {
        "/": '<form action="/next" method="post"><input name="id" aria-label="아이디"><button>다음</button></form>',
        "/next": '<form action="/login" method="post"><input name="pw" type="password" aria-label="비밀번호">'
        "<button>로그인</button></form>",
    }
    monkeypatch.setattr(test_browser_session, "page_for", lambda method, path, form: pages.get(path, "<h1>환영합니다</h1>"))
    await desk.call("browser_visit", url=shop[0])
    fill = {"action": "fill_vault", "ref": desk.ref("아이디"), "name": "아이디", "field": "username"}
    running, card = await desk.ask(steps=[fill, {"action": "click", "ref": desk.ref("다음"), "name": "다음"}])
    assert card.action == "'아이디' 칸에 넣고 '다음' 을(를) 누릅니다"
    await desk.logins.save(card.id, values(log_in=True))
    desk.page = page = json.loads(await running)
    item = {"item_id": page["item_id"], "item_label": page["item_label"], "field": "password"}
    steps = [("fill_vault", "비밀번호", item), ("click", "로그인", {})]
    assert await desk.risk(*steps) == RiskLevel.HIGH and "POST /login" not in shop[1]
    assert "환영합니다" in (await desk.act(*steps))["text"]


@needs_chromium
async def test_saving_only_leaves_the_page_alone(desk, shop):  # noqa: F811
    url, seen = shop
    await desk.call("browser_visit", url=url)
    running, card = await desk.ask()
    await desk.logins.save(card.id, values())
    desk.page = page = json.loads(await running)
    assert page["login"] == browser_login.SAVED and "POST /login" not in seen
    (item,) = await desk.vault.list()
    # 넣고 누르려면 전처럼 승인을 받는다.
    assert await desk.risk(*login_steps(item)) == RiskLevel.HIGH
    await desk.act(*login_steps(item))
    assert "POST /login" in seen


@needs_chromium
@pytest.mark.parametrize(
    "change",
    [
        "history.replaceState(null, '', '/?next=/pay')",
        "document.querySelector('button').innerText = '탈퇴'",
        "document.querySelector('[type=password]').placeholder = '새 비밀번호'",
        "document.querySelector('form').outerHTML += ''",
        "document.querySelector('[name=id]').style.display = 'none'",
        "location.reload()",
        "location.hostname = 'other.example'",
    ],
)
async def test_a_page_changed_since_the_card_needs_its_own_approval(desk, shop, change):  # noqa: F811
    """카드에 적은 것과 하나라도 다르면 저장만 하고, 넣거나 누르지 않는다."""
    url, seen = shop
    await desk.call("browser_visit", url=url)
    running, card = await desk.ask()
    (session,) = desk.sessions._sessions.values()
    before = len(seen)
    await session.page.evaluate(change)
    if "location." in change:
        async with asyncio.timeout(5):
            while len(seen) == before:
                await asyncio.sleep(0.02)
        await session.page.wait_for_load_state()
    await desk.logins.save(card.id, values(log_in=True))
    page = json.loads(await running)
    assert page["login"] == browser_login.CHANGED and "POST /login" not in seen
    assert len(await desk.vault.list()) == 1
    written = await session.page.evaluate("[...document.querySelectorAll('input')].map(el => el.value).join()")
    assert USER_ID not in written and PASSWORD not in written


@needs_chromium
async def test_a_login_written_only_halfway_is_told_so(desk, shop):  # noqa: F811
    url, seen = shop
    await desk.call("browser_visit", url=url)
    running, card = await desk.ask()
    (session,) = desk.sessions._sessions.values()
    await session.page.evaluate(
        "void (document.querySelector('[name=id]').oninput = () => document.querySelector('[type=password]').remove())"
    )
    await desk.logins.save(card.id, values(log_in=True))
    page = json.loads(await running)
    assert page["login"] == browser_login.STOPPED and "POST /login" not in seen
    assert await session.page.evaluate("document.querySelector('[name=id]').value") == USER_ID


@needs_chromium
@pytest.mark.parametrize("name", ["회원 탈퇴", "주문하기", "Delete account"])
async def test_a_button_that_does_more_than_log_in_needs_its_own_approval(desk, shop, monkeypatch, name):  # noqa: F811
    monkeypatch.setattr(test_browser_session, "page_for", lambda *_: FORM.replace("로그인", name))
    await desk.call("browser_visit", url=shop[0])
    press = {"action": "click", "ref": desk.ref(name), "name": name}
    running, card = await desk.ask(steps=[*desk.steps_of("아이디", "비밀번호"), press])
    assert card.action is None
    saved = await desk.logins.save(card.id, values(log_in=True))
    assert not saved.log_in and json.loads(await running)["login"] == browser_login.SAVED
    assert "POST /login" not in shop[1]


BUTTON = "<button>로그인</button>"
ENTERS = {
    "submit": (BUTTON.replace("로그인", "회원 탈퇴"), True),
    "image": ('<input type="image" alt="회원 탈퇴">', True),
    # 폼이 스스로 보내지 않고 스크립트가 누른다.
    "script": ('<button type="button">회원 탈퇴</button>', True),
    "login": (BUTTON, False),
    "login where the page replaced Map": (test_browser_session.OWN_MAP + BUTTON, False),
    "login beside another": (f'{BUTTON}<button type="button">취소</button>', False),
    "login in another form": (f"{BUTTON}</form><form><button>주문하기</button>", False),
}


@needs_chromium
@pytest.mark.parametrize(("buttons", "more"), ENTERS.values(), ids=ENTERS)
async def test_enter_is_as_careful_as_the_button_it_presses(desk, shop, monkeypatch, buttons, more):  # noqa: F811
    monkeypatch.setattr(test_browser_session, "page_for", lambda *_: FORM.replace(BUTTON, buttons))
    await desk.call("browser_visit", url=shop[0])
    enter = {"action": "enter", "ref": desk.ref("비밀번호"), "name": "비밀번호"}
    running, card = await desk.ask(steps=[*desk.steps_of("아이디", "비밀번호"), enter])
    assert (card.action is None) is more
    await desk.logins.save(card.id, values(log_in=True))
    assert json.loads(await running)["login"] == (browser_login.SAVED if more else browser_login.LOGGED_IN)
    assert ("POST /login" in shop[1]) is not more


@needs_chromium
@pytest.mark.parametrize(
    ("path", "action", "more"),
    [
        ("/member/withdraw", "/check", True),
        ("/member", "/memberWithdraw.do", True),
        ("/member/secession", "/check", True),
        ("/login?next=/order/cancel", "/check?next=/withdraw", False),
    ],
)
async def test_a_plain_button_on_a_page_for_leaving_needs_its_own_approval(desk, shop, monkeypatch, path, action, more):  # noqa: F811
    form = FORM.replace("로그인", "확인").replace("/login", action)
    monkeypatch.setattr(test_browser_session, "page_for", lambda *_: form)
    await desk.call("browser_visit", url=shop[0].rstrip("/") + path)
    press = {"action": "click", "ref": desk.ref("확인"), "name": "확인"}
    running, card = await desk.ask(steps=[*desk.steps_of("아이디", "비밀번호"), press])
    assert (card.action is None) is more
    running.cancel()


@needs_chromium
@pytest.mark.parametrize("wrong", ["search", "link", "visible", "no_press", "no_fill", "not_a_list"])
async def test_the_card_takes_only_the_fields_and_the_button(desk, shop, wrong):  # noqa: F811
    await desk.call("browser_visit", url=shop[0])
    user, password, press = desk.steps()
    steps = {
        "search": [user, {**password, "action": "fill", "text": "x"}, press],
        "link": [user, password, {"action": "click", "ref": desk.ref("주문 내역"), "name": "주문 내역"}],
        # 비밀번호를 글이 보이는 칸에 넣게 할 수 없다.
        "visible": [{**user, "field": "password"}, press],
        "no_press": [user, password],
        "no_fill": [press],
        "not_a_list": None,
    }[wrong]
    with pytest.raises(ToolError):
        await desk.tools["browser_ask_login"].handler({"steps": steps})
    assert desk.announced == []


@needs_chromium
async def test_a_login_saved_on_another_host_is_pointed_out(desk, shop):  # noqa: F811
    """목록에 없는 곳은 하위 도메인마다 주인이 다를 수 있다. 저장한 곳에서만 묻지 않고 이어서 한다."""
    url, seen = shop
    here, there = "a.mall.example", "b.mall.example"
    await desk.call("browser_visit", url=url.replace("shop.example", here))
    running, card = await desk.ask()
    await desk.logins.save(card.id, values())
    await running
    (item,) = await desk.vault.list()
    assert (item.domains, item.login_host) == (["mall.example"], here)

    def press():
        return {**desk.arguments(*login_steps(item)), "site": desk.page["site"]}

    act = desk.tools["browser_act"]
    told = {}
    for host in (here, there):
        await desk.call("browser_visit", url=url.replace("shop.example", host))
        await act.check(press())
        told[host] = act.describe(press())
    assert "다른 주소" not in told[here]
    assert told[there].endswith(f"\n저장한 곳({here})과 다른 주소입니다")
    # 볼트 값을 넣지 않는 누르기에는 적지 않는다.
    only = {"site": there, "steps": [press()["steps"][-1]]}
    await act.check(only)
    assert "다른 주소" not in act.describe(only)

    running, card = await desk.ask(item_id=item.id)
    assert (card.action, card.caution) == (None, f"저장한 곳({here})과 다른 주소입니다")
    saved = await desk.logins.save(card.id, values(NEW, log_in=True))
    assert not saved.log_in and json.loads(await running)["login"] == browser_login.SAVED
    assert "POST /login" not in seen
    assert [i.login_host for i in await desk.vault.list()] == [here]


@needs_chromium
@pytest.mark.parametrize("end", ["canceled", "expired"])
async def test_a_card_that_was_not_used_is_not_shown_again(desk, shop, monkeypatch, end):  # noqa: F811
    await desk.call("browser_visit", url=shop[0])
    if end == "expired":
        monkeypatch.setattr(browser_login, "WAIT_SECONDS", 0.2)
    running, card = await desk.ask()
    if end == "canceled":
        await desk.logins.finish(card.id, "canceled")
    with pytest.raises(ToolError, match="저장하지 않겠다고" if end == "canceled" else "답하지 않아"):
        await running
    assert desk.announced[-1].status == end and await desk.vault.list() == []
    with pytest.raises(LoginError) as refused:
        await desk.logins.save(card.id, values())
    assert refused.value.status == 410 and await desk.vault.list() == []
    for name, arguments in (("browser_ask_login", {"steps": desk.steps()}), ("browser_ask_user", {"reason": "로그인"})):
        with pytest.raises(ToolError, match="이번 답에서는 다시"):
            await desk.tools[name].handler(arguments)
    # 다음 부탁에서는 다시 물을 수 있다.
    browser_task_id.set("task_2")
    desk.sessions.release("task_1")
    monkeypatch.undo()
    running, card = await desk.ask()
    await desk.logins.finish(card.id, "canceled")
    with pytest.raises(ToolError):
        await running


@needs_chromium
async def test_the_user_can_log_in_without_saving(desk, shop):  # noqa: F811
    await desk.call("browser_visit", url=shop[0])
    running, card = await desk.ask()
    assert (await desk.logins.finish(card.id, "direct")).status == "direct"
    while not desk.handovers.waiting():
        await asyncio.sleep(0.02)
    (screen,) = desk.handovers.waiting()
    assert (screen.site, screen.reason) == ("shop.example", "로그인 버튼까지 눌러 로그인해 주세요")
    # 끝난 카드로는 저장할 수 없다.
    with pytest.raises(LoginError):
        await desk.logins.save(card.id, values())
    await desk.handovers.finish(screen.id, "done")
    page = json.loads(await running)
    assert "끝냈다고" in page["handover"] and "item_id" not in page
    assert "직접 로그인하기를 골라" in page["handover"] and "저장하지 않았습니다" in page["handover"]
    assert await desk.vault.list() == []


@needs_chromium
async def test_an_app_that_cannot_draw_the_card_gets_the_screen(desk, shop):  # noqa: F811
    """옛 앱에는 카드가 보이지 않는다. 기다리지 않고 전처럼 화면을 넘긴다."""
    desk.app.clear()
    await desk.call("browser_visit", url=shop[0])
    running, screen = await desk.ask()
    assert (screen.site, screen.reason) == ("shop.example", browser_login.DIRECT)
    assert desk.logins.waiting() == [] and desk.handovers.waiting() == [screen]
    await desk.handovers.finish(screen.id, "done")
    told = json.loads(await running)["handover"]
    # 카드를 띄웠다거나 저장했다고 답하지 않게 한다.
    assert "끝냈다고" in told and "카드는 띄우지 않았습니다" in told and "저장하지 않았습니다" in told
    with pytest.raises(ToolError, match="옛 앱"):
        await desk.tools["vault_ask_login"].handler({})
    assert len(desk.announced) == 2 and await desk.vault.list() == []


@needs_chromium
async def test_a_stopped_run_closes_the_card(desk, shop):  # noqa: F811
    await desk.call("browser_visit", url=shop[0])
    running, card = await desk.ask()
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert desk.announced[-1].status == "canceled" and desk.logins.waiting() == []
    await desk.call("browser_look")


@needs_chromium
async def test_a_changed_password_is_written_over_the_old_one(desk, shop):  # noqa: F811
    item = await add_login(desk.vault)
    other = await add_login(desk.vault, ("other.example",))
    await desk.call("browser_visit", url=shop[0])
    with pytest.raises(ToolError, match=item.id):
        await desk.ask()
    for wrong in (other.id, "vlt_none", ["x"]):
        with pytest.raises(ToolError, match="이 사이트에 저장한 로그인"):
            await desk.ask(item_id=wrong)
    running, card = await desk.ask(item_id=item.id)
    assert (card.site, card.item_label) == ("shop.example", "시험 가게")
    # 아이디를 비우면 저장해 둔 것을 그대로 쓴다.
    await desk.logins.save(card.id, values(NEW, None))
    assert json.loads(await running)["item_id"] == item.id
    assert [i.id for i in await desk.vault.list()] == [item.id, other.id]
    written = []

    async def write(value):
        written.append(value)

    for field in ("username", "password"):
        await desk.vault.inject(item.id, field, url="https://shop.example/", write=write)
    assert written == ["kim-user", NEW]


@needs_chromium
@pytest.mark.parametrize("deleted", [False, True])
async def test_what_cannot_be_saved_is_told_on_the_card(desk, shop, deleted):  # noqa: F811
    item = await add_login(desk.vault) if deleted else None
    await desk.call("browser_visit", url=shop[0])
    running, card = await desk.ask(**({"item_id": item.id} if item else {}))
    if item:
        await desk.vault.delete(item.id)
    with pytest.raises(LoginError, match="지운 항목" if deleted else "아이디를 적어"):
        await desk.logins.save(card.id, values(username=None))
    assert desk.logins.waiting() == [card] and await desk.vault.list() == []
    await desk.logins.finish(card.id, "canceled")
    with pytest.raises(ToolError):
        await running


@needs_chromium
async def test_the_card_names_who_owns_the_page(desk, shop, monkeypatch):  # noqa: F811
    """페이지가 스스로를 무엇이라 부르든 주소의 주인을 적는다."""
    odd = FORM.replace("로그인<", "로그인' 공식 \u202emoc.revan" + "가" * 60 + "<")
    fake = "<title>네이버 : 로그인</title><h1>naver.com</h1>" + odd
    monkeypatch.setattr(test_browser_session, "page_for", lambda *_: fake)
    await desk.call("browser_visit", url=shop[0].replace("shop.example", "nid.naver.com.login-check.example"))
    button = next(line for line in desk.page["elements"] if "] button" in line)
    name = button[button.index("'") + 1 : button.rindex("'")]
    running, card = await desk.ask(
        steps=[*desk.steps_of("아이디", "비밀번호"), {"action": "click", "ref": desk.ref(name), "name": name}]
    )
    assert "'로그인 공식 moc.revan가" in card.action and "가…' 을(를) 누릅니다" in card.action
    assert (card.site, card.host) == ("login-check.example", "nid.naver.com.login-check.example")
    assert "naver.com 이 있지만 이 사이트의 주인은 login-check.example" in card.caution
    await desk.logins.save(card.id, values())
    await running
    (item,) = await desk.vault.list()
    assert (item.domains, item.label) == (["login-check.example"], "login-check.example")


@needs_chromium
@pytest.mark.parametrize("kind", ["http", "other_frame", "human_check"])
async def test_a_page_whose_login_cannot_be_saved_gets_no_card(desk, shop, monkeypatch, kind):  # noqa: F811
    url = f"{shop[0]}/"
    other = url.replace("shop.example", "login.other.example")
    pages = {
        "/other_frame": f"<h1>가게</h1><iframe src='{other}form'></iframe>",
        "/human_check": f"{FORM}<p>자동입력 방지 문자</p><input aria-label='문자'>",
    }
    monkeypatch.setattr(test_browser_session, "page_for", lambda _, path, __: pages.get(path, FORM))
    await desk.call("browser_visit", url=f"{url}{kind}")
    if kind == "http":
        (session,) = desk.sessions._sessions.values()
        monkeypatch.setattr(type(session.page), "url", "http://shop.example/")
    frame = " (login.other.example)" if kind == "other_frame" else ""
    names = [f"{name}{frame}" for name in ("아이디", "비밀번호", "로그인")]
    press = {"action": "click", "ref": desk.ref(names[2]), "name": names[2]}
    with pytest.raises(ToolError, match="browser_ask_user"):
        await desk.ask(steps=[*desk.steps_of(*names[:2]), press])
    assert desk.announced == []


@needs_chromium
@pytest.mark.parametrize("script", ["location.reload()", "for (const end = Date.now() + 2000; Date.now() < end;);"])
async def test_a_page_that_reloads_or_hangs_gets_no_card(desk, shop, monkeypatch, script):  # noqa: F811
    monkeypatch.setattr(browser_login, "ACTION_SECONDS", 0.5)
    await desk.call("browser_visit", url=shop[0])
    (session,) = desk.sessions._sessions.values()
    await session.page.evaluate(f"setTimeout(() => {{ {script} }}); 0")
    await asyncio.sleep(0.3)
    with pytest.raises(ToolError, match="browser_look 으로 다시 확인"):
        await desk.ask()
    assert desk.announced == []


# --- 앱이 부르는 API ---


@needs_chromium
def test_the_login_stays_out_of_everything_but_the_vault(deepseek, shop, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    url, seen = shop
    client, sent = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": url})),
            tool_reply("browser_ask_login", json.dumps({"steps": STEPS}, ensure_ascii=False)),
            text_reply("로그인된 것을 확인했습니다"),
        ],
        vault_key=KEY,
        # 사용자를 기다리는 시간은 실행 시간 상한에 들어가지 않는다.
        agent_max_seconds=8,
    )
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    with client.websocket_connect(**APP) as ws:
        accepted = chat(client, "시험 가게 주문 내역 보여 줘")
        card = receive_until(ws, "vault.login.requested")[-1]["data"]["login"]
        assert (card["task_id"], card["conversation_id"]) == (
            accepted["task_id"],
            accepted["conversation_id"],
        )
        listed = client.get(CARDS)
        assert listed.json() == {"items": [card]} and listed.headers["cache-control"] == "no-store"
        time.sleep(8)
        one = f"{CARDS}/{card['id']}"
        login = {"username": USER_ID, "password": PASSWORD, "log_in": True}
        for wrong in (
            {"username": USER_ID},
            {**login, "password": ""},
            {**login, "password": PASSWORD * 2000},
            {"password": PASSWORD},
        ):
            refused = client.post(f"{one}/save", json=wrong)
            assert refused.status_code == 422 and PASSWORD not in refused.text and USER_ID not in refused.text
        assert client.post(f"{one}/save", json=login, headers={"Authorization": ""}).status_code == 401
        # 사이트는 카드에 적힌 것이고 앱이 보낸 것으로 바뀌지 않는다.
        saved = client.post(f"{one}/save", json={**login, "site": "naver.com", "domains": ["naver.com"]})
        assert saved.json() == {**card, "status": "saved", "log_in": True}
        assert saved.headers["cache-control"] == "no-store"
        assert receive_until(ws, "vault.login.updated")[-1]["data"]["login"]["status"] == "saved"
    wait_for_task(client, accepted["task_id"], "completed")
    assert client.get(CARDS).json() == {"items": []}
    assert client.post(f"{one}/finish", json={"result": "canceled"}).status_code == 409
    assert client.post(f"{CARDS}/lgn_none/save", json=login).status_code == 404
    (item,) = client.get(ITEMS).json()["items"]
    assert item["domains"] == ["shop.example"] and item["id"] in sent[-1]["messages"][-1]["content"]

    outbox = client.get("/api/v1/devices/phone/notifications/outbox").json()["items"]
    notice = next(n for n in outbox if n["kind"] == "vault_login")
    assert (notice["title"], notice["body"]) == (
        "로그인이 필요해요",
        "shop.example 의 아이디와 비밀번호를 적어 주세요",
    )
    assert notice["payload"]["login_id"] == card["id"]
    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    ours = [(e["action"], e["detail"]) for e in audit if e["target"] == card["id"]]
    assert ours == [
        ("vault.login_asked", {"task_id": accepted["task_id"], "site": "shop.example"}),
        ("vault.login_ended", {"status": "saved", "log_in": True}),
    ]
    stored = client.get(
        "/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}
    ).text
    everything = (json.dumps(sent, ensure_ascii=False), stored, str(audit), str(outbox), caplog.text)
    # 사이트가 넣은 값을 다시 보여 줘도 가려진다.
    for text in everything:
        assert USER_ID not in text and PASSWORD not in text
    assert seen.count("POST /login") == 1 and client.get("/api/v1/approvals").json()["items"] == []


@needs_chromium
def test_stopping_the_answer_closes_the_card_and_writes_nothing(deepseek, shop):  # noqa: F811
    url, seen = shop
    client, _ = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": url})),
            tool_reply("browser_ask_login", json.dumps({"steps": STEPS}, ensure_ascii=False)),
        ],
        vault_key=KEY,
    )
    runtime = client.app.state.runtime
    runtime.browser_reader._resolver = public_resolver
    runtime.browser_reader._connect = connect_public_to_local
    with client.websocket_connect(**APP) as ws:
        task_id = chat(client, "시험 가게 주문 내역 보여 줘")["task_id"]
        card = receive_until(ws, "vault.login.requested")[-1]["data"]["login"]
        assert stop(client, task_id)["status"] == "canceled"
        assert receive_until(ws, "vault.login.updated")[-1]["data"]["login"]["status"] == "canceled"
    login = {"username": USER_ID, "password": PASSWORD, "log_in": True}
    assert client.get(CARDS).json() == {"items": []}
    assert client.post(f"{CARDS}/{card['id']}/save", json=login).status_code == 410
    assert client.get(ITEMS).json()["items"] == [] and "POST /login" not in seen
    (session,) = runtime.browser_sessions._sessions.values()
    written = "['id', 'pw'].map(name => document.querySelector(`[name=${name}]`).value).join('')"
    assert client.portal.call(session.page.evaluate, written) == ""
    # 아무것도 하지 않은 것이 분명하므로 됐는지 모른다고 하지 않는다.
    assert last_said(client) == "멈췄습니다. 하지 못한 일: 로그인 저장."


@needs_chromium
@pytest.mark.parametrize("then", ["saved", "direct"])
def test_stopping_after_the_card_was_answered_does_not_say_nothing_was_done(deepseek, shop, monkeypatch, then):  # noqa: F811
    client, _ = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": shop[0]})),
            tool_reply("browser_ask_login", json.dumps({"steps": STEPS}, ensure_ascii=False)),
        ],
        vault_key=KEY,
    )
    runtime = client.app.state.runtime
    runtime.browser_reader._resolver = public_resolver
    runtime.browser_reader._connect = connect_public_to_local
    began = []

    async def hold(*arguments):
        began.append(arguments)
        await asyncio.Event().wait()

    monkeypatch.setattr(runtime.browser_sessions, "act", hold)
    monkeypatch.setattr(runtime.handovers, "hand_over", hold)
    with client.websocket_connect(**APP) as ws:
        task_id = chat(client, "시험 가게 주문 내역 보여 줘")["task_id"]
        card = receive_until(ws, "vault.login.requested")[-1]["data"]["login"]
        one, login = f"{CARDS}/{card['id']}", {"username": USER_ID, "password": PASSWORD, "log_in": True}
        if then == "saved":
            assert client.post(f"{one}/save", json=login).status_code == 200
        else:
            assert client.post(f"{one}/finish", json={"result": "direct"}).status_code == 200
        while not began:
            time.sleep(0.02)
        stop(client, task_id)
    assert last_said(client) == "멈췄습니다. 됐는지 확인하지 못한 일: 로그인 저장."


def test_a_card_lost_in_a_restart_is_put_up_again(deepseek):  # noqa: F811
    """카드만 떠 있을 때 꺼졌으면 아무것도 하지 않은 것이 분명하므로, 이어서 답할 때 다시 띄울 수 있다."""
    client, sent = deepseek(
        [tool_reply("vault_ask_login", "{}"), tool_reply("vault_ask_login", "{}"), text_reply("저장했습니다")],
        vault_key=KEY,
    )
    with client.websocket_connect(**APP) as ws:
        task_id = chat(client, "볼트 열어")["task_id"]
        first = receive_until(ws, "vault.login.requested")[-1]["data"]["login"]
        restart(client)
        again = receive_until(ws, "vault.login.requested")[-1]["data"]["login"]
        assert again["id"] != first["id"] and client.get(CARDS).json() == {"items": [again]}
        login = {"username": USER_ID, "password": PASSWORD, "site": "github.com"}
        assert client.post(f"{CARDS}/{again['id']}/save", json=login).status_code == 200
    wait_for_task(client, task_id, "completed")
    assert "됐는지 모르는 일" not in json.dumps(sent[1]["messages"], ensure_ascii=False)


def test_the_card_is_not_offered_without_a_vault(make_client):
    without, tools = (make_client(**options).app.state.runtime.tools for options in ({}, {"vault_key": KEY}))
    for name in ("browser_ask_login", "vault_ask_login"):
        assert without.get(name) is None
        tool = tools.get(name)
        assert assess_risk(tool, {}) == RiskLevel.LOW and "site" not in tool.spec.parameters["properties"]


def test_a_short_word_brings_the_card_with_an_empty_site(deepseek):  # noqa: F811
    client, sent = deepseek(
        [tool_reply("vault_ask_login", "{}"), text_reply("github.com 로그인을 저장했습니다")], vault_key=KEY
    )
    with client.websocket_connect(**APP) as ws:
        task_id = chat(client, "볼트 열어")["task_id"]
        card = receive_until(ws, "vault.login.requested")[-1]["data"]["login"]
        assert card["site"] is None and card["host"] is None
        login = {"username": USER_ID, "password": PASSWORD}
        refused = client.post(f"{CARDS}/{card['id']}/save", json={**login, "site": "깃허브"})
        assert refused.status_code == 422 and "주소로 적어 주세요" in refused.json()["error"]["message"]
        assert PASSWORD not in refused.text
        saved = client.post(f"{CARDS}/{card['id']}/save", json={**login, "site": "github.com"})
        assert (saved.status_code, saved.json()["site"]) == (200, "github.com")
    wait_for_task(client, task_id, "completed")
    outbox = client.get("/api/v1/devices/phone/notifications/outbox").json()["items"]
    notice = next(n for n in outbox if n["kind"] == "vault_login")
    assert (notice["title"], notice["body"]) == ("로그인 저장", "저장할 사이트의 아이디와 비밀번호를 적어 주세요")
    assert PASSWORD not in json.dumps(sent, ensure_ascii=False) and USER_ID not in str(outbox)


def test_the_app_that_connected_last_decides_whether_the_card_is_shown(deepseek):  # noqa: F811
    client, sent = deepseek(
        [tool_reply("vault_ask_login", "{}"), text_reply("앱의 볼트에서 추가해 주세요")], vault_key=KEY
    )
    with client.websocket_connect(**APP):
        pass
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        wait_for_task(client, chat(client, "볼트 열어")["task_id"], "completed")
        ws.send_json({"type": "ping"})
        assert "vault.login.requested" not in [event["type"] for event in receive_until(ws, "pong")]
    assert "옛 앱" in [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"][-1]


@pytest.mark.parametrize("then", ["connects", "never connects", "stopped"])
def test_after_a_restart_the_card_waits_for_the_app_to_connect(deepseek, monkeypatch, then):  # noqa: F811
    """새로 켠 서버는 어떤 앱인지 아직 모른다. 옛 앱이라고 하지 않고 첫 연결을 기다린다."""
    monkeypatch.setattr(main, "APP_SECONDS", 0.2 if then == "never connects" else 30)
    client, sent = deepseek([tool_reply("vault_ask_login", "{}"), text_reply("알겠습니다")], vault_key=KEY)
    task_id = chat(client, "볼트 열어")["task_id"]
    store = client.app.state.runtime.store
    while "tool.waits" not in [action for action, _ in client.portal.call(store.task_log, task_id)]:
        time.sleep(0.02)
    if then == "stopped":
        stop(client, task_id)
        assert last_said(client) == "멈췄습니다. 하지 못한 일: 로그인 저장."
        return
    if then == "connects":
        with client.websocket_connect(**APP) as ws:
            card = receive_until(ws, "vault.login.requested")[-1]["data"]["login"]
            assert client.post(f"{CARDS}/{card['id']}/finish", json={"result": "canceled"}).status_code == 200
    wait_for_task(client, task_id, "completed")
    told = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"][-1]
    assert "옛 앱" not in told and ("아직 연결하지 않아" in told) is (then == "never connects")


# --- 저장한 항목 고치기 ---


@pytest.fixture(params=["memory", pytest.param("postgres", marks=needs_postgres)])
def client(request):
    options = {"vault_key": KEY}
    if request.param == "postgres":
        options |= {"store": "postgres", "database_url": request.getfixturevalue("database_url")}
    with build_client(**options) as client:
        yield client


def test_only_the_written_fields_change(client):
    item = add(client)
    # 이름과 도메인은 보내도 바뀌지 않는다.
    body = {"fields": {"password": NEW}, "domains": ["evil.com"], "label": "다른 이름"}
    changed = client.patch(f"{ITEMS}/{item['id']}", json=body)
    assert changed.json() == item and client.get(ITEMS).json()["items"] == [item]
    assert inject(client, item["id"]) == [NEW]
    assert inject(client, item["id"], field="username") == ["kim-user"]
    store = client.app.state.runtime.store
    audit = client.portal.call(store.list_audit)
    assert [e["target"] for e in audit if e["action"] == "vault.updated"] == [item["id"]]
    record = client.portal.call(store.get_vault_record, item["id"])
    assert NEW.encode() not in record.ciphertext
    for text in (changed.text, str(audit), repr(record)):
        assert NEW not in text

    for wrong in (
        {"fields": {}},
        {"fields": {"password": ""}},
        {"fields": {"pin": NEW}},
    ):
        refused = client.patch(f"{ITEMS}/{item['id']}", json=wrong)
        assert refused.status_code == 422 and NEW not in refused.text
    missing = client.patch(f"{ITEMS}/vlt_none", json={"fields": {"password": NEW}})
    assert missing.status_code == 404
    assert client.get(ITEMS).json()["items"] == [item] and inject(client, item["id"]) == [NEW]


def test_the_old_password_does_not_come_back_after_a_restart(client, caplog):
    """옛 비밀번호는 다시 알 수 없어, 그것을 넣던 때까지의 툴 결과를 모델에 보내지 않는다."""
    item, other = add(client), add(client, label="그대로")
    inject(client, item["id"])
    inject(client, other["id"])
    store = client.app.state.runtime.store
    before = {i: at for i, _, at in client.portal.call(store.list_vault_injections)}
    client.patch(f"{ITEMS}/{item['id']}", json={"fields": {"password": NEW}})
    assert restarted_vault(client).unredactable_until == before[item["id"]]
    inject(client, item["id"])
    vault = restarted_vault(client)
    (updated,) = client.portal.call(store.list_vault_updates).values()
    assert vault.unredactable_until == updated and vault.redact(NEW) == REDACTED
    assert item["id"] in caplog.text and other["id"] not in caplog.text and NEW not in caplog.text
