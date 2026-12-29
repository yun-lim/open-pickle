"""임시: 결제창(새 창)이 열리거나 스스로 닫히는 동안 앱이 화면을 청하면 얼마 만에 무엇을 받는지."""
import asyncio, time, pytest
from app.tools import browser_handover
from .test_browser_handover import PHONE, pages, phone, shop, settled  # noqa: F401
from . import test_browser_session

@pytest.mark.parametrize("n", range(3))
@pytest.mark.parametrize("wait", [0, 0.01, 0.02, 0.03, 0.05, 0.1])
@pytest.mark.parametrize("how", ["open", "close", "close and go", "close later", "close after confirm"])
async def test_pop(phone, shop, monkeypatch, how, wait, n):  # noqa: F811
    act = {"open": "", "close": "window.close()", "close and go": "opener.location = '/paid'; window.close()",
           "close later": "setTimeout(() => { opener.location = '/paid'; window.close() }, 30)",
           "close after confirm": "if (confirm('결제')) { opener.location = '/paid'; window.close() }"}[how]
    def page_for(method, path, sent):
        if path == "/pop": return PHONE + f'<button style="top:100px" onclick="{act}">결제</button>'
        return PHONE + ("<h1>결제 완료</h1>" if path == "/paid" else """<button style="top:100px" onclick="window.open('/pop')">결제창</button>""")
    monkeypatch.setattr(test_browser_session, "page_for", page_for)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    first = phone.window
    await phone.screen(handover)
    await phone.tap(handover, 100)
    if how != "open":
        await settled(lambda: asyncio.sleep(0, phone.window is not first and phone.window.url.endswith("/pop")))
        await phone.window.wait_for_load_state()
        await phone.screen(handover)
        await phone.tap(handover, 100)
        if how == "close after confirm":
            for _ in range(2): await phone.screen(handover)
            await asyncio.sleep(browser_handover.DIALOG_SECONDS)
            await phone.tap(handover, 500, x=.75)
    await asyncio.sleep(wait)
    t = time.monotonic()
    try: await phone.screen(handover); got = "ok"
    except Exception as exc: got = type(exc).__name__
    took = time.monotonic() - t
    print(f"\n#### {how.replace(' ', '-')} {wait} {got} {took:.2f}", flush=True)
    await phone.handovers.finish(handover.id, "done")
    await asyncio.gather(running, return_exceptions=True)
