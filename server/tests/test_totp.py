"""인증 앱 코드: 설정 키를 볼트에 맡기면 승인받은 로그인 바로 뒤에 그 순간의 코드를 넣는다.

화면은 실제 Chromium 과 로컬 시험 사이트로 확인한다. 외부 인터넷은 쓰지 않는다.
"""
from __future__ import annotations

import asyncio
import base64
import datetime
import json
import logging
import os
import re
import time
from urllib.parse import quote

import pytest

from app import schemas as s
from app import vault as vault_module
from app.schemas import RiskLevel, VaultItemCreate
from app.tools.browser_login import LoginError
from app.tools.browser_photo import _patterns
from app.tools.browser_session import CODE_TOO, browser_task_id
from app.tools.registry import ToolError, approved_card
from app.totp import IS_A_CODE, NOT_A_KEY, NOT_BY_TIME, TOO_SHORT, BadKey, Totp, read_key
from app.vault import REDACTED

from . import test_browser_session
from .test_agent import chat, deepseek, receive_until, text_reply, tool_reply  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_session import KEY, PASSWORD, shop  # noqa: F401
from .test_runtime import wait_for_task
from .test_save_login import APP, CARDS, STEPS, client, desk, values  # noqa: F401
from .test_vault import URL as ITEMS
from .test_vault import add, inject

needs_chromium = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1", reason="OPEN_PICKLE_TEST_CHROMIUM=1 이 필요하다"
)
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
LOGIN = {"username": "kim-user", "password": PASSWORD, "totp": SECRET}
NOW = 1_800_000_000
FIRST, NEXT = (read_key(SECRET).code(NOW // 30 + n) for n in (0, 1))


# --- RFC 6238 ---


@pytest.mark.parametrize(
    ("at", "codes"),
    [
        (59, ("94287082", "46119246", "90693936")),
        (1111111109, ("07081804", "68084774", "25091201")),
        (1111111111, ("14050471", "67062674", "99943326")),
        (1234567890, ("89005924", "91819424", "93441116")),
        (2000000000, ("69279037", "90698825", "38618901")),
        (20000000000, ("65353130", "77737706", "47863826")),
    ],
)
def test_the_codes_of_the_standard(at, codes):
    digits = b"1234567890" * 7
    for algorithm, length, code in zip(("SHA1", "SHA256", "SHA512"), (20, 32, 64), codes, strict=True):
        totp = Totp(digits[:length], digits=8, algorithm=algorithm)
        assert totp.code(totp.turn(at)) == code


def test_the_key_can_be_written_as_the_site_shows_it():
    key = base64.b32decode(SECRET)
    spaced = " ".join(SECRET[n : n + 4] for n in range(0, len(SECRET), 4)).lower()
    label = quote("시험 가게:kim@example.com")
    for text in (SECRET, f" {spaced}\n", spaced.replace(" ", "-"), f"otpauth://totp/{label}?secret={SECRET}&issuer=x"):
        assert read_key(text) == Totp(key)
    # 길이가 8의 배수가 아니어도 '=' 를 적지 않는다.
    assert read_key(SECRET[:26]).key == key[:16]
    address = f"OTPAUTH://TOTP/x?secret={SECRET}&algorithm=sha256&digits=8&period=60"
    assert read_key(address) == Totp(key, digits=8, period=60, algorithm="SHA256")


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("482913", IS_A_CODE),
        ("482 913", IS_A_CODE),
        ("", NOT_A_KEY),
        ("내 비밀번호", NOT_A_KEY),
        ("Pa55word-not-a-key!", NOT_A_KEY),
        ("JBSWY3DP", TOO_SHORT),
        ("https://shop.example/2fa", NOT_A_KEY),
        ("otpauth://totp/x", NOT_A_KEY),
        ("otpauth://totp/x?secret=0189", NOT_A_KEY),
        (f"otpauth://totp/x?secret={SECRET}&digits=0", NOT_A_KEY),
        (f"otpauth://totp/x?secret={SECRET}&period=0", NOT_A_KEY),
        (f"otpauth://totp/x?secret={SECRET}&algorithm=MD5", NOT_A_KEY),
        (f"otpauth://hotp/x?secret={SECRET}&counter=1", NOT_BY_TIME),
        ("otpauth-migration://offline?data=abc", NOT_A_KEY),
        ("otpauth://[", NOT_A_KEY),
    ],
)
def test_what_is_not_a_key_is_refused(text, why):
    with pytest.raises(BadKey) as refused:
        read_key(text)
    assert str(refused.value) == why


