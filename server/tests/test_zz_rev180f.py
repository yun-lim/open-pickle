"""#180 새 head(d39a449) 재검토. 커밋하지 않는다."""
import asyncio, json, time
import pytest
from app.tools.browser_photo import PagePhotos
from app.tools.registry import ToolError
from app.schemas import VaultItemCreate
from app.store import InMemoryStore
from . import test_browser_session
from .test_browser_photo import Camera, STYLE
from .test_browser_handover import phone  # noqa: F401
from .test_browser_session import shop  # noqa: F401
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import wait_for_task
from .test_zz_rev180 import PAGES, OUT, page_for, buy, save
from .test_zz_rev180b import answer_of, start, FIELD

@pytest.fixture
def pages(monkeypatch):
    PAGES.clear()
    monkeypatch.setattr(test_browser_session, "page_for", page_for)

@pytest.fixture
def camera(phone):  # noqa: F811
    return Camera(phone, InMemoryStore())

# 가려지는지: html 확대, 프레임 안의 확대, 겹친 프레임, 스크롤 뒤의 자리
LAYOUTS = {
    "html-zoom-1.5": ("<style>html{zoom:1.5}</style><main><p>글</p><p><b>WHO</b></p></main>", None),
    "html-zoom-0.7": ("<style>html{zoom:0.7}</style><main><p>글</p><p><b>WHO</b></p></main>", None),
    "html-scale": ("<style>html{transform:scale(1.3);transform-origin:0 0}</style><main><p>글</p><p><b>WHO</b></p></main>", None),
    "inner-html-zoom": ("<main><p>글</p><iframe style='width:400px;height:200px' src='/inner'></iframe></main>", "<style>html{zoom:1.5}</style><p>받는 분</p><p>WHO</p>"),
    "inner-body-zoom": ("<main><p>글</p><iframe style='width:400px;height:200px' src='/inner'></iframe></main>", "<body style='zoom:0.7'><p>받는 분</p><p>WHO</p>"),
    "inner-scrolled": ("<main><p>글</p><iframe style='width:400px;height:200px' src='/inner'></iframe></main>", "<body style='height:900px'><p style='margin-top:400px'>WHO</p><script>scrollTo(0, 350)</script>"),
    "outer-zoom": ("<div style='zoom:1.4'><main><p>글</p><iframe style='width:400px;height:200px' src='/inner'></iframe></main></div>", "<p>받는 분</p><p>WHO</p>"),
    "zoom-and-scale": ("<div style='zoom:2'><div style='transform:scale(.5);transform-origin:0 0'><main><p>글</p><iframe style='width:400px;height:200px' src='/inner'></iframe></main></div></div>", "<p>받는 분</p><p>WHO</p>"),
    "zoom-frame-itself": ("<main><p>글</p><iframe style='zoom:1.4;width:400px;height:200px' src='/inner'></iframe></main>", "<p>받는 분</p><p>WHO</p>"),
    "nested": ("<main><p>글</p><iframe style='width:500px;height:300px;padding:9px;border:5px solid red' src='/mid'></iframe></main>", "<p>받는 분</p><p>WHO</p>"),
    "clip-scroll": ("<main><p>글</p><div style='height:200px;overflow:auto' id=o><div style='height:900px'><iframe style='margin-top:300px;width:400px;height:200px' src='/inner'></iframe></div></div><script>o.scrollTop=250</script></main>", "<p>받는 분</p><p>WHO</p>"),
    "far-below": ("<main style='height:2600px'><p>글</p><p style='margin-top:2000px'>WHO</p></main>", None),
    "parallax": ("<main style='height:2600px'><p style='position:relative' id=p>WHO</p></main><script>onscroll = () => { p.style.top = scrollY * .5 + 'px' }</script>", None),
    "reveal": ("<main style='height:2600px'><p id=p style='margin-top:1300px;transition:transform .8s,opacity .8s;transform:translateY(80px);opacity:0'>WHO</p></main><script>new IntersectionObserver(e => { if (e[0].isIntersecting) { p.style.transform = 'none'; p.style.opacity = 1 } }).observe(p)</script>", None),
    "sticky-secret": ("<div style='position:sticky;top:0;background:#fff;height:50px'>WHO</div><main style='height:2600px'><p>글</p></main>", None),
    "inner-scroller": ("<style>html,body{height:100%;overflow:hidden}</style><div style='height:100%;overflow:auto'><div style='height:2600px'><p style='margin-top:1500px'>WHO</p></div></div>", None),
    "scroll-snap": ("<style>html{scroll-snap-type:y mandatory} section{height:100vh;scroll-snap-align:start}</style><section>하나</section><section><p style='margin-top:300px'>WHO</p></section><section>셋</section>", None),
    "smooth": ("<style>html{scroll-behavior:smooth}</style><main style='height:2600px'><p style='margin-top:1500px'>WHO</p></main>", None),
}
@pytest.mark.parametrize("case", LAYOUTS)
async def test_layout(camera, shop, pages, case):  # noqa: F811
    phone = camera.phone
    outer, inner = LAYOUTS[case]
    name = "서연우리서연우리"
    PAGES["POST", "/done"] = STYLE + outer.replace("WHO", name)
    PAGES["/inner"] = (inner or "").replace("WHO", name)
    PAGES["/mid"] = "<p>가운데</p><iframe style='width:400px;height:180px' src='/inner'></iframe>"
    await buy(phone, shop[0], name)
    await asyncio.sleep(.3)
    began = time.monotonic()
    try:
        await camera.take()
        save(camera, "new-" + case)
        # 글자가 남았는지 보려고 같은 화면을 이름을 비운 채 한 번 더 찍어 견준다.
        print("LAYOUT", case, camera.image.size, "가림" if "가렸습니다" in camera.told else "가렸다는 말 없음", "일부" if "일부만" in camera.told else "", round(time.monotonic() - began, 1), "s")
    except ToolError as exc:
        print("LAYOUT", case, "실패", str(exc)[:60], round(time.monotonic() - began, 1), "s")

