"""주문이 두 번 갈 길을 하나씩 만든다. 막는지 보는 것이 아니라 가게가 받은 수를 적는다."""
import asyncio, json, os
import pytest
from . import test_browser_session
from .test_browser_handover import PHONE, phone, settled, pages  # noqa: F401
from .test_browser_session import shop  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1", reason="chromium")
R = "location.reload()"
def later(ms): return f"let t; onresize = () => {{ clearTimeout(t); t = setTimeout(() => {R}, {ms}) }}"
NOW = f"onresize = () => {R}"
WIDTH = f"const w = innerWidth; onresize = () => {{ if (innerWidth !== w) {R} }}"
POLL = f"const w = innerWidth; setInterval(() => {{ if (innerWidth !== w) {R} }}, 1000)"
SAVED = "if (sessionStorage.w && sessionStorage.w != innerWidth) { sessionStorage.w = innerWidth; location.reload() } else sessionStorage.w = innerWidth"
DONE = """<h1>주문이 완료되었습니다</h1><button style="top:100px" onclick="location.reload()">새로 고침</button>
<form action="/done" method="post"><button style="top:200px">다시 주문</button></form><a href="/next" style="top:300px">다음</a>
<button style="top:400px" onclick="setTimeout(() => location.reload(), 700)">잠시 뒤 새로 고침</button><p style="position:absolute;top:600px">빈 곳</p>"""
def store(done, form_script="", top="", action="/done", slow=0):
    head = lambda x: f"{PHONE}<script>{x}</script>"
    def page(method, path, sent):
        if method == "POST":
            if slow: import time; time.sleep(slow)
            return head(done) + DONE
        if path == "/pay": return head("") + f'<form action="{action}" method="post"><button style="top:20px">결제</button></form>'
        if path == "/next": return head("") + "<h1>다음 화면</h1>"
        if path.startswith("/framed"):
            host = "location.hostname" if "same" in path else "'pay.example'"
            return head(top) + f"""<h1>주문서</h1><iframe style="position:absolute;top:200px;width:100%;height:300px;border:0"></iframe>
<script>document.querySelector('iframe').src = 'https://' + {host} + ':' + location.port + '/pay'</script>"""
        if path == "/named": return head(top) + '<form action="/done" method="post" target="pay"><button style="top:100px">확인</button></form><iframe name="pay" style="position:absolute;top:200px;width:100%"></iframe>'
        return head(form_script) + '<form action="/done" method="post"><button style="top:100px">확인</button></form>'
    return page
def n(shop): return shop[1].count("POST /done")
def out(name, *x): 
    with open(os.environ["RV_OUT"], "a") as f: print(name, *x, file=f, flush=True)
async def start(phone, shop, monkeypatch, page, path="/order"):
    monkeypatch.setattr(test_browser_session, "page_for", page)
    await phone.call("browser_visit", url=f"{shop[0]}{path}")
async def finish(phone, running, handover):
    await phone.handovers.finish(handover.id, "done"); return json.loads(await running)
async def sent(shop, k=1): await settled(lambda: asyncio.sleep(0, n(shop) >= k))

@pytest.mark.parametrize("move", ["없음", "scroll", "drag", "tap 빈 곳"])
@pytest.mark.parametrize("script,name", [(later(300), "0.3초"), (later(1000), "1초"), (later(2000), "2초"), (POLL, "1초마다 봄")])
async def test_a_touch(phone, shop, monkeypatch, move, script, name):
    async def touch(h):
        if move == "scroll": await phone.send(h, type="scroll", dy=0.3)
        if move == "drag": await phone.send(h, type="drag", x=0.5, y=0.9, to_x=0.5, to_y=0.7)
        if move == "tap 빈 곳": await phone.tap(h, 600)
    # 비서가 주문한 완료 화면을 넘겨받아 만진다
    await start(phone, shop, monkeypatch, store(script)); await phone.act(("click", "확인", {}))
    r, h = await phone.ask(); await asyncio.sleep(0.15); await touch(h); await asyncio.sleep(2.6); a = n(shop)
    page = await finish(phone, r, h); await asyncio.sleep(2.6); b = n(shop)
    out(f"A 비서가 주문 | {name} | {move} | 넘긴 뒤 {a} 되돌린 뒤 {b}")

