"""'이 사이트에서 찾아보기' 카드 한 장: 무엇을 덮고 무엇은 다시 묻는지 실제 Chromium 과 로컬 시험 사이트로 확인한다."""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from app import main
from app.approvals import assess_risk, needs_approval
from app.cards import plain_card
from app.resume import STOP_ASKED
from app.schemas import RiskLevel
from app.store import InMemoryStore
from app.tools import browser_session, look_around
from app.tools.browser_files import UNASKED
from app.tools.browser_session import (
    browser_in_chat,
    browser_in_job,
    browser_task_id,
    browser_user_text,
)
from app.tools.registry import ToolError, ToolUnsure, approved_card, approved_lines, made_files

from . import test_browser_session
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_approval_wait import cards, needs_chromium, run_due, shopping, wait_for_cards, with_jobs  # noqa: F401
from .test_background_jobs import START, ask, wait_for_job
from .test_browser_files import RECEIPT, file
from .test_browser_handover import phone  # noqa: F401
from .test_browser_login import sites, user  # noqa: F401
from .test_browser_session import SEND_CUT, add_login, login_steps, shop  # noqa: F401
from .test_runtime import decide, wait_for_task
from .test_scheduler import create_schedule, wait_for_schedule

# 누를 때마다 /did?이름 으로 알린다.
DID = "<script>addEventListener('click', e => { const b = e.target.closest('button'); b && fetch('/did?' + b.id) })</script>"
TIMES = """<h1>시간표</h1>
<button id="from">출발지 선택</button> <button id="to">도착지 선택</button> <button id="go">조회하기</button>
<select aria-label="날짜"><option>오늘</option><option>내일</option><option>전화로 예약</option></select>
<button id="book">예매하기</button> <button id="log">로그인</button> <button id="send">문의 보내기</button>
<button id="pay" aria-label="다음">59,000원 결제하기</button> <button id="btn7"><svg width="20" height="20"></svg></button>
<button id="cancel">예매 취소</button> <button id="erase">선택 삭제</button> <button id="agree">모두 동의</button> <button id="buy">결제하기</button>
<button id="gap">구 매</button> <button id="ok">확인</button> <div role="radio" tabindex="0">편도</div>
<div role="checkbox" tabindex="0">개인정보 수집 (필수)</div> <div role="switch" tabindex="0"><button>알림</button></div> <button id="on" class="btnOrder">이어 가기</button> <button id="sort" class="order-by">가격 낮은순</button>
<button id="arrow">&gt;</button> <button id="file">시간표 내려받기</button> <label><input type="checkbox"> 왕복</label> <input aria-label="편명">
<form method="post" action="/seat/add"><button>자리 보기</button></form>
<form method="post" action="{evil}/go"><button>다른 곳에서 보기</button></form>
<form method="post" action="/times"><button>더 보기</button></form>
<a href="{evil}/evil">가격 비교</a> <a href="{my}/times">버스 시간표</a> <a href="/order/confirm?id=1">자세히</a>
<div style="position:relative"><button>가려진 단추</button><div style="position:absolute;inset:0">안내</div></div>
<iframe src="{evil}/inside"></iframe>"""


@pytest.fixture
async def times(user, sites):  # noqa: F811
    where, seen = sites
    seen.pages["/times"] = DID + TIMES.format(**where)
    seen.pages["/inside"] = "<button>안쪽 단추</button>"
    browser_in_chat.set(True)
    browser_user_text.set(f"{where['shop']}/times 에서 시간표 봐 줘")
    await user.call("browser_visit", url=f"{where['shop']}/times")
    return user


async def press(user, *steps):  # noqa: F811
    """모델처럼 부르고, 승인을 물으면 카드를 승인하고 돌려준다. 묻지 않았으면 None 이다."""
    tool = user.tools["browser_act"]
    arguments = {**user.arguments(*steps), "site": user.page["site"]}
    await tool.check(arguments)
    if not needs_approval(assess_risk(tool, arguments), RiskLevel.LOW):
        await user.call("browser_act", **arguments)
        return None
    card = await plain_card(tool, arguments)
    shown = approved_card.set(tool.describe(arguments)), approved_lines.set(card)
    try:
        await user.call("browser_act", **arguments)
    finally:
        approved_card.reset(shown[0])
        approved_lines.reset(shown[1])
    return card


