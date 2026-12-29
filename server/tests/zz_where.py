"""임시: 그리는 사이 페이지가 넘어간 뒤, 누른 자리가 페이지의 어디에 떨어지는지. 돌려받은 뒤 비서의 누르기도 본다."""
import asyncio, json, time, pytest
from app.tools import browser_handover
from .test_browser_handover import PHONE, pages, phone, shop, settled, answered  # noqa: F401
from . import test_browser_session

@pytest.mark.parametrize("n", range(3))
@pytest.mark.parametrize("how", ["location = '/'", "setTimeout(() => { if (confirm('결제')) location = '/' }, 30)"])
async def test_where(phone, shop, monkeypatch, how, n):  # noqa: F811
    monkeypatch.setattr(test_browser_session, "page_for", lambda *_: f"""{PHONE}<button style="top:100px" onclick="{how}">다음</button>
<script>const at = []; addEventListener('click', e => at.push([e.clientX, e.clientY]), true); addEventListener('resize', () => at.push('크기'))</script>""")
    await phone.call("browser_visit", url=shop[0])
    running, handover = await phone.ask()
    dialogs, got = phone.handovers._find(handover.id).dialogs, []
    for wait in (0, 0.01, 0.02, 0.03, 0.04):
        await phone.tap(handover, 100)
        await asyncio.sleep(wait)
        async def screen():
            try: await phone.screen(handover)
            except Exception: return "ERR"
            return "ok"
        s = [await screen()]
        if "confirm" in how:
            await asyncio.sleep(.1)
            if dialogs:
                await answered(phone, handover, .75); s.append(await screen()); await asyncio.sleep(1.6)
            else: s.append("창 없음")
        await asyncio.sleep(.5); s.append(await screen())
        await phone.tap(handover, 700)
        await asyncio.sleep(.1)
        got.append((wait, "/".join(s), str((await phone.window.evaluate("at")))))
    print(f"\n#### {how[:12]} 누른 곳 [210, 720] -> {got}", flush=True)
    await phone.handovers.finish(handover.id, "done")
    phone.page = json.loads(await running)
    await phone.window.evaluate("at.length = 0; document.querySelector('button').onclick = null")
    await phone.act(("click", "다음", {}))
    print(f"\n#### 돌려받은 뒤 {await phone.window.evaluate('[innerWidth, innerHeight, devicePixelRatio, ...at]')}", flush=True)