# --- 볼트 ---


@pytest.fixture
def clock(monkeypatch):
    """서버의 시계. now[0] 을 바꾸면 그때가 된다."""
    now = [NOW]
    monkeypatch.setattr(vault_module, "utcnow", lambda: datetime.datetime.fromtimestamp(now[0], datetime.UTC))
    return now


def test_the_vault_gives_out_the_code_and_never_the_key(client, clock):  # noqa: F811
    item = add(client, fields=LOGIN)
    assert item["fields"] == ["password", "totp", "username"]
    vault, store = client.app.state.runtime.vault, client.app.state.runtime.store
    # 같은 코드는 사이트가 다시 받지 않으므로 다음 것을 넣는다. 그보다 앞서가지는 않는다.
    assert inject(client, item["id"], "totp") == [FIRST]
    assert inject(client, item["id"], "totp") == [NEXT] and inject(client, item["id"], "totp") == [NEXT]
    clock[0] += 300
    later = read_key(SECRET).code(clock[0] // 30)
    assert inject(client, item["id"], "totp") == [later]

    # 띄어 보여 줘도 가리고, 더 긴 번호의 일부는 가리지 않는다.
    shown = f"코드 {FIRST}, {NEXT[:3]} {NEXT[3:]}, 주문 9{FIRST}, {FIRST}0"
    assert vault.redact(shown) == f"코드 {REDACTED}, {REDACTED}, 주문 9{FIRST}, {FIRST}0"
    with pytest.raises(ToolError, match="등록한 도메인이 아닙니다"):
        inject(client, item["id"], "totp", url="https://evil.com/")
    audit = client.portal.call(store.list_audit)
    assert {"field": "totp", "host": "nid.naver.com"} in [e["detail"] for e in audit]
    record = client.portal.call(store.get_vault_record, item["id"])
    for text in (client.get(ITEMS).text, str(audit), repr(record)):
        assert SECRET not in text and not any(code in text for code in (FIRST, NEXT, later))
    assert SECRET.encode() not in record.ciphertext


def test_a_wrong_key_is_not_saved_and_the_reason_is_told(client):  # noqa: F811
    refused = client.post(ITEMS, json={"kind": "login", "label": "a", "domains": ["a.com"], "fields": {**LOGIN, "totp": "123456"}})
    item = add(client, fields={k: v for k, v in LOGIN.items() if k != "totp"})
    for response in (refused, client.patch(f"{ITEMS}/{item['id']}", json={"fields": {"totp": "123456"}})):
        (error,) = response.json()["error"]["details"]["errors"]
        assert response.status_code == 422 and (error["type"], error["msg"]) == ("totp_key", IS_A_CODE)
        assert "123456" not in response.text and PASSWORD not in response.text
    assert client.get(ITEMS).json()["items"] == [item]


def test_the_key_is_added_and_removed_alone(client, clock):  # noqa: F811
    item = add(client, fields={k: v for k, v in LOGIN.items() if k != "totp"})
    one = f"{ITEMS}/{item['id']}"
    assert client.patch(one, json={"fields": {"totp": SECRET}}).json()["fields"] == ["password", "totp", "username"]
    # 아이디와 비밀번호를 모두 새로 적어도 적지 않은 키는 남는다.
    changed = client.patch(one, json={"fields": {"username": "lee-user", "password": "새 비밀번호"}})
    assert "totp" in changed.json()["fields"] and inject(client, item["id"], "totp") == [FIRST]
    for wrong in ({"remove": ["password"]}, {"remove": ["pin"]}, {"remove": []}, {}):
        assert client.patch(one, json=wrong).status_code == 422
    assert client.patch(one, json={"remove": ["totp"]}).json() == item
    with pytest.raises(ToolError, match="없는 필드"):
        inject(client, item["id"], "totp")
    assert inject(client, item["id"]) == ["새 비밀번호"]


def test_what_was_not_rewritten_stays(client):  # noqa: F811
    card = {"number": "4111111111111111", "exp_month": "8", "exp_year": "2029", "holder": "KIM MINJUN"}
    item = add(client, kind="card", fields=card)
    new = {"number": "5555555555554444", "exp_month": "9", "exp_year": "2030"}
    assert client.patch(f"{ITEMS}/{item['id']}", json={"fields": new}).json() == item
    assert inject(client, item["id"], "holder") == ["KIM MINJUN"] and inject(client, item["id"], "number") == [new["number"]]


# --- 로그인 ---

FIELD = '<input name="code" aria-label="인증번호">'
ASK = f"<h1>2단계 인증</h1><p>인증 앱에 표시된 코드를 입력하세요</p>{FIELD}<button>확인</button>"
SPLIT = "<h1>인증번호를 입력하세요</h1><div>" + '<input maxlength="1" aria-label="자리">' * 6 + """</div>
<input type="hidden" name="code"><button>확인</button><script>const boxes = [...document.querySelectorAll('[maxlength]')];
boxes.forEach(box => { box.oninput = () => { document.querySelector('[name=code]').value = boxes.map(b => b.value).join(''); }; });
</script>"""
SENDS = f"""<h1>인증번호를 입력하세요</h1>{FIELD}<button>확인</button><script>
document.querySelector('[name=code]').oninput = event => event.target.value.length === 6 && event.target.form.submit();</script>"""


@pytest.fixture
async def login(desk, shop, clock, monkeypatch):  # noqa: F811
    """비밀번호 다음에 코드를 묻는 사이트. site 의 asks 를 바꾸면 그 화면이 나오고, takes 에 있는 코드만 받는다."""

    class Site:
        asks, takes, sent = ASK, (FIRST,), []

    site, original = Site(), test_browser_session.page_for
    site.sent = []

    def page_for(method, path, form):
        page = f'<form action="/code" method="post">{site.asks}</form>'
        if (method, path) == ("POST", "/code"):
            site.sent.append(form.get("code", [""])[0])
            return f"<h1>환영합니다</h1><p>코드 {site.sent[-1]}</p>" if site.sent[-1] in site.takes else f"<p>틀렸습니다</p>{page}"
        return page if path in ("/login", "/code") else original(method, path, form)

    monkeypatch.setattr(test_browser_session, "page_for", page_for)
    fields = {"username": "kim-user", "password": PASSWORD, "totp": SECRET}
    item = await desk.vault.add(VaultItemCreate(kind="login", label="시험 가게", domains=["shop.example"], fields=fields))
    await desk.call("browser_visit", url=shop[0])

    def fill(name, what):
        return ("fill_vault", name, {"item_id": item.id, "item_label": item.label, "field": what})

    async def log_in(*more):
        steps = (fill("아이디", "username"), fill("비밀번호", "password"), ("click", "로그인", {}))
        assert await desk.risk(*steps) is RiskLevel.HIGH
        return await desk.act(*steps)

    desk.site, desk.log_in, desk.item, desk.fill = site, log_in, item, fill
    desk.code = (fill("인증번호", "totp"), ("click", "확인", {}))
    return desk


@needs_chromium
async def test_the_code_goes_in_with_the_approved_login(login):
    steps = (login.fill("아이디", "username"), login.fill("비밀번호", "password"), ("click", "로그인", {}))
    arguments = login.arguments(*steps)
    await login.tools["browser_act"].check(arguments)
    # 승인 카드에 코드도 넣는다고 적는다.
    assert CODE_TOO in login.sessions.describe(arguments)
    assert CODE_TOO in [line.text for line in login.sessions.plain(arguments).lines]

    page = await login.log_in()
    assert f"item_id: {login.item.id}" in page["note"] and "묻지 말고" in page["note"]
    assert await login.risk(*login.code) is RiskLevel.LOW
    page = await login.act(*login.code)
    assert login.site.sent == [FIRST] and "환영합니다" in page["text"] and "note" not in page
    # 사이트가 코드를 다시 보여 줘도 모델과 사진에는 가린다.
    result = login.vault.redact(json.dumps(page, ensure_ascii=False))
    assert FIRST in page["text"] and FIRST not in result and REDACTED in result
    session = login.sessions._sessions["conv_test"]
    assert any(pattern.search(f"코드 {FIRST[:3]} {FIRST[3:]}") for pattern in _patterns(session))
    assert not any(FIRST in text or SECRET in text for text in (repr(session), repr(login.vault)))


@needs_chromium
async def test_a_wrong_code_is_followed_by_the_next_one_and_then_the_user(login):
    login.site.takes = ()
    await login.log_in()
    page = await login.act(*login.code)
    assert "한 번만 더" in page["note"] and await login.risk(*login.code) is RiskLevel.LOW
    page = await login.act(*login.code)
    assert login.site.sent == [FIRST, NEXT]
    assert "2번 넣었지만" in page["note"] and "browser_ask_user" in page["note"]
    with pytest.raises(ToolError, match="browser_ask_user"):
        await login.risk(*login.code)
    assert len(login.site.sent) == 2


@needs_chromium
@pytest.mark.parametrize("wrong", ["late", "other_task", "handed_over", "other_item", "never"])
async def test_the_code_goes_nowhere_but_into_the_approved_login(login, shop, monkeypatch, wrong):  # noqa: F811
    if wrong != "never":
        await login.log_in()
    else:
        await login.call("browser_visit", url=f"{shop[0]}/code")
        assert "browser_ask_user" in login.page["note"] and "item_id" not in login.page["note"]
    session = login.sessions._sessions["conv_test"]
    if wrong == "late":
        session.code_pass.until = time.monotonic() - 1
    elif wrong == "other_task":
        browser_task_id.set("task_2")
        login.sessions._users.clear()
    elif wrong == "handed_over":
        running = asyncio.ensure_future(login.tools["browser_ask_user"].handler({"reason": "확인"}))
        while len(login.announced) == 0:
            await asyncio.sleep(0.01)
        await login.handovers.finish(login.announced[-1].id, "done")
        await running
    elif wrong == "other_item":
        other = await login.vault.add(
            VaultItemCreate(kind="login", label="다른 것", domains=["shop.example"], fields=LOGIN)
        )
        login.code = (
            ("fill_vault", "인증번호", {"item_id": other.id, "item_label": other.label, "field": "totp"}),
            ("click", "확인", {}),
        )
    for run in (login.risk, login.act):
        with pytest.raises(ToolError, match="browser_ask_user"):
            await run(*login.code)
    assert login.site.sent == []


@needs_chromium
@pytest.mark.parametrize(
    "asks",
    [
        f"<p>문자로 받은 인증번호 6자리를 입력해 주세요</p>{FIELD}<button>확인</button>",
        f"<p>010-****-5678 로 인증번호를 보냈습니다</p>{FIELD}<button>확인</button>",
        f"<p>Enter the verification code. We sent it to k***@example.com</p>{FIELD}<button>확인</button>",
        f"<p>자동입력 방지 문자</p><input aria-label='문자'>{FIELD}<button>확인</button>",
        "<p>검색</p><input name='q' aria-label='인증번호'><button>확인</button>",
        # 인증 앱은 다른 방법으로 바꾸는 링크일 뿐이고, 지금 묻는 것은 보낸 번호다.
        f"<p>인증번호를 보냈습니다</p>{FIELD}<button>확인</button><a href='/otp'>인증 앱으로 확인하기</a>",
        f"<p>인증번호를 입력하세요</p>{FIELD}<button>확인</button><button type='button'>인증번호 재전송</button>",
        f"<p>휴대폰 인증</p>{FIELD}<button>확인</button>",
        f"<p>카드 인증번호(CVC)</p>{FIELD}<button>확인</button>",
        f"<p>로봇이 아닙니다</p><input type='checkbox' aria-label='확인'><p>인증 앱의 코드</p>{FIELD}<button>확인</button>",
    ],
)
async def test_what_is_not_the_code_of_the_app_is_left_to_the_user(login, asks):
    login.site.asks = asks
    page = await login.log_in()
    assert "item_id" not in page.get("note", "")
    for run in (login.risk, login.act):
        with pytest.raises(ToolError, match="browser_ask_user"):
            await run(*login.code)
    assert login.site.sent == []


@needs_chromium
@pytest.mark.parametrize(
    "words",
    [
        "인증 앱에 표시된 코드나 문자로 받은 번호를 입력하세요",
        "OTP 번호를 입력하세요",
        "Open your authenticator app to view your verification code",
        "인증번호를 입력하세요</p><button type='button'>문자로 인증번호 받기</button><p>",
    ],
)
async def test_the_ways_a_page_asks_for_the_code_of_the_app(login, words):
    login.site.asks = f"<p>{words}</p>{FIELD}<button>확인</button>"
    page = await login.log_in()
    assert "묻지 말고" in page["note"] and await login.risk(*login.code) is RiskLevel.LOW
    await login.act(*login.code)
    assert login.site.sent == [FIRST]


@needs_chromium
@pytest.mark.parametrize("asks", [SPLIT, SENDS], ids=["split", "sends"])
async def test_the_ways_a_page_takes_the_code(login, asks):
    login.site.asks = asks
    page = await login.log_in()
    name = "자리" if asks is SPLIT else "인증번호"
    assert "묻지 말고" in page["note"]
    page = await login.act(login.fill(name, "totp"), ("click", "확인", {}))
    assert login.site.sent == [FIRST] and "환영합니다" in page["text"]


@needs_chromium
async def test_a_button_that_does_more_needs_its_own_approval(login):
    login.site.asks = ASK.replace("확인", "회원 탈퇴")
    await login.log_in()
    assert await login.risk(login.fill("인증번호", "totp"), ("click", "회원 탈퇴", {})) is RiskLevel.HIGH


@needs_chromium
async def test_a_key_saved_after_the_card_was_shown_is_not_used(login):
    steps = (login.fill("아이디", "username"), login.fill("비밀번호", "password"), ("click", "로그인", {}))
    arguments = login.arguments(*steps)
    login.sessions._shown[browser_task_id.get()] = login.sessions._sessions["conv_test"]
    approved_card.set("shop.example: 2칸 입력, '로그인' 누르기")
    try:
        page = await login.call("browser_act", **arguments)
    finally:
        approved_card.set(None)
    assert "item_id" not in page["note"] and "browser_ask_user" in page["note"]
    with pytest.raises(ToolError, match="browser_ask_user"):
        await login.risk(*login.code)


@needs_chromium
async def test_the_code_can_be_on_the_same_page_as_the_password(login, shop, monkeypatch):  # noqa: F811
    page = '<form action="/code" method="post"><input name="id" aria-label="아이디"><input name="pw" type="password" ' \
        'aria-label="비밀번호"><input name="code" autocomplete="one-time-code" aria-label="인증번호"><button>로그인</button></form>'
    before = test_browser_session.page_for
    monkeypatch.setattr(test_browser_session, "page_for", lambda m, path, form: page if path == "/all" else before(m, path, form))
    await login.call("browser_visit", url=f"{shop[0]}/all")
    steps = (login.fill("아이디", "username"), login.fill("비밀번호", "password"), login.fill("인증번호", "totp"), ("click", "로그인", {}))
    # 세 칸을 카드 하나에 적고 승인을 받는다.
    assert await login.risk(*steps) is RiskLevel.HIGH
    assert "환영합니다" in (await login.act(*steps))["text"] and login.site.sent == [FIRST]


@needs_chromium
async def test_the_card_saves_the_key_and_the_login_goes_on(login, shop):  # noqa: F811
    await login.vault.delete(login.item.id)
    running, card = await login.ask()
    assert card.action == "'아이디', '비밀번호' 칸에 넣고 '로그인' 을(를) 누릅니다"
    with pytest.raises(LoginError) as refused:
        await login.logins.save(card.id, values().model_copy(update={"totp": s.SecretStr("123456")}))
    assert refused.value.status == 422 and str(refused.value) == IS_A_CODE
    await login.logins.save(card.id, s.LoginValues(username="lee", password=PASSWORD, totp=SECRET, log_in=True))
    page = json.loads(await running)
    assert f"item_id: {page['item_id']}" in page["note"]
    # 저장한 로그인을 고치는 카드에는 코드도 넣는다고 적고, 새로 적지 않은 키는 그대로 둔다.
    await login.call("browser_visit", url=shop[0])
    running, card = await login.ask(item_id=page["item_id"])
    assert "인증 앱 코드도" in card.action
    await login.logins.save(card.id, s.LoginValues(password=PASSWORD, log_in=True))
    assert "묻지 말고" in json.loads(await running)["note"]


@needs_chromium
def test_the_key_and_the_code_stay_out_of_everything(deepseek, shop, clock, monkeypatch, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    received, before, plan = [], test_browser_session.page_for, {}

    def page_for(method, path, form):
        if (method, path) == ("POST", "/code"):
            received.append(form["code"][0])
            return f"<h1>환영합니다</h1><p>코드 {received[-1]}</p>"
        return f'<form action="/code" method="post">{ASK}</form>' if path == "/login" else before(method, path, form)

    class EnterCode:
        status_code = 200

        @property
        def content(self):
            return tool_reply("browser_act", json.dumps(plan, ensure_ascii=False)).content

    class SayWhatItSaw:
        """화면이 다시 보여 준 코드의 줄을 그대로 답에 옮긴다."""

        status_code = 200

        @property
        def content(self):
            seen = re.search(r"코드 [^\\\"]+", sent[-1]["messages"][-1]["content"])
            return text_reply(f"로그인했습니다. {seen[0]}").content

    monkeypatch.setattr(test_browser_session, "page_for", page_for)
    app, sent = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": shop[0]})),
            tool_reply("browser_ask_login", json.dumps({"steps": STEPS}, ensure_ascii=False)),
            EnterCode(),
            SayWhatItSaw(),
        ],
        vault_key=KEY,
    )
    runtime = app.app.state.runtime
    runtime.browser_reader._resolver, runtime.browser_reader._connect = public_resolver, connect_public_to_local
    with app.websocket_connect(**APP) as ws:
        accepted = chat(app, "시험 가게에 로그인해 줘")
        card = receive_until(ws, "vault.login.requested")[-1]["data"]["login"]

        # 볼트 항목의 id 는 저장할 때 정해진다. 모델이 화면의 note 를 보고 부르는 것처럼 채운다.
        add_record = runtime.store.add_vault_record

        async def remember(record):
            step = {"action": "fill_vault", "ref": 1, "name": "인증번호", "item_id": record.id, "item_label": record.label}
            plan.update(site="shop.example", steps=[{**step, "field": "totp"}, {"action": "click", "ref": 2, "name": "확인"}])
            await add_record(record)

        monkeypatch.setattr(runtime.store, "add_vault_record", remember)
        saved = app.post(f"{CARDS}/{card['id']}/save", json={**LOGIN, "log_in": True})
        assert saved.status_code == 200 and SECRET not in saved.text
    wait_for_task(app, accepted["task_id"], "completed")
    assert received == [FIRST] and app.get("/api/v1/approvals").json()["items"] == []
    stored = app.get("/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}).text
    outbox = app.get("/api/v1/devices/phone/notifications/outbox").text
    audit = str(app.portal.call(runtime.store.list_audit))
    assert "'field': 'totp'" in audit and f"로그인했습니다. 코드 {REDACTED}" in stored
    for text in (json.dumps(sent, ensure_ascii=False), stored, outbox, audit, caplog.text):
        assert SECRET not in text and FIRST not in text and PASSWORD not in text