@pytest.mark.parametrize("move", ["없음", "scroll", "tap 빈 곳"])
@pytest.mark.parametrize("script,name", [(NOW, "바로"), (later(300), "0.3초"), (later(1000), "1초")])
async def test_a2_user_orders(phone, shop, monkeypatch, move, script, name):
    await start(phone, shop, monkeypatch, store(script)); r, h = await phone.ask()
    await phone.tap(h, 100); await sent(shop); await asyncio.sleep(0.25)
    if move == "scroll": await phone.send(h, type="scroll", dy=0.3)
    if move == "tap 빈 곳": await phone.tap(h, 600)
    await asyncio.sleep(2); a = n(shop); await finish(phone, r, h); await asyncio.sleep(1.5)
    out(f"A2 사용자가 주문 | {name} | {move} | 만진 뒤 {a} 되돌린 뒤 {n(shop)}")

@pytest.mark.parametrize("path", ["/framed", "/framed-same"])
@pytest.mark.parametrize("script,name", [(NOW, "바로"), (later(300), "0.3초"), (WIDTH, "너비")])
async def test_b_frames(phone, shop, monkeypatch, path, script, name):
    await start(phone, shop, monkeypatch, store(script), path); r, h = await phone.ask()
    await asyncio.sleep(0.5); await phone.tap(h, 220); await sent(shop); await asyncio.sleep(1.5); a = n(shop)
    await phone.screen(h); await finish(phone, r, h); await asyncio.sleep(1.5)
    frames = [f.url.split("/")[2].split(":")[0] for f in phone.window.frames[1:]]
    out(f"B 프레임 {path} {frames} | {name} | 누른 뒤 {a} 되돌린 뒤 {n(shop)}")

async def test_b2_top_reloads_with_a_paid_frame(phone, shop, monkeypatch):
    for path in ("/framed-same", "/framed", "/named"):
        shop[1].clear(); await start(phone, shop, monkeypatch, store("", top=WIDTH), path); r, h = await phone.ask()
        await asyncio.sleep(0.6); await phone.tap(h, 100 if path == "/named" else 220); await sent(shop); await asyncio.sleep(0.6); a = n(shop)
        await finish(phone, r, h); await asyncio.sleep(1.5)
        out(f"B2 맨 위(GET)가 새로 고침 {path} | 누른 뒤 {a} 되돌린 뒤 {n(shop)} | {[x for x in shop[1] if 'fav' not in x]}")

@pytest.mark.parametrize("name,script", [("history.go(0)", "onresize = () => history.go(0)"), ("navigation.reload()", "onresize = () => navigation.reload()"),
    ("matchMedia", "matchMedia('(max-width: 600px)').addEventListener('change', () => location.reload())"),
    ("ResizeObserver", "addEventListener('load', () => { let first = true; new ResizeObserver(() => { if (!first) location.reload(); first = false }).observe(document.documentElement) })"),
    ("visualViewport", "visualViewport.addEventListener('resize', () => location.reload())"),
    ("orientation", "screen.orientation.addEventListener('change', () => location.reload()); addEventListener('orientationchange', () => location.reload())"),
    ("열 때 적어 둔 너비와 다르면", SAVED)])
async def test_c_other_ways(phone, shop, monkeypatch, name, script):
    # 비서가 주문한 뒤 넘김
    await start(phone, shop, monkeypatch, store(script, form_script=SAVED if script is SAVED else "")); await phone.act(("click", "확인", {})); a0 = n(shop)
    r, h = await phone.ask(); await asyncio.sleep(1); a = n(shop); await finish(phone, r, h); await asyncio.sleep(1); b = n(shop)
    # 넘겨받은 사용자가 주문
    shop[1].clear(); await phone.call("browser_visit", url=f"{shop[0]}/order"); r, h = await phone.ask(); await phone.tap(h, 100); await sent(shop); await asyncio.sleep(1); c = n(shop)
    await finish(phone, r, h); await asyncio.sleep(1)
    out(f"C {name} | 비서 주문 {a0} 넘긴 뒤 {a} 되돌린 뒤 {b} | 사용자 주문 {c} 되돌린 뒤 {n(shop)}")

