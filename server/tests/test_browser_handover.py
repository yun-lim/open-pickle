"""브라우저 넘겨받기(browser_ask_user): 실제 Chromium 과 로컬 시험 사이트로 확인한다. 외부 인터넷은 쓰지 않는다."""
from __future__ import annotations

import asyncio
import contextlib
import io
import itertools
import json
import logging
import os
import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from app import schemas as s
from app.approvals import assess_risk
from app.main import _announce_handover
from app.schemas import RiskLevel
from app.store import InMemoryStore, utcnow
from app.tools import browser_handover, browser_session, browser_window
from app.tools.browser_handover import (
    BrowserHandovers,
    HandoverConflict,
    HandoverEnded,
    HandoverError,
    HandoverMoved,
    HandoverNotFound,
)
from app.tools.browser_session import (
    TYPED,
    BrowserSessions,
    browser_conversation_id,
    browser_task_id,
)
from app.tools.registry import ToolError, ToolUnsure, made_files
from app.vault import Vault

from . import test_browser_session
from .conftest import TOKEN
from .test_agent import chat, deepseek, receive_until, text_reply, tool_reply  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_session import KEY, Browser, make_reader, shop  # noqa: F401
from .test_runtime import wait_for_task

pytestmark = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)

USER_ID, PASSWORD = "kim-user", "S3cret-pw-값"
PHONE = '<meta name="viewport" content="width=device-width"><style>* { box-sizing: border-box } ' \
    "body { margin: 0; height: 2000px } input, button, a, [contenteditable] " \
    "{ position: absolute; left: 20px; width: 380px; height: 40px }</style>"
# 누를 곳은 아래 at() 으로 세로 위치만 고른다.
LOGIN = PHONE + """<form action="/login" method="post">
<input name="id" aria-label="아이디" style="top:100px"><input name="pw" type="password" style="top:200px">
<button style="top:300px">로그인</button></form>"""
PAY = PHONE + """<button style="top:100px" onclick="if (confirm('5,000원을 결제할까요?')) location = '/paid'">
결제하기</button><button style="top:200px" onclick="alert('카드를 확인하세요')">카드</button>"""
TOOLS = PHONE + """<div contenteditable style="top:100px"></div><textarea></textarea>
<form action="/find"><input name="q" style="top:200px"></form>
<a href="http://10.0.0.5/secret" style="top:300px">내부</a><a href="/wide" style="top:400px">넓은 화면</a>
<button style="top:500px" onclick="window.open('/popup')">새 창</button>
<input id="slide" type="range" min="0" max="100" value="0" style="top:600px">"""
# 확인 창의 "확인" 과 같은 자리에 있는 결제 버튼
BUY = PHONE + """<button style="top:500px" onclick="if (confirm('5,000원을 결제할까요?')) location = '/paid'">
결제하기</button>"""
FRAMED = PHONE + "<iframe src='/' style='border:0;width:420px;height:780px'></iframe>"
MOVES = PHONE + """<button style="top:100px" onclick="location.hostname = 'evil.example'">이벤트</button>"""
WIDE = """<body style="margin:0;width:1200px;height:3000px">
<button style="position:absolute;left:1000px;top:100px;width:150px;height:60px"
 onclick="document.title='오른쪽'">오른쪽 끝</button>"""

# 사용자가 넘겨받아 넣은 값이 마지막에 만진 칸이 아닌 곳에 남는 페이지. 칸의 이름만 보고는 가릴 수 없게 적는다.
GUIDE = "<p style='margin:0;height:100px;overflow:hidden'>" + "안내 글입니다. " * 20 + "</p>"


def boxes(count, size):
    """다 채우면 다음 칸으로 저절로 넘어가는 칸들"""
    cells = "".join(
        f'<input class="box" maxlength="{size}" aria-label="{n}번째 칸" style="position:static;width:50px">'
        for n in range(1, count + 1)
    )
    return f"""{PHONE}{GUIDE}<div>{cells}</div><script>
for (const box of document.querySelectorAll('.box')) box.addEventListener('input', () => {{
  if (box.value.length >= box.maxLength) box.nextElementSibling?.focus();
}});</script>"""


KEYPAD = PHONE + '<input id="k" readonly aria-label="누른 값" style="top:50px">' + "".join(
    f'<button style="top:{100 + n * 50}px" onclick="k.value += {n}">{n}</button>' for n in range(10)
)
ZIP = PHONE + """<button style="top:100px" onclick="opener.document.querySelector('input').value = '서울 비밀로 7'; window.close()">
여기</button>"""
ORDER = PHONE + """<input name="orderer" aria-label="주문자" style="top:100px"><input name="receiver" aria-label="받는 사람"
style="top:150px"><button style="top:200px" onclick="put(orderer.value)">주문자와 같음</button>
<button style="top:250px" onclick="window.open('/zip')">주소 찾기</button>
<button style="top:300px" onclick="again()">다시 그리기</button>
<button style="top:350px" onclick="location = '/check?' + encodeURIComponent(orderer.value)">다음</button>
<input type="checkbox" aria-label="선물" style="top:400px"><input type="radio" name="r" aria-label="문 앞" style="top:450px">
<select aria-label="고를 달" style="position:absolute;top:500px;left:20px"><option>01</option><option>02</option></select>
<script>const [orderer, receiver] = document.querySelectorAll('input'), put = text => { receiver.value = text; };
const again = () => { document.body.innerHTML = '<input id="r7" aria-label="다시 확인하세요" value="' + orderer.value + '">'; };
</script>"""
CHECK = """<input aria-label="보내는 분"><script>
document.querySelector('input').value = decodeURIComponent(location.search.slice(1));</script>"""
HIDDEN = "(채워져 있음, 값은 숨김)"
# 창의 크기가 바뀌면 새로 고치는 페이지
RELOADS = {
    "now": "onresize = () => location.reload()",
    "later": "let t; onresize = () => { clearTimeout(t); t = setTimeout(() => location.reload(), 300) }",
    "width": "const w = innerWidth; onresize = () => { if (innerWidth !== w) location.reload() }",
}


def sells(script, target=""):
    """주문을 받으면 폼의 응답으로 완료 화면을 주는 가게. 화면마다 script 가 돈다."""
    head = f"{PHONE}<script>{script}</script>"
    # 결제창은 빈 창을 먼저 열고 거기에 폼을 보내기도 한다.
    opens = "window.open('', 'blank')" if target == "blank" else ""
    form = f"""<form action="/done" method="post" target="{target}"><button style="top:100px" onclick="{opens}">확인</button></form>
<iframe name="pay" style="position:absolute;top:200px;width:100%"></iframe>"""
    done = """<h1>주문이 완료되었습니다</h1><button style="top:100px" onclick="location.reload()">새로 고침</button>
<form action="/done" method="post"><button style="top:200px">다시 주문</button></form>"""
    return lambda method, path, sent: head + (done if method == "POST" else form)


def page_for(method, path, form):
    if method == "POST" and path == "/login":
        return f"<h1>환영합니다 {form['id'][0]}</h1><p>입력: {form['pw'][0]}</p><a href='/{form['id'][0]}'>내 정보</a>"
    if path.startswith("/find"):
        return "<h1>찾기 결과</h1>"
    if path.startswith("/check?"):
        return CHECK
    pages = {
        "/code": boxes(6, 1),
        "/card": boxes(4, 4),
        "/keypad": KEYPAD,
        "/zip": ZIP,
        "/order": ORDER,
        "/": LOGIN,
        "/pay": PAY,
        "/buy": BUY,
        "/paid": "<h1>결제 완료</h1>",
        "/framed": FRAMED,
        "/moves": MOVES,
        "/tools": TOOLS,
        "/wide": WIDE,
        "/popup": "<h1>새 창입니다</h1>",
    }
    return pages.get(path, "<h1>기타</h1>")


@pytest.fixture(autouse=True)
def pages(monkeypatch):
    monkeypatch.setattr(test_browser_session, "page_for", page_for)


class Phone(Browser):
    """모델이 넘긴 화면을 사용자처럼 만진다."""

    def __init__(self, sessions, vault, handovers, announced):
        super().__init__(sessions, vault)
        self.tools |= {tool.spec.name: tool for tool in handovers.tools()}
        self.handovers, self.announced = handovers, announced
        # 마지막으로 받은 그림의 번호. 새 앱은 누를 때 보던 그림의 번호를 함께 보낸다.
        self.number, self.old_app = None, False

    async def ask(self, reason="로그인해 주세요"):
        """넘기고 기다리는 툴 실행과 넘긴 화면을 돌려준다."""
        seen = len(self.announced)
        running = asyncio.ensure_future(self.tools["browser_ask_user"].handler({"reason": reason}))
        while len(self.announced) == seen:
            await asyncio.sleep(0.02)
            if running.done():
                await running
        return running, self.announced[-1]

    async def send(self, handover, number=None, **action):
        kind = {"tap": s.BrowserTap, "drag": s.BrowserDrag, "text": s.BrowserText, "key": s.BrowserKey,
                "scroll": s.BrowserScroll, "back": s.BrowserBack}[action["type"]]
        await self.handovers.send(handover.id, kind(**action), None if self.old_app else number or self.number)

    async def screen(self, handover):
        image, _, _, self.number = await self.handovers.screen(handover.id)
        return image

    async def look(self, handover):
        """창에 답한 뒤 앱처럼 새 화면을 받고, 연달아 누른 것으로 치지 않을 때까지 기다린다."""
        await self.screen(handover)
        await asyncio.sleep(browser_handover.BEHIND_SECONDS)

    async def tap(self, handover, top, x=0.5, number=None):
        """세로 위치가 top 픽셀인 요소의 가운데."""
        await self.send(handover, number, type="tap", x=x, y=(top + 20) / 800)

    async def log_in(self, handover):
        await self.tap(handover, 100)
        await self.send(handover, type="text", text=USER_ID)
        await self.send(handover, type="key", key="Tab")
        # 한 글자씩 보내다 고쳐 써도 하나의 값으로 가린다.
        for part in ("S3cret", "-pw-값", "x"):
            await self.send(handover, type="text", text=part)
        await self.send(handover, type="key", key="Backspace")
        await self.send(handover, type="key", key="Enter")

    @property
    def window(self):
        return self.sessions._sessions["conv_test"].page


@pytest.fixture
async def phone(shop):  # noqa: F811
    vault = Vault(InMemoryStore(), bytes.fromhex(KEY))
    reader = make_reader()
    sessions = BrowserSessions(reader, vault)
    announced = []

    async def announce(handover, moved=False):
        announced.append(handover)

    browser_conversation_id.set("conv_test")
    browser_task_id.set("task_1")
    yield Phone(sessions, vault, BrowserHandovers(sessions, reader, announce), announced)
    await sessions.close()
    await reader.close()


async def settled(check):
    """이동 중에는 페이지를 읽지 못할 수 있으므로 될 때까지 다시 본다."""
    from playwright.async_api import Error as PlaywrightError

    async with asyncio.timeout(5):
        while True:
            with contextlib.suppress(PlaywrightError):
                if await check():
                    return
            await asyncio.sleep(0.05)


