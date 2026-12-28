"""#180 검토 이어서: 사진 없이 견주기, 넘겨받은 창. 커밋하지 않는다."""
import json, pytest
from .test_browser_photo import *  # noqa
from .test_browser_photo import STYLE
from .test_browser_handover import USER_ID
from .test_rv180_photo import PAGES, pages, visit  # noqa
OUT = os.path.expanduser("~/.capy/work/rev180/head3")

ONCE = "<script>const b=BASE; let n=0; setInterval(()=>{ if (window.off) return; fetch(b+'/confirm',{method:'POST',mode:'no-cors'}).then(()=>{log.push('됨')},()=>{log.push('실패'); MISS}) }, 700)</script>"
@pytest.mark.parametrize("miss", ["one", "three"])
@pytest.mark.parametrize("where", ["same", "api"])
@pytest.mark.parametrize("photo", [False, True])
async def test_control(camera, shop, where, photo, miss):
    base = "''" if where == "same" else "location.origin.replace('shop.example','api.shop.example')"
    fail = "document.querySelector('#say').innerText='결제에 실패했습니다'"
    body = ONCE.replace("BASE", base).replace("MISS", fail if miss == "one" else f"if (++n > 2) {fail}")
    w = await visit(camera, shop, "poll", body)
    await w.wait_for_timeout(1500)
    if photo: await camera.take()
    else: await w.wait_for_timeout(2500)
    await w.wait_for_timeout(1500)
    print(f"#### 견주기 {where} 사진={photo} {miss}:", await w.evaluate("log.join(' ')"), "|", await w.evaluate("say.innerText"), "| 서버", sum("/confirm" in l for l in shop[1]), "| 알림", photo and "막았습니다" in camera.told)

async def test_how_long(camera, shop):
    for name, tall in (("short", 0), ("long", 2600), ("verylong", 9000)):
        w = await visit(camera, shop, name, f"<div style='height:{tall}px'></div>")
        await w.evaluate("window.bad=[]; window.t0=performance.now(); void setInterval(()=>{const at=performance.now(); fetch('/tick',{method:'POST'}).catch(()=>bad.push(at))}, 50)")
        await camera.take()
        await w.wait_for_timeout(300)
        print(f"#### 끊는 시간 {name}:", await w.evaluate("Math.round(bad.at(-1)-bad[0])"), "ms")

CASES = {
    "echo": "<input id=c aria-label=칸 oninput=\"for (const e of document.querySelectorAll('.e')) e.textContent=value\" style='position:absolute;top:100px;left:20px;width:380px;height:40px'><p class=e style='position:absolute;top:200px'></p><div style='height:2300px'></div><p>끝 <b class=e></b></p>",
    "bar": "<div id=h style='position:sticky;top:0;height:120px;background:#fd0'>머리띠 <b class=e></b></div><input id=c aria-label=칸 oninput=\"for (const e of document.querySelectorAll('.e')) e.textContent=value\" style='position:absolute;top:100px;left:20px;width:380px;height:40px;z-index:3'><div style='height:900px'></div><p>가운데 <b class=e></b></p><div style='height:1500px'></div><p>끝 <b class=e></b></p><script>onscroll=()=>{h.style.height=scrollY>50?'50px':'120px'}</script>",
    "shy": "<header id=h style='transition:transform .2s'>머리띠 <b class=e></b></header><input id=c aria-label=칸 oninput=\"for (const e of document.querySelectorAll('.e')) e.textContent=value\" style='position:absolute;top:100px;left:20px;width:380px;height:40px;z-index:3'><div style='height:800px'></div><p>가운데 <b class=e></b></p><p>가운데 <b class=e></b></p><p>가운데 <b class=e></b></p><div style='height:1500px'></div><p>끝 <b class=e></b></p><script>let y=0;onscroll=()=>{h.style.transform=scrollY>y?'translateY(-60px)':'';y=scrollY}</script>",
    "timer": "<input id=c aria-label=칸 style='position:absolute;top:100px;left:20px;width:380px;height:40px'><p style='margin-top:200px'>적은 값 <b class=e></b></p><script>setInterval(()=>{for (const e of document.querySelectorAll('.e')) e.textContent=Math.random()<.5?'':c.value}, 40)</script>",
    "canvas": "<input id=c aria-label=칸 oninput=\"const x=k.getContext('2d'); x.clearRect(0,0,400,60); x.font='30px sans-serif'; x.fillText(value,5,40)\" style='position:absolute;top:100px;left:20px;width:380px;height:40px'><canvas id=k width=400 height=60 style='position:absolute;top:200px'></canvas>",
    "alt": "<input id=c aria-label=칸 oninput=\"document.title=value; t.title=value; a.setAttribute('data-x', value)\" style='position:absolute;top:100px;left:20px;width:380px;height:40px'><style>#a::after{content:attr(data-x)}</style><p id=a style='margin-top:200px'>꾸밈 </p><p id=t>제목</p>",
}
@pytest.mark.parametrize("case", CASES)
async def test_user_wrote(camera, shop, case):
    phone = camera.phone
    PAGES[f"/u-{case}"] = STYLE + CASES[case]
    await phone.call("browser_visit", url=f"{shop[0].rstrip('/')}/u-{case}")
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await phone.send(handover, type="text", text="gildong-7788")
    await phone.handovers.finish(handover.id, "done")
    page = json.loads(await running)
    look = json.dumps(page, ensure_ascii=False)
    try:
        await camera.take(); camera.image.save(f"{OUT}/user-{case}.png"); told = camera.told[60:200]
    except ToolError as e: told = f"오류: {e}"
    print(f"#### 넘겨받아 적은 값[{case}]: 모델에 보임={'gildong' in look}", "|", told)
    if case == "echo":
        for guess in ("gildong", "끝 gil", "7788"):
            with pytest.raises(ToolError): await camera.take(around=guess)
        await camera.take(around="끝"); camera.image.save(f"{OUT}/user-around.png")