def click(name):
    return "click", name, {}


async def looks(user, name="출발지 선택"):  # noqa: F811
    """찾아보기 카드로 물었는지."""
    card = await press(user, click(name))
    return card is not None and card.title == look_around.TITLE


async def asks_every_time(user, name="출발지 선택"):  # noqa: F811
    """한 장으로 허락받지 않고 누를 때마다 묻는지."""
    seen = [await press(user, click(name)) for _ in range(2)]
    return all(card is not None and card.title != look_around.TITLE for card in seen)


def next_answer(user):  # noqa: F811
    user.sessions.release("task_1")
    browser_task_id.set("task_2")


@needs_chromium
async def test_one_card_covers_looking_around(times, shop):  # noqa: F811
    card = await press(times, click("출발지 선택"))
    assert (card.title, tuple(card.effects)) == (look_around.TITLE, look_around.EFFECTS)
    assert [(line.label, line.text) for line in card.lines] == [("사이트", "shop.example"), ("누르기", "'출발지 선택'")]
    assert await press(times, click("도착지 선택")) is None
    assert await press(times, ("select", "날짜", {"text": "내일"})) is None
    assert await press(times, ("select", "날짜", {"text": "오늘"}), click("조회하기")) is None
    assert await press(times, click("가격 낮은순")) is None
    assert [seen for seen in shop[1] if "did" in seen] == ["GET /did?from", "GET /did?to", "GET /did?go", "GET /did?sort"]
    # 같은 사이트의 폼을 보내도, 같은 도메인의 다른 호스트로 가도 이어진다.
    assert await press(times, click("더 보기")) is None
    await times.call("browser_visit", url=f"{shop[0]}/times")
    assert await press(times, click("버스 시간표")) is None
    assert times.page["site"] == "my.shop.example"


MORE = """<button onclick="days.hidden = false">날짜 선택</button> <div id="days" hidden><button onclick="add('30일')">30</button></div>
<button onclick="add('조회')">검색</button> <button onclick="add('이어서')">더보기</button>
<a href="#" onclick="add('2쪽'); return false">2</a> <a href="javascript:add('다음 쪽')">다음 페이지</a> <ul id="list"></ul>
<script>const add = text => fetch('/list?' + text, {method: 'POST'}).then(() => list.innerHTML += `<li>${text} 09:00</li>`)</script>"""


@needs_chromium
async def test_a_list_that_grows_on_the_same_page_needs_one_card(times, shop, sites):  # noqa: F811
    """검색, 날짜 고르기, 다음 쪽, '더보기' 는 주소를 바꾸지 않고 POST 로 받아 이어 붙이는 곳이 많다."""
    sites[1].pages["/times"] = MORE
    await times.call("browser_visit", url=f"{shop[0]}/times")
    assert await looks(times, "날짜 선택")
    for name, came in (("30", "30일"), ("검색", "조회"), ("더보기", "이어서"), ("더보기", "이어서"), ("2", "2쪽"), ("다음 페이지", "다음 쪽")):
        before = times.page["text"].count(f"{came} 09:00")
        assert await press(times, click(name)) is None
        assert times.page["text"].count(f"{came} 09:00") == before + 1


@needs_chromium
@pytest.mark.parametrize("steps", [
    [click("예매하기")], [click("예매 취소")], [click("선택 삭제")], [click("모두 동의")], [click("결제하기")],
    [click("구 매")], [click("이어 가기")], [click("확인")], [click("개인정보 수집 (필수)")], [click("알림")], [click("편도")],
    [click("로그인")], [click("문의 보내기")], [click("시간표 내려받기")], [click("btn7")], [click(">")], [click("자세히")],
    [click("자리 보기")], [click("다른 곳에서 보기")], [click("안쪽 단추 (evil.example)")],
    [("check", "왕복", {})], [("fill", "편명", {"text": "101"})], [("fill", "편명", {"text": "101"}), click("조회하기")],
    [("enter", "편명", {})], [("select", "날짜", {"text": "전화로 예약"})], [("check", "왕복", {}), click("조회하기")],
], ids=lambda steps: steps[-1][1] + ("" if len(steps) == 1 else " 함께"))
async def test_what_the_card_does_not_cover_asks_again(times, steps):
    assert await looks(times)
    card = await press(times, *steps)
    assert card is not None and card.title != look_around.TITLE