async def test_the_user_logs_in_and_the_model_goes_on(phone, shop, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    url, seen = shop
    await phone.call("browser_visit", url=url)
    running, handover = await phone.ask()
    assert (handover.site, handover.title, handover.status) == ("shop.example", "가게", "waiting")
    assert (handover.width, handover.height) == (420, 800)
    assert 590 < (handover.expires_at - handover.created_at).total_seconds() <= 600
    assert phone.handovers.waiting() == [handover]
    # 화면은 약속한 비율로, 글자가 또렷하게 두 배로 그린다.
    assert Image.open(io.BytesIO(await phone.screen(handover))).size == (840, 1600)
    # 넘긴 동안에는 모델이 이 화면을 읽거나 만질 수 없다.
    for name, arguments in (
        ("browser_look", {}),
        ("browser_visit", {"url": url}),
        ("browser_act", phone.arguments(("click", "로그인", {}))),
        ("browser_ask_user", {"reason": "또"}),
    ):
        with pytest.raises(ToolError, match="사용자가 지금"):
            await phone.tools[name].handler(arguments)
    with pytest.raises(ToolError, match="사용자가 지금"):
        await phone.risk(("click", "로그인", {}))

    await phone.log_in(handover)
    await settled(lambda: asyncio.sleep(0, "POST /login" in seen))
    assert not running.done()
    finished = await phone.handovers.finish(handover.id, "done")
    assert finished.status == "done" and phone.announced[-1] == finished
    result = await running
    phone.page = page = json.loads(result)
    assert "환영합니다" in page["text"] and "끝냈다고" in page["handover"]
    assert await phone.window.evaluate("[innerWidth, innerHeight, devicePixelRatio]") == [1280, 900, 1]
    # 사이트가 입력한 글을 다시 보여 줘도 모델이 받는 글, 링크, 로그에는 없다.
    assert TYPED in page["text"] and phone.handovers.waiting() == []
    for text in (result, caplog.text, str(phone.announced)):
        assert USER_ID not in text and PASSWORD not in text
    # 가린 채로도 같은 자리에서 이어서 할 수 있다.
    page = await phone.act(("click", "내 정보", {}))
    assert "기타" in page["text"] and USER_ID not in json.dumps(page)
    assert seen[-1] == f"GET /{USER_ID}"


async def test_finished_screens_stay_finished(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.handovers.finish(handover.id, "canceled")
    with pytest.raises(ToolError, match="하지 않겠다고") as refusal:
        await running
    assert not isinstance(refusal.value, ToolUnsure)
    assert (await phone.handovers.finish(handover.id, "canceled")).status == "canceled"
    with pytest.raises(HandoverConflict):
        await phone.handovers.finish(handover.id, "done")
    with pytest.raises(HandoverEnded):
        await phone.screen(handover)
    with pytest.raises(HandoverEnded):
        await phone.tap(handover, 100)
    with pytest.raises(HandoverNotFound):
        await phone.handovers.screen("hov_none")
    assert [h.status for h in phone.announced] == ["waiting", "canceled"]
    # 같은 답에서 또 묻지 않는다. 다음 요청에서는 다시 넘길 수 있다.
    with pytest.raises(ToolError, match="하지 않겠다고"):
        await phone.ask()
    assert len(phone.announced) == 2
    phone.sessions.release("task_1")
    browser_task_id.set("task_2")
    running, handover = await phone.ask()
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_a_screen_nobody_takes_expires(phone, shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(browser_handover, "WAIT_SECONDS", 0.5)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    # 사용자가 로그인이나 결제까지 하고 끝을 누르지 않았을 수 있다.
    with pytest.raises(ToolUnsure, match="안에 사용자가 끝내지 않아"):
        await running
    with pytest.raises(ToolUnsure, match="안에 사용자가 끝내지 않아"):
        await phone.ask()
    assert phone.announced[-1].status == "expired" and phone.handovers.waiting() == []
    with pytest.raises(HandoverConflict):
        await phone.handovers.finish(handover.id, "done")
    assert "로그인" in str((await phone.call("browser_look"))["elements"])


async def test_a_window_closed_after_the_user_finished_may_have_worked(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.window.close()
    await phone.handovers.finish(handover.id, "done")
    with pytest.raises(ToolUnsure, match="끝냈다고 했지만"):
        await running


async def test_a_stopped_run_closes_the_screen(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert phone.announced[-1].status == "canceled"
    assert "로그인" in str((await phone.call("browser_look"))["elements"])


async def test_a_lent_session_is_not_closed(phone, shop, monkeypatch):  # noqa: F811
    await phone.call("browser_visit", url=shop[0])
    monkeypatch.setattr(browser_session, "SESSION_IDLE_SECONDS", 0.5)
    phone.sessions._touch("conv_test", phone.sessions._sessions["conv_test"])
    running, handover = await phone.ask()
    await asyncio.sleep(1)
    monkeypatch.setattr(browser_session, "SESSION_IDLE_SECONDS", 60)
    for key in ("b", "c"):
        browser_conversation_id.set(key)
        await phone.call("browser_visit", url=shop[0])
    assert list(phone.sessions._sessions) == ["conv_test", "c"]
    other, _ = await phone.ask()
    browser_conversation_id.set("d")
    with pytest.raises(ToolError, match="다른 대화"):
        await phone.call("browser_visit", url=shop[0])
    other.cancel()
    await phone.screen(handover)
    await phone.handovers.finish(handover.id, "done")
    assert "로그인" in await running


async def test_the_user_answers_the_payment_dialog(phone, shop):  # noqa: F811
    url, seen = shop
    await phone.call("browser_visit", url=f"{url}/pay")
    running, handover = await phone.ask("결제하기를 눌러 주세요")
    page_screen = await phone.screen(handover)
    # alert 와 confirm 창은 페이지를 멈추므로 같은 자리에 그려 보여 준다.
    await phone.tap(handover, 200)
    alert = await phone.screen(handover)
    assert alert != page_screen and Image.open(io.BytesIO(alert)).size == (840, 1600)
    await asyncio.sleep(browser_handover.DIALOG_SECONDS)
    await phone.tap(handover, 100)  # 버튼 밖을 누르면 그대로다.
    assert await phone.screen(handover) == alert

    async def answer(x):
        # 앱처럼 앞 그림을 받은 뒤에 다음 그림을 요청한다.
        for _ in range(2):
            await phone.screen(handover)
        await asyncio.sleep(browser_handover.DIALOG_SECONDS)
        await phone.tap(handover, 500, x=x)
        # 답한 바로 뒤에 누른 것은 버리므로 조금 기다렸다가, 새 화면을 보고 나서 누른다.
        await asyncio.sleep(browser_handover.DIALOG_SECONDS)
        await phone.look(handover)

    await answer(0.2)
    # 연달아 누른 것은 보지 못한 창의 답이 되지 않는다.
    await phone.tap(handover, 100)
    await phone.tap(handover, 500, x=0.8)
    await phone.screen(handover)
    await phone.tap(handover, 500, x=0.8)
    await answer(0.2)
    assert await phone.window.evaluate("location.pathname") == "/pay" and "GET /paid" not in seen
    await phone.tap(handover, 100)
    await answer(0.8)
    await settled(lambda: asyncio.sleep(0, "GET /paid" in seen))
    await phone.handovers.finish(handover.id, "done")
    assert "결제 완료" in await running


async def test_a_dialog_is_answered_only_after_the_phone_has_it(phone, shop, monkeypatch):  # noqa: F811
    url, seen = shop
    reader = phone.handovers._reader
    draw = reader.draw

    async def slow_draw(*args, **kwargs):
        await asyncio.sleep(browser_handover.DIALOG_SECONDS + 0.2)
        return await draw(*args, **kwargs)

    monkeypatch.setattr(reader, "draw", slow_draw)
    await phone.call("browser_visit", url=f"{url}/buy")
    running, handover = await phone.ask("결제하기를 눌러 주세요")
    dialogs = phone.handovers._find(handover.id).dialogs

    async def tap_while_drawing():
        screen = asyncio.ensure_future(phone.screen(handover))
        await asyncio.sleep(0.1)
        await phone.tap(handover, 500, x=0.8)
        await screen

    # 화면이 늦어 같은 자리를 다시 눌러도, 그리는 동안과 그림이 가는 동안에는 답이 되지 않는다.
    await phone.tap(handover, 500, x=0.8)
    await tap_while_drawing()
    assert len(dialogs) == 1
    await asyncio.sleep(browser_handover.DIALOG_SECONDS)
    await phone.tap(handover, 500, x=0.8)
    assert len(dialogs) == 1
    # 다음 그림을 요청했으니 앞 그림은 폰에 닿았다. 그때부터 센다.
    await tap_while_drawing()
    assert len(dialogs) == 1 and "GET /paid" not in seen
    await phone.tap(handover, 500, x=0.8)
    await settled(lambda: asyncio.sleep(0, "GET /paid" in seen))
    await phone.handovers.finish(handover.id, "done")
    assert "결제 완료" in await running


async def test_a_dialog_left_open_does_not_block_the_model(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/pay")
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await phone.handovers.finish(handover.id, "done")
    assert "결제하기" in await running
    assert "GET /paid" not in shop[1]


async def test_scroll_drag_back_and_windows(phone, shop):  # noqa: F811
    url, seen = shop
    await phone.call("browser_visit", url=f"{url}/tools")
    running, handover = await phone.ask()
    first = phone.window
    await phone.send(handover, type="drag", x=0.07, y=620 / 800, to_x=0.9, to_y=620 / 800)
    assert int(await first.evaluate("document.querySelector('#slide').value")) > 80
    await phone.send(handover, type="scroll", dy=0.5)
    await settled(lambda: first.evaluate("scrollY === 400"))
    await phone.send(handover, type="scroll", dy=-1)
    await settled(lambda: first.evaluate("scrollY === 0"))
    # 폭이 고정된 페이지도 폰처럼 줄여 다 보이고, 보이는 자리를 누를 수 있다.
    await phone.tap(handover, 400)
    await settled(lambda: first.evaluate("location.pathname === '/wide'"))
    await phone.send(handover, type="tap", x=1075 / 1200, y=130 / (1200 * 800 / 420))
    await settled(lambda: first.evaluate("document.title === '오른쪽'"))
    await phone.send(handover, type="back")
    await settled(lambda: first.evaluate("location.pathname === '/tools'"))
    # 새 창이 뜨면 그 창을 보여 주고, 뒤로 가면 닫는다.
    await phone.tap(handover, 500)
    await settled(lambda: asyncio.sleep(0, phone.window is not first))
    await phone.window.wait_for_load_state()
    assert Image.open(io.BytesIO(await phone.screen(handover))).size == (840, 1600)
    await phone.send(handover, type="back")
    await settled(lambda: asyncio.sleep(0, phone.window is first))
    # 닫힌 창의 그림을 보고 누른 것은 남은 창에 전하지 않는다. 앱은 새 그림을 받고 누른다.
    with pytest.raises(HandoverMoved):
        await phone.tap(handover, 300)
    await phone.screen(handover)
    # 사용자가 눌러도 검사 프록시를 지나므로 내부 주소로는 나가지 못한다.
    await phone.tap(handover, 300)
    await settled(lambda: first.evaluate("!location.href.includes('/tools')"))
    await phone.handovers.finish(handover.id, "done")
    assert "기타" not in await running and "GET /secret" not in seen


@pytest.mark.parametrize("reload", RELOADS)
@pytest.mark.parametrize("target", ["", "_blank", "blank", "pay"])
async def test_an_order_is_sent_once_though_the_screen_changes_size(phone, shop, monkeypatch, reload, target):  # noqa: F811
    """완료 화면이 폰 크기로 바뀌거나 되돌아올 때 새로 고쳐도 같은 주문을 다시 보내지 않는다."""
    monkeypatch.setattr(test_browser_session, "page_for", sells("", target))
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    monkeypatch.setattr(test_browser_session, "page_for", sells(RELOADS[reload], target))
    running, handover = await phone.ask()
    first = phone.window
    await phone.tap(handover, 100)
    await settled(lambda: asyncio.sleep(0, "POST /done" in shop[1] and (phone.window is not first) == ("blank" in target)))
    await asyncio.sleep(0.5)
    await phone.screen(handover)
    await asyncio.sleep(0.5)
    await phone.handovers.finish(handover.id, "done")
    page = json.loads(await running)
    await asyncio.sleep(0.5)
    assert shop[1].count("POST /done") == 1
    assert ("완료" in page["text"]) is (target != "pay")
    assert await phone.window.evaluate("[innerWidth, innerHeight, devicePixelRatio]") == [1280, 900, 1]


async def test_an_order_the_model_sent_is_not_sent_again_by_handing_over(phone, shop, monkeypatch):  # noqa: F811
    """크기가 바뀌고 한참 뒤에 새로 고쳐도 같다."""
    slow = RELOADS["later"].replace("300", "4000")
    monkeypatch.setattr(test_browser_session, "page_for", sells(slow))
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    assert "완료" in (await phone.act(("click", "확인", {})))["text"]
    running, handover = await phone.ask()
    await phone.handovers.finish(handover.id, "done")
    assert "완료" in await running
    await asyncio.sleep(4.5)
    assert shop[1].count("POST /done") == 1


async def test_what_the_user_presses_is_sent(phone, shop, monkeypatch):  # noqa: F811
    """사용자가 새로 고침이나 주문을 다시 누르면 그만큼만 보낸다."""
    monkeypatch.setattr(test_browser_session, "page_for", sells(RELOADS["now"]))
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    await phone.act(("click", "확인", {}))
    running, handover = await phone.ask()
    for top, sent in (100, 2), (200, 3):
        # 폰 크기로 바뀌거나 폰 크기로 새로 열릴 때마다 스스로 새로 고치려 하므로, 그것부터 취소한다.
        await choose(phone, handover, sends=False)
        await phone.look(handover)
        # 막 뜬 화면에 떨어진 누르기는 치지 않으므로 화면을 본 뒤에 누른다.
        await asyncio.sleep(browser_window.SETTLED_SECONDS)
        await phone.tap(handover, top)
        await settled(lambda sent=sent: asyncio.sleep(0, shop[1].count("POST /done") == sent))
    await phone.handovers.finish(handover.id, "done")
    await running
    await asyncio.sleep(0.5)
    assert shop[1].count("POST /done") == 3


async def answered(phone, handover, x):
    """앱처럼 창의 그림을 받고 그다음 화면을 청한 뒤에 단추를 누른다."""
    for _ in range(2):
        await phone.screen(handover)
    await asyncio.sleep(browser_handover.DIALOG_SECONDS)
    await phone.tap(handover, 500, x=x)


async def choose(phone, handover, sends):
    """폼을 다시 보낼지 묻는 창에서 '취소' 나 '다시 보내기' 를 누른다."""
    dialogs = phone.handovers._find(handover.id).dialogs
    await settled(lambda: asyncio.sleep(0, len(dialogs) == 1))
    asked = dialogs[0]
    assert asked.message == browser_handover.SEND_AGAIN
    await answered(phone, handover, 0.75 if sends else 0.25)
    # 답한 창은 닫힌다. 스스로 되풀이해 새로 고치는 화면이면 벌써 다음 것을 묻고 있을 수 있다.
    assert all(dialog is not asked for dialog in dialogs)


def sold(script, *buttons):
    """주문의 완료 화면. 위에서부터 100 픽셀마다 누르면 그 스크립트를 하는 버튼이 있다."""
    tops = enumerate(buttons, 1)
    done = "".join(f'<button style="top:{n * 100}px" onclick="{press}">버튼</button>' for n, press in tops)
    return lambda method, path, sent: (
        f"{PHONE}<script>{script}</script><h1>처리 중</h1>{done}" if method == "POST" else sells("")(method, path, sent)
    )


async def order(phone, url):
    await phone.call("browser_visit", url=f"{url}/order")
    assert "처리 중" in (await phone.act(("click", "확인", {})))["text"]


@pytest.mark.parametrize(
    "touch",
    [
        {"type": "scroll", "dy": 0.3},
        {"type": "drag", "x": 0.5, "y": 0.8, "to_x": 0.5, "to_y": 0.5},
        {"type": "tap", "x": 0.5, "y": 0.8},
        {"type": "tap", "x": 0.5, "y": 120 / 800},
    ],
    ids=["scroll", "drag", "blank", "another button"],
)
async def test_looking_around_does_not_send_the_order_again(phone, shop, monkeypatch, touch):  # noqa: F811
    """크기가 바뀌고 한참 뒤에 새로 고치기 전에 화면을 둘러보거나 다른 버튼을 눌러도, 새로 고치려고 누른 것이 아니다."""
    slow = RELOADS["later"].replace("300", "4000")
    monkeypatch.setattr(test_browser_session, "page_for", sold(slow, "document.title = '눌림'"))
    await order(phone, shop[0])
    running, handover = await phone.ask()
    await phone.send(handover, **touch)
    await asyncio.sleep(5)
    assert shop[1].count("POST /done") == 1
    await phone.handovers.finish(handover.id, "done")
    # 옛 화면의 "처리 중" 을 보고 답하지 않게 한다.
    assert "주문 내역" in json.loads(await running)["not_reloaded"]
    assert "not_reloaded" in await phone.call("browser_look")
    assert "not_reloaded" not in await phone.call("browser_visit", url=f"{shop[0]}/order")


async def test_a_press_just_before_the_size_changes_is_not_a_reload(phone, shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(test_browser_session, "page_for", sold(RELOADS["now"], "document.title = '눌림'"))
    await order(phone, shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await phone.handovers.finish(handover.id, "done")
    assert "not_reloaded" in await running
    assert shop[1].count("POST /done") == 1


async def test_a_press_reloads_once_even_a_little_later(phone, shop, monkeypatch):  # noqa: F811
    """버튼이 0.7초 뒤에 새로 고쳐도 되고, 한 번 누른 것으로 두 번 새로 고치지는 못한다."""
    late, twice = "setTimeout(() => location.reload(), 700)", "location.reload(); setTimeout(() => location.reload(), 100)"
    answer = sold(RELOADS["width"], late, twice)

    def slowly(method, path, sent):
        if method == "POST" and shop[1].count("POST /done") == 3:
            time.sleep(1)
        return answer(method, path, sent)

    monkeypatch.setattr(test_browser_session, "page_for", slowly)
    await order(phone, shop[0])
    running, handover = await phone.ask()
    for top, sent, width in (100, 2, 430), (200, 3, 440):
        # 새로 고친 화면은 폰 크기로 열려, 처음처럼 크기가 바뀐 옛 화면으로 만든다.
        await phone.window.set_viewport_size({"width": width, "height": 800})
        await choose(phone, handover, sends=False)
        await phone.look(handover)
        await phone.tap(handover, top)
        await settled(lambda sent=sent: asyncio.sleep(0, shop[1].count("POST /done") == sent))
        await asyncio.sleep(1.5)
        assert shop[1].count("POST /done") == sent
    await phone.handovers.finish(handover.id, "done")
    await running


async def starts_reloading(window):
    """페이지가 스스로 새로 고치기 시작했다고 알린다. 진짜로 하면, 폼을 보내기 전에 다음 새로 고침이 오는지가 그때그때 다르다."""
    cdp, target = await window.watch(window.context.pages[-1])
    event = {"frameId": target["targetId"], "navigationType": "reload"}
    return lambda: cdp._impl_obj.emit("Page.frameStartedNavigating", event)


async def test_a_page_that_reloads_as_the_user_presses_sends_once(phone, shop, monkeypatch):  # noqa: F811
    """새로 고침 버튼을 누른 순간 페이지도 스스로 새로 고친다. 누른 것이 버려져 다시 묻지 않고, 두 번 보내지도 않는다."""
    pages = posted(lambda n: f"""<h1>{n}번째 화면</h1><button style="top:100px" onclick="location.reload()">새로 고침</button>""")
    monkeypatch.setattr(test_browser_session, "page_for", pages)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await reads(phone, "1번째 화면")
    await asyncio.sleep(browser_window.SETTLED_SECONDS)
    window = phone.sessions._sessions["conv_test"].window
    presses, reloads = window.presses, await starts_reloading(window)
    monkeypatch.setattr(window, "presses", lambda: (presses(), reloads()))
    await phone.tap(handover, 100)
    await reads(phone, "2번째 화면")
    await asyncio.sleep(1)
    assert shop[1].count("POST /done") == 2 and phone.handovers._find(handover.id).dialogs == []
    await phone.handovers.finish(handover.id, "done")
    await running


@pytest.mark.parametrize("button", [False, True], ids=["blank", "button"])
async def test_the_second_tap_of_a_double_tap_is_not_a_reload(phone, shop, monkeypatch, button):  # noqa: F811
    """주문을 두 번 누르면 둘째는 막 뜬 완료 화면에 떨어진다. 빈 자리여도, 버튼이 있어도 새로 고치려고 누른 것이 아니다."""
    monkeypatch.setattr(test_browser_session, "page_for", sold(RELOADS["later"], *["document.title = '눌림'"] * button))
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await settled(lambda: phone.window.evaluate("document.body.innerText.includes('처리 중')"))
    await phone.tap(handover, 100)
    await asyncio.sleep(1)
    assert shop[1].count("POST /done") == 1
    await phone.handovers.finish(handover.id, "done")
    await running


@pytest.mark.parametrize("by", ["app", "page", "forward"])
async def test_going_back_does_not_send_the_order_again(phone, shop, monkeypatch, by):  # noqa: F811
    """완료 화면에서 다른 화면으로 갔다가 돌아가도 사용자가 고르기 전에는 주문을 다시 보내지 않고, 취소하면 모델에 알린다."""
    url, seen = shop
    here = f"{PHONE}<h1>다음 화면</h1><button style='top:100px' onclick='history.go({1 if by == 'forward' else -1})'>이동</button>"
    pages = sold("", "location.href = '/next'")
    monkeypatch.setattr(
        test_browser_session, "page_for", lambda *request: here if request[1] == "/next" else pages(*request)
    )
    await order(phone, url)
    running, handover = await phone.ask()
    if by == "forward":
        # 완료 화면에서 뒤로 간 화면은 폼이 있던 첫 화면이다. 거기서 앞으로 간다.
        await phone.send(handover, type="back")
        await settled(lambda: phone.window.evaluate("location.pathname === '/order'"))
        await phone.window.evaluate("setTimeout(() => history.forward(), 0)")
    else:
        await phone.tap(handover, 100)
        await settled(lambda: phone.window.evaluate("document.body.innerText.includes('다음 화면')"))
        await (phone.send(handover, type="back") if by == "app" else phone.tap(handover, 100))
    await choose(phone, handover, sends=False)
    assert seen.count("POST /done") == 1
    await phone.screen(handover)
    await phone.handovers.finish(handover.id, "done")
    page = json.loads(await running)
    assert page["url"].endswith("/order" if by == "forward" else "/next") and "주문 내역" in page["not_resent"]
    assert "not_resent" not in await phone.call("browser_look")
    assert seen.count("POST /done") == 1


def posted(screen, first="보내기"):
    """폼을 보낼 때마다 screen(몇 번째인지) 을 보여 주는 사이트"""
    times = itertools.count(1)
    form = f'{PHONE}<form action="/done" method="post"><button style="top:100px">{first}</button></form>'
    return lambda method, path, sent: PHONE + screen(next(times)) if path == "/done" and method == "POST" else form


async def reads(phone, words):
    await settled(lambda: phone.window.evaluate("words => document.body.innerText.includes(words)", words))


@pytest.mark.parametrize("wait", [0, 300, 1000])
async def test_a_login_that_reloads_itself_goes_on_when_the_user_says_so(phone, shop, monkeypatch, wait):  # noqa: F811
    once = f"<h1>로그인하는 중</h1><script>setTimeout(() => location.reload(), {wait})</script>"
    monkeypatch.setattr(test_browser_session, "page_for", posted(lambda n: once if n == 1 else "<h1>로그인됨</h1>"))
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await choose(phone, handover, sends=True)
    await reads(phone, "로그인됨")
    await phone.handovers.finish(handover.id, "done")
    page = await running
    assert shop[1].count("POST /done") == 2 and "로그인됨" in page
    assert "not_reloaded" not in page and "not_resent" not in page


async def test_a_window_that_reloads_the_one_that_opened_it(phone, shop, monkeypatch):  # noqa: F811
    """주문서에서 연 로그인 창이 주문서를 새로 고치고 닫힌다."""
    sheet = "<h1>주문서 {}</h1><button style='top:100px' onclick=\"window.open('/in')\">로그인</button>"
    pages = posted(lambda n: sheet.format("로그인 전" if n == 1 else "로그인됨"))
    closes = "<script>setTimeout(() => { opener.location.reload(); close() }, 500)</script>"
    monkeypatch.setattr(
        test_browser_session, "page_for", lambda *request: closes if request[1] == "/in" else pages(*request)
    )
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await reads(phone, "로그인 전")
    await phone.tap(handover, 100)
    await choose(phone, handover, sends=True)
    await reads(phone, "주문서 로그인됨")
    await phone.handovers.finish(handover.id, "done")
    assert "주문서 로그인됨" in await running


@pytest.mark.parametrize("sends", [True, False], ids=["send", "cancel"])
async def test_a_paid_sheet_does_not_silently_keep_its_pay_button(phone, shop, monkeypatch, sends):  # noqa: F811
    """주문서 안에서 결제하고 조금 뒤에 새로 고친다. 그대로 두면 결제 버튼이 남아 한 번 더 누를 수 있다."""
    pay = "<h1>주문서</h1><button style='top:100px' onclick='setTimeout(() => location.reload(), 2500)'>결제</button>"
    monkeypatch.setattr(test_browser_session, "page_for", posted(lambda n: pay if n == 1 else "<h1>결제 완료</h1>"))
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await reads(phone, "주문서")
    await asyncio.sleep(browser_window.SETTLED_SECONDS)
    await phone.tap(handover, 100)
    await choose(phone, handover, sends)
    if sends:
        await reads(phone, "결제 완료")
    await phone.handovers.finish(handover.id, "done")
    page = json.loads(await running)
    assert shop[1].count("POST /done") == 1 + sends
    assert ("결제 완료" in page["text"], "not_reloaded" in page) == (sends, not sends)


async def test_going_back_to_the_sheet_after_a_refused_payment(phone, shop, monkeypatch):  # noqa: F811
    """결제하지 못한 까닭을 alert 로 알리고 폼으로 연 주문서로 돌아간다. 취소해도 뒤로를 누르면 또 묻는다."""
    sheet = '<h1>주문서</h1><form action="/refused" method="post"><button style="top:100px">결제</button></form>'
    refused = "<script>alert('배송지를 적어 주세요'); history.back()</script>"
    pages = posted(lambda n: sheet)
    monkeypatch.setattr(
        test_browser_session, "page_for", lambda *request: refused if request[1] == "/refused" else pages(*request)
    )
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    dialogs = phone.handovers._find(handover.id).dialogs
    await phone.tap(handover, 100)
    await reads(phone, "주문서")
    await phone.tap(handover, 100)
    await settled(lambda: asyncio.sleep(0, len(dialogs) == 1))
    assert dialogs[0].message == "배송지를 적어 주세요"
    for _ in range(2):
        await phone.screen(handover)
    await asyncio.sleep(browser_handover.DIALOG_SECONDS)
    await phone.tap(handover, 500)
    await choose(phone, handover, sends=False)
    assert shop[1].count("POST /done") == 1 and phone.window.url.endswith("/refused")
    await phone.send(handover, type="back")
    await choose(phone, handover, sends=True)
    await reads(phone, "주문서")
    assert shop[1].count("POST /done") == 2 and shop[1].count("POST /refused") == 1
    await phone.handovers.finish(handover.id, "done")
    assert "주문서" in await running


async def test_a_page_that_keeps_reloading_asks_again_only_after_a_press(phone, shop, monkeypatch):  # noqa: F811
    """창이 되풀이해서 화면을 가리면 사용자가 아무것도 할 수 없다."""
    keeps = "<h1>처리 중</h1><button style='top:100px'>확인</button><script>setInterval(() => location.reload(), 300)</script>"
    monkeypatch.setattr(test_browser_session, "page_for", posted(lambda n: keeps))
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    dialogs = phone.handovers._find(handover.id).dialogs
    await phone.tap(handover, 100)
    await settled(lambda: asyncio.sleep(0, bool(dialogs)))
    # 묻는 동안 또 새로 고치려 해도 창은 하나이고, 답은 그 뒤의 것에 쓰인다.
    await asyncio.sleep(1)
    while shop[1].count("POST /done") == 1:
        # 답한 것을 보내기 바로 전에 또 새로 고치면 보내지 않고 다시 묻기도 한다. 보낸 화면도 곧 다시 물으므로, 답한 바로 뒤에
        # 창이 없는지는 보지 않는다.
        await settled(lambda: asyncio.sleep(0, len(dialogs) == 1))
        await answered(phone, handover, 0.75)
        await settled(lambda: asyncio.sleep(0, bool(dialogs) or shop[1].count("POST /done") == 2))
    await choose(phone, handover, sends=False)
    await asyncio.sleep(1)
    for dy in 0.3, -0.3:
        await phone.send(handover, type="scroll", dy=dy)
    await asyncio.sleep(1)
    assert dialogs == [] and shop[1].count("POST /done") == 2
    await phone.look(handover)
    # 누른 바로 뒤의 새로 고침 하나는 누른 것으로 보아 보내고, 그다음 것부터 다시 묻는다. 누르기 바로 전에 시작한 것이 먼저
    # 물었으면 그 하나도 보내지 않는다. 어느 쪽이든 묻는 동안에는 보내지 않는다.
    await phone.tap(handover, 100)
    await settled(lambda: asyncio.sleep(0, bool(dialogs)))
    sent = shop[1].count("POST /done")
    assert sent in (2, 3)
    await asyncio.sleep(1)
    assert shop[1].count("POST /done") == sent and len(dialogs) == 1
    await phone.handovers.finish(handover.id, "done")
    assert "not_reloaded" in await running
    await asyncio.sleep(1)
    # 끝난 뒤에는 볼 사람이 없으므로 묻지 않고 끊는다.
    assert shop[1].count("POST /done") == sent and dialogs == []


@pytest.mark.parametrize("pressed", ["before it asks", "while it asks"])
@pytest.mark.parametrize("sends", [True, False], ids=["send", "cancel"])
async def test_a_press_around_the_question_does_not_send_before_the_answer(phone, shop, monkeypatch, pressed, sends):  # noqa: F811
    """스스로 되풀이해 새로 고치는 화면에서 버튼을 누르는 순간 묻는 창이 떴다. 그 누르기가 다음 새로 고침을 허락하면 안 된다."""
    waits = "<h1>처리 중</h1><button style='top:100px' onclick='document.title = 1'>확인</button>"
    monkeypatch.setattr(test_browser_session, "page_for", posted(lambda n: waits))
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    state, window = phone.handovers._find(handover.id), phone.sessions._sessions["conv_test"].window
    await phone.tap(handover, 100)
    await reads(phone, "처리 중")
    await asyncio.sleep(browser_window.SETTLED_SECONDS)
    reload = "setTimeout(() => location.reload())"
    if pressed == "before it asks":
        asks, stopped, tapped = window.sends_again, asyncio.Event(), asyncio.Event()

        async def after_the_tap(leaves):
            stopped.set()
            await tapped.wait()
            return await asks(leaves)

        monkeypatch.setattr(window, "sends_again", after_the_tap)
        await phone.window.evaluate(reload)
        await stopped.wait()
        await phone.tap(handover, 100)
        tapped.set()
        await settled(lambda: asyncio.sleep(0, bool(state.dialogs)))
    else:
        at = phone.handovers._at

        async def asked_meanwhile(page, x, y):
            found = await at(page, x, y)
            await page.evaluate(reload)
            await settled(lambda: asyncio.sleep(0, bool(state.dialogs)))
            return found

        monkeypatch.setattr(phone.handovers, "_at", asked_meanwhile)
        await phone.tap(handover, 100)
    # 창이 떠 있으면 누르기는 기다리지 않고 답한다.
    await settled(lambda: phone.window.evaluate("document.title === '1'"))
    for _ in range(2):
        await phone.window.evaluate(reload)
        await asyncio.sleep(0.3)
        assert shop[1].count("POST /done") == 1 and len(state.dialogs) == 1
    await choose(phone, handover, sends=sends)
    if sends:
        await settled(lambda: asyncio.sleep(0, shop[1].count("POST /done") == 2))
        await reads(phone, "처리 중")
    await phone.window.evaluate(reload)
    await asyncio.sleep(0.5)
    assert shop[1].count("POST /done") == 1 + sends and len(state.dialogs) == sends
    await phone.handovers.finish(handover.id, "done")
    await running


@pytest.mark.parametrize(
    ("target", "leaves"),
    [
        ("", "location = '/next'"),
        ("pay", "location = '/next'"),
        ("pay", "frameElement.remove()"),
        ("_blank", "window.close()"),
    ],
    ids=["page", "frame", "removed frame", "closed window"],
)
async def test_the_question_closes_with_the_page_it_is_about(phone, shop, monkeypatch, target, leaves):  # noqa: F811
    """묻던 화면이 없어졌는데 창이 남으면, 새 화면에서 누른 것이 창에 떨어져 버려진다."""
    pays = """<button style="top:500px" onclick="document.title = '눌림'">결제하기</button>"""
    form = f"""{pays}<form action="/done" method="post" target="{target}"><button style="top:100px">보내기</button></form>
<iframe name="pay" style="position:absolute;top:200px"></iframe>"""
    screens = {"/done": "<h1>처리 중</h1>", "/next": pays}
    monkeypatch.setattr(test_browser_session, "page_for", lambda method, path, sent: PHONE + screens.get(path, form))
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    state = phone.handovers._find(handover.id)

    def asks(script):
        return phone.window.context.pages[-1].frames[-1].evaluate(script)

    await phone.tap(handover, 100)
    await settled(lambda: asks("document.body.innerText.includes('처리 중')"))
    await asks("setTimeout(() => location.reload())")
    await settled(lambda: asyncio.sleep(0, bool(state.dialogs)))
    for _ in range(2):
        await phone.screen(handover)
    await asyncio.sleep(browser_handover.DIALOG_SECONDS)
    await asks(f"setTimeout(() => {{ {leaves} }})")
    await settled(lambda: asyncio.sleep(0, state.dialogs == []))
    # 창의 단추를 누르려던 것은 새 화면의 결제 버튼을 누르지 않는다.
    await phone.tap(handover, 500)
    await settled(lambda: phone.window.evaluate("document.title !== '눌림'"))
    await phone.look(handover)
    await phone.tap(handover, 500)
    await settled(lambda: phone.window.evaluate("document.title === '눌림'"))
    assert shop[1].count("POST /done") == 1
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_a_new_window_does_not_send_its_order_again_by_itself(phone, shop, monkeypatch):  # noqa: F811
    """누르면 열리는 새 창이 주문을 받고 스스로 새로 고친다. 그 창을 연 누르기가 새로 고침까지 허락하지 않는다."""
    form = """<form action="/done" method="post" target="_blank"><button style="top:100px">주문</button></form>"""
    done = "<h1>주문 완료</h1><script>setTimeout(() => location.reload(), 300)</script>"
    monkeypatch.setattr(
        test_browser_session, "page_for", lambda method, path, sent: PHONE + (done if method == "POST" else form)
    )
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await choose(phone, handover, sends=False)
    await asyncio.sleep(1)
    assert shop[1].count("POST /done") == 1
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_a_page_that_opened_while_a_form_was_stopped_is_not_asked_about(phone, shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(test_browser_session, "page_for", posted(lambda n: "<h1>처리 중</h1>", "새 화면"))
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await reads(phone, "처리 중")
    cdp, _ = await phone.sessions._sessions["conv_test"].window.watch(phone.window)
    send, opened = cdp.send, asyncio.Event()

    async def opens_meanwhile(method, params=None):
        answer = await send(method, params)
        if method == "Fetch.failRequest":
            await phone.window.evaluate("setTimeout(() => { location = '/next' })")
            await reads(phone, "새 화면")
            opened.set()
        return answer

    monkeypatch.setattr(cdp, "send", opens_meanwhile)
    await phone.window.evaluate("setTimeout(() => location.reload())")
    await opened.wait()
    await asyncio.sleep(0.2)
    assert phone.handovers._find(handover.id).dialogs == []
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_a_press_for_a_question_that_just_closed_is_not_given_to_the_page(phone, shop, monkeypatch):  # noqa: F811
    """창에 누른 것을 다루는 사이 묻던 화면이 새 화면으로 바뀌었다."""
    pays = """<button style="top:500px" onclick="document.title = '눌림'">결제하기</button>"""
    first = """<form action="/done" method="post"><button style="top:100px">보내기</button></form>"""
    screens = {"/done": "<h1>처리 중</h1>", "/next": pays}
    monkeypatch.setattr(test_browser_session, "page_for", lambda method, path, sent: PHONE + screens.get(path, first))
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    state, window = phone.handovers._find(handover.id), phone.sessions._sessions["conv_test"].window
    await phone.tap(handover, 100)
    await reads(phone, "처리 중")
    await phone.window.evaluate("setTimeout(() => location.reload())")
    await settled(lambda: asyncio.sleep(0, bool(state.dialogs)))
    signs = window.sign_in

    async def opens_meanwhile(host):
        await phone.window.evaluate("setTimeout(() => { location = '/next' })")
        await settled(lambda: asyncio.sleep(0, state.dialogs == []))
        await reads(phone, "결제하기")
        await signs(host)

    monkeypatch.setattr(window, "sign_in", opens_meanwhile)
    await phone.tap(handover, 500)
    monkeypatch.setattr(window, "sign_in", signs)
    await asyncio.sleep(0.2)
    assert await phone.window.evaluate("document.title") != "눌림"
    await phone.handovers.finish(handover.id, "done")
    await running


@pytest.mark.parametrize("when", ["before ours", "with ours"])
async def test_a_page_that_reloads_as_the_user_agrees_sends_once(phone, shop, monkeypatch, when):  # noqa: F811
    """다시 보내겠다고 답한 순간 페이지도 스스로 새로 고친다. 또 묻지 않고, 두 번 보내지도 않는다."""
    monkeypatch.setattr(test_browser_session, "page_for", posted(lambda n: f"<h1>{n}번째 화면</h1>"))
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    dialogs = phone.handovers._find(handover.id).dialogs
    await phone.tap(handover, 100)
    await reads(phone, "1번째 화면")
    await phone.window.evaluate("setTimeout(() => location.reload())")
    window = phone.sessions._sessions["conv_test"].window
    cdp, _ = await window.watch(phone.window)
    send, reloads = cdp.send, await starts_reloading(window)

    async def page_reloads_too(method, params=None):
        if method == "Page.createIsolatedWorld" and when == "before ours":
            world = await send(method, params)
            await phone.window.evaluate("setTimeout(() => location.reload())")
            await settled(lambda: asyncio.sleep(0, shop[1].count("POST /done") == 2))
            return world
        if method == "Runtime.evaluate" and when == "with ours":
            reloads()
        return await send(method, params)

    monkeypatch.setattr(cdp, "send", page_reloads_too)
    await choose(phone, handover, sends=True)
    await reads(phone, "2번째 화면")
    await asyncio.sleep(1)
    assert shop[1].count("POST /done") == 2 and dialogs == []
    await phone.handovers.finish(handover.id, "done")
    await running


@pytest.mark.parametrize("sends", [True, False], ids=["send", "cancel"])
async def test_the_user_may_think_before_answering(phone, shop, monkeypatch, sends):  # noqa: F811
    """입력 하나를 기다리는 시간보다 늦게 답해도 된다. 돌아간 화면이 비서가 연 화면이 된다."""
    monkeypatch.setattr(browser_handover, "ACTION_SECONDS", 2)
    pages = sold("", "location.href = '/next'")
    monkeypatch.setattr(
        test_browser_session, "page_for",
        lambda *request: f"{PHONE}<h1>다음 화면</h1>" if request[1] == "/next" else pages(*request),
    )
    await order(phone, shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await reads(phone, "다음 화면")
    opened = phone.sessions._sessions["conv_test"].window.opened
    await phone.send(handover, type="back")
    await asyncio.sleep(2.5)
    await choose(phone, handover, sends)
    await reads(phone, "처리 중" if sends else "다음 화면")
    window = phone.sessions._sessions["conv_test"].window
    await settled(lambda: asyncio.sleep(0, window.opened.endswith("/done") if sends else window.opened == opened))
    await phone.handovers.finish(handover.id, "done")
    assert ("not_resent" in await running) is not sends
    assert shop[1].count("POST /done") == 1 + sends


@pytest.mark.parametrize("sends", [True, False], ids=["send", "cancel"])
async def test_an_answer_for_a_page_that_moved_on_sends_nothing(phone, shop, monkeypatch, sends):  # noqa: F811
    """묻는 사이 페이지가 스스로 다음 폼을 보냈다. 그 폼까지 다시 보내지 않는다."""
    moves = """<h1>처리 중</h1><form action="/next" method="post"></form>
<script>setTimeout(() => location.reload(), 300); setTimeout(() => document.forms[0].submit(), 900)</script>"""
    pages = posted(lambda n: moves)
    monkeypatch.setattr(
        test_browser_session, "page_for", lambda *request: "<h1>주문 내역</h1>" if request[1] == "/next" else pages(*request)
    )
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await reads(phone, "주문 내역")
    # 묻던 화면이 없어지면 창도 닫힌다. 그때 창의 단추를 누른 것은 아무것도 하지 않는다.
    await settled(lambda: asyncio.sleep(0, phone.handovers._find(handover.id).dialogs == []))
    await phone.tap(handover, 500, x=0.75 if sends else 0.25)
    await asyncio.sleep(0.5)
    await reads(phone, "주문 내역")
    await phone.handovers.finish(handover.id, "done")
    assert "not_reloaded" not in await running
    assert shop[1].count("POST /done") == shop[1].count("POST /next") == 1


@pytest.mark.parametrize("then", ["tap", "drag", "enter", "text"])
@pytest.mark.parametrize("answer", ["send", "cancel", "alert"])
async def test_what_follows_an_answer_does_not_press_what_was_behind_it(phone, shop, monkeypatch, answer, then):  # noqa: F811
    """창이 닫히면 그 자리에 커서까지 있는 결제 버튼이 있다. 단추를 두세 번 누르거나 이어서 엔터를 눌러도 결제하지 않는다."""
    pays = """<h1>주문서</h1><button style="top:500px" autofocus onclick="fetch('/paid', {method: 'POST'})">결제</button>"""
    asks = "alert('쿠폰을 받았습니다')" if answer == "alert" else "location.reload()"
    pages = posted(lambda n: pays + f"<script>setTimeout(() => {asks}, 300)</script>" * (n == 1))
    monkeypatch.setattr(test_browser_session, "page_for", pages)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    dialogs, x = phone.handovers._find(handover.id).dialogs, 0.25 if answer == "cancel" else 0.75
    await phone.tap(handover, 100)
    await settled(lambda: asyncio.sleep(0, len(dialogs) == 1))
    for _ in range(2):
        await phone.screen(handover)
    await asyncio.sleep(browser_handover.DIALOG_SECONDS)
    await phone.tap(handover, 500, x)
    assert dialogs == []
    for _ in range(3):
        if then == "tap":
            await phone.tap(handover, 500, x)
        elif then == "drag":
            await phone.send(handover, type="drag", x=x, y=0.65, to_x=x + 0.05, to_y=0.65)
        else:
            what = {"type": "key", "key": "Enter"} if then == "enter" else {"type": "text", "text": " "}
            # 앱이 이어서 보낼 것까지 버리게 못 했다고 답한다.
            with pytest.raises(browser_handover.HandoverError):
                await phone.send(handover, **what)
        await asyncio.sleep(0.15)
    await reads(phone, "주문서")
    await phone.look(handover)
    assert "POST /paid" not in shop[1] and shop[1].count("POST /done") == 1 + (answer == "send")
    await phone.tap(handover, 500, x)
    await settled(lambda: asyncio.sleep(0, shop[1].count("POST /paid") == 1))
    await phone.handovers.finish(handover.id, "done")
    await running


class App:
    """앱의 순서대로 누른다. 화면을 계속 받고, 앞서 보낸 입력이 모두 담긴 화면이 보일 때만 누른 것을 보낸다. trip 은 오가는 시간이다."""

    def __init__(self, phone, handover, trip):  # noqa: F811
        self.phone, self.handover, self.trip = phone, handover, trip
        self.sent = self.settled = 0
        # 보이는 화면을 청할 때까지 끝난 입력의 수
        self.shown, self.number = -1, None
        self.refresh = asyncio.Event()
        self.sending = []

    async def watch(self):
        while True:
            settled_before = self.settled
            await asyncio.sleep(self.trip / 2)
            await self.phone.screen(self.handover)
            number = self.phone.number
            await asyncio.sleep(self.trip / 2)
            self.shown, self.number = settled_before, number
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.refresh.wait(), 1)
            self.refresh.clear()

    def tap(self, top, x):
        if self.shown == self.sent:
            self.sent += 1
            self.sending.append(asyncio.ensure_future(self._send(top, x, self.number)))

    async def _send(self, top, x, number):
        await asyncio.sleep(self.trip / 2)
        with contextlib.suppress(HandoverMoved):
            await self.phone.tap(self.handover, top, x, number)
        await asyncio.sleep(self.trip / 2)
        self.settled += 1
        self.refresh.set()


@contextlib.asynccontextmanager
async def asked_over_a_pay_button(phone, shop, monkeypatch, trip):  # noqa: F811
    """'취소' 자리에 결제 버튼이 있는 화면을 다시 보낼지 묻는 창이 앱에 보인다."""
    pays = '<h1>주문서</h1><form action="/paid" method="post"><button style="top:500px">결제하기</button></form>'
    pages = posted(lambda n: pays + "<script>setTimeout(() => location.reload(), 300)</script>" * (n == 1))
    monkeypatch.setattr(test_browser_session, "page_for", pages)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    state, app = phone.handovers._find(handover.id), App(phone, handover, trip)
    await phone.tap(handover, 100)
    await settled(lambda: asyncio.sleep(0, len(state.dialogs) == 1))
    watching = asyncio.ensure_future(app.watch())
    await settled(lambda: asyncio.sleep(0, state.dialog_seen_at is not None))
    await asyncio.sleep(browser_handover.DIALOG_SECONDS)
    yield app
    assert state.dialogs == []
    watching.cancel()
    await asyncio.gather(*app.sending)
    await phone.handovers.finish(handover.id, "done")
    await running


@pytest.mark.parametrize(("trip", "gap", "times"), [(0.1, 0.4, 3), (0.35, 0.5, 3), (0.25, 0.5, 6)])
async def test_pressing_cancel_again_and_again_does_not_pay(phone, shop, monkeypatch, trip, gap, times):  # noqa: F811
    """취소를 여러 번 누르면 뒤의 것은 창 뒤의 결제 버튼에 떨어진다. 앱은 새 화면이 올 때까지 보내지 않아 띄엄띄엄 온다."""
    async with asked_over_a_pay_button(phone, shop, monkeypatch, trip) as app:
        for _ in range(times):
            app.tap(500, x=0.25)
            await asyncio.sleep(gap)
        await asyncio.sleep(trip)
        assert "POST /paid" not in shop[1]
        # 화면을 보고 나서 누르면 결제된다.
        await asyncio.sleep(trip + browser_handover.BEHIND_SECONDS)
        app.tap(500, x=0.25)
        await settled(lambda: asyncio.sleep(0, shop[1].count("POST /paid") == 1))


async def test_a_screen_that_comes_late_after_an_answer_is_not_pressed_at_once(phone, shop):  # noqa: F811
    """답한 뒤 새 화면이 늦게 왔다. 답한 때부터 세면 그 화면을 보자마자 누른 것이 결제 버튼에 떨어진다."""
    await phone.call("browser_visit", url=f"{shop[0]}/buy")
    running, handover = await phone.ask()
    dialogs = phone.handovers._find(handover.id).dialogs
    await phone.tap(handover, 500)
    await answered(phone, handover, 0.25)
    await asyncio.sleep(browser_handover.BEHIND_SECONDS)
    await phone.screen(handover)
    await phone.tap(handover, 500)
    assert dialogs == []
    await phone.look(handover)
    await phone.tap(handover, 500)
    assert len(dialogs) == 1
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_the_app_is_told_how_long_a_press_is_ignored(phone, shop, monkeypatch):  # noqa: F811
    """그동안 앱이 '잠시 뒤 눌러 주세요'를 보인다. 그 시간이 지난 뒤에 누르면 한 번에 눌린다."""
    asks = "if (confirm('하나')) confirm('둘')"
    monkeypatch.setattr(test_browser_session, "page_for", lambda *_: f"""{PHONE}<button style="top:500px" onclick="{asks}">확인</button>""")
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    dialogs, full = phone.handovers._find(handover.id).dialogs, browser_handover.BEHIND_SECONDS * 1000
    monkeypatch.setattr(browser_handover, "DIALOG_SECONDS", 1)

    async def wait_ms():
        return (await phone.handovers.screen(handover.id))[2]

    assert await wait_ms() == 0
    await phone.tap(handover, 500)
    for message in "하나", "둘":
        await settled(lambda message=message: asyncio.sleep(0, [d.message for d in dialogs] == [message]))
        # 창의 그림을 받은 앱이 다음 화면을 청해야 세기 시작한다. 앞의 창에 막 답했어도 이 창의 시간만 센다.
        assert await wait_ms() == 1000
        left = await wait_ms()
        assert 0 < left <= 1000
        await phone.tap(handover, 500, x=0.75)
        assert [d.message for d in dialogs] == [message]
        await asyncio.sleep(left / 1000)
        assert await wait_ms() == 0
        await phone.tap(handover, 500, x=0.75)
    assert full - 200 < await wait_ms() <= full
    await asyncio.sleep(0.5)
    assert 0 < await wait_ms() <= full - 500
    # 그동안 누른 것은 버리고 다시 센다.
    await phone.tap(handover, 500)
    assert dialogs == []
    left = await wait_ms()
    assert full - 200 < left <= full
    await asyncio.sleep(left / 1000)
    await phone.tap(handover, 500)
    assert len(dialogs) == 1
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_a_dialog_after_another_is_answered_too(phone, shop, monkeypatch):  # noqa: F811
    """창에 답하자마자 다음 창이 뜬다. 창 뒤의 화면이 아니므로 새 창의 답은 버리지 않는다."""
    asks = "if (confirm('하나') && confirm('둘')) document.title = '끝'"
    monkeypatch.setattr(test_browser_session, "page_for", lambda *_: f"""{PHONE}<button style="top:100px" onclick="{asks}">확인</button>""")
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    dialogs = phone.handovers._find(handover.id).dialogs
    await phone.tap(handover, 100)
    for message in "하나", "둘":
        await settled(lambda message=message: asyncio.sleep(0, [d.message for d in dialogs] == [message]))
        await answered(phone, handover, 0.75)
    await settled(lambda: phone.window.evaluate("document.title === '끝'"))
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_pressing_slowly_after_an_answer_is_not_ignored_for_long(phone, shop, monkeypatch):  # noqa: F811
    """버릴 때마다 다시 세기만 하면, 눌리지 않아 1초마다 다시 누르는 사용자는 아무것도 누르지 못한다."""
    async with asked_over_a_pay_button(phone, shop, monkeypatch, 0.25) as app:
        for _ in range(7):
            app.tap(500, x=0.25)
            await asyncio.sleep(1)
        assert shop[1].count("POST /paid") == 1


@pytest.mark.parametrize("twice", [False, True], ids=["one", "same twice"])
async def test_going_back_two_steps_sends_the_form_that_was_stopped(phone, shop, monkeypatch, twice):  # noqa: F811
    """주소 하나로 주문서와 결제를 넘기는 가게. 주문서로 돌아가겠다고 했는데 결제를 다시 보내면 안 된다."""
    steps = []

    def step(name, following):
        return f"""<form action="/order.do" method="post"><input type="hidden" name="step" value="{following}">
<h1>{name}</h1><button style="top:100px">다음</button></form>"""

    def one_address(method, path, sent):
        if method == "GET":
            return PHONE + (step("장바구니", "sheet") if path != "/history" else "<h1>주문 내역</h1><button style='top:100px' onclick='history.go(-2)'>주문서로</button>")
        steps.append(sent["step"][0])
        if steps[-1] == "sheet" and not (twice and steps == ["sheet"]):
            return PHONE + step("주문서", "pay")
        if steps[-1] == "sheet":
            return PHONE + step("주문서", "sheet")
        return f"{PHONE}<h1>결제 완료</h1><button style='top:100px' onclick=\"location = '/history'\">내역</button>"

    monkeypatch.setattr(test_browser_session, "page_for", one_address)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    for words in ("주문서", "주문서", "결제 완료", "주문 내역") if twice else ("주문서", "결제 완료", "주문 내역"):
        done = len(steps)
        await phone.tap(handover, 100)
        await settled(lambda: asyncio.sleep(0, len(steps) > done or words == "주문 내역"))
        await reads(phone, words)
        await asyncio.sleep(0.2)
    before = list(steps)
    await phone.tap(handover, 100)
    await choose(phone, handover, sends=True)
    await settled(lambda: asyncio.sleep(0, len(steps) > len(before)))
    await asyncio.sleep(0.5)
    assert steps == [*before, "sheet"]
    # 같은 내용으로 연 화면이 둘이어도 가려던 데로 간다.
    assert await phone.window.evaluate("navigation.currentEntry.index") == 1 + twice
    await phone.handovers.finish(handover.id, "done")
    assert "not_resent" not in await running


async def test_an_answer_does_not_send_another_form(phone, shop, monkeypatch):  # noqa: F811
    """주문서로 돌아가겠다고 답한 순간에 페이지가 스스로 결제 화면으로 돌아가도, 그 답으로 결제를 보내지 않는다."""
    steps = []

    def three_steps(method, path, sent):
        if method == "POST":
            steps.append(path)
        if path == "/history":
            return PHONE + "<h1>주문 내역</h1><button style='top:100px' onclick='history.go(-2)'>주문서로</button>"
        if path == "/pay":
            return PHONE + "<h1>결제 완료</h1><button style='top:100px' onclick=\"location = '/history'\">내역</button>"
        name, to = ("주문서", "/pay") if path == "/sheet" else ("장바구니", "/sheet")
        return f'{PHONE}<h1>{name}</h1><form action="{to}" method="post"><button style="top:100px">다음</button></form>'

    monkeypatch.setattr(test_browser_session, "page_for", three_steps)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    for words in ("주문서", "결제 완료", "주문 내역"):
        await phone.tap(handover, 100)
        await reads(phone, words)
        await asyncio.sleep(0.2)
    cdp, _ = await phone.handovers._find(handover.id).session.window.watch(phone.window)
    send, moved = cdp.send, asyncio.Event()

    async def page_moves_first(method, params=None):
        if method != "Page.navigateToHistoryEntry":
            return await send(method, params)
        await phone.window.evaluate("history.go(-1)")
        moved.set()

    monkeypatch.setattr(cdp, "send", page_moves_first)
    await phone.tap(handover, 100)
    await choose(phone, handover, sends=True)
    await moved.wait()
    await asyncio.sleep(0.5)
    assert steps == ["/sheet", "/pay"]
    await phone.handovers.finish(handover.id, "done")
    await running


async def finish_first(phone, handover, running, answered):
    """보낸 폼의 응답이 오기 전에 끝낸다. 응답은 answered 를 켜면 온다."""
    await phone.handovers.finish(handover.id, "done")
    await asyncio.sleep(0.3)
    answered.set()
    return await running


@pytest.mark.parametrize("asked", [False, True], ids=["pressed", "asked"])
async def test_nothing_is_sent_again_after_the_window_is_given_back(phone, shop, monkeypatch, asked):  # noqa: F811
    """주문을 누르자마자 끝내면 스스로 새로 고치는 화면이 끝낸 뒤에 열린다. 볼 사람이 없는데 주문을 되풀이하면 안 된다."""
    answered = threading.Event()

    def waits(n):
        if n == 1 + asked:
            answered.wait(20)
        return "<h1>결제 대기</h1><script>setTimeout(() => location.reload(), 300)</script>"

    monkeypatch.setattr(test_browser_session, "page_for", posted(waits))
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    if asked:
        await choose(phone, handover, sends=True)
    await settled(lambda: asyncio.sleep(0, shop[1].count("POST /done") == 1 + asked))
    await finish_first(phone, handover, running, answered)
    await reads(phone, "결제 대기")
    await asyncio.sleep(2)
    assert shop[1].count("POST /done") == 1 + asked
    assert "주문 내역" in (await phone.call("browser_look"))["not_reloaded"]


@pytest.mark.parametrize("known", [True, False], ids=["seen", "with a file"])
async def test_a_page_opened_after_the_window_is_given_back_does_not_reload_itself(phone, shop, monkeypatch, known):  # noqa: F811
    """결제사가 돌려받은 창에서 완료 화면으로 넘긴다. 크기가 바뀐 적이 없어도 그 화면이 스스로 결제를 되풀이하면 안 된다."""
    if not known:
        # 폰의 파일을 붙인 폼은 보내는 내용을 볼 수 없다.
        monkeypatch.setattr(browser_window, "_form", lambda request: None)
    form = '<form action="{}" method="post"><button style="top:100px">{}</button></form>'
    waits = "<h1>결제 대기</h1><script>setInterval(() => location.reload(), 300)</script>"

    def page(method, path, sent):
        if method == "POST":
            return PHONE + (waits if path == "/paid" else form.format("/paid", "승인 중"))
        return PHONE + form.format("/done", "보내기")

    monkeypatch.setattr(test_browser_session, "page_for", page)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await reads(phone, "승인 중")
    await phone.handovers.finish(handover.id, "done")
    await running
    await phone.window.evaluate("document.forms[0].submit()")
    await reads(phone, "결제 대기")
    await asyncio.sleep(2)
    assert shop[1].count("POST /paid") == 1
    assert "주문 내역" in (await phone.call("browser_look"))["not_reloaded"]


@pytest.mark.parametrize(("through", "enctype"), [
    ("", ""), ("/wait", ""), ("", "multipart/form-data"),
], ids=["at once", "through another page", "in parts"])
async def test_a_script_does_not_send_the_same_form_after_the_window_is_given_back(phone, shop, monkeypatch, through, enctype):  # noqa: F811
    """새로 고치지 않고 같은 폼을 스크립트로 다시 보내는 화면도 같다. 누르면 보내고, 다른 폼은 누르지 않아도 보낸다."""
    answered = threading.Event()

    def form(to, script="", name=""):
        return f"""{PHONE}<form action="{to}" method="post" enctype="{enctype}"><input type="hidden" name="item" value="컵">
<button style="top:100px">{name or '보내기'}</button></form><script>{script}</script>"""

    submits = "setTimeout(() => document.forms[0].submit(), 300)"

    def page(method, path, sent):
        if path == "/done" and method == "POST":
            answered.wait(20)
            return form("/done", f"location = '{through}'" if through else submits, "다시 주문")
        if path == "/approved":
            return form("/paid", submits)
        return form("/done", submits, "다시 주문") if path == "/wait" else form("/done")

    monkeypatch.setattr(test_browser_session, "page_for", page)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await settled(lambda: asyncio.sleep(0, "POST /done" in shop[1]))
    await finish_first(phone, handover, running, answered)
    await reads(phone, "다시 주문")
    await asyncio.sleep(2)
    assert shop[1].count("POST /done") == 1
    assert "주문 내역" in (await phone.call("browser_look"))["not_reloaded"]
    # 비서가 막 열린 화면을 곧바로 눌러도 누른 것이다.
    monkeypatch.setattr(browser_window, "SETTLED_SECONDS", 60)
    await phone.act(("click", "다시 주문", {}))
    await settled(lambda: asyncio.sleep(0, shop[1].count("POST /done") == 2))
    await phone.call("browser_visit", url=f"{shop[0]}/approved")
    await settled(lambda: asyncio.sleep(0, "POST /paid" in shop[1]))


@pytest.mark.parametrize("saw", [False, True], ids=["only logged in", "saw one"])
async def test_pages_that_check_the_login_with_a_form_open_after_the_window_is_given_back(phone, shop, monkeypatch, saw):  # noqa: F811
    """열 때마다 스크립트가 같은 폼을 보내 로그인을 확인하는 사이트. 비서가 새로 연 화면이 보내는 것은 되풀이가 아니다."""
    asked = []

    def page(method, path, sent):
        if path == "/check":
            return PHONE + f"""<h1>{asked[-1]} 내용</h1><a href="/bills">청구서</a>
<button style="top:100px" onclick="location = '/my'">내 주문</button>"""
        if path in ("/my", "/bills"):
            asked.append(path)
            return """<p>로그인 확인 중</p><form action="/check" method="post"><input type="hidden" name="site" value="shop">
</form><script>document.forms[0].submit()</script>"""
        if path == "/login":
            return PHONE + """<h1>로그인됨</h1><button style="top:100px" onclick="location = '/my'">내 주문</button>"""
        return PHONE + '<form action="/login" method="post"><button style="top:100px">로그인</button></form>'

    monkeypatch.setattr(test_browser_session, "page_for", page)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await reads(phone, "로그인됨")
    if saw:
        await phone.tap(handover, 100)
        await reads(phone, "/my 내용")
    await phone.handovers.finish(handover.id, "done")
    await running
    for path in ("/my", "/bills", "/my"):
        await phone.call("browser_visit", url=shop[0] + path)
        await reads(phone, f"{path} 내용")
        assert "not_reloaded" not in await phone.call("browser_look")
    await phone.act(("click", "청구서", {}))
    await reads(phone, "/bills 내용")
    await phone.call("browser_look")
    await phone.act(("click", "내 주문", {}))
    await reads(phone, "/my 내용")
    assert "not_reloaded" not in await phone.call("browser_look")
    # 한 번 보낸 뒤에는 그 화면이 되풀이하는 것이다.
    count = shop[1].count("POST /check")
    await phone.window.evaluate("""document.body.innerHTML += '<form action="/check" method="post"><input name="site" value="shop">';
document.forms[0].submit()""")
    await asyncio.sleep(0.5)
    assert shop[1].count("POST /check") == count and "not_reloaded" in await phone.call("browser_look")


@pytest.mark.parametrize("does", ["opens a file", "presses a button"])
async def test_the_screen_the_user_left_does_not_send_again_though_the_model_goes_on(phone, shop, monkeypatch, does):  # noqa: F811
    """비서가 주소를 열거나 버튼을 눌렀어도 화면이 그대로면, 되풀이하던 옛 화면이 주문을 다시 보내지 못한다."""
    monkeypatch.setattr(browser_window, "RELOAD_SECONDS", 0.3)
    phone.sessions._store = InMemoryStore()
    made_files.set([])

    def receipt(handler):
        handler.send_response(200)
        handler.send_header("Content-Disposition", "attachment; filename=receipt.csv")
        handler.end_headers()
        handler.wfile.write(b"1,100")

    def page(method, path, sent):
        if path == "/receipt":
            return receipt
        if method == "POST" or path == "/wait":
            return PHONE + """<h1>결제 대기</h1><form action="/done" method="post"></form>
<button style="top:300px" onclick="document.title = '눌림'">안내 닫기</button>"""
        return PHONE + '<form action="/done" method="post"><button style="top:100px">보내기</button></form>'

    monkeypatch.setattr(test_browser_session, "page_for", page)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await reads(phone, "결제 대기")
    await phone.handovers.finish(handover.id, "done")
    await running
    if does == "opens a file":
        assert "receipt.csv" in (await phone.call("browser_visit", url=f"{shop[0]}/receipt"))["downloads"][0]
    else:
        await phone.call("browser_look")
        assert (await phone.act(("click", "안내 닫기", {})))["title"] == "눌림"
    await asyncio.sleep(0.5)
    await phone.window.evaluate("document.forms[0].submit()")
    await asyncio.sleep(1)
    assert shop[1].count("POST /done") == 1
    assert "주문 내역" in (await phone.call("browser_look"))["not_reloaded"]
    # 옛 화면이 스스로 옮겨 간 곳도 비서가 연 것이 아니다.
    await phone.window.evaluate("location = '/wait'")
    await phone.window.wait_for_url("**/wait")
    await phone.window.evaluate("document.forms[0].submit()")
    await asyncio.sleep(1)
    assert shop[1].count("POST /done") == 1


async def test_an_order_in_a_new_window_is_not_sent_again_by_the_page_that_opened_it(phone, shop, monkeypatch):  # noqa: F811
    """돌려받아 비서가 연 화면을 다시 넘겼다. 사용자가 새 창에서 보낸 주문을 그 화면이 되풀이하지 못한다."""
    form = '<form action="/done" method="post"><button style="top:{}px">보내기</button></form>'

    def page(method, path, sent):
        if method == "POST":
            return PHONE + "<h1>주문 완료</h1>"
        opens = """<button style="top:100px" onclick="window.open('/sheet')">주문서</button>""" if path == "/" else ""
        return PHONE + opens + form.format(300 if opens else 100)

    monkeypatch.setattr(test_browser_session, "page_for", page)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.handovers.finish(handover.id, "done")
    await running
    await phone.call("browser_visit", url=shop[0])
    opener = phone.window
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await settled(lambda: phone.window.evaluate("location.pathname === '/sheet' && document.readyState === 'complete'"))
    await phone.tap(handover, 100)
    await reads(phone, "주문 완료")
    await phone.handovers.finish(handover.id, "done")
    await running
    await opener.evaluate("document.forms[0].submit()")
    await asyncio.sleep(1)
    assert shop[1].count("POST /done") == 1


async def test_the_question_says_what_may_happen(phone, shop, monkeypatch):  # noqa: F811
    reader, drawn = phone.handovers._reader, []
    draw = reader.draw

    async def keep(html, **size):
        drawn.append(html)
        return await draw(html, **size)

    monkeypatch.setattr(reader, "draw", keep)
    monkeypatch.setattr(test_browser_session, "page_for", sold(RELOADS["now"]))
    await order(phone, shop[0])
    running, handover = await phone.ask()
    await choose(phone, handover, sends=False)
    assert "<b>취소</b><b>다시 보내기</b>" in drawn[-1]
    assert "한 번 더 들어갈 수 있습니다" in drawn[-1] and "주문 내역" in drawn[-1]
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_the_model_cannot_send_the_order_again_by_going_back(phone, shop, monkeypatch):  # noqa: F811
    """로그인하지 않은 창에서 비서가 페이지의 뒤로 버튼을 눌러도 같다."""
    here = "<h1>다음 화면</h1><button onclick='history.back()'>이전</button>"
    pages = sold("", "location.href = '/next'")
    monkeypatch.setattr(
        test_browser_session, "page_for", lambda *request: here if request[1] == "/next" else pages(*request)
    )
    await order(phone, shop[0])
    await phone.act(("click", "버튼", {}))
    page = await phone.act(("click", "이전", {}))
    assert page["url"].endswith("/next") and "주문 내역" in page["not_resent"]
    assert shop[1].count("POST /done") == 1


async def test_other_reloads_go_on(phone, shop, monkeypatch):  # noqa: F811
    """크기가 바뀌지 않았는데 스스로 새로 고치는 결제 대기 화면과, 보낸 것이 없는 화면은 그대로 둔다."""
    wait = "if (!sessionStorage.n) { sessionStorage.n = 1; setTimeout(() => location.reload(), 200) }"
    monkeypatch.setattr(test_browser_session, "page_for", lambda *request: sells(wait if request[0] == "POST" else "")(*request))
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    await phone.act(("click", "확인", {}))
    await settled(lambda: asyncio.sleep(0, shop[1].count("POST /done") == 2))
    monkeypatch.setattr(test_browser_session, "page_for", sells(RELOADS["width"]))
    await phone.call("browser_visit", url=f"{shop[0]}/wide")
    running, handover = await phone.ask()
    await settled(lambda: asyncio.sleep(0, shop[1].count("GET /wide") == 2))
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_what_the_user_wrote_stays_out_of_ordinary_fields_too(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/tools")
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await phone.send(handover, type="text", text="비밀 메모 내용")
    await phone.handovers.finish(handover.id, "done")
    result = await running
    assert "비밀 메모" in await phone.window.inner_text("body")
    assert "비밀 메모" not in result and TYPED in result
    running, handover = await phone.ask()
    await phone.tap(handover, 200)
    await phone.send(handover, type="text", text="비밀 검색어")
    await phone.send(handover, type="key", key="Enter")
    await settled(lambda: phone.window.evaluate("location.pathname === '/find'"))
    await phone.handovers.finish(handover.id, "done")
    page = json.loads(await running)
    assert page["url"].endswith(f"/find?q={TYPED}")


@pytest.mark.parametrize(("path", "text", "count"), [("/code", "482913", 6), ("/card", "4111222233334444", 4)])
async def test_a_value_split_over_fields_is_not_listed(phone, shop, path, text, count):  # noqa: F811
    await phone.call("browser_visit", url=shop[0] + path)
    running, handover = await phone.ask()
    await phone.send(handover, type="tap", x=30 / 420, y=120 / 800)
    await phone.send(handover, type="text", text=text)
    written = "[...document.querySelectorAll('.box')].map(box => box.value).join('')"
    assert await phone.window.evaluate(written) == text
    await phone.handovers.finish(handover.id, "done")
    page = json.loads(await running)
    assert page["elements"] == [f"[{n}] field '{n}번째 칸' {HIDDEN}" for n in range(1, count + 1)]


async def test_a_value_pressed_on_a_keypad_is_not_listed(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/keypad")
    running, handover = await phone.ask()
    for digit in "482913":
        await phone.tap(handover, 100 + int(digit) * 50)
    assert await phone.window.evaluate("k.value") == "482913"
    await phone.handovers.finish(handover.id, "done")
    assert json.loads(await running)["elements"][0].startswith(f"[1] field '누른 값' {HIDDEN}")


async def test_an_address_picked_in_another_window_is_not_listed(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    running, handover = await phone.ask()
    first = phone.window
    await phone.tap(handover, 250)
    await settled(lambda: asyncio.sleep(0, phone.window is not first))
    await phone.window.wait_for_load_state()
    await phone.tap(handover, 100)
    await settled(lambda: asyncio.sleep(0, phone.window is first))
    await phone.handovers.finish(handover.id, "done")
    result = await running
    assert f"field '주문자' {HIDDEN}" in result and "비밀로" not in result


async def test_a_button_that_closes_its_window_is_not_an_error(phone, shop, monkeypatch):  # noqa: F811
    """주소 찾기나 결제 창은 누르는 순간 닫히기도 한다. 손을 떼기 전에 닫혀도 누른 것이다."""
    monkeypatch.setattr("tests.test_browser_handover.ZIP", ZIP.replace("onclick", "onmousedown"))
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    running, handover = await phone.ask()
    first = phone.window
    await phone.tap(handover, 250)
    await settled(lambda: asyncio.sleep(0, phone.window is not first))
    popup = phone.window
    await popup.wait_for_load_state()

    async def click(x, y):
        await popup.mouse.move(x, y)
        await popup.mouse.down()
        await settled(lambda: asyncio.sleep(0, popup.is_closed()))
        await popup.mouse.up()

    monkeypatch.setattr(popup.mouse, "click", click)
    await phone.tap(handover, 100)
    assert await first.input_value("[name=orderer]") == "서울 비밀로 7"
    assert phone.window is first
    await phone.handovers.finish(handover.id, "done")
    await running


@pytest.mark.parametrize("closes_at", [3, 6])
async def test_a_key_after_the_code_closes_its_window_goes_nowhere(phone, shop, monkeypatch, closes_at):  # noqa: F811
    """인증번호 창이 글을 쓰는 중이나 다 쓴 뒤에 닫혀도, 이어서 보낸 엔터가 남은 창의 버튼을 누르지 않는다."""
    code = f"""{PHONE}<input style="top:100px" oninput="if (value.length === {closes_at}) window.close()">"""
    monkeypatch.setattr("tests.test_browser_handover.ZIP", code)
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    running, handover = await phone.ask()
    first = phone.window
    await phone.tap(handover, 250)
    await settled(lambda: asyncio.sleep(0, phone.window is not first))
    await phone.window.wait_for_load_state()
    await phone.tap(handover, 100)
    with contextlib.suppress(HandoverError):
        await phone.send(handover, type="text", text="482913")
        await settled(lambda: asyncio.sleep(0, phone.window is first))
        await phone.send(handover, type="key", key="Enter")
    await settled(lambda: asyncio.sleep(0, phone.window is first))
    await asyncio.sleep(0.3)
    assert first.context.pages == [first]
    # 화면을 보고 다시 누르면 된다.
    await phone.tap(handover, 100)
    await phone.send(handover, type="text", text="김")
    assert await first.input_value("[name=orderer]") == "김"
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_text_after_the_code_closes_its_window_is_hidden_by_itself(phone, shop, monkeypatch):  # noqa: F811
    """인증번호 창이 닫혀 거절된 뒤에 쓴 글은 인증번호에 붙지 않고 그 글대로 가려진다."""
    code = PHONE + """<input style="top:100px" oninput="if (value.length === 6) {
        opener.document.querySelector('.box').focus(); window.close(); }">"""
    main = boxes(4, 1) + """<button style="top:300px" onclick="window.open('/zip')">인증</button><p id="said"></p><script>
document.addEventListener('input', () => { said.textContent =
    '보안번호 ' + [...document.querySelectorAll('.box')].map(box => box.value).join('') + ' 확인'; });</script>"""
    monkeypatch.setattr("tests.test_browser_handover.ZIP", code)
    monkeypatch.setattr("tests.test_browser_handover.ORDER", main)
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    running, handover = await phone.ask()
    first = phone.window
    await phone.tap(handover, 300)
    await settled(lambda: asyncio.sleep(0, phone.window is not first))
    await phone.window.wait_for_load_state()
    await phone.tap(handover, 100)
    with contextlib.suppress(HandoverError):
        await phone.send(handover, type="text", text="482913")
    await settled(lambda: asyncio.sleep(0, phone.window is first))
    with pytest.raises(HandoverError):
        await phone.send(handover, type="key", key="Enter")
    for digit in "7391":
        await phone.send(handover, type="text", text=digit)
    assert await first.inner_text("#said") == "보안번호 7391 확인"
    await phone.handovers.finish(handover.id, "done")
    answer = str(await running)
    assert "보안번호" in answer and "7391" not in answer


async def test_a_value_the_page_copied_is_not_listed(phone, shop):  # noqa: F811
    """비서가 적은 칸이어도 페이지가 사용자의 값으로 덮어쓰거나, 다시 그리거나, 다음 페이지에 옮겨 적으면 숨긴다."""
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await phone.send(handover, type="text", text="이서연")
    await phone.handovers.finish(handover.id, "done")
    phone.page = json.loads(await running)
    page = await phone.act(("fill", "받는 사람", {"text": "홍길동"}))
    assert page["elements"][:2] == [f"[1] field '주문자' {HIDDEN}", "[2] field '받는 사람' 값 '홍길동'"]
    page = await phone.act(("click", "주문자와 같음", {}))
    assert page["elements"][1] == f"[2] field '받는 사람' {HIDDEN}"
    page = await phone.act(("click", "다시 그리기", {}))
    assert page["elements"] == [f"[1] field '다시 확인하세요' {HIDDEN}"]
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    await phone.window.evaluate("orderer.value = '이서연'")
    page = await phone.act(("click", "다음", {}))
    assert page["elements"] == [f"[1] field '보내는 분' {HIDDEN}"]


async def test_what_the_user_picked_is_not_listed(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    running, handover = await phone.ask()
    await phone.tap(handover, 400)
    await phone.tap(handover, 450)
    # 넘긴 화면에서는 select 목록이 펼쳐지지 않아 사용자가 키보드로 고른 것처럼 바꾼다.
    await phone.window.evaluate("document.querySelector('select').value = '02'")
    await phone.handovers.finish(handover.id, "done")
    phone.page = page = json.loads(await running)
    listed = "\n".join(page["elements"])
    assert "toggle '선물' (켜졌는지는 숨김)" in listed and "toggle '문 앞' (켜졌는지는 숨김)" in listed
    assert f"select '고를 달' 선택지: 01, 02 {HIDDEN}" in listed
    page = await phone.act(("uncheck", "선물", {}), ("select", "고를 달", {"text": "01"}))
    listed = "\n".join(page["elements"])
    assert "toggle '선물' (꺼짐)" in listed and "선택지: 01, 02 값 '01'" in listed


@pytest.mark.parametrize("path", ["/", "/framed"])
async def test_a_short_value_the_user_wrote_is_not_listed(phone, shop, path):  # noqa: F811
    await phone.call("browser_visit", url=shop[0] + path)
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await phone.send(handover, type="text", text="kim")
    await phone.handovers.finish(handover.id, "done")
    result = await running
    assert "아이디" in result and "(채워져 있음, 값은 숨김)" in result and "kim" not in result


@pytest.mark.parametrize("path", ["/", "/framed"])
async def test_a_corrected_value_is_hidden_as_it_was_sent(phone, shop, path):  # noqa: F811
    url, seen = shop
    await phone.call("browser_visit", url=url + path)
    running, handover = await phone.ask()
    for top, text in ((100, "kim-user2"), (200, "S3cret-pwX")):
        await phone.tap(handover, top)
        await phone.send(handover, type="text", text=text)
    # 칸을 다시 눌러 마지막 글자만 고친다.
    for top, text in ((100, "1"), (200, "Y")):
        await phone.tap(handover, top)
        await phone.send(handover, type="key", key="Backspace")
        await phone.send(handover, type="text", text=text)
    await phone.tap(handover, 300)
    await settled(lambda: asyncio.sleep(0, "POST /login" in seen))
    await phone.handovers.finish(handover.id, "done")
    result = await running
    assert TYPED in result
    assert "kim-user1" not in result and "S3cret-pwY" not in result


@pytest.fixture
def held(monkeypatch):
    """그림을 그리기 시작하면 답하는 주소(/held…)와, 켜야 답하는 주소(/slow). 나머지는 other(path) 가 정한다."""
    from playwright.async_api import CDPSession

    draws, send = threading.Event(), CDPSession.send
    held = SimpleNamespace(draws=draws, slow=threading.Event(), other=lambda path: "")

    async def sent(cdp, method, params=None):
        if method == "Page.captureScreenshot":
            draws.set()
        return await send(cdp, method, params)

    def page(method, path, form):
        def answer(handler):
            (held.slow if path == "/slow" else draws).wait(20)
            body = held.other(path).encode()
            handler.send_response(200)
            handler.send_header("Content-Type", "text/html; charset=utf-8")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)

        return answer if path.startswith(("/held", "/slow")) else held.other(path)

    monkeypatch.setattr(CDPSession, "send", sent)
    monkeypatch.setattr(test_browser_session, "page_for", page)
    yield held
    draws.set()
    held.slow.set()


@pytest.mark.parametrize("moves", ["link", "closes"])
async def test_the_screen_comes_while_the_page_moves_on(phone, shop, held, moves):  # noqa: F811
    """앱은 누르자마자 화면을 청한다. 그리는 사이 새 페이지가 열리거나 결제창이 닫혀도 오류 대신 바뀐 화면을 받고,

    그다음에 누른 것도 보이는 단추에 닿는다.
    """
    presses = {
        "/": "window.open('/sheet')" if moves == "closes" else "location = '/held/1'",
        "/sheet": "fetch('/held').then(() => { opener.location = '/'; window.close() })",
    }
    held.other = lambda path: f"""{PHONE}<button style="top:100px"
onclick="{presses.get(path, "location = '/held/' + Date.now()")}">다음</button>"""
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    for _ in range(8):
        before, asked = phone.window.url, len(shop[1])
        held.draws.clear()
        await phone.tap(handover, 100)
        await settled(lambda asked=asked: asyncio.sleep(0, len(shop[1]) > asked))
        await phone.screen(handover)
        await settled(lambda before=before: asyncio.sleep(0, phone.window.url != before))
        await phone.window.wait_for_load_state()
        await phone.screen(handover)
    await phone.handovers.finish(handover.id, "done")
    await running


@pytest.mark.parametrize("through", ["", "/held"])
async def test_the_screen_comes_while_the_next_page_is_slow(phone, shop, monkeypatch, held, through):  # noqa: F811
    """결제를 처리하느라 다음 페이지가 늦어도 지금 화면을 받는다. 그리는 사이 거쳐 가는 페이지가 열려도 그렇다."""
    monkeypatch.setattr(browser_handover, "ACTION_SECONDS", 5)
    held.other = lambda path: PHONE + (
        "<h1>처리하고 있습니다</h1><script>location = '/slow'</script>" if path == "/held"
        else f"""<button style="top:100px" onclick="location = '{through or '/slow'}'">결제</button>"""
    )
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.screen(handover)
    held.draws.clear()
    await phone.tap(handover, 100)
    await settled(lambda: asyncio.sleep(0, f"GET {through or '/slow'}" in shop[1]))
    for _ in range(3):
        await phone.screen(handover)
    assert "GET /slow" in shop[1] and not phone.window.url.endswith("/slow")
    held.slow.set()
    await settled(lambda: asyncio.sleep(0, phone.window.url.endswith("/slow")))
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_waiting_for_the_next_page_is_not_a_failure(phone, shop, monkeypatch):  # noqa: F811
    """보일 것이 없는 페이지는 다음 페이지가 열릴 때까지 그림이 오지 않고, 열리는 순간에는 오류가 나기도 한다."""
    from playwright.async_api import Error as PlaywrightError

    monkeypatch.setattr(browser_handover, "MOVING_SECONDS", 0.2)
    shoot, waits = BrowserHandovers._shoot, [0.5]

    async def moving(cdp):
        if waits:
            await asyncio.sleep(waits.pop())
            raise PlaywrightError("Unable to capture screenshot")
        return await shoot(cdp)

    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    monkeypatch.setattr(BrowserHandovers, "_shoot", staticmethod(moving))
    await phone.screen(handover)
    # 오류만 이어지면 그만둔다.
    waits.extend([0] * 20)
    with pytest.raises(HandoverError):
        await phone.screen(handover)
    await phone.handovers.finish(handover.id, "done")
    await running


ORDER_NOW = '<form action="/paid" method="post"><button style="top:500px">주문하기</button></form>'


@pytest.mark.parametrize("old_app", [False, True], ids=["app", "old-app"])
@pytest.mark.parametrize("moves", ["page", "address"])
async def test_a_press_on_the_last_screen_does_not_press_the_new_one(phone, shop, held, moves, old_app):  # noqa: F811
    """앞 화면의 '다음'을 재촉하듯 또 눌러도 새 화면의 같은 자리에 있는 '주문하기'가 눌리지 않는다."""
    goes = "location = '/slow'" if moves == "page" else """fetch('/slow').then(() => {
history.pushState(0, '', '/order'); document.body.innerHTML = document.querySelector('template').innerHTML })"""
    held.other = lambda path: PHONE + (
        f'<button style="top:500px" onclick="{goes}">다음</button><template>{ORDER_NOW}</template>' if path == "/" else ORDER_NOW
    )
    phone.old_app = old_app
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.screen(handover)
    await phone.tap(handover, 500)
    await settled(lambda: asyncio.sleep(0, "GET /slow" in shop[1]))
    await phone.screen(handover)
    seen = phone.number
    if moves == "page":
        # 다음 페이지가 늦으면 누르기는 그 페이지가 열릴 때까지 기다린다.
        late = asyncio.ensure_future(phone.tap(handover, 500))
        await asyncio.sleep(0.3)
        assert not late.done()
    held.slow.set()
    await settled(lambda: asyncio.sleep(0, not phone.window.url.endswith("/")))
    if moves == "address":
        late = asyncio.ensure_future(phone.tap(handover, 500))
    with pytest.raises(HandoverMoved):
        await late
    # 새 화면의 그림을 보냈어도, 폰에 닿기 전에 누른 것은 앞 화면을 보고 누른 것이다.
    await phone.screen(handover)
    with pytest.raises(HandoverMoved):
        await phone.tap(handover, 500, number=seen)
    await asyncio.sleep(0.3)
    assert "POST /paid" not in shop[1]
    if old_app:
        await asyncio.sleep(browser_handover.UNSEEN_SECONDS)
    await phone.tap(handover, 500)
    await settled(lambda: asyncio.sleep(0, "POST /paid" in shop[1]))
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_a_second_enter_does_not_send_the_form_of_the_next_page(phone, shop, held):  # noqa: F811
    """새 페이지의 칸에 커서가 있으면 엔터가 그 폼을 보낸다. 글을 쓰는 동안 주소만 바뀐 것은 새 페이지가 아니다."""
    form = """<form action="{}" method="post"><input name="q" autofocus style="top:100px"
oninput="history.replaceState(0, '', '?q=' + value.length)"><button style="top:500px">다음</button></form>"""
    held.other = lambda path: PHONE + form.format("/paid" if path == "/slow" else "/slow")
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    await phone.screen(handover)
    await phone.tap(handover, 100)
    await phone.send(handover, type="text", text="운동화")
    await settled(lambda: asyncio.sleep(0, phone.window.url.endswith("?q=3")))
    await phone.send(handover, type="key", key="Enter")
    await settled(lambda: asyncio.sleep(0, "POST /slow" in shop[1]))
    again = asyncio.ensure_future(phone.send(handover, type="key", key="Enter"))
    await asyncio.sleep(0.3)
    held.slow.set()
    with pytest.raises(HandoverMoved):
        await again
    await settled(lambda: phone.window.evaluate("location.pathname === '/slow' && document.activeElement.name === 'q'"))
    await asyncio.sleep(0.3)
    assert "POST /paid" not in shop[1]
    await phone.screen(handover)
    await phone.send(handover, type="key", key="Enter")
    await settled(lambda: asyncio.sleep(0, "POST /paid" in shop[1]))
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_a_press_that_was_not_sent_permits_nothing(phone, shop):  # noqa: F811
    """누르지 않은 것을 새로 열린 사이트를 만진 것으로 치면, 그 사이트가 로그인해 둔 곳을 열 수 있다."""
    await phone.call("browser_visit", url=f"{shop[0]}/moves")
    running, handover = await phone.ask()
    await phone.screen(handover)
    await phone.tap(handover, 100)
    await settled(lambda: phone.window.evaluate("location.hostname === 'evil.example'"))
    with pytest.raises(HandoverMoved):
        await phone.tap(handover, 100)
    trail = phone.sessions._sessions["conv_test"].window.trail
    assert "evil.example" not in trail
    await phone.screen(handover)
    await phone.tap(handover, 100)
    assert "evil.example" in trail
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_a_picture_taken_while_the_address_changes_is_taken_again(phone, shop, monkeypatch):  # noqa: F811
    """바뀐 화면이 그려졌는데 앞 화면의 번호를 붙이면, 그것을 보고 누른 것을 버리게 된다."""
    shoot, changes = BrowserHandovers._shoot, iter(range(1))

    async def changing(cdp):
        shot = await shoot(cdp)
        for n in itertools.islice(changes, 1):
            await phone.window.evaluate(f"history.pushState(0, '', '/step{n}')")
        return shot

    monkeypatch.setattr(test_browser_session, "page_for", lambda *_: PHONE + ORDER_NOW)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    monkeypatch.setattr(BrowserHandovers, "_shoot", staticmethod(changing))
    await phone.screen(handover)
    await phone.tap(handover, 500)
    await settled(lambda: asyncio.sleep(0, "POST /paid" in shop[1]))
    # 쉬지 않고 주소를 바꾸는 페이지도 그림은 준다.
    changes = itertools.count()
    async with asyncio.timeout(3):
        await phone.screen(handover)
    await phone.handovers.finish(handover.id, "done")
    await running


async def test_the_site_name_follows_the_page(phone, shop):  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/moves")
    running, handover = await phone.ask()
    await phone.screen(handover)
    assert handover.site == "shop.example" and phone.announced == [handover]
    await phone.tap(handover, 100)
    await settled(lambda: phone.window.evaluate("location.hostname === 'evil.example'"))
    # 바뀐 화면을 보내기 전에 바뀐 이름을 먼저 알리고, 그림에도 그 그림의 호스트를 붙인다.
    assert (await phone.handovers.screen(handover.id))[1] == "evil.example"
    moved = phone.announced[-1]
    assert moved == handover.model_copy(update={"site": "evil.example"})
    assert phone.handovers.waiting() == [moved]
    await phone.screen(handover)
    assert phone.announced == [handover, moved]
    await phone.handovers.finish(handover.id, "done")
    await running


def test_a_new_site_name_is_only_an_update(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply("네")])
    runtime, now = client.app.state.runtime, utcnow()
    handover = s.BrowserHandover(
        id="hov_1", conversation_id="conv_1", task_id="task_1", site="evil.example", title="", reason="로그인",
        status="waiting", width=420, height=800, created_at=now, expires_at=now,
    )
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        client.portal.call(_announce_handover, runtime, handover, True)
        event = receive_until(ws, "browser.handover.updated")[-1]["data"]["handover"]
    assert (event["site"], event["status"]) == ("evil.example", "waiting")
    assert client.get("/api/v1/devices/phone/notifications/outbox").json()["items"] == []
    assert not [e for e in client.portal.call(runtime.store.list_audit) if e["target"] == "hov_1"]


async def test_one_task_at_a_time_uses_the_browser(phone, shop):  # noqa: F811
    url, _ = shop
    await phone.call("browser_visit", url=f"{url}/pay")
    pay = phone.arguments(("click", "결제하기", {}))
    browser_task_id.set("task_2")
    for name, arguments in (
        ("browser_visit", {"url": url}),
        ("browser_look", {}),
        ("browser_act", pay),
        ("browser_ask_user", {"reason": "로그인해 주세요"}),
    ):
        with pytest.raises(ToolError, match="다른 일이 지금 브라우저를 쓰고"):
            await phone.tools[name].handler(arguments)
    with pytest.raises(ToolError, match="다른 일이 지금 브라우저를 쓰고"):
        await phone.risk(("click", "결제하기", {}))
    # 앞의 일이 끝나면 같은 화면을 이어 쓴다.
    phone.sessions.release("task_1")
    assert "결제하기" in str((await phone.call("browser_look"))["elements"])
    browser_task_id.set("task_1")
    with pytest.raises(ToolError, match="다른 일이 지금 브라우저를 쓰고"):
        await phone.call("browser_look")


async def test_two_tasks_opening_at_once_do_not_replace_each_other(phone, shop):  # noqa: F811
    async def visit(task_id):
        browser_task_id.set(task_id)
        return await phone.tools["browser_visit"].handler({"url": shop[0]})

    opened = await asyncio.gather(visit("task_1"), visit("task_2"), return_exceptions=True)
    assert sorted(type(result) for result in opened if isinstance(result, ToolError)) == [ToolError]
    assert len(phone.window.context.browser.contexts) == 1


async def test_a_page_in_use_is_not_closed_for_another_task(phone, shop):  # noqa: F811
    async def visit(number):
        browser_conversation_id.set(f"conv_{number}")
        browser_task_id.set(f"task_{number}")
        await phone.call("browser_visit", url=shop[0])

    await visit(1)
    await visit(2)
    with pytest.raises(ToolError, match="다른 대화나 예약 작업"):
        await visit(3)
    phone.sessions.release("task_1")
    await visit(3)
    assert list(phone.sessions._sessions) == ["conv_2", "conv_3"]


def test_a_finished_schedule_closes_only_its_own_page(deepseek, shop):  # noqa: F811
    visit = tool_reply("browser_visit", json.dumps({"url": shop[0]}))
    client, sent = deepseek(
        [visit, text_reply("네"), visit, text_reply("네"), tool_reply("browser_look", "{}"), text_reply("네")]
    )
    runtime = client.app.state.runtime
    reader = runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    accepted = chat(client, "시험 가게 열어 줘")
    wait_for_task(client, accepted["task_id"], "completed")
    conversation = accepted["conversation_id"]
    assert list(runtime.browser_sessions._sessions) == [conversation]

    schedules = "/api/v1/schedules"
    schedule = client.post(
        schedules,
        json={"title": "가게", "prompt": "가게 확인", "schedule_type": "daily", "daily_time": "09:00"},
    ).json()
    client.post(f"{schedules}/{schedule['id']}/run")
    while client.get(f"{schedules}/{schedule['id']}").json()["last_status"] != "completed":
        time.sleep(0.05)
    assert "로그인" in sent[3]["messages"][-1]["content"]
    assert list(runtime.browser_sessions._sessions) == [conversation]
    # 앞의 실행이 끝났으므로 같은 대화의 다음 요청이 그 화면을 이어 쓴다.
    again = chat(client, "다시 봐 줘", conversation)
    wait_for_task(client, again["task_id"], "completed")
    assert "로그인" in sent[-1]["messages"][-1]["content"]


def test_chat_hands_the_screen_over_and_goes_on(deepseek, shop, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    url, seen = shop
    client, sent = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": url})),
            tool_reply("browser_ask_user", json.dumps({"reason": "로그인해 주세요"})),
            text_reply("로그인된 것을 확인했습니다"),
        ],
        # 사용자를 기다리는 시간은 실행 시간 상한에 들어가지 않는다.
        agent_max_seconds=8,
    )
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    base = "/api/v1/browser/handovers"
    assert client.get(base).json() == {"items": []}
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client, "시험 가게 주문 내역 보여 줘")
        handover = receive_until(ws, "browser.handover.requested")[-1]["data"]["handover"]
        assert handover["conversation_id"] == accepted["conversation_id"]
        assert (handover["task_id"], handover["status"]) == (accepted["task_id"], "waiting")
        listed = client.get(base)
        assert listed.json() == {"items": [handover]} and listed.headers["cache-control"] == "no-store"
        time.sleep(8)
        one = f"{base}/{handover['id']}"
        screen = client.get(f"{one}/screen")
        assert (screen.headers["content-type"], screen.headers["cache-control"]) == ("image/jpeg", "no-store")
        assert (screen.headers["x-handover-site"], screen.headers["x-handover-wait-ms"]) == ("shop.example", "0")
        number = screen.headers["x-handover-screen"]
        assert number == "1"
        unseen = client.post(f"{one}/input", json={"type": "tap", "x": 0.5, "y": 0.4}, headers={"X-Handover-Screen": "7"})
        assert (unseen.status_code, unseen.headers["cache-control"]) == (412, "no-store")
        for action in (
            {"type": "tap", "x": 0.5, "y": 0.15},
            {"type": "text", "text": USER_ID},
            {"type": "tap", "x": 0.5, "y": 0.275},
            {"type": "text", "text": PASSWORD},
            {"type": "tap", "x": 0.5, "y": 0.4},
        ):
            sent_input = client.post(f"{one}/input", json=action, headers={"X-Handover-Screen": number})
            assert (sent_input.status_code, sent_input.content) == (204, b"")
        for wrong in ({"type": "tap", "x": 2, "y": 0}, {"type": "key", "key": "F5"}, {"type": "text"},
                      {"type": "text", "text": PASSWORD * 1000}):
            refused = client.post(f"{one}/input", json=wrong)
            assert refused.status_code == 422 and PASSWORD not in refused.text
        assert client.get(f"{one}/screen", headers={"Authorization": ""}).status_code == 401
        while "POST /login" not in seen:
            time.sleep(0.05)
        finished = client.post(f"{one}/finish", json={"result": "done"})
        assert finished.json() == {**handover, "status": "done"}
        assert receive_until(ws, "browser.handover.updated")[-1]["data"]["handover"]["status"] == "done"
    wait_for_task(client, accepted["task_id"], "completed")
    assert client.post(f"{one}/finish", json={"result": "done"}).status_code == 200
    conflict = client.post(f"{one}/finish", json={"result": "canceled"})
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "conflict"
    gone = client.get(f"{one}/screen")
    assert gone.status_code == 410 and gone.headers["cache-control"] == "no-store"
    assert client.post(f"{one}/input", json={"type": "back"}).status_code == 410
    assert client.get(f"{base}/hov_none/screen").status_code == 404

    outbox = client.get("/api/v1/devices/phone/notifications/outbox").json()["items"]
    notice = next(n for n in outbox if n["kind"] == "browser_handover")
    assert (notice["title"], notice["body"]) == ("직접 확인해 주세요", "shop.example: 로그인해 주세요")
    assert notice["payload"] == {
        "handover_id": handover["id"],
        "conversation_id": accepted["conversation_id"],
        "task_id": accepted["task_id"],
    }
    # 입력한 글은 모델 요청, 대화, 감사 로그, 알림, 로그 어디에도 없다.
    assert "환영합니다" in sent[-1]["messages"][-1]["content"]
    stored = client.get(
        "/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}
    ).text
    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    ours = [(e["action"], e["detail"]) for e in audit if e["target"] == handover["id"]]
    assert ours == [
        ("browser.handed_over", {"task_id": accepted["task_id"]}),
        ("browser.handover_ended", {"status": "done"}),
    ]
    for text in (json.dumps(sent, ensure_ascii=False), stored, str(audit), str(outbox), caplog.text):
        assert USER_ID not in text and PASSWORD not in text


async def test_only_a_visible_check_stops_the_page(phone, shop, monkeypatch):  # noqa: F811
    widget = "https://www.google.com/recaptcha/api2/anchor?k=1"
    article = "<p>" + "오늘 구글은 캡차를 바꾼다고 밝혔다. " * 30 + "</p>"
    header = '<header><input aria-label="검색"><button>검색</button></header>'
    field = '<input aria-label="칸">'
    login = f"{field}<input type='password'><button>로그인</button>"
    # (화면, 멈춰야 하는지)
    cases = {
        "news": (f"{header}<article><h2>captcha 가 사라진다</h2>{article}<h2>2단계 인증</h2>{article}</article>", None),
        "menu": (f"{header}<nav>2단계 인증</nav><a href='/x'>보안 문자 안내</a><p>2단계 인증 <button>켜기</button></p>", None),
        "hidden": (f"<div style='display:none'>인증번호를 입력하세요{field}</div><p>본문</p>", None),
        "badge": (f"<iframe src='{widget}&size=invisible' width=256 height=60></iframe>", None),
        "waiting": (f"<iframe src='{widget}' width=300 height=74 style='visibility:hidden'></iframe>", None),
        "solved": (f"<iframe src='{widget}' width=300 height=74></iframe>"
                   "<textarea name='g-recaptcha-response' style='display:none'>token</textarea>", None),
        "typed": ("<p>자동입력 방지 문자</p><input value='ab12'><button>로그인</button>", None),
        "notice": (f"{login}<p>This site is protected by reCAPTCHA.</p><p>2단계 인증을 켜면 안전합니다</p>", None),
        "login": (f"{login}<p>자동입력 방지 문자</p>{field}", "자동입력 방지 문자"),
        "widget": (f"<iframe src='{widget}' width=300 height=74></iframe>"
                   "<textarea name='g-recaptcha-response' style='display:none'></textarea>", "캡차"),
        "image": (f"<div><p>자동입력 방지 문자를 입력하세요</p>{field}</div>", "자동입력 방지 문자"),
        "code": (f"<p>문자로 받은 인증번호 6자리를 입력해 주세요</p><div>{field}</div>", "인증번호"),
        "otp": ("<input autocomplete='one-time-code' aria-label='숫자'>", "인증번호"),
        "robot": ("<h1>로봇이 아닙니다</h1><button>확인</button>", "로봇이 아닌지 확인"),
        "card": ("<form><label>Card number <input name='number'></label>"
                 "<label>Security code <input name='cvc' aria-label='Security code'></label></form>", None),
        "card_ko": ("<p>카드번호</p><input autocomplete='cc-number'><p>보안코드</p><input autocomplete='cc-csc'>", None),
        "card_sms": ("<input aria-label='카드번호' value='1234'><p>문자로 받은 인증번호를 입력해 주세요</p>" + field,
                     "인증번호"),
        "coupon": ("<p>쿠폰 확인코드</p><input placeholder='쿠폰 확인코드'><button>적용</button>", None),
        "coupon_sms": (f"<p>쿠폰을 받으려면 인증번호를 입력해 주세요</p>{field}", "인증번호"),
        "faq": ("<input name='q' placeholder='검색어를 입력하세요'><h2>인증번호가 오지 않아요</h2><p>스팸함을 보세요</p>", None),
        "signup": ("<p>이름</p><input name='name'><p>전화번호</p><input name='tel'><button>인증번호 받기</button>", None),
        "offscreen": (f"{field}<input name='captcha' style='position:absolute;left:-9999px'>", None),
    }
    monkeypatch.setattr(test_browser_session, "page_for", lambda method, path, form: cases.get(path[1:], [""])[0])
    await phone.call("browser_visit", url=shop[0])
    await phone.window.context.route(
        "https://www.google.com/**", lambda route: route.fulfill(body="<p>확인</p>", content_type="text/html")
    )
    for name, (_, expected) in cases.items():
        await phone.call("browser_visit", url=f"{shop[0]}/{name}")
        assert phone.sessions._sessions["conv_test"].stopped_by == expected, name
        assert ("browser_ask_user" in phone.page.get("note", "")) == bool(expected), name


def test_asking_the_user_needs_no_approval():
    tool = BrowserHandovers(None, None, None).tools()[0]
    assert assess_risk(tool, {"reason": "로그인"}) is RiskLevel.LOW