@pytest.mark.parametrize("script,name", [(NOW, "바로"), (later(300), "0.3초"), (WIDTH, "너비")])
async def test_d_timing(phone, shop, monkeypatch, script, name):
    # 누르자마자 끝냈어요 / 답이 늦을 때 / 만진 직후 끝냈어요 / 거듭 넘기기
    res = []
    for slow in (0, 0.6):
        shop[1].clear(); await start(phone, shop, monkeypatch, store(script, slow=slow)); r, h = await phone.ask(); await phone.tap(h, 100)
        await finish(phone, r, h); await asyncio.sleep(2); res.append(n(shop))
    shop[1].clear(); await start(phone, shop, monkeypatch, store(script)); r, h = await phone.ask(); await phone.tap(h, 100); await sent(shop); await asyncio.sleep(0.8)
    await phone.tap(h, 600); await finish(phone, r, h); await asyncio.sleep(1); res.append(n(shop))
    for _ in range(3):
        r, h = await phone.ask(); await finish(phone, r, h)
    await asyncio.sleep(1); res.append(n(shop))
    out(f"D {name} | 누르자마자 끝냄 {res[0]} | 답이 늦음 {res[1]} | 만진 직후 끝냄 {res[2]} | 세 번 더 넘김 {res[3]}")

async def test_e_after_the_cut(phone, shop, monkeypatch):
    # 끊은 뒤에도 다음 이동, 다음 누르기, 스스로 누른 새로 고침이 되는지
    await start(phone, shop, monkeypatch, store(NOW)); await phone.act(("click", "확인", {})); r, h = await phone.ask(); await asyncio.sleep(0.5); a = n(shop)
    await phone.tap(h, 400); await asyncio.sleep(1.5); b = n(shop)
    await phone.tap(h, 100); await asyncio.sleep(0.8); c = n(shop)
    await phone.tap(h, 200); await asyncio.sleep(0.8); d = n(shop)
    await phone.tap(h, 300); await settled(lambda: asyncio.sleep(0, "GET /next" in shop[1])); await phone.send(h, type="back"); await asyncio.sleep(1); e = n(shop); url = phone.window.url
    page = await finish(phone, r, h)
    out(f"E 넘긴 뒤 {a} | 0.7초 뒤 새로 고치는 버튼 {b} | 새로 고침 {c} | 다시 주문 {d} | 다음 갔다 뒤로 {e} {url.rsplit('/', 1)[1]} {page['text'][:40]!r}")
    page = await phone.call("browser_visit", url=f"{shop[0]}/next"); await asyncio.sleep(0.3)
    out(f"E 다음 이동 {page['text'][:30]!r} 주문 {n(shop)}")

async def test_f_what_the_model_presses(phone, shop, monkeypatch):
    # 되돌려받은 뒤 비서가 완료 화면의 버튼을 누름
    for name in ("새로 고침", "잠시 뒤 새로 고침", "다시 주문"):
        shop[1].clear(); await start(phone, shop, monkeypatch, store("")); await phone.act(("click", "확인", {})); r, h = await phone.ask(); phone.page = await finish(phone, r, h)
        risk = await phone.risk(("click", name, {})); await phone.act(("click", name, {})); await asyncio.sleep(1.2)
        out(f"F 되돌려받은 뒤 비서가 '{name}' 위험도 {risk.value} | 주문 {n(shop)}")

async def test_g_new_windows_under_load(phone, shop, monkeypatch):
    from .test_browser_handover import sells, RELOADS
    res = {}
    for target in ("_blank", "blank"):
        for _ in range(12):
            shop[1].clear(); monkeypatch.setattr(test_browser_session, "page_for", sells("", target)); await phone.call("browser_visit", url=f"{shop[0]}/order")
            monkeypatch.setattr(test_browser_session, "page_for", sells(RELOADS["now"], target)); r, h = await phone.ask(); await phone.tap(h, 100); await sent(shop); await asyncio.sleep(0.6)
            await phone.screen(h); await asyncio.sleep(0.3); await finish(phone, r, h); await asyncio.sleep(0.3); res.setdefault(target, []).append(n(shop))
    out(f"G 새 창 12번씩 {res}")