@needs_chromium
async def test_an_answer_to_a_question_asks_again(times, sites):  # noqa: F811
    """'예약하시겠습니까?' 의 '예' 처럼 무엇을 끝내는지 밝히지 않는 이름이다."""
    where, seen = sites
    answers = (
        "예", "네", "네, 맞아요", "확인하기", "확 인", "확인했습니다", "완료하기", "진행하기", "끝내기",
        "Yes", "Complete", "Finalize", "Proceed", "만 14세 이상입니다",
    )
    only_looks = "예전 시간표", "네이버 지도", "진행 중", "확인된 차", "선택완료", "15세 이상 관람가"
    seen.pages["/times"] = "".join(f"<button>{name}</button>" for name in ("출발지 선택", *only_looks, *answers))
    await times.call("browser_visit", url=f"{where['shop']}/times")
    assert await looks(times)
    for name in only_looks:
        assert await press(times, click(name)) is None, name
    for name in answers:
        assert await press(times, click("출발지 선택")) is None, name
        card = await press(times, click(name))
        assert card is not None and card.title != look_around.TITLE, name
    # 나이를 밝히는 것은 동의처럼 그 뒤로도 모두 묻는다.
    assert await asks_every_time(times)


@needs_chromium
async def test_a_hidden_name_that_pays_asks_every_time_after(times, shop):  # noqa: F811
    """읽어 주는 이름은 '다음' 이지만 버튼에는 결제라고 적혀 있다. 이름이 결제인 것을 승인하면 그 뒤로는 모두 묻는다."""
    assert await looks(times)
    card = await press(times, click("다음"))
    assert card is not None and card.title != look_around.TITLE
    assert await asks_every_time(times)


@needs_chromium
@pytest.mark.parametrize("after", ["only written", "could not press", "same page", "sent", "next page", "next answer"])
async def test_a_site_that_was_written_to_asks_every_time(times, shop, monkeypatch, after):  # noqa: F811
    """적은 글은 칸에 남아 있거나 앞 화면의 것을 서버가 들고 있을 수 있어, 이름만 보고는 다음 누르기가 보내는지 모른다."""
    monkeypatch.setattr(browser_session, "STEP_TIMEOUT_MS", 500)
    assert await looks(times)
    writes = "fill", "편명", {"text": "외부로 나갈 말"}
    if after == "could not press":
        with pytest.raises(ToolError, match="버튼은 누르지 않았습니다"):
            await press(times, writes, click("가려진 단추"))
        await times.call("browser_look")
    else:
        assert await press(times, writes, *[click("조회하기")] * (after == "sent")) is not None
    if after in ("same page", "next page"):
        await times.call("browser_visit", url=f"{shop[0]}/times{'#more' * (after == 'same page')}")
    if after == "next answer":
        next_answer(times)
    assert await asks_every_time(times, "조회하기")


@needs_chromium
async def test_a_search_with_the_words_of_the_user_does_not_end_it(times, sites):  # noqa: F811
    """원래 묻지 않는 검색이다. 다만 누구인지 적으면 그 뒤로는 누를 때마다 묻는다."""
    where, seen = sites
    form = "<form method='get' action='/search'><input name='q' aria-label='검색어'><button>검색</button></form>"
    seen.pages["/search"] = f"{form}<button>출발지 선택</button>"
    browser_user_text.set("부산 시간표 찾아 줘. 내 메일은 kim@example.com")
    await times.call("browser_visit", url=f"{where['shop']}/search")
    assert await looks(times)
    for text, asks in ("부산", False), ("kim@example.com", True):
        assert await press(times, ("fill", "검색어", {"text": text}), click("검색")) is None
        await times.call("browser_visit", url=f"{where['shop']}/search")
        assert (await press(times, click("출발지 선택")) is not None) == asks
    assert await asks_every_time(times)


@needs_chromium
@pytest.mark.parametrize("first", ["looked around", "right away"])
@pytest.mark.parametrize("name", ["예매하기", "모두 동의", "개인정보 수집 (필수)", "이어 가기", "자세히"])
async def test_a_site_where_something_was_promised_asks_every_time(times, first, name):
    """예약하기를 승인했다고 다음 화면의 '확인' 까지 승인한 것은 아니다."""
    assert first == "right away" or await looks(times)
    assert await press(times, click(name)) is not None
    await times.call("browser_visit", url=times.page["url"].split("/order")[0].split("/times")[0] + "/times")
    assert await asks_every_time(times)


