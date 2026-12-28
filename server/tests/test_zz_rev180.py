"""#180 검토용 재현. 커밋하지 않는다."""
import asyncio, io, json, os, time
import pytest
from PIL import Image
from app.tools import browser_photo
from app.tools.browser_photo import COVER, PagePhotos
from app.tools.files import made_files
from app.tools.registry import ToolError
from app.schemas import VaultItemCreate
from app.store import InMemoryStore
from . import test_browser_session, test_browser_photo as base
from .test_browser_photo import Camera, STYLE, order
from .test_browser_handover import USER_ID, phone  # noqa: F401
from .test_browser_session import shop  # noqa: F401
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_runtime import wait_for_task

OUT = os.path.expanduser("~/.capy/work/rev180/head3")
os.makedirs(OUT, exist_ok=True)
PAGES = {}

def page_for(method, path, form):
    if (method, path) in PAGES:
        return PAGES[method, path]
    if path in PAGES:
        return PAGES[path]
    return base.page_for(method, path, form)

@pytest.fixture(autouse=True)
def pages(monkeypatch):
    PAGES.clear()
    monkeypatch.setattr(test_browser_session, "page_for", page_for)

@pytest.fixture
def camera(phone):  # noqa: F811
    return Camera(phone, InMemoryStore())

def save(camera, name):
    camera.image.save(f"{OUT}/{name}.png")

async def add(phone, **fields):
    return await phone.vault.add(VaultItemCreate(kind="address", label="집", domains=["shop.example"], fields=fields))

async def buy(phone, url, name="서연우리", **more):
    """받는 분에 볼트 값을 넣고 주문한다."""
    await phone.call("browser_visit", url=url)
    item = await add(phone, name=name, line1="서울 세종대로 1")
    return await phone.act(("fill_vault", "받는 분", {"item_id": item.id, "item_label": "집", "field": "name"}), ("click", "주문", {}))

# --- 1. around 로 숨긴 글을 한 글자씩 알아내기
async def test_around_tells_what_is_hidden(camera, shop):  # noqa: F811
    phone = camera.phone
    await phone.call("browser_visit", url=f"{shop[0]}/code")
    running, handover = await phone.ask()
    await phone.tap(handover, 100)
    await phone.send(handover, type="text", text=USER_ID)
    await phone.handovers.finish(handover.id, "done")
    page = json.loads(await running)
    print("MODEL SEES", page["text"], page["elements"])
    assert USER_ID not in json.dumps(page, ensure_ascii=False)
    known, calls, photos = "", 0, 0
    letters = "abcdefghijklmnopqrstuvwxyz0123456789-_.@"
    began = time.monotonic()
    while True:
        for letter in letters:
            calls += 1
            if len(camera.made) == 5:
                camera.made.clear()
            try:
                await camera.take(around="입력:" + known + letter)
            except ToolError as exc:
                assert "찾지 못했습니다" in str(exc)
                continue
            photos += 1
            known += letter
            break
        else:
            break
    print("FOUND", known, "of", USER_ID, "calls", calls, "photos", photos, round(time.monotonic() - began), "s")
    assert known.lower() != USER_ID.lower()

async def test_around_on_a_card_number(camera, shop):  # noqa: F811
    phone = camera.phone
    page = await order(phone, shop[0])
    assert "4111 1111" not in page["text"]
    print("MODEL SEES", page["text"])
    right = wrong = 0
    with pytest.raises(ToolError, match="찾지 못했습니다"):
        await camera.take(around="VISA4112")
    await camera.take(around="VISA41111")
    raise AssertionError("around 가 숨긴 카드 번호를 맞혔다고 알려 준다: " + camera.told)

# --- 2. 가려지지 않는 자리
async def covered(camera, shop, body, selector, name="서연우리", tag=""):
    PAGES["POST", "/done"] = STYLE + "<main>" + body.replace("WHO", name) + "</main>"
    page = await buy(camera.phone, shop[0], name)
    await camera.take()
    save(camera, tag)
    print(tag, "MODEL", page["text"][:200], page["elements"][:4], "TOLD", camera.told)
    return await camera.is_hidden(selector)

