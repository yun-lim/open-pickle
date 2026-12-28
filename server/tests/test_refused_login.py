"""넘겨받은 화면의 Google 로그인: 가짜 거절 화면으로 확인한다. 실제 Google 에는 접속하지 않는다."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.main import TOOL_HISTORY_RECORD_MAX_CHARS
from app.tools import browser_handover, browser_login
from app.tools.browser_session import TYPED
from app.tools.refused_login import GoogleLogin
from app.tools.registry import ToolError, ToolUnsure

from . import test_browser_session
from .test_browser_handover import PHONE, phone, pytestmark, settled  # noqa: F401
from .test_browser_session import PASSWORD, add_login, login_steps, shop  # noqa: F401
from .test_save_login import FORM as LOGIN
from .test_save_login import desk  # noqa: F401

REFUSED = "/v3/signin/rejected?continue=https%3A%2F%2Fshop.example%2Fcb%3Fstate%3Dsecret-state"
CLOSE = '<button style="top:300px" onclick="window.close()">닫기</button>'
RETRY = """<button style="top:350px" onclick="location = '/ask'">다시 시도</button>"""
FORM = '<input name="id" aria-label="아이디" style="top:200px"><input type="password" style="top:250px">'
TITLED = PHONE + """<input aria-label="아이디" style="top:100px" oninput="document.title = '다시 확인: ' + this.value">"""


def google(path):
    """시험 서버의 포트로 여는 가짜 Google 주소."""
    return f"'https://accounts.google.com:' + location.port + '{path}'"


@pytest.fixture(autouse=True)
def pages(monkeypatch):
    def button(onclick):
        return f'{PHONE}{FORM}<button style="top:100px" onclick="{onclick}">Google로 계속하기</button>'

    found = {
        "/": button(f"location = {google(REFUSED)}"),
        "/popup": button(f"window.open({google('/o/oauth2/auth?client_id=1')})"),
        "/o/oauth2/auth?client_id=1": f"=> {REFUSED}",
        REFUSED: PHONE + CLOSE + RETRY + "<script>document.title = '로그인 - Google 계정'</script>",
        "/titled": TITLED,
        "/ko": "<h1>로그인할 수 없음</h1><p>브라우저 또는 앱이 안전하지 않을 수 있습니다.</p>",
        "/en": "<h1>Couldn’t sign you in</h1><p>This browser or app may not be secure.</p>",
        "/ask": "<h1>로그인</h1><input aria-label='이메일'>",
        "/card": f"{LOGIN}<button>Google로 계속하기</button>",
        "/plain": LOGIN,
    }
    monkeypatch.setattr(
        test_browser_session, "page_for", lambda method, path, form: found.get(path, "<h1>기타</h1>")
    )
    return found


async def stop(phone, handover, running):  # noqa: F811
    """그만두고, 모델이 들은 말을 돌려준다."""
    await phone.handovers.finish(handover.id, "canceled")
    with pytest.raises(ToolError) as told:
        await running
    return str(told.value)


async def test_the_way_that_is_refused_is_told_before_and_after(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    assert handover.note == (
        "'Google로 계속하기'는 Google이 막습니다. shop.example의 아이디와 비밀번호로 로그인해 주세요."
    )
    await phone.screen(handover)
    assert phone.announced == [handover]
    await phone.tap(handover, 100)
    await settled(lambda: phone.window.evaluate("document.title.startsWith('로그인')"))
    await phone.screen(handover)
    moved = phone.announced[-1]
    assert (moved.site, moved.status) == ("accounts.google.com", "waiting")
    assert "프로그램이 여는 브라우저의 로그인을 막습니다" in moved.note and "shop.example의 아이디와 비밀번호" in moved.note
    # 돌아온 로그인 화면에서도 까닭과 다른 길이 보인다.
    await phone.send(handover, type="back")
    await settled(lambda: phone.window.evaluate("location.hostname === 'shop.example'"))
    await phone.screen(handover)
    assert phone.announced[-1] == moved.model_copy(update={"site": "shop.example"})
    told = await stop(phone, handover, running)
    assert "멈춘 화면: shop.example, 페이지 제목 '가게'" in told and "앞서 Google 이 Google 로그인을 막았습니다" in told
    assert "이 화면에서 왜 멈췄는지는 모르니" in told and "쪽이 막은 것이 아닙니다" not in told
    assert "shop.example의 아이디와 비밀번호로 로그인하기" in told
    # 다음 말에 답할 때도 잘리지 않고 보인다.
    assert len(f"browser_ask_user: {told}") <= TOOL_HISTORY_RECORD_MAX_CHARS
    with pytest.raises(ToolError) as again:
        await phone.ask()
    assert str(again.value) == told


async def test_where_the_user_stopped_is_told_without_the_address(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await settled(lambda: phone.window.evaluate("document.title.startsWith('로그인')"))
    told = await stop(phone, handover, running)
    assert "멈춘 화면: accounts.google.com, 페이지 제목 '로그인 - Google 계정'" in told and "비밀번호 찾기" in told
    assert "shop.example 쪽이 막은 것이 아닙니다" in told and "짐작해" not in told
    for hidden in ("secret-state", "rejected", "https", "?"):
        assert hidden not in told


@pytest.mark.parametrize("end", ["done", "canceled"])
async def test_what_the_site_did_after_the_refusal_is_not_explained(phone, shop, pages, end):  # noqa: F811
    pages["/locked"] = "<script>document.title = '계정이 잠겼습니다'</script><h1>계정이 잠겼습니다</h1>"
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await settled(lambda: phone.window.evaluate("document.title.startsWith('로그인')"))
    await phone.screen(handover)
    await phone.window.goto(f"{shop[0]}/locked")
    if end == "canceled":
        told = await stop(phone, handover, running)
        assert "페이지 제목 '계정이 잠겼습니다'" in told and "이 화면에서 왜 멈췄는지는 모르니" in told
    else:
        await phone.handovers.finish(handover.id, "done")
        told = json.loads(await running)["handover"]
    assert "앞서 Google 이 Google 로그인을 막았습니다" in told
    assert "쪽이 막은 것이 아닙니다" not in told and "아이디와 비밀번호" not in told


async def test_saved_values_are_hidden_before_the_title_is_cut(phone, shop, pages):  # noqa: F811
    """제목이 잘리는 자리에 걸친 값의 앞부분도 모델에 가지 않고, 제목은 따옴표를 닫지 못한다."""
    item = await add_login(phone.vault)
    for before in (30, 50, 58):
        pages["/titled"] = f"""{PHONE}<input type="password" aria-label="비밀번호" style="top:100px"
          oninput="document.title = '가'.repeat({before}) + this.value + String.fromCharCode(39) + ' 뒤'">"""
        await phone.call("browser_visit", url=f"{shop[0]}/titled")
        await phone.act(login_steps(item, click=False)[1])
        running, handover = await phone.ask()
        told = await stop(phone, handover, running)
        phone.sessions._sessions["conv_test"].declined = None
        assert "가" * before in told and PASSWORD[:2] not in told and "' 뒤" not in told


@pytest.mark.parametrize("site", ["www.youtube.com", "www.google.co.kr", "mail.google.com", "www.blogger.com"])
async def test_sites_without_their_own_password_are_not_told_to_use_one(phone, shop, site):  # noqa: F811
    await phone.call("browser_visit", url=shop[0].replace("shop.example", site))
    running, handover = await phone.ask()
    assert f"{site}에는 여기서 로그인할 수 없습니다" in handover.note
    await phone.tap(handover, 100)
    await settled(lambda: phone.window.evaluate("document.title.startsWith('로그인')"))
    await phone.screen(handover)
    told = await stop(phone, handover, running)
    for text in (handover.note, phone.announced[-1].note, told):
        assert "Google 연결" in text and "비밀번호" not in text and "쪽이 막은 것이" not in text


@pytest.mark.parametrize("site", ["notgoogle.com", "google.com.evil.example", "myyoutube.com"])
def test_a_site_that_only_looks_like_google_has_its_own_password(site):
    assert f"{site}의 아이디와 비밀번호" in GoogleLogin(site=site, refused=True)._note()


async def test_a_refusal_in_a_closed_window_is_remembered(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/popup")
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await settled(lambda: phone.window.evaluate("document.title.startsWith('로그인')"))
    await phone.screen(handover)
    await phone.tap(handover, 300)
    await settled(lambda: phone.window.evaluate("location.pathname === '/popup'"))
    await phone.screen(handover)
    assert phone.announced[-1].site == "shop.example" and "비밀번호 찾기" in phone.announced[-1].note
    await phone.handovers.finish(handover.id, "done")
    done = json.loads(await running)["handover"]
    assert done.startswith(browser_handover.DONE) and "Google 이 Google 로그인을 막았습니다" in done


async def test_a_refusal_is_remembered_when_the_user_tries_google_again(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await settled(lambda: phone.window.evaluate("document.title.startsWith('로그인')"))
    await phone.screen(handover)
    await phone.tap(handover, 350)
    await settled(lambda: phone.window.evaluate("location.pathname === '/ask'"))
    assert "Google 이 Google 로그인을 막았습니다" in await stop(phone, handover, running)


@pytest.mark.parametrize("end", ["done", "canceled"])
async def test_the_login_card_and_the_screen_after_it_say_the_same(desk, shop, end):  # noqa: F811
    await desk.call("browser_visit", url=f"{shop[0]}/card")
    running, card = await desk.ask()
    assert card.note == "'Google로 계속하기'는 Google이 막습니다. shop.example의 아이디와 비밀번호로 로그인해 주세요."
    await desk.logins.finish(card.id, "direct")
    while not desk.handovers.waiting():
        await asyncio.sleep(0.02)
    (screen,) = desk.handovers.waiting()
    assert screen.note == card.note
    (session,) = desk.sessions._sessions.values()
    await session.page.evaluate(f"location = {google(REFUSED)}")
    await settled(lambda: session.page.evaluate("document.title.startsWith('로그인')"))
    await desk.handovers.screen(screen.id)
    await desk.handovers.finish(screen.id, end)
    if end == "done":
        told = json.loads(await running)["handover"]
        assert told.startswith(browser_login.CHOSE_DIRECT)
    else:
        with pytest.raises(ToolError, match="멈춘 화면: accounts.google.com") as stopped:
            await running
        told = str(stopped.value)
    assert "Google 이 Google 로그인을 막았습니다" in told and "shop.example의 아이디와 비밀번호" in told


async def test_a_login_card_warns_only_about_what_is_there(desk, shop):  # noqa: F811
    await desk.call("browser_visit", url=f"{shop[0]}/plain")
    running, card = await desk.ask()
    assert card.note == ""
    await desk.logins.finish(card.id, "canceled")
    with pytest.raises(ToolError):
        await running
    # 사이트가 비어 있으면 어디서나 맞는 말만 한다.
    running, card = await desk.ask("vault_ask_login")
    assert card.note == "'Google로 계속하기'는 Google이 막습니다. 그 사이트의 아이디와 비밀번호를 적어 주세요."
    await desk.logins.finish(card.id, "canceled")
    with pytest.raises(ToolError):
        await running


async def test_other_screens_only_say_where_the_user_stopped(phone, shop, monkeypatch):  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/titled")
    running, handover = await phone.ask()
    assert handover.note == ""
    await phone.tap(handover, 100)
    await phone.send(handover, type="text", text="kim-secret")
    told = await stop(phone, handover, running)
    assert f"멈춘 화면: shop.example, 페이지 제목 '다시 확인: {TYPED}'" in told and "짐작해 적지 마세요" in told
    assert "Google" not in told and "kim-secret" not in told
    monkeypatch.setattr(browser_handover, "WAIT_SECONDS", 0.5)
    phone.sessions._sessions["conv_test"].declined = None
    running, _ = await phone.ask()
    with pytest.raises(ToolUnsure, match="멈춘 화면: shop.example"):
        await running


@pytest.mark.parametrize(
    ("path", "refused"),
    [("/v3/signin/rejected", True), ("/signin/v2/deniedsigninrejected", True), ("/ko", True), ("/en", True), ("/ask", False)],
)
async def test_the_refusal_is_known_by_its_address_or_words(phone, shop, path, refused):  # noqa: F811
    await phone.call("browser_visit", url=shop[0].replace("shop.example", "accounts.google.com") + path)
    running, handover = await phone.ask()
    # 어느 사이트에서 왔는지 모르면 Google 계정에 로그인하려던 것일 수 있어 연결도 알린다.
    assert "Google 연결" in handover.note
    told = await stop(phone, handover, running)
    assert ("Google 이 Google 로그인을 막았습니다" in told) == refused
    assert ("짐작해 적지 마세요" in told) != refused


async def test_only_a_login_with_google_is_warned_about(phone, shop, pages):  # noqa: F811
    icon = "<svg width='20' height='20'></svg>"
    cases = {
        "ko": ("<button>Google로 계속하기</button>", True),
        "account": ("<a href='/x'><img alt='' src='/g.png'> Google 계정으로 로그인</a>", True),
        "gu": ("<div role='button'>구글로 시작하기</div>", True),
        "en": ("<form><button><span>Continue</span> <span>with Google</span></button></form>", True),
        "submit": ("<input type='submit' value='Sign in with Google'>", True),
        "address": (f"<a href='/users/auth/google_oauth2'>{icon}</a>", True),
        "icon": (f"<input type='password'><button aria-label='Google'>{icon}</button>", True),
        "hidden": ("<button style='display:none'>Google로 계속하기</button>", False),
        "article": ("<a href='/news'>구글 로그인이 안 될 때 확인해야 할 일곱 가지 방법과 자주 묻는 질문을 모두 모았습니다</a>", False),
        "footer": ("<a href='/x'>Google</a><a href='/login?next=google'>로그인</a><button>Google Play 에서 받기</button>", False),
        "plain": ("<input type='password'><button>로그인</button>", False),
    }
    pages.update({f"/{name}": html for name, (html, _) in cases.items()})
    warned = {}
    for name in cases:
        await phone.call("browser_visit", url=f"{shop[0]}/{name}")
        running, handover = await phone.ask()
        warned[name] = bool(handover.note)
        await phone.handovers.finish(handover.id, "done")
        await running
    assert warned == {name: expected for name, (_, expected) in cases.items()}