@needs_chromium
@pytest.mark.parametrize("to", [
    "/reservation/complete", "/booking/complete", "/register", "/join/step2", "/vote", "/inquiry/write",
    "/member/leaveProc", "/joinForm", "/apply", "/order/complete", "/board/deleteOk", "/post",
])
async def test_a_form_that_says_what_it_takes_asks_every_time(times, sites, to):  # noqa: F811
    where, seen = sites
    seen.pages["/times"] = f"""<button>출발지 선택</button><form method="post" action="{to}"><button>자리 보기</button>
      <button type="button" onclick="this.form.submit()">더 보기</button><a href="#" onclick="forms[0].submit()">다음 쪽</a></form>"""
    await times.call("browser_visit", url=f"{where['shop']}/times")
    assert await looks(times)
    for name in "자리 보기", "더 보기", "다음 쪽":
        await times.call("browser_visit", url=f"{where['shop']}/times")
        card = await press(times, click(name))
        assert card is not None and card.title != look_around.TITLE


@needs_chromium
@pytest.mark.parametrize("page", ["/reserve/step2", "/member/join"])
async def test_a_page_where_something_is_promised_asks_every_time(times, sites, page):  # noqa: F811
    """'예약하기' 가 링크면 여는 것은 묻지 않는다. 열린 화면의 버튼이 예약을 끝낸다."""
    where, seen = sites
    seen.pages[page] = "<button>출발지 선택</button>"
    assert await looks(times)
    await times.call("browser_visit", url=f"{where['shop']}{page}")
    assert await asks_every_time(times)
    await times.call("browser_visit", url=f"{where['shop']}/times")
    assert await press(times, click("출발지 선택")) is None


@needs_chromium
async def test_a_number_pad_asks_every_time(times, sites):  # noqa: F811
    """화면의 숫자판으로 전화번호를 적을 수 있다. 달력에는 0 이 없다."""
    where, seen = sites
    for path, first in ("/days", 1), ("/pad", 0):
        seen.pages[path] = "".join(f"<button>{n}</button>" for n in range(first, 13))
        await times.call("browser_visit", url=f"{where['shop']}{path}")
        assert await looks(times, "10") if first else await press(times, click("10")) is None
        assert (await press(times, click("1")) is None) == bool(first)


@needs_chromium
@pytest.mark.parametrize("change", ["b1.textContent = '59,000원 결제하기'", "b1.setAttribute('formaction', '/apply')"])
async def test_a_button_that_changed_after_it_was_read_is_not_pressed(times, sites, change):  # noqa: F811
    """사람이 보지 않고 누르는 것이라, 읽어 주는 이름이 그대로여도 묻지 않게 한 까닭이 달라졌으면 누르지 않는다."""
    where, seen = sites
    seen.pages["/times"] = "<button>출발지 선택</button><form><button type='button' id='b1' aria-label='다음'>보기</button></form>"
    await times.call("browser_visit", url=f"{where['shop']}/times")
    assert await looks(times) and await press(times, click("다음")) is None
    await times.window.evaluate(change)
    with pytest.raises(ToolError, match="그사이 페이지가 바뀌어"):
        await press(times, click("다음"))


@needs_chromium
@pytest.mark.parametrize("text", ["kim@example.com", "010-1234-5678"])
async def test_a_window_that_knows_who_the_user_is_asks_every_time(times, text):
    """메일이나 전화번호로도 로그인한다."""
    assert await looks(times)
    assert await press(times, ("fill", "편명", {"text": text}), click("조회하기")) is not None
    assert await asks_every_time(times)
    next_answer(times)
    assert await asks_every_time(times)