CASES = {
    "plain": ("<p><b id=a>WHO</b></p>", "#a"),
    "placeholder": ("<input id=a placeholder='WHO' aria-label=x>", "#a"),
    "alt": ("<img id=a src=/none.png alt='WHO' width=200 height=40>", "#a"),
    "zoom": ("<div style='zoom:1.6'><p><b id=a>WHO</b></p></div>", "#a"),
    "bodyzoom": ("<script>document.body.style.zoom = 1.5</script><p>글</p><p><b id=a>WHO</b></p>", "#a"),
    "scale": ("<div style='transform:scale(1.7);transform-origin:0 0'><p><b id=a>WHO</b></p></div>", "#a"),
    "rotate": ("<div style='transform:rotate(90deg);width:200px;height:200px'><p><b id=a>WHO</b></p></div>", "#a"),
    "letters": ("<p id=a style='display:flex'><i>서</i><i>연</i><i>우</i><i>리</i></p>", "#a i"),
    "letters-inline": ("<p id=a><i>서</i><i>연</i><i>우</i><i>리</i></p>", "#a i"),
    "listbox": ("<select id=a size=3><option>WHO</option></select>", "#a option"),
    "svg": ("<svg width=300 height=60><text id=a x=10 y=30>WHO</text></svg>", "#a"),
    "slot": ("<x-a id=a>WHO</x-a><script>document.getElementById('a').attachShadow({mode:'open'}).innerHTML='<b><slot></slot></b>'</script>", "#a"),
    "button": ("<button id=a>WHO</button>", "#a"),
    "frame-scale": ("<iframe id=a style='transform:scale(1.5);transform-origin:0 0;width:200px;height:60px;border:0' srcdoc=\"<body style='margin:0'><b style='display:block;height:60px'>WHO</b>\"></iframe>", "#a"),
    "frame-zoom": ("<div style='zoom:1.5'><iframe id=a style='width:200px;height:60px' srcdoc=\"<p>WHO</p>\"></iframe></div>", "#a"),
    "datalist": ("<input id=a list=l value='WHO' aria-label=y>", "#a"),
    "title-case": ("<p><b id=a style='text-transform:uppercase'>WHO</b></p>", "#a"),
    "legend": ("<details open><summary id=a>WHO</summary>내용</details>", "#a"),
    "shadow-text": ("<p><b id=a style='text-shadow:0 60px 0 red'>WHO</b></p>", "#a"),
    "marquee": ("<marquee behavior=slide><b id=a>WHO</b></marquee>", "#a"),
    "object": ("<object id=a data='data:text/html;charset=utf-8,<p>WHO</p>' width=200 height=60></object>", "#a"),
}
@pytest.mark.parametrize("case", CASES)
async def test_covered(camera, shop, case):  # noqa: F811
    body, selector = CASES[case]
    assert await covered(camera, shop, body, selector, tag=case)

# --- 3. 창 크기를 바꿀 때 새로 고치는 주문 완료 화면
@pytest.mark.parametrize("script", ["onresize = () => location.reload()", ""])
async def test_the_order_is_sent_once(camera, shop, script):  # noqa: F811
    PAGES["POST", "/done"] = STYLE + f"<main style='height:1500px'><h1>주문이 완료되었습니다</h1><p>주문번호 1</p></main><script>{script}</script>"
    page = await buy(camera.phone, shop[0])
    assert "완료" in page["text"]
    before = shop[1].count("POST /done")
    try:
        await camera.take()
        told = camera.told
    except Exception as exc:
        told = repr(exc)
    await asyncio.sleep(1)
    print("POSTS", before, "->", shop[1].count("POST /done"), told)
    assert shop[1].count("POST /done") == before == 1

# --- 4. html 의 높이가 0 인 페이지
@pytest.mark.parametrize("head", ["<style>body{margin:0;position:fixed;width:100%;height:100%;overflow:auto}</style>", "<style>body{margin:0}#app{position:absolute;inset:0}</style>"])
async def test_a_page_whose_html_has_no_height(camera, shop, head):  # noqa: F811
    PAGES["/flat"] = head + "<div id=app><h1>예약이 완료되었습니다</h1><p>예약번호 777</p></div>"
    page = await camera.phone.call("browser_visit", url=f"{shop[0]}/flat")
    assert "777" in page["text"]
    for around in ("", "예약번호"):
        try:
            await camera.take(around=around)
            print("OK", repr(around), camera.told)
        except Exception as exc:
            print("FAILED", repr(around), repr(exc))
    await camera.take()

def test_the_answer_when_the_html_has_no_height(deepseek, shop):  # noqa: F811
    PAGES["/flat"] = "<style>body{margin:0;position:fixed;width:100%}</style><h1>예약이 완료되었습니다</h1><p>예약번호 777</p>"
    client, sent = deepseek([
        tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/flat"})),
        tool_reply("browser_photo", '{"title": "예약 확인"}'),
        text_reply("예약번호는 777 입니다"),
    ])
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    accepted = chat(client, f"{shop[0]}/flat 화면을 사진으로 보여 줘")
    task = wait_for_task(client, accepted["task_id"], "completed")
    items = client.get("/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}).json()["items"]
    answer = next(m for m in items if m["role"] == "assistant")
    print("TOOL", [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"][-1])
    print("ANSWER", answer["text"], answer["attachments"])
    assert answer["attachments"]

# --- 5. 사진만 찍고 엑셀을 만들었다고 할 때
def test_a_photo_is_not_the_spreadsheet(deepseek, shop):  # noqa: F811
    client, sent = deepseek([
        tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/long"})),
        tool_reply("browser_photo", '{"title": "접수 화면"}'),
        text_reply("엑셀 파일을 만들었어요."),
        text_reply("엑셀 파일을 만들었어요."),
        text_reply("엑셀 파일을 만들었어요."),
        text_reply("엑셀 파일을 만들었어요."),
        text_reply("엑셀 파일을 만들었어요."),
        text_reply("엑셀 파일을 만들었어요."),
        text_reply("엑셀 파일을 만들었어요."),
        text_reply("엑셀 파일을 만들었어요."),
    ])
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    accepted = chat(client, f"{shop[0]}/long 의 접수 번호를 엑셀 파일로 만들어 줘")
    wait_for_task(client, accepted["task_id"], "completed")
    items = client.get("/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}).json()["items"]
    answer = next(m for m in items if m["role"] == "assistant")
    print("ANSWER", answer["text"], [f["name"] for f in answer["attachments"]], "CALLS", len(sent))
    assert "붙은 파일 없음" in answer["text"] or len(sent) > 3
