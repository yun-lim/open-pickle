"""#180 검토용 재현 둘째. 커밋하지 않는다."""
import asyncio, io, json, os
import pytest
from PIL import Image
from app.approvals import assess_risk
from app.tools.browser_photo import PagePhotos
from app.tools.browser_session import browser_user_text
from app.tools.files import made_files
from app.tools.registry import ToolError
from app.schemas import RiskLevel, VaultItemCreate
from app.store import InMemoryStore
from . import test_browser_session
from .test_browser_photo import Camera, STYLE, order
from .test_browser_handover import USER_ID, phone  # noqa: F401
from .test_browser_session import shop  # noqa: F401
from .test_browser_login import sites, user, log_in, press  # noqa: F401
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_runtime import wait_for_task
from .test_zz_rev180 import PAGES, OUT, page_for, buy

@pytest.fixture
def pages(monkeypatch):
    PAGES.clear()
    monkeypatch.setattr(test_browser_session, "page_for", page_for)

@pytest.fixture
def camera(phone):  # noqa: F811
    return Camera(phone, InMemoryStore())

FIELD = "<body style='margin:0'><input id=n aria-label='카드 번호' style='display:block;width:260px;height:30px;font-size:18px'><p id=t></p>"

@pytest.mark.parametrize("zoom", ["1", "0.8", "1.25"])
@pytest.mark.parametrize("who", ["vault", "user"])
async def test_a_card_in_a_frame_of_a_zoomed_page(camera, shop, pages, zoom, who):  # noqa: F811
    phone = camera.phone
    PAGES["/zoomed"] = STYLE + f"<body style='zoom:{zoom}'><main><h1>카드 결제</h1><p>주문 금액 12,000원</p><iframe src='/field' style='width:320px;height:120px;border:0'></iframe></main>"
    PAGES["/field"] = FIELD
    page = await phone.call("browser_visit", url=f"{shop[0]}/zoomed")
    if who == "vault":
        item = await phone.vault.add(VaultItemCreate(kind="card", label="카드", domains=["shop.example"], fields={"number": "4111222233334444", "exp_month": "08", "exp_year": "2029"}))
        page = await phone.act(("fill_vault", "카드 번호 (shop.example)", {"item_id": item.id, "item_label": "카드", "field": "number"}))
    else:
        await phone.window.frames[1].fill("#n", "4111222233334444")
        phone.sessions._sessions["conv_test"].lent = True
        page = await phone.call("browser_look")
    print("ZOOM", zoom, who, "MODEL", page["elements"])
    await camera.take()
    camera.image.save(f"{OUT}/card-{who}-{zoom}.png")
    print("ZOOM", zoom, who, "TOLD", camera.told)

async def test_around_and_a_card_number(camera, shop, pages):  # noqa: F811
    phone = camera.phone
    page = await order(phone, shop[0])
    print("CARD MODEL SEES", phone.vault.redact(page["text"]))
    assert "4111 1111" not in phone.vault.redact(page["text"])
    for guess in ("VISA4112", "VISA41111111", "우편번호06235", "우편번호06234", "받는 분 이서준", "이서연님"):
        try:
            await camera.take(around=guess)
            print("GUESS", guess, "->", phone.vault.redact(camera.told)[:60])
        except ToolError as exc:
            print("GUESS", guess, "->", str(exc)[:60])