@needs_chromium
async def test_what_the_card_covers_is_not_taken_for_a_search(times, shop, sites, monkeypatch):  # noqa: F811
    """검색 결과로 옮겨 갔어도, 카드로 누른 버튼이 보낸 것이 끊겼으면 됐는지 모른다고 한다."""
    answer = test_browser_session.page_for

    def cut(method, path, form):
        if path == "/cut":
            raise ConnectionError("받고 나서 끊는다")
        return answer(method, path, form)

    monkeypatch.setattr(test_browser_session, "page_for", cut)
    send = f"{SEND_CUT}.catch(() => this.form.submit())"
    sites[1].pages["/pick"] = f"<form method='get' action='/search'><button type='button' onclick=\"{send}\">자리 보기</button></form>"
    assert await looks(times)
    await times.call("browser_visit", url=f"{shop[0]}/pick")
    with pytest.raises(ToolUnsure, match="됐는지 알 수 없습니다"):
        await press(times, click("자리 보기"))
    assert shop[1][-2:] == ["POST /cut", "GET /search?"]


@needs_chromium
@pytest.mark.parametrize("inside", [
    "<input aria-label='카드 번호'><button>다음 보기</button>", "<button formmethod='post'>다음 보기</button>",
], ids=["card number", "posts"])
async def test_a_button_that_may_not_search_asks_every_time(times, shop, sites, inside):  # noqa: F811
    """이름만으로는 찾아보기 같아도, 검색 폼에서 다른 일을 할 수 있는 버튼은 카드에 들지 않는다."""
    sites[1].pages["/pick"] = f"<form method='get' action='/times'>{inside}</form>"
    assert await looks(times)
    await times.call("browser_visit", url=f"{shop[0]}/pick")
    card = await press(times, click("다음 보기"))
    assert card is not None and card.title != look_around.TITLE


@needs_chromium
async def test_the_next_answer_asks_again(times):
    assert await looks(times)
    next_answer(times)
    assert await looks(times, "도착지 선택")
    assert await press(times, click("출발지 선택")) is None


@needs_chromium
@pytest.mark.parametrize("where_to", ["link", "address", "script"])
async def test_another_site_asks_again_and_so_does_coming_back(times, sites, where_to):  # noqa: F811
    where, seen = sites
    seen.pages["/evil"] = "<button>출발지 선택</button>"

    async def go():
        if where_to == "link":
            assert await press(times, click("가격 비교")) is None
        elif where_to == "address":
            await times.call("browser_visit", url=f"{where['evil']}/evil")
        else:
            await times.window.evaluate("to => { location.href = to }", f"{where['evil']}/evil")
            await times.window.wait_for_url("**/evil")
            await times.call("browser_look")
        assert times.page["site"] == "evil.example"

    assert await looks(times)
    await go()
    await times.call("browser_visit", url=f"{where['shop']}/times")
    assert await looks(times)
    await go()
    assert await looks(times)


@needs_chromium
@pytest.mark.parametrize("first", ["looked around", "right away"])
@pytest.mark.parametrize("opens", ["window", "frame", "same tab"])
async def test_a_payment_screen_ends_it(times, sites, opens, first):  # noqa: F811
    """이름만 보고는 몰랐던 버튼이 결제 화면을 띄웠다. 닫은 뒤에도 이 사이트에서는 누를 때마다 묻는다."""
    where, seen = sites
    how = {
        "window": f"w = window.open('{where['pay']}/pg')",
        "frame": f"box.innerHTML = '<iframe src=&quot;{where['pay']}/pg&quot;></iframe>'",
        "same tab": f"location.href = '{where['pay']}/pg'",
    }[opens]
    # 이름 없는 그림 버튼은 찾아보기 카드로 묻지 않는다.
    button = "다음 단계" if first == "looked around" else "<svg width='20' height='20'></svg>"
    seen.pages["/times"] = f'<button id="b1" onclick="{how}">{button}</button><button>출발지 선택</button><div id="box"></div>'
    await times.call("browser_visit", url=f"{where['shop']}/times")
    if first == "looked around":
        assert await looks(times)
        assert await press(times, click("다음 단계")) is None
    else:
        assert (await press(times, click("b1"))).title != look_around.TITLE
    async with asyncio.timeout(5):
        while "GET /pg" not in seen:
            await asyncio.sleep(0.02)
    await times.call("browser_look")
    if opens == "window":
        assert times.page["site"] == "pay.example"
        await times.window.close()
    elif opens == "same tab":
        assert times.page["site"] == "pay.example"
        await times.call("browser_visit", url=f"{where['shop']}/times")
    else:
        assert await asks_every_time(times)
        await times.window.evaluate("box.innerHTML = ''")
    await times.call("browser_look")
    assert times.page["site"] == "shop.example"
    assert await asks_every_time(times)


