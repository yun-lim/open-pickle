"""임시: 마지막 누르기의 때를 바꿔 가며 차례를 적는다."""
import asyncio, time, random
import pytest
from app.tools import browser_handover, browser_window
from . import test_browser_session
from .test_browser_handover import *  # noqa
from .test_browser_handover import choose, posted, settled, phone, shop  # noqa

@pytest.mark.parametrize("n", range(120))
async def test_probe(phone, shop, monkeypatch, n):  # noqa: F811
    t0, log = time.monotonic(), []
    def note(what): log.append(f"{time.monotonic() - t0:.3f} {what}")
    keeps = "<h1>처리 중</h1><button style='top:100px'>확인</button><script>setInterval(() => location.reload(), 300)</script>"
    screen = posted(lambda n: keeps)
    def page_for(method, path, sent):
        if method == "POST": note(f"POST {path}")
        return screen(method, path, sent)
    monkeypatch.setattr(test_browser_session, "page_for", page_for)
    presses = browser_window.Window.presses
    monkeypatch.setattr(browser_window.Window, "presses", lambda self: (note("PRESS"), presses(self))[1])
    on_dialog = browser_handover._Handover.on_dialog
    monkeypatch.setattr(browser_handover._Handover, "on_dialog", lambda self, d: (note("ASK"), on_dialog(self, d))[1])
    sends = browser_handover._Handover.sends_again
    async def sends_again(self, *leaves):
        note(f"refused declined={self.declined} open={len(self.dialogs)}")
        got = await sends(self, *leaves)
        note(f"answer {got}")
        return got
    monkeypatch.setattr(browser_handover._Handover, "sends_again", sends_again)
    bad = []
    async def step(what, wait):
        try: await wait
        except (TimeoutError, AssertionError) as exc: bad.append(f"{what}: {type(exc).__name__} {exc}"); note("BAD " + what)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    dialogs = phone.handovers._find(handover.id).dialogs
    await phone.tap(handover, 100)
    await step("first ask", settled(lambda: asyncio.sleep(0, bool(dialogs))))
    await asyncio.sleep(1)
    note("choose send"); await step("choose send", choose(phone, handover, sends=True))
    await step("second post", settled(lambda: asyncio.sleep(0, shop[1].count("POST /done") == 2)))
    note("choose cancel"); await step("choose cancel", choose(phone, handover, sends=False))
    await asyncio.sleep(1)
    for dy in 0.3, -0.3:
        await phone.send(handover, type="scroll", dy=dy)
    await asyncio.sleep(1 + n % 24 * 0.0125)
    quiet = (list(dialogs) == [], shop[1].count("POST /done"))
    await phone.look(handover)
    note("tap"); await phone.tap(handover, 100); note("tapped")
    await step("last ask", settled(lambda: asyncio.sleep(0, bool(dialogs))))
    asked = shop[1].count("POST /done")
    note(f"asked with {asked}")
    await asyncio.sleep(1)
    await phone.handovers.finish(handover.id, "done"); note("done")
    await running
    await asyncio.sleep(1)
    after = shop[1].count("POST /done")
    ok = not bad and quiet == (True, 2) and asked in (2, 3) and after == asked
    print(f"\nRUN {n} {'ok' if ok else 'BAD'} quiet={quiet} asked={asked} after={after} {bad}")
    if not ok: print("\n".join("   " + line for line in log))
    assert ok


@pytest.mark.parametrize("n", range(30))
@pytest.mark.parametrize("when", ["before ours", "with ours"])
async def test_agrees(phone, shop, monkeypatch, n, when):  # noqa: F811
    await test_a_page_that_reloads_as_the_user_agrees_sends_once(phone, shop, monkeypatch, when)


@pytest.mark.parametrize("n", range(10))
@pytest.mark.parametrize("pressed", ["before it asks", "while it asks"])
@pytest.mark.parametrize("sends", [True, False])
async def test_around(phone, shop, monkeypatch, n, pressed, sends):  # noqa: F811
    await test_a_press_around_the_question_does_not_send_before_the_answer(phone, shop, monkeypatch, pressed, sends)
