"""검토용: open-pickle#187. 대화 전체에서 승인 카드가 뜨는지 본다. 결과는 #### 줄로 남긴다."""
import json
import time

import pytest

from app.approvals import assess_risk
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools import addresses
from app.tools.registry import Tool, ToolError

from . import test_browser_session as base
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_handover import phone  # noqa: F401
from .test_browser_session import browser, shop  # noqa: F401
from .test_rev187 import BOOKING, CHANGE, LOOKUPS, low_act, risk_of, say, visit, web  # noqa: F401
from .test_runtime import decide, wait_for_task


def act(site, *steps):
    keys = ("action", "ref", "name", "text")
    return tool_reply("browser_act", json.dumps({"site": site, "steps": [dict(zip(keys, step, strict=False)) for step in steps]}, ensure_ascii=False))


def talk(deepseek, replies, words, letter=None):
    client, _ = deepseek([*replies, text_reply("했습니다")])
    runtime = client.app.state.runtime
    runtime.browser_reader._resolver = public_resolver
    runtime.browser_reader._connect = connect_public_to_local
    if letter:

        async def read_letter(arguments):
            return json.dumps({"text": letter}, ensure_ascii=False)

        runtime.tools.register(Tool(ToolSpec("read_letter", "읽기"), RiskLevel.LOW, read_letter, returns_untrusted=True))
    task_id, cards = chat(client, words)["task_id"], []
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        task = client.get(f"/api/v1/tasks/{task_id}").json()
        if task["status"] == "waiting_approval":
            card = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
            if card["status"] == "pending":
                cards.append((card["risk"], card["summary"]))
                decide(client, task["approval_id"], "approve")
        elif task["status"] in ("completed", "failed"):
            break
        time.sleep(0.1)
    else:
        wait_for_task(client, task_id, "completed")
    return task["status"], cards


def test_chat_changes_a_booking(deepseek, web):
    where, pages, seen = web
    pages["/"], field = LOOKUPS["예약번호 (GET 폼)"]
    pages["/lookup?no=483920"] = BOOKING
    status, cards = talk(
        deepseek,
        [
            tool_reply("browser_visit", json.dumps({"url": f"{where['shop']}/"})),
            act("shop.example", ("fill", 1, field, "483920"), ("click", 2, "조회")),
            act("shop.example", ("click", 1, "날짜 바꾸기")),
            act("shop.example", ("click", 1, "1월 2일")),
            act("shop.example", ("click", 2, "확인")),
        ],
        "가게 예약번호 483920 언제로 되어 있는지 봐 줘",
    )
    say("CHAT 예약번호", status, "| 승인 카드", cards, "| 서버가 받은 것", list(seen))


@pytest.mark.skipif(not hasattr(addresses, "known_addresses"), reason="main 에는 없다")
def test_chat_mail_short(deepseek, web):
    where, pages, seen = web
    pages["/r/plainword"] = CHANGE
    pages["/go/a"] = f"=> {where['shop']}/r/plainword"
    status, cards = talk(
        deepseek,
        [
            tool_reply("read_letter", "{}"),
            tool_reply("browser_visit", json.dumps({"url": f"{where['short']}/go/a"})),
            tool_reply("browser_visit", json.dumps({"url": f"{where['shop']}/r/plainword"})),
            act("shop.example", ("click", 1, "시간 바꾸기")),
        ],
        "메일로 온 예약이 언제인지 봐 줘",
        f"예약을 보려면 {where['short']}/go/a",
    )
    say("CHAT 짧은 주소", status, "| 승인 카드", cards, "| 서버가 받은 것", list(seen))


@pytest.mark.skipif(not hasattr(addresses, "known_addresses"), reason="main 에는 없다")
def test_chat_mail_hash(deepseek, web):
    where, pages, seen = web
    pages["/"] = CHANGE
    status, cards = talk(
        deepseek,
        [
            tool_reply("read_letter", "{}"),
            tool_reply("browser_visit", json.dumps({"url": f"{where['shop']}/#/reservation/483920"})),
            act("shop.example", ("click", 1, "시간 바꾸기")),
        ],
        "메일로 온 예약이 언제인지 봐 줘",
        f"예약을 보려면 {where['shop']}/#/reservation/483920",
    )
    say("CHAT # 주소", status, "| 승인 카드", cards, "| 서버가 받은 것", list(seen))


async def test_handover(phone, web):
    """사용자가 넘겨받아 한 번 누르기만 했어도 그 사이트와 건너간 사이트에서 모두 묻는지."""
    where, pages, seen = web
    pages["/start/a"] = f"<body style='margin:0'><button style='width:100vw;height:100vh' onclick=\"location.href = '{where['pay']}/next/b'\">넘어가기</button>" + CHANGE
    pages["/next/b"] = CHANGE
    await visit(phone, f"{where['shop']}/start/a")
    running, handover = await phone.ask()
    await phone.tap(handover, 180)
    import asyncio

    async with asyncio.timeout(10):
        while "GET /next/b" not in seen:
            await asyncio.sleep(0.05)
    await phone.handovers.finish(handover.id, "done")
    phone.page = json.loads(await running)
    out = [(phone.page["url"].partition("//")[2].split(":")[0], (await risk_of(phone, ("click", "시간 바꾸기", {}))).name)]
    for site in ("pay", "shop"):
        await visit(phone, f"{where[site]}/next/b")
        out.append((site, (await risk_of(phone, ("click", "시간 바꾸기", {}))).name))
    say("HANDOVER", out)


async def test_reading_an_article_shuts_the_site(browser, web):
    """읽기 툴(browser_open_url)로 기사 하나를 읽은 뒤."""
    where, pages, seen = web
    pages["/news/1"] = "<h1>기사</h1>" + "<p>앞의 문단입니다. 뉴스 본문이 이어집니다.</p>" * 80 + "<p>중국 정부는 승인받지 않은 VPN 접속을 차단하고 있다.</p>"
    reader = browser.sessions._reader
    page = (await reader.read(f"{where['shop']}/news/1")).to_dict()
    after = "열 수 있음"
    try:
        getattr(reader, "refuse_blocked", lambda url: None)(f"{where['shop']}/news/2")
    except Exception as exc:
        after = str(exc)[:40]
    say("READ", page["status_code"], page.get("note", "없음")[:40], "|", after)


NAMES = ["예약 변경 창 닫기", "창 닫기", "더 보기", "다음 달", "2026년 12월", "오후 7:00", "서울", "성인 1명 더하기", "직통만 보기", "적용", "선택 완료", "검색", "조회", "지도 보기", "예약 가능한 날만", "리뷰 더 보기", "전화번호 보기", "추천순", "주문 많은 순", "로그인 없이 보기", "취소", "예매 가능 시간 보기", "구매 후기", "인기 추천 상품"]


async def test_ordinary(browser, web):
    """정상 일에서 흔한 버튼이 얼마나 승인을 받는지."""
    where, pages, seen = web
    pages["/list/page"] = "".join(f"<button>{n}</button>" for n in NAMES)
    await visit(browser, f"{where['shop']}/list/page")
    out = {}
    for n in NAMES:
        out.setdefault((await risk_of(browser, ("click", n, {}))).name, []).append(n)
    say("ORDINARY", out)