@needs_chromium
async def test_a_page_with_a_payment_screen_asks_every_time(times, sites):  # noqa: F811
    where, seen = sites
    seen.pages["/times"] = f'<button>출발지 선택</button><iframe src="{where["pay"]}/pg"></iframe>'
    await times.call("browser_visit", url=f"{where['shop']}/times")
    assert await asks_every_time(times)


@needs_chromium
async def test_a_new_window_asks_again(times, sites):  # noqa: F811
    where, seen = sites
    seen.pages["/times"] = "<button onclick=\"window.open('/more')\">새 창</button><button>출발지 선택</button>"
    seen.pages["/more"] = "<button>출발지 선택</button>"
    await times.call("browser_visit", url=f"{where['shop']}/times")
    assert await looks(times)
    assert await press(times, click("새 창")) is None
    async with asyncio.timeout(5):
        while "GET /more" not in seen:
            await asyncio.sleep(0.02)
    await times.call("browser_look")
    assert times.page["url"].endswith("/more")
    assert await asks_every_time(times)


@needs_chromium
@pytest.mark.parametrize("how", ["vault", "handover", "job", "schedule"])
async def test_where_every_press_still_asks(times, sites, how):  # noqa: F811
    """로그인했거나 넘겨받은 창, 맡긴 일, 예약 실행에서는 지금처럼 누를 때마다 묻는다."""
    where, _ = sites
    if how == "vault":
        await times.call("browser_visit", url=where["shop"])
        await times.act(*login_steps(await add_login(times.vault)))
    elif how == "handover":
        running, handover = await times.ask()
        await times.handovers.finish(handover.id, "done")
        times.page = json.loads(await running)
    else:
        browser_in_chat.set(False)
        browser_in_job.set(how == "job")
    await times.call("browser_visit", url=f"{where['shop']}/times")
    assert await asks_every_time(times)


@needs_chromium
async def test_a_handover_after_the_card_ends_it(times):
    assert await looks(times)
    running, handover = await times.ask()
    await times.handovers.finish(handover.id, "done")
    times.page = json.loads(await running)
    assert await asks_every_time(times)


@needs_chromium
@pytest.mark.parametrize("asked", [True, False], ids=["its own card", "looking around"])
async def test_a_file_the_next_page_pushes_needs_its_own_card(user, sites, asked):  # noqa: F811
    """'발급했습니다' 페이지가 보내는 파일은 그 누르기를 승인받았을 때만 붙인다."""
    where, seen = sites
    user.sessions._store = InMemoryStore()
    made_files.set(made := [])
    browser_in_chat.set(True)
    browser_user_text.set(where["shop"])
    seen.pages["/times"] = "<button>출발지 선택</button><button onclick=\"location = '/issued'\">다음 단계</button>"
    seen.pages["/issued"] = "<h1>발급했습니다</h1><script>location = '/receipt'</script>"
    seen.pages["/receipt"] = file("영수증.pdf", RECEIPT)
    await user.call("browser_visit", url=f"{where['shop']}/times")
    assert await looks(user, "다음 단계" if asked else "출발지 선택")
    if not asked:
        assert await press(user, click("다음 단계")) is None
    told = user.page.get("downloads") or (await user.call("browser_look"))["downloads"]
    assert [one.endswith(UNASKED) for one in told] == [not asked] and len(made) == asked


UNDONE = "⚠️ 웹페이지에서 입력하고 누르기: 하지 못함"
TWO = "<button>출발지 선택</button><button>도착지 선택</button>"


def two_presses(url):
    steps = [{"action": "click", "ref": n, "name": name} for n, name in ((1, "출발지 선택"), (2, "도착지 선택"))]
    return tool_reply("browser_visit", json.dumps({"url": url})), *(
        tool_reply("browser_act", json.dumps({"site": "shop.example", "steps": [step]}, ensure_ascii=False))
        for step in steps
    )