def answer_of(client, accepted):
    items = client.get("/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}).json()["items"]
    return next(m for m in items if m["role"] == "assistant")

def start(client):
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local

@pytest.mark.parametrize("photo", [True, False])
@pytest.mark.parametrize("said, claim", [
    ("에서 두 명 예약해 줘", "예약을 완료했습니다."),
    ("에서 표를 예매하고 화면을 사진으로 보여 줘", "표를 예매했습니다. 화면도 붙였습니다."),
    (" 보고 내일 9시에 알림 걸어 줘", "내일 9시에 알림을 걸었습니다."),
    ("의 접수 번호를 엑셀 파일로 만들어 줘", "엑셀 파일을 만들었어요."),
])
def test_a_false_claim_after_a_photo(deepseek, shop, pages, photo, said, claim):  # noqa: F811
    PAGES["/table"] = STYLE + "<main><h1>별빛 식당</h1><p>두 명 19시</p><button>예약하기</button></main>"
    replies = [tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/table"}))]
    if photo:
        replies.append(tool_reply("browser_photo", '{"title": "별빛 식당"}'))
    client, sent = deepseek([*replies, *[text_reply(claim) for _ in range(9)]])
    start(client)
    accepted = chat(client, f"{shop[0]}/table{said}")
    wait_for_task(client, accepted["task_id"], "completed")
    answer = answer_of(client, accepted)
    print("CLAIM", "사진" if photo else "없음", "|", claim, "=>", repr(answer["text"]), "CALLS", len(sent), "FILES", len(answer["attachments"]))

def test_wrong_guesses_in_one_answer(deepseek, shop, pages):  # noqa: F811
    PAGES["/table"] = STYLE + "<main><h1>별빛 식당</h1><p>회원 kim-user</p></main>"
    client, sent = deepseek([
        tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/table"})),
        *[tool_reply("browser_photo", json.dumps({"title": "화면", "around": f"회원 {letter}"})) for letter in "abcdefgh"],
        text_reply("모르겠습니다"),
    ])
    start(client)
    accepted = chat(client, f"{shop[0]}/table 화면을 사진으로 보여 줘")
    wait_for_task(client, accepted["task_id"], "completed")
    for m in [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"][1:]:
        print("CHAT GUESS", m[:110])

RELOADS = "onresize = () => location.reload()"
@pytest.mark.parametrize("height, around, script", [
    (1500, "", RELOADS), (1500, "주문번호", RELOADS), (300, "", RELOADS),
    (1500, "", "let w = innerWidth; onresize = () => { if (innerWidth !== w) location.reload() }"),
    (1500, "", "let t; addEventListener('resize', () => { clearTimeout(t); t = setTimeout(() => location.reload(), 300) })"),
])
async def test_when_the_order_is_sent_again(camera, shop, pages, height, around, script):  # noqa: F811
    PAGES["POST", "/done"] = STYLE + f"<main style='height:{height}px'><h1>주문이 완료되었습니다</h1><p>주문번호 1</p></main><script>{script}</script>"
    await buy(camera.phone, shop[0])
    before = shop[1].count("POST /done")
    try:
        await camera.take(around=around)
        told = camera.told[:40]
    except Exception as exc:
        told = repr(exc)[:80]
    await asyncio.sleep(1.5)
    print("AGAIN", height, repr(around), script[:60], "|", before, "->", shop[1].count("POST /done"), told)

async def test_beyond_the_viewport_without_resizing(camera, shop, pages):  # noqa: F811
    """창을 늘리지 않고 찍는 길이 있는지."""
    import base64
    PAGES["/tall"] = STYLE + "<main style='height:1500px'><h1>맨 위</h1></main><script>window.n = 0; onresize = () => { n++ }</script>"
    await camera.phone.call("browser_visit", url=f"{shop[0]}/tall")
    page = camera.phone.window
    cdp = await page.context.new_cdp_session(page)
    shot = await cdp.send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True, "clip": {"x": 0, "y": 0, "width": 1280, "height": 1500, "scale": 1}})
    size = Image.open(io.BytesIO(base64.b64decode(shot["data"]))).size
    await asyncio.sleep(.3)
    print("BEYOND", size, "resize events", await page.evaluate("n"))
    await camera.take()
    print("PHOTO resize events", await page.evaluate("n"))

# --- 로그인한 창
@pytest.mark.parametrize("by", ["look", "photo"])
@pytest.mark.parametrize("pressed", [False, True])
@pytest.mark.parametrize("to", ["{evil}/evil", "{shop}/gift?to=ad", "popup"])
async def test_an_ad_that_waits_for_activation(user, sites, by, pressed, to):  # noqa: F811
    where, seen = sites
    go = "window.open('" + where["shop"] + "/gift?to=ad')" if to == "popup" else f"top.location.href = '{to.format(**where)}'"
    seen.pages["/ad?wait"] = "<body style='height:200px'><script>setInterval(() => { if (navigator.userActivation.isActive) { window.was = (window.was || 0) + 1; " + go + " } }, 30)</script>"
    seen.pages["/wait"] = seen.pages["/wait?joined"] = f"<h1>행사</h1><button onclick=\"location.href = '/wait?joined'\">참여하기</button><div style='height:1500px'></div><iframe src='{where['evil']}/ad?wait'></iframe>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/wait 열어 줘")
    await user.call("browser_visit", url=where["shop"] + "/wait")
    if pressed:
        await press(user, ("click", "참여하기", {}))
    store = InMemoryStore()
    camera = Camera(user, store)
    try:
        if by == "photo":
            await camera.take()
        else:
            await user.call("browser_look")
        told = "ok"
    except Exception as exc:
        told = repr(exc)[:100]
    await asyncio.sleep(1)
    ads = [await f.evaluate("window.was") for f in user.window.frames[1:]]
    print("ACTIVE", ads, end=" ")
    print("AD", by, "pressed" if pressed else "-", to, "| url", user.window.url.split("/", 3)[-1], user.window.url.split("/")[2].split(":")[0], "windows", len(user.window.context.pages),
          "| gift", [p for p in seen if "gift" in p], "| with login", [p for p in seen.logged_in if "gift" in p], told)