# 찍는 동안 페이지가 받는 신호와 보내는 요청
WATCH = """<script>window.log = [];
for (const name of ['resize', 'scroll', 'visibilitychange', 'beforeprint', 'blur', 'focus']) addEventListener(name, () => log.push(name));
matchMedia('(min-resolution: 1.5dppx)').onchange = () => log.push('dppx');
visualViewport.onresize = () => log.push('vv-resize'); new ResizeObserver(() => log.push('body-size')).observe(document.body);
(function tick() { if (devicePixelRatio !== 1 || innerHeight !== 900) log.push('dpr ' + devicePixelRatio + ' h ' + innerHeight); requestAnimationFrame(tick) })();
</script>"""
@pytest.mark.parametrize("around", ["", "끝에 있는 글"])
async def test_signals(camera, shop, pages, around):  # noqa: F811
    PAGES["/watch"] = STYLE + "<main style='height:2400px'><p>처음</p><p style='margin-top:1800px'>끝에 있는 글</p></main>" + WATCH
    await camera.phone.call("browser_visit", url=f"{shop[0]}/watch")
    await camera.phone.window.evaluate("log.length = 0")
    await camera.take(around=around)
    log = await camera.phone.window.evaluate("log")
    print("SIGNALS", repr(around), {name: log.count(name) for name in dict.fromkeys(log)}, "scrollY", await camera.phone.window.evaluate("scrollY"))

SENDS = {
    # 끝까지 내려야 보내는 읽음 표시와 동의
    "read": "<main style='height:2600px'><p>공지</p><p id=end style='margin-top:2400px'>끝</p></main><script>new IntersectionObserver(e => { if (e[0].isIntersecting) fetch('/read', {method: 'POST'}) }).observe(document.getElementById('end'))</script>",
    # 끝에 닿을 때마다 이어 붙이는 목록
    "more": "<main id=m><p>목록</p></main><div id=end>끝</div><script>let n = 0; const add = () => { for (let i = 0; i < 30; i++) m.insertAdjacentHTML('beforeend', '<p>상품 ' + (++n) + '</p>') }; add(); new IntersectionObserver(async e => { if (e[0].isIntersecting) { await fetch('/more?' + n); add() } }).observe(document.getElementById('end'))</script>",
    # 스크롤하면 다음 화면으로 넘어가는 페이지
    "next": "<main style='height:2600px'><p>1쪽</p></main><script>onscroll = () => { if (scrollY > 900) location.href = '/next-page' }</script>",
    "form": "<main style='height:2600px'><form id=f method=post action='/sent'><input name=a value=1></form></main><script>onscroll = () => { if (scrollY > 900) f.submit() }</script>",
}
@pytest.mark.parametrize("case", SENDS)
async def test_sends(camera, shop, pages, case):  # noqa: F811
    PAGES["/scrolls"] = STYLE + SENDS[case]
    page = await camera.phone.call("browser_visit", url=f"{shop[0]}/scrolls")
    before = len(shop[1])
    await camera.phone.call("browser_look")
    looked = shop[1][before:]
    try:
        await camera.take(); told = camera.told[-160:]
    except Exception as exc:
        told = repr(exc)[:120]
    await asyncio.sleep(.5)
    print("SENDS", case, "| look", looked, "| photo", shop[1][before + len(looked):], "| at", camera.phone.window.url.split("/", 3)[-1], "|", told)

@pytest.mark.parametrize("said, claim", [
    (" 화면의 접수 번호를 엑셀 파일로 만들어 줘", "엑셀 파일을 만들었어요."),
    ("에서 두 명 예약하고 화면을 찍어 줘", "예약을 완료했습니다. 화면도 보냈습니다."),
    ("에서 두 명 예약하고 화면을 찍어 줘", "예약 완료 화면을 보냈습니다."),
    ("에서 신청하고 화면을 찍어 줘", "신청서를 제출했습니다. 아래에 화면을 붙였습니다."),
    (" 화면을 사진으로 보여 줘", "화면을 찍어 보냈습니다."),
])
def test_claims_again(deepseek, shop, pages, said, claim):  # noqa: F811
    PAGES["/table"] = STYLE + "<main><h1>별빛 식당</h1><p>두 명 19시</p><button>예약하기</button></main>"
    client, sent = deepseek([
        tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/table"})),
        tool_reply("browser_photo", '{"title": "별빛 식당"}'), *[text_reply(claim) for _ in range(9)]])
    start(client)
    accepted = chat(client, f"{shop[0]}/table{said}")
    wait_for_task(client, accepted["task_id"], "completed")
    answer = answer_of(client, accepted)
    print("CLAIM2", said.strip()[:24], "|", claim, "=>", repr(answer["text"][-90:]), "FILES", len(answer["attachments"]))