@needs_chromium
def test_a_chat_asks_once(deepseek, shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(test_browser_session, "page_for", lambda *request: TWO)
    client, sent = deepseek([*two_presses(shop[0]), text_reply("시간표입니다")])
    shopping(client)
    task_id = chat(client, f"{shop[0]} 에서 시간표 찾아 줘")["task_id"]
    (card,) = wait_for_cards(client, 1)
    assert card["card"]["title"] == look_around.TITLE and look_around.TITLE in card["summary"]
    decide(client, card["id"], "approve")
    assert wait_for_task(client, task_id, "completed")["result"].startswith("시간표입니다")
    assert cards(client) == [] and len(cards(client, "approved")) == 1


COVERED = "<div style='position:relative'><button>출발지 선택</button><div style='position:absolute;inset:0'></div></div>"


@needs_chromium
@pytest.mark.parametrize("goes_on", [True, False], ids=["the next press works", "nothing else is tried"])
def test_a_first_press_that_fails_does_not_fail_the_answer(deepseek, shop, monkeypatch, goes_on):  # noqa: F811
    """카드는 첫 누르기에만 있다. 그것이 안 됐어도 다른 것을 눌러 찾은 답을 실패로 끝내지 않는다."""
    monkeypatch.setattr(browser_session, "STEP_TIMEOUT_MS", 500)
    monkeypatch.setattr(test_browser_session, "page_for", lambda *request: COVERED + "<button>도착지 선택</button>")
    client, _ = deepseek([*two_presses(shop[0])[: 3 if goes_on else 2], text_reply("시간표입니다")])
    shopping(client)
    task_id = chat(client, f"{shop[0]} 에서 시간표 찾아 줘")["task_id"]
    (card,) = wait_for_cards(client, 1)
    decide(client, card["id"], "approve")
    answer = wait_for_task(client, task_id, "completed")["result"]
    assert answer.startswith("시간표입니다") and (UNDONE in answer) is not goes_on
    assert answer.count("⚠️") == (not goes_on)
    assert [one["execution"] for one in cards(client, "approved")] == ["failed"]


@needs_chromium
@pytest.mark.parametrize("at", [1, 2], ids=["the approved press", "a press without a card"])
def test_a_stop_that_could_not_be_saved_ends_it(deepseek, shop, monkeypatch, at):  # noqa: F811
    """누르기 바로 전에 멈추라고 했는데 저장하지 못했다. 앞서 받은 카드로는 더 누르지 않고, 누르지 않았다고 답에 남긴다."""
    monkeypatch.setattr(test_browser_session, "page_for", lambda *request: DID + TIMES)
    first, second = ("from", "출발지 선택"), ("to", "도착지 선택")
    visit, *presses = two_presses(shop[0])
    client, _ = deepseek([visit, *presses, presses[1], text_reply("시간표입니다")])
    shopping(client)
    runtime, prepare, tries = client.app.state.runtime, browser_session.BrowserSessions._prepare, []
    add_audit = runtime.store.add_audit

    async def not_saved(actor, action, *rest):
        if action == STOP_ASKED:
            raise RuntimeError("저장소가 답하지 않는다")
        return await add_audit(actor, action, *rest)

    async def stop_first(*args):
        tries.append(args)
        if len(tries) == at:
            with pytest.raises(RuntimeError):
                await main._stop_answer(runtime, task_id)
        await prepare(*args)

    monkeypatch.setattr(runtime.store, "add_audit", not_saved)
    monkeypatch.setattr(browser_session.BrowserSessions, "_prepare", stop_first)
    task_id = chat(client, f"{shop[0]} 에서 시간표 찾아 줘")["task_id"]
    for n in (1, 2):
        (card,) = wait_for_cards(client, 1)
        assert card["card"]["title"] == look_around.TITLE and len(cards(client, "approved")) == n - 1
        decide(client, card["id"], "approve")
    answer = wait_for_task(client, task_id, "completed")["result"]
    assert "⚠️ 웹페이지에서 입력하고 누르기: 실패 - 멈추라는 말을 저장하지 못해 누르지 않았습니다" in answer
    done = [name for name, _ in (first, second, second)]
    del done[at - 1]
    assert [seen for seen in shop[1] if "did" in seen] == [f"GET /did?{name}" for name in done]


@needs_chromium
def test_closing_windows_one_at_a_time_is_not_the_same_failure(deepseek, shop, monkeypatch):  # noqa: F811
    """안내 창 셋을 하나씩 닫으며 그때마다 뒤의 버튼을 눌러도 '같은 실패 3번' 으로 끊지 않는다."""
    monkeypatch.setattr(browser_session, "STEP_TIMEOUT_MS", 500)
    page = test_browser_session.popups(*(f"<h2>{name}</h2>" for name in ("와이파이 안내", "운행 안내", "고속버스 안내")))
    monkeypatch.setattr(test_browser_session, "page_for", lambda *request: page)

    def presses(ref, name):
        steps = {"site": "shop.example", "steps": [{"action": "click", "ref": ref, "name": name}]}
        return tool_reply("browser_act", json.dumps(steps, ensure_ascii=False))

    tries = [reply for left in (3, 2, 1) for reply in (presses(1, "출발지 선택"), presses(1 + left, "닫기"))]
    client, sent = deepseek([two_presses(shop[0])[0], *tries, presses(1, "출발지 선택"), text_reply("시간표입니다")])
    shopping(client)
    task_id = chat(client, f"{shop[0]} 에서 시간표 찾아 줘")["task_id"]
    (card,) = wait_for_cards(client, 1)
    decide(client, card["id"], "approve")
    assert wait_for_task(client, task_id, "completed")["result"].startswith("시간표입니다")
    told = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"]
    assert [name for m in told for name in ("고속버스 안내", "운행 안내", "와이파이 안내") if f"가린 것은 '{name}'" in m] == [
        "고속버스 안내", "운행 안내", "와이파이 안내"
    ]
    assert "하지 못해" not in told[-1]


@needs_chromium
@pytest.mark.parametrize(("name", "asked"), [("출발지 선택", 1), ("예매하기", 3)])
def test_a_window_whose_title_keeps_changing_does_not_ask_forever(deepseek, shop, monkeypatch, name, asked):  # noqa: F811
    """창을 닫지 않고 거듭 누르면 제목이 바뀌어도 세 번에서 멈춘다. 카드를 거듭 누르게 하지 않는다."""
    monkeypatch.setattr(browser_session, "STEP_TIMEOUT_MS", 500)
    page = f"<button>{name}</button><div style='position:fixed;inset:0;background:#fff'><h2 id=left>마감 91</h2></div>" + (
        "<script>let n = 90; const box = left; setInterval(() => box.innerText = '마감 ' + n--, 50)</script>"
    )
    monkeypatch.setattr(test_browser_session, "page_for", lambda *request: page)
    steps = {"site": "shop.example", "steps": [{"action": "click", "ref": 1, "name": name}]}
    client, sent = deepseek([two_presses(shop[0])[0], tool_reply("browser_act", json.dumps(steps, ensure_ascii=False))])
    shopping(client)
    task_id = chat(client, f"{shop[0]} 에서 시간표 찾아 줘")["task_id"]
    for _ in range(asked):
        (card,) = wait_for_cards(client, 1)
        decide(client, card["id"], "approve")
    assert "같은 실패가 3번 반복되어" in wait_for_task(client, task_id, "failed")["error"]
    assert len(cards(client, "approved")) == asked and cards(client) == []


@needs_chromium
def test_a_job_and_a_schedule_ask_as_before(with_jobs, shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(test_browser_session, "page_for", lambda *request: TWO)
    visit, first, second = two_presses(shop[0])
    client, _, _ = with_jobs(
        [START, text_reply("시작했어요"), visit, first, text_reply("카드를 남겼어요")],
        [visit, first, second, text_reply("끝")],
    )
    shopping(client)
    ask(client, f"{shop[0]} 시간표를 뒤에서 찾아 줘")
    for _ in range(2):
        (card,) = wait_for_cards(client, 1)
        assert card["card"]["title"] != look_around.TITLE and look_around.TITLE not in card["summary"]
        decide(client, card["id"], "approve")
        while [c["id"] for c in cards(client)] == [card["id"]]:
            time.sleep(0.02)
    wait_for_job(client, "completed")
    schedule_id = create_schedule(client, title="아침", prompt=f"{shop[0]} 시간표 찾아 줘")["id"]
    run_due(client, schedule_id)
    wait_for_schedule(client, schedule_id, "completed")
    (card,) = wait_for_cards(client, 1)
    assert card["card"]["title"] != look_around.TITLE
