"""임시: 누른 뒤 페이지가 넘어가는 동안 앱이 화면을 청하면 얼마 만에 무엇을 받는지."""
import asyncio, time, pytest
from app.tools import browser_handover
from .test_browser_handover import PHONE, pages, phone, shop, settled  # noqa: F401
from . import test_browser_session

TIMES = {}

@pytest.mark.parametrize("n", range(3))
@pytest.mark.parametrize("wait", [0, 0.01, 0.02, 0.03, 0.05])
@pytest.mark.parametrize("how", ["confirm", "link", "form", "other site", "redirect", "back"])
async def test_scr(phone, shop, monkeypatch, how, wait, n):  # noqa: F811
    act = {"confirm": "if (confirm('결제')) location = '/paid'", "link": "location = '/paid'", "form": "document.forms[0].submit()",
           "other site": "location = location.origin.replace('shop.', 'evil.') + '/paid'", "redirect": "location = '/hop'", "back": "location = '/paid'"}[how]
    def page_for(method, path, sent):
        if path == "/hop": return f"=> {shop[0].replace('shop.', 'evil.')}/paid"
        return PHONE + ("<h1>결제 완료</h1>" if path == "/paid" else f'<form action="/paid" method="post"></form><button style="top:100px" onclick="{act}">결제</button>')
    monkeypatch.setattr(test_browser_session, "page_for", page_for)
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    before = await phone.screen(handover)
    if how == "back":
        await phone.tap(handover, 100); await asyncio.sleep(1)
        await phone.send(handover, type="back")
    elif how == "confirm":
        await phone.tap(handover, 100)
        for _ in range(2): await phone.screen(handover)
        await asyncio.sleep(browser_handover.DIALOG_SECONDS)
        await phone.tap(handover, 500, x=.75)
    else:
        await phone.tap(handover, 100)
    await asyncio.sleep(wait)
    t = time.monotonic()
    try: await phone.screen(handover); got = "ok"
    except Exception as exc: got = type(exc).__name__
    took = time.monotonic() - t
    url = phone.window.url.split("/")[-1]
    print(f"\n#### {how} {wait} {got} {took:.2f}초 /{url}", flush=True)
    await phone.handovers.finish(handover.id, "done")
    await running
