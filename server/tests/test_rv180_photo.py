"""#180 (29a353c, 5156606) 검토: 요청을 끊는 것이 풀리는지, 로그인과 결제 화면, 숨길 값. 커밋하지 않는다."""
import asyncio, pytest
from .test_browser_photo import *  # noqa
from .test_browser_photo import STYLE, Camera
from . import test_browser_session

PAGES = {}
LOG = "<script>window.log=[]; const post=(u,o={})=>fetch(u,{method:'POST',...o}).then(()=>log.push('됨 '+u),()=>{log.push('실패 '+u); document.querySelector('#say').innerText='결제에 실패했습니다'});</script>"
TALL = "<div style='height:2600px'>긴 글</div>"

@pytest.fixture(autouse=True)
def pages(monkeypatch):
    real = test_browser_session.page_for
    def page_for(method, path, form):
        key = path.split("?")[0]
        return PAGES[key] if key in PAGES and method == "GET" else real(method, path, form)
    monkeypatch.setattr(test_browser_session, "page_for", page_for)

async def visit(camera, shop, name, body):
    PAGES[f"/{name}"] = STYLE + LOG + f"<main><p id=say>결제 중</p>{body}</main>" + TALL
    await camera.phone.call("browser_visit", url=f"{shop[0].rstrip('/')}/{name}")
    return camera.phone.window

async def free(camera, shop, tag):
    w = camera.phone.window
    await w.evaluate("fetch('/after-%s',{method:'POST'}).then(()=>1,()=>0)" % tag)
    ok = f"POST /after-{tag}" in shop[1]
    print(f"#### 풀림[{tag}]: 보냄={ok} 남은 가로채기={len(w._impl_obj._routes)}")
    assert ok and not w._impl_obj._routes

async def test_released(camera, shop, monkeypatch):
    w = await visit(camera, shop, "plain", "")
    await camera.take(); await free(camera, shop, "ok")
    await w.evaluate("""() => { const i=document.createElement('input'); i.type='password'; i.value='pw-secret-1'; i.style.position='absolute'; document.body.append(i);
      window.t=setInterval(()=>{ i.style.top=(50+Math.random()*300)+'px' }, 3); }""")
    with pytest.raises(ToolError) as e: await camera.take()
    print("####", e.value); await free(camera, shop, "moving")
    await w.evaluate("clearInterval(t)")
    monkeypatch.setattr(browser_photo, "PHOTO_SECONDS", 0.6)
    with pytest.raises(ToolError) as e: await camera.take()
    print("####", e.value); await free(camera, shop, "timeout")
    monkeypatch.setattr(browser_photo, "PHOTO_SECONDS", 40)
    for after in (0.02, 0.3, 0.8, 1.5):
        run = asyncio.ensure_future(camera.take()); await asyncio.sleep(after); run.cancel()
        with pytest.raises(asyncio.CancelledError): await run
        await free(camera, shop, f"cancel{after}")
    real = w.unroute
    async def broken(*a, **k): raise RuntimeError("unroute 실패")
    monkeypatch.setattr(w, "unroute", broken)
    await camera.take(); monkeypatch.setattr(w, "unroute", real)
    await w.evaluate("fetch('/after-broken',{method:'POST'})")
    print("#### unroute 가 실패해도 보냄:", "POST /after-broken" in shop[1])

@pytest.mark.parametrize("where", ["same", "api"])
async def test_payment_polling(camera, shop, where):
    base = "''" if where == "same" else "location.origin.replace('shop.example','api.shop.example')"
    w = await visit(camera, shop, "poll", f"<script>const b={base}; setInterval(()=>post(b+'/confirm',{{mode:'no-cors'}}), 700)</script>")
    await camera.take()
    print(f"#### 결제 확인 POST[{where}]:", await w.evaluate("log.slice(-6)"), await w.evaluate("say.innerText"), "| 모델에 알림:", "막았습니다" in camera.told, "| 서버가 받은 것", sum("/confirm" in l for l in shop[1]))
    print("####", camera.told)

@pytest.mark.parametrize("delay", [2200, 3000])
async def test_auto_submit(camera, shop, delay):
    w = await visit(camera, shop, "acs", f"<form id=f method=post action='/3ds'></form><script>setTimeout(()=>f.submit(), {delay})</script>")
    try: await camera.take(); told = camera.told
    except ToolError as e: told = f"오류: {e}"
    await w.wait_for_timeout(1500)
    print(f"#### 저절로 넘어가는 폼[{delay}]:", w.url.rsplit("/",1)[1], "보냄", "POST /3ds" in shop[1], "|", told)

async def test_in_flight(camera, shop):
    w = await visit(camera, shop, "flight", "")
    await w.evaluate("void post('/slow-pay')")
    await camera.take(); await w.wait_for_timeout(300)
    print("#### 찍기 직전에 보낸 것:", await w.evaluate("log"), "POST /slow-pay" in shop[1], "막았습니다" in camera.told)

async def test_login_goes_on(camera, shop):
    phone = camera.phone
    page = await phone.call("browser_visit", url=shop[0])
    item = await phone.vault.add(VaultItemCreate(kind="login", label="가게", domains=["shop.example"], fields={"username": "lee-user", "password": "Pa55-처음 것"}))
    fill = lambda name, field: ("fill_vault", name, {"item_id": item.id, "item_label": "가게", "field": field})
    await phone.act(fill("아이디", "username"))
    await camera.take(); print("#### 로그인 도중:", camera.told[-150:])
    page = await phone.act(fill("아이디", "username"), fill("비밀번호", "password"), ("click", "로그인", {}))
    print("#### 찍은 뒤 로그인:", "환영합니다" in page["text"])
    await camera.take(); camera.image.save("/tmp/rv180-login.png")