async def test_h_waiting(phone, shop, monkeypatch):
    # 폼의 응답으로 온 결제 대기 화면이 1초마다 스스로 새로 고침
    for where in ("비서가 연 뒤 넘기지 않음", "넘기기 전에 열림", "폰에서 열림"):
        shop[1].clear(); await start(phone, shop, monkeypatch, store("setTimeout(() => location.reload(), 1000)")); r = None
        if where != "폰에서 열림": await phone.act(("click", "확인", {}))
        if where != "비서가 연 뒤 넘기지 않음": r, h = await phone.ask()
        if where == "폰에서 열림": await phone.tap(h, 100)
        await asyncio.sleep(3.5); a = n(shop)
        if r: await finish(phone, r, h); await asyncio.sleep(2.5)
        out(f"H 대기 화면 | {where} | 3.5초 동안 {a} 되돌린 뒤 {n(shop)}")

@pytest.mark.parametrize("script,name", [("", "새로 고치지 않음"), (NOW, "바로"), (later(300), "0.3초")])
async def test_i_back(phone, shop, monkeypatch, script, name):
    for who in ("비서", "사용자"):
        shop[1].clear(); await start(phone, shop, monkeypatch, store(script))
        if who == "비서": await phone.act(("click", "확인", {}))
        r, h = await phone.ask()
        if who == "사용자": await phone.tap(h, 100)
        await sent(shop); await asyncio.sleep(0.8); a = n(shop)
        await phone.tap(h, 300); await settled(lambda: asyncio.sleep(0, "GET /next" in shop[1])); await asyncio.sleep(0.5); b = n(shop)
        await phone.send(h, type="back"); await asyncio.sleep(1.5); c = n(shop); t = (await phone.window.evaluate("document.body.innerText"))[:20]; u = phone.window.url.rsplit("/", 1)[1]
        await finish(phone, r, h); await asyncio.sleep(1)
        out(f"I 뒤로 | {name} | {who} 주문 {a} | 다음 화면 {b} | 뒤로 {c} ({u} {t!r}) | 되돌린 뒤 {n(shop)}")

async def test_i2_back_plain(phone, shop, monkeypatch):
    # 넘기지 않고, 로그인하지 않은 창에서 스크립트가 뒤로 감
    await start(phone, shop, monkeypatch, store("")); await phone.act(("click", "확인", {})); await phone.window.evaluate("location = '/next'"); await asyncio.sleep(0.5)
    await phone.window.evaluate("history.back()"); await asyncio.sleep(1)
    out(f"I2 로그인하지 않은 창에서 뒤로 {n(shop)} {phone.window.url.rsplit('/', 1)[-1]}")

@pytest.mark.parametrize("script,name", [("", "새로 고치지 않음"), (NOW, "바로"), (later(300), "0.3초"), (later(1000), "1초")])
async def test_j_double_tap(phone, shop, monkeypatch, script, name):
    # 폰에서 주문을 두 번 누름. 둘째 누름은 완료 화면의 빈 자리에 떨어진다.
    res = []
    for gap in (0, 0.2, 0.4):
        shop[1].clear(); base = store(script)
        await start(phone, shop, monkeypatch, lambda m, p, s, base=base: base(m, p, s).replace('<button style="top:100px" onclick="location.reload()">새로 고침</button>', "")); r, h = await phone.ask()
        await phone.tap(h, 100); await asyncio.sleep(gap); await phone.tap(h, 100); await asyncio.sleep(2); a = n(shop); await finish(phone, r, h); await asyncio.sleep(1.2); res.append((gap, a, n(shop)))
    out(f"J 두 번 누름 | {name} | (사이, 누른 뒤, 되돌린 뒤) {res}")

@pytest.mark.parametrize("routed", [False, True])
@pytest.mark.parametrize("by", ["go_back", "history.back()"])
async def test_k_why_back_resends(phone, shop, monkeypatch, routed, by):
    from playwright.async_api import Error
    await start(phone, shop, monkeypatch, store(""))
    if routed: await phone.sessions._sessions["conv_test"].window.sign_in("shop.example")
    await phone.act(("click", "확인", {})); await phone.window.evaluate("location = '/next'"); await asyncio.sleep(0.6); a = n(shop); err = ""
    try:
        if by == "go_back": await phone.window.go_back(wait_until="commit", timeout=5000)
        else: await phone.window.evaluate("history.back()")
    except Error as e: err = str(e).splitlines()[0][:90]
    await asyncio.sleep(1); out(f"K route {'있음' if routed else '없음'} | {by} | {a} → {n(shop)} | {phone.window.url.rsplit(':', 1)[-1]} {err}")
