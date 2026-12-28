"""no-resend: 폰에서 뜬 결제 대기 화면이 스스로 새로 고칠 때. 커밋하지 않는다."""
import asyncio, json
import pytest
from . import test_browser_session
from .test_browser_handover import PHONE, phone, settled, sells  # noqa: F401
from .test_browser_session import shop  # noqa: F401

WAITS = {
    "once": "setTimeout(() => location.reload(), 1000)",
    "every": "setInterval(() => location.reload(), 1000)",
    "meta": "document.write('<meta http-equiv=refresh content=1>')",
    "xhr": "setInterval(() => fetch('/poll'), 500)",
}

@pytest.mark.parametrize("wait", WAITS)
@pytest.mark.parametrize("touch", [False, True])
async def test_a_page_that_waits_on_the_phone(phone, shop, monkeypatch, wait, touch):  # noqa: F811
    monkeypatch.setattr(test_browser_session, "page_for", sells(""))
    await phone.call("browser_visit", url=f"{shop[0]}/order")
    body = f"{PHONE}<script>{WAITS[wait]}</script><h1>결제를 확인하고 있습니다</h1><button style='top:100px' onclick='1'>기다리는 중</button>"
    running, handover = await phone.ask()
    monkeypatch.setattr(test_browser_session, "page_for", lambda *request: body)
    await phone.tap(handover, 100)
    await settled(lambda: asyncio.sleep(0, "POST /done" in shop[1]))
    await asyncio.sleep(3.6)
    first = [one for one in shop[1] if "done" in one]
    if touch:
        await phone.tap(handover, 100)
        await asyncio.sleep(3)
    print("WAIT", wait, "touch" if touch else "-", len(first), "->", [one for one in shop[1] if "done" in one])
    await phone.handovers.finish(handover.id, "done")
    print("WAIT READ", json.loads(await running)["text"][:40])
