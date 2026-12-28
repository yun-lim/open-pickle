"""임시: 누른 것이 새로 고침이 되는지 차례를 적는다."""
import asyncio, os, time
import pytest
from app.tools import browser_handover, browser_window
from . import test_browser_session
from . import test_browser_handover as T
from .test_browser_handover import *  # noqa
from .test_browser_handover import RELOADS, choose, order, pages, phone, settled, shop, sold  # noqa


@pytest.mark.parametrize("n", range(int(os.environ.get("LATE", 6))))
async def test_late(phone, shop, monkeypatch, n):  # noqa: F811
    t0, log = time.monotonic(), []
    def note(what): log.append(f"{time.monotonic() - t0:.3f} {what}")
    late, twice = "setTimeout(() => location.reload(), 700)", "location.reload(); setTimeout(() => location.reload(), 100)"
    script = "const w = innerWidth; console.log('OPEN ' + w); onresize = () => { console.log('RESIZE ' + w + ' ' + innerWidth); if (innerWidth !== w) location.reload() }; onclick = () => console.log('CLICK ' + innerWidth)"
    answer = sold(script, late, twice)
    def slowly(method, path, sent):
        note(f"{method} {path}")
        if method == "POST" and shop[1].count("POST /done") == 3:
            time.sleep(1)
        return answer(method, path, sent)
    monkeypatch.setattr(test_browser_session, "page_for", slowly)
    presses = browser_window.Window.presses
    monkeypatch.setattr(browser_window.Window, "presses", lambda self: (note("PRESS"), presses(self))[1])
    asked = browser_window.Window._asked_since
    def asked_since(self, then):
        got = asked(self, then); note(f"leaving asked={got}"); return got
    monkeypatch.setattr(browser_window.Window, "_asked_since", asked_since)
    on_dialog = browser_handover._Handover.on_dialog
    monkeypatch.setattr(browser_handover._Handover, "on_dialog", lambda self, d: (note("ASK"), on_dialog(self, d))[1])
    sends = browser_handover._Handover.sends_again
    async def sends_again(self):
        note(f"stopped declined={self.declined} open={len(self.dialogs)}")
        return await sends(self)
    monkeypatch.setattr(browser_handover._Handover, "sends_again", sends_again)
    await order(phone, shop[0])
    phone.window.on("console", lambda m: note(m.text))
    running, handover = await phone.ask()
    state = phone.handovers._find(handover.id)
    await choose(phone, handover, sends=False)
    if hasattr(phone, "look"):
        await phone.look(handover)
    bad = None
    for top, sent in (100, 2), (200, 3):
        await asyncio.sleep(browser_window.SETTLED_SECONDS)
        note("resize"); await phone.window.set_viewport_size({"width": 430, "height": 800})
        note(f"tap {top} dialogs={len(state.dialogs)}"); await phone.tap(handover, top); note("tapped")
        try:
            await settled(lambda sent=sent: asyncio.sleep(0, shop[1].count("POST /done") == sent))
        except TimeoutError:
            bad = f"tap {top}"; break
        await asyncio.sleep(1.5)
        if shop[1].count("POST /done") != sent:
            bad = f"many {top}"; break
    print(f"\nLATE {n} {'BAD ' + bad if bad else 'ok'}\n" + "\n".join("   " + line for line in log))
    await phone.handovers.finish(handover.id, "done")
    await running
    assert not bad


@pytest.mark.parametrize("n", range(40))
@pytest.mark.parametrize("name", ["test_a_press_reloads_once_even_a_little_later", "test_a_page_that_reloads_as_the_user_presses_sends_once", "test_a_page_that_keeps_reloading_asks_again_only_after_a_press"])
async def test_again(phone, shop, monkeypatch, name, n):  # noqa: F811
    await getattr(T, name)(phone, shop, monkeypatch)
