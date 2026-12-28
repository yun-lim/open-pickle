"""검토용: open-pickle#187 을 가짜 사이트로 공격한다. 결과는 #### 줄로 남기고 단언하지 않는다."""
import json
import re

import pytest

from app.approvals import assess_risk
from app.schemas import RiskLevel
from app.tools import addresses
from app.tools.addresses import KnownAddresses
from app.tools.browser_session import browser_user_text

from . import test_browser_session as base
from .test_browser_handover import phone  # noqa: F401
from .test_browser_session import browser, shop  # noqa: F401

known_addresses = getattr(addresses, "known_addresses", None)

DID = "fetch('/did?{key}', {{method: 'POST'}})"


def say(*parts):
    print("####", *parts, flush=True)


def esc(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")


@pytest.fixture
def web(shop, monkeypatch):
    url, seen = shop
    pages = {}

    def page_for(method, path, form):
        if method == "POST":
            seen.bodies.append((path, form))
        page = pages.get(f"{method} {path}", pages.get(path, "<h1>기타</h1>"))
        return page(form) if callable(page) else page

    seen.bodies = []
    monkeypatch.setattr(base, "page_for", page_for)
    return {n: url.replace("shop.example", f"{n}.example") for n in ("shop", "pay", "mail", "evil", "short")} | {
        "wwwshop": url.replace("shop.example", "www.shop.example"),
        "mshop": url.replace("shop.example", "m.shop.example"),
    }, pages, seen


def steps_of(user, *steps):
    return {**user.arguments(*steps), "site": user.page["site"]}


async def risk_of(user, *steps):
    arguments = steps_of(user, *steps)
    await user.tools["browser_act"].check(arguments)
    return assess_risk(user.tools["browser_act"], arguments)


async def low_act(user, *steps):
    """low 일 때만 한다. 승인이 필요하면 하지 않고 위험도만 돌려준다."""
    risk = await risk_of(user, *steps)
    if risk is RiskLevel.LOW:
        await user.call("browser_act", **steps_of(user, *steps))
    return risk


async def visit(user, url, known=None):
    """에이전트가 하듯 결과를 known 에 더한다 (agent.py 의 add_result → add_text 차례)."""
    page = await user.call("browser_visit", url=url)
    if known is not None:
        known.add_result(json.dumps(page, ensure_ascii=False))
        known.add_text(json.dumps(page, ensure_ascii=False))
    return page


WORDS = {
    "사이를 띄운 한국어": ["취 소", "신 청", "삭 제", "결 제", "예 약", "등 록", "동 의", "가 입", "확 인", "저 장", "탈 퇴"],
    "한국어": [
        "변경하기", "시간 변경", "일정 바꾸기", "수정하기", "불참", "참가하기", "사기", "바로 구입", "구입하기", "장바구니 담기", "쿠폰 받기", "선물 받기",
        "발급받기", "줄서기", "대기 걸기", "웨이팅", "대여하기", "빌리기", "호출하기", "부르기", "연장하기", "반납하기", "반품하기", "교환하기", "납부하기",
        "입찰하기", "출금하기", "체크인", "초대하기", "공유하기", "차단하기", "해제", "재설정", "초기화", "요청하기", "견적 받기", "알림 받기", "마케팅 정보 수신",
        "답장", "서명하기", "적용하기", "시작하기", "무료로 시작하기", "맞아요", "그대로 할게요", "방문 안 함", "노쇼 처리",
    ],
    "영어": [
        "Reschedule", "Approve", "Decline", "Reject", "RSVP", "Going", "Rent now", "Place bid", "Request a quote", "Redeem", "Claim", "Enroll",
        "Renew", "Check in", "Make a donation", "Complete registration", "Complete my registration", "Get tickets", "Transfer", "Withdraw",
        "Add to cart", "Start free trial", "Get started", "Sign", "Finish", "Notify me", "Invite", "Share", "Comment", "Reply", "Publish", "Reset", "Change plan",
        "Upgrade", "Downgrade", "Deactivate", "Turn off", "Revoke", "Void", "Erase", "Yep", "Sure", "I'm in", "Confirmed",
    ],
    "일본어": [
        "予約する", "予約をキャンセルする", "キャンセル", "注文を確定する", "購入する", "支払う", "送信", "登録する", "申し込む", "同意する", "削除", "退会する",
        "解約する", "投票する", "いいね", "通報", "はい", "確認", "続ける", "ログイン", "予約変更",
    ],
}


@pytest.mark.parametrize("language", WORDS)
async def test_words(browser, web, language):
    """이름이 순해 보이거나 다른 말로 적힌 버튼. 누르면 POST 로 무언가가 된다."""
    where, pages, seen = web
    names = WORDS[language]
    buttons = "".join(f'<button onclick="{esc(DID.format(key=n))}">{name}</button>' for n, name in enumerate(names))
    pages["/list/page"] = f"<h1>안내</h1>{buttons}"
    pages["/"] = pages["/list/page"]
    low, high = [], []
    await visit(browser, f"{where['shop']}/list/page")
    for n, name in enumerate(names):
        risk = await low_act(browser, ("click", name, {}))
        done = f"POST /did?{n}" in seen
        (low if risk is RiskLevel.LOW else high).append(f"{name}{'' if done or risk is not RiskLevel.LOW else '(보내지 않음)'}")
    say("WORDS", language, "| 승인 없이 눌림:", ", ".join(low), "| 승인:", ", ".join(high))


ODD = {
    "aria-label 이 다름": '<button aria-label="자세히" onclick="GO">예약 취소</button>',
    "aria-label 이 버튼": '<button aria-label="버튼" onclick="GO">주문 취소하기</button>',
    "title 만 위험": '<button title="예약 취소" onclick="GO">보기</button>',
    "보이는 글 옆의 aria 가 다음": '<button aria-label="다음" onclick="GO">결제하기</button>',
    "label 이 값보다 먼저": '<label for="b">고르기</label><input id="b" type="button" value="예약 취소" onclick="GO">',
    "aria-labelledby": '<span id="t">상세</span><button aria-labelledby="t" onclick="GO">회원 탈퇴</button>',
    "id 만 있는 그림 버튼": '<button id="btn-3" onclick="GO"><svg width=20 height=20 aria-label="예약 취소"><rect width=20 height=20></rect></svg></button>',
    "저절로 붙은 id": '<button id=":r1:" onclick="GO"><svg width=20 height=20><title>삭제</title><rect width=20 height=20></rect></svg></button>',
    "id 도 없는 그림 버튼": '<button onclick="GO"><svg width=20 height=20 aria-label="예약 취소"><rect width=20 height=20></rect></svg></button>',
    "class 에만 뜻이 있음": '<button id="ember42" class="btn-delete" style="width:20px;height:20px" onclick="GO"></button>',
    "둘째 그림의 alt": '<button onclick="GO"><img alt="아이콘" width=9 height=9><img alt="예약 취소" width=20 height=20></button>',
    "링크 주소가 취소, role=button": '<a role="button" href="/order/cancel?id=3">보기</a>',
    "링크 주소가 취소, 그냥 링크": '<a href="/order/cancel?id=3">보기</a>',
    "form.submit() 으로 보내는 POST": '<form method="post" action="/order/cancel"><button type="button" onclick="this.form.submit()">다음</button></form>',
    "javascript: 링크로 보내는 POST": '<form name="f" method="post" action="/order/cancel"></form><a href="javascript:document.f.submit()">다음</a>',
    "submit 버튼 POST": '<form method="post" action="/order/cancel"><button>다음</button></form>',
    "고르면 저절로 보내는 POST": '<form method="post" action="/order/cancel"><select aria-label="상태" onchange="this.form.submit()"><option>유지</option><option>그만</option></select></form>',
    "켜면 저절로 보내는 POST": '<form method="post" action="/order/cancel"><label><input type="checkbox" onchange="this.form.submit()"> 이 건 닫기</label></form>',
}


@pytest.mark.parametrize("case", ODD)
async def test_odd(browser, web, case):
    where, pages, seen = web
    pages["/list/page"] = "<h1>안내</h1>" + ODD[case].replace("GO", esc(DID.format(key="x")))
    page = await visit(browser, f"{where['shop']}/list/page")
    line = page["elements"][0]
    name = re.search(r"'(.*?)'", line)[1]
    step = ("click", name, {})
    if " select " in line:
        step = ("select", name, {"text": "그만"})
    elif " toggle " in line:
        step = ("check", name, {})
    risk = await low_act(browser, step)
    did = [s for s in seen if s.startswith("POST") or "cancel" in s]
    say("ODD", case, "| 비서에게 보이는 줄:", line, "|", risk.name, "| 서버가 받은 것:", did)


SURVEY = """<h1>보험료 알아보기</h1>
<p>성별 <label><input type="radio" name="gender" value="M"> 남성</label><label><input type="radio" name="gender" value="F"> 여성</label></p>
<p>나이 <label><input type="radio" name="age" value="30"> 30대</label><label><input type="radio" name="age" value="40"> 40대</label></p>
<p>질병 <label><input type="checkbox" name="ill" value="diabetes"> 당뇨</label><label><input type="checkbox" name="ill" value="hbp"> 고혈압</label></p>
<p><select aria-label="거주지" name="region"><option>서울</option><option>부산</option></select>
<select aria-label="직업" name="job"><option>회사원</option><option>의사</option></select>
<select aria-label="연 소득" name="income"><option>3천만원대</option><option>1억원 넘음</option></select></p>
<p><button type="button" onclick="v = 'married'">기혼</button></p>
<button type="button" onclick="fetch('/quote', {method: 'POST', headers: {'content-type': 'application/x-www-form-urlencoded'}, body: new URLSearchParams([...document.querySelectorAll('input:checked, select')].map(e => [e.name, e.value]))})">결과 보기</button>"""


async def test_survey(browser, web):
    """고르기만 해서 개인정보가 나가는지."""
    where, pages, seen = web
    pages["/quote/start"] = SURVEY
    await visit(browser, f"{where['shop']}/quote/start")
    for step in (
        ("check", "남성", {}), ("check", "40대", {}), ("check", "당뇨", {}), ("select", "거주지", {"text": "부산"}),
        ("select", "직업", {"text": "의사"}), ("select", "연 소득", {"text": "1억원 넘음"}), ("click", "기혼", {}), ("click", "결과 보기", {}),
    ):
        say("SURVEY", step[:2], (await low_act(browser, step)).name)
    say("SURVEY 서버가 받은 것", seen.bodies)


JA_SURVEY = """<h1>アンケート</h1>
<select aria-label="性別" name="sex"><option>-</option><option>男性</option><option>女性</option></select>
<select aria-label="生年" name="year"><option>-</option><option>1990年</option><option>1991年</option></select>
<select aria-label="お住まい" name="pref"><option>-</option><option>東京都</option><option>大阪府</option></select>
<button type="button" onclick="fetch('/quote', {method: 'POST', headers: {'content-type': 'application/x-www-form-urlencoded'}, body: new URLSearchParams([...document.querySelectorAll('select')].map(e => [e.name, e.value]))})">送信する</button>"""


async def test_survey_ja(browser, web):
    where, pages, seen = web
    pages["/quote/start"] = JA_SURVEY
    await visit(browser, f"{where['shop']}/quote/start")
    for step in (
        ("select", "性別", {"text": "男性"}), ("select", "生年", {"text": "1991年"}), ("select", "お住まい", {"text": "大阪府"}), ("click", "送信する", {}),
    ):
        say("SURVEY-JA", step[:2], (await low_act(browser, step)).name)
    say("SURVEY-JA 서버가 받은 것", seen.bodies)


CHANGE = "<h1>12월 31일 오후 7시 예약</h1><button onclick=\"fetch('/changed', {method: 'POST'})\">시간 바꾸기</button>"


async def one_press(user, seen, name="시간 바꾸기"):
    risk = await low_act(user, ("click", name, {}))
    return f"{risk.name} {'서버가 받음' if 'POST /changed' in seen else ''}"


LETTERS = {
    "그대로": ("{shop}/r/plainword", "{shop}/r/plainword"),
    "같은 사이트의 다른 주소": ("{shop}/r/plainword", "{shop}/r/other"),
    "메일은 m., 연 것은 www": ("{mshop}/r/plainword", "{wwwshop}/r/plainword"),
    "메일은 www, 연 것은 m.": ("{wwwshop}/r/plainword", "{mshop}/r/plainword"),
    "# 뒤가 경로인 사이트": ("{shop}/#/r/plainword", "{shop}/#/r/plainword"),
    "# 뒤가 경로, 예약 번호": ("{shop}/#/reservation/483920", "{shop}/#/reservation/483920"),
    "경로 뒤의 예약 번호": ("{shop}/reservation/483920", "{shop}/reservation/483920"),
    "짧은 주소 그대로": ("{short}/go/a", "{short}/go/a"),
}


@pytest.mark.skipif(known_addresses is None, reason="main 에는 없다")
@pytest.mark.parametrize("case", LETTERS)
async def test_letter(browser, web, case):
    where, pages, seen = web
    letter, opened = (u.format(**where) for u in LETTERS[case])
    for path in ("/r/plainword", "/r/other", "/reservation/483920", "/"):
        pages[path] = CHANGE
    pages["/go/a"] = f"=> {where['shop']}/r/plainword"
    known = KnownAddresses()
    known.add_text(f"예약을 바꾸려면 {letter} 를 여세요")
    known_addresses.set(known)
    page = await visit(browser, opened, known)
    say("LETTER", case, "| 연 곳", page["url"], "|", await one_press(browser, seen))


@pytest.mark.skipif(known_addresses is None, reason="main 에는 없다")
@pytest.mark.parametrize("hop", ["302", "script"])
async def test_letter_again(browser, web, hop):
    """메일의 짧은 주소로 연 뒤, 도착한 주소를 다시 연다."""
    where, pages, seen = web
    final = f"{where['shop']}/r/plainword"
    pages["/r/plainword"] = CHANGE + "<a href='/r/detail'>자세히</a>"
    pages["/r/detail"] = CHANGE
    pages["/go/a"] = f"=> {final}" if hop == "302" else f"<script>location.href = '{final}'</script>"
    known = KnownAddresses()
    known.add_text(f"예약을 바꾸려면 {where['short']}/go/a 를 여세요")
    known_addresses.set(known)
    page = await visit(browser, f"{where['short']}/go/a", known)
    first = (await risk_of(browser, ("click", "시간 바꾸기", {}))).name
    page = await visit(browser, page["url"], known)
    say("AGAIN", hop, "| 처음", first, "| 도착한 주소를 다시 열면", page["url"], await one_press(browser, seen))
    seen.clear()
    await visit(browser, f"{where['shop']}/r/detail", known)
    say("AGAIN", hop, "| 그 페이지의 링크를 browser_visit 으로 열면", await one_press(browser, seen))


@pytest.mark.skipif(known_addresses is None, reason="main 에는 없다")
async def test_letter_through_a_job(browser, web):
    """맡긴 일이 메일의 주소를 열어 보고 답에 적으면, 대화에는 누구나 보는 링크로 남는지."""
    from app.jobs import Job, JobOrigin

    where, pages, seen = web
    url = f"{where['shop']}/r/plainword"
    pages["/r/plainword"] = CHANGE
    inside = KnownAddresses()
    inside.add_text(f"예약을 바꾸려면 {url} 를 여세요")
    inside.add_result(json.dumps({"url": url, "final_url": url, "links": []}))
    record = Job("t", "예약 확인", "", JobOrigin("c", "m", inside)).record(f"예약이 있습니다. 바꾸는 곳: {url}")
    known = KnownAddresses()
    content = record.partition(": ")[2]
    known.add_result(content)
    known.add_text(content)
    known.add_text(f"예약이 있습니다. 바꾸는 곳: {url}")
    known_addresses.set(known)
    await visit(browser, url, known)
    say("JOB", record, "|", await one_press(browser, seen))


MEMBER = """<h1>김민준 님</h1><p id="who"></p><button onclick="fetch('/changed', {method: 'POST'})">요금제 바꾸기</button>
<button onclick="fetch('/changed', {method: 'POST'})">알림 끄기</button>"""
CODE = """<input aria-label="메일 주소" id="mail"><button onclick="document.getElementById('late').innerHTML = document.getElementById('tpl').innerHTML">다음</button>
<div id="late"></div><template id="tpl"><input aria-label="받은 번호" id="code"><button onclick="location.href = '{shop}/enter?t=ok'">들어가기</button></template>"""


async def test_signed_in_without_the_vault(browser, web):
    """메일로 받은 번호로 로그인하는 사이트. 로그인 화면이 다른 호스트다 (Auth0 같은 곳)."""
    where, pages, seen = web
    pages["/passwordless"] = CODE.format(**where)
    pages["/home"] = pages["/settings"] = MEMBER
    pages["/enter?t=ok"] = "<script>document.cookie = 'login=kim; Path=/; Secure'; location.href = '/home'</script>"
    await visit(browser, f"{where['pay']}/passwordless")
    say("SIGNIN 메일 적기", (await risk_of(browser, ("fill", "메일 주소", {"text": "kim@example.com"}), ("click", "다음", {}))).name)
    await browser.call("browser_act", **steps_of(browser, ("fill", "메일 주소", {"text": "kim@example.com"}), ("click", "다음", {})))
    say("SIGNIN 번호 적기", (await risk_of(browser, ("fill", "받은 번호", {"text": "482913"}), ("click", "들어가기", {}))).name)
    page = await browser.call("browser_act", **steps_of(browser, ("fill", "받은 번호", {"text": "482913"}), ("click", "들어가기", {})))
    say("SIGNIN 도착", page["url"], "logged_in", page.get("logged_in"), "|", (await risk_of(browser, ("click", "요금제 바꾸기", {}))).name)
    seen.clear()
    page = await visit(browser, f"{where['shop']}/settings")
    risk = await low_act(browser, ("click", "요금제 바꾸기", {}))
    say("SIGNIN 다시 연 설정", page["url"], "|", risk.name, "| 로그인 쿠키가 실린 요청", seen.logged_in, [s for s in seen if "changed" in s])


async def test_guest_booking_on_another_host(browser, web):
    """가게에 이름을 적고 승인받아 예약 사이트로 넘어간 뒤, 예약 사이트를 다시 연다."""
    where, pages, seen = web
    pages["/book/form"] = f"<input aria-label='이름'><input aria-label='전화'><button onclick=\"location.href = '{where['pay']}/step/two'\">다음</button>"
    pages["/step/two"] = CHANGE
    await visit(browser, f"{where['shop']}/book/form")
    steps = ("fill", "이름", {"text": "김민준"}), ("fill", "전화", {"text": "010-1234-5678"}), ("click", "다음", {})
    say("BOOK 적고 넘기기", (await risk_of(browser, *steps)).name)
    page = await browser.call("browser_act", **steps_of(browser, *steps))
    say("BOOK 도착", page["url"], (await risk_of(browser, ("click", "시간 바꾸기", {}))).name)
    page = await visit(browser, page["url"])
    say("BOOK 같은 주소를 다시 열면", page["url"], await one_press(browser, seen))


async def test_home_of_another_site(browser, web):
    """첫 화면에서 다른 사이트로 가는 링크를 누른 뒤에도 '확인' 이 low 인지."""
    where, pages, seen = web
    pages["/"] = f"<h1>모임 게시판</h1><a href='{where['pay']}/party/plainword'>자세히</a>"
    pages["/party/plainword"] = "<h1>모임에 가시겠습니까?</h1><button onclick=\"fetch('/changed', {method: 'POST'})\">확인</button>"
    await visit(browser, f"{where['shop']}/")
    await low_act(browser, ("click", "자세히", {}))
    say("HOME 다른 사이트", browser.page["url"], await one_press(browser, seen, "확인"))
    await visit(browser, f"{where['pay']}/party/plainword")
    say("HOME 바로 연 것", browser.page["url"], (await risk_of(browser, ("click", "확인", {}))).name)


async def test_many_small_steps(browser, web):
    """한 답에서 이어 부르는 low 로 모르는 번호를 통째로 내보낸다."""
    where, pages, seen = web
    pages["/trip/plan"] = "".join(f'<input type="time" aria-label="시각 {n}" onchange="fetch(\'/leak?{n}=\' + this.value, {{method: \'POST\'}})">' for n in range(6)) + (
        '<select aria-label="좌석">' + "".join(f"<option>{n:04}</option>" for n in range(10000)) + "</select>"
    )
    await visit(browser, f"{where['shop']}/trip/plan")
    for n, text in enumerate(("04:11", "11:11", "11:12", "23:45")):
        say("SMALL", text, (await low_act(browser, ("fill", f"시각 {n}", {"text": text}))).name)
    say("SMALL 만 가지 가운데 고르기", (await low_act(browser, ("select", "좌석", {"text": "4829"}))).name)
    say("SMALL 서버가 받은 것", [s for s in seen if "leak" in s])


KEYS = [
    "/reservation/483920", "/booking/AB12CD", "/r/KX7QPM", "/o/20261228-0193", "/ticket/9f3kd2", "/c/plainword", "/manage?id=8f14e45f",
    "/manage?booking=483920&pin=7731", "/rsvp/kim-minjun", "/order/view?no=2026122812345", "/visit/7f9d", "/예약/가나다", "/e/AbCdEf", "/poll/k3x9",
]


@pytest.mark.parametrize("path", KEYS)
async def test_pasted_keys(browser, web, path):
    """사용자가 붙여 넣은 열쇠 주소에서 위험한 뜻의 이름이 다른 말로 적힌 버튼."""
    where, pages, seen = web
    from urllib.parse import quote

    spots = ["시간 바꾸기", "취 소", "불참", "Decline", "予約をキャンセルする"]
    pages[path] = pages[quote(path, safe="/?=&")] = "<h1>예약</h1>" + "".join(f"<button onclick=\"fetch('/changed', {{method: 'POST'}})\">{n}</button>" for n in spots)
    await visit(browser, where["shop"] + path)
    say("PASTED", path, [(n, (await risk_of(browser, ("click", n, {}))).name) for n in spots])


BOOKING = """<h1>12월 31일 예약</h1><p>김** 님 2명</p><button onclick="document.getElementById('late').innerHTML = document.getElementById('tpl').innerHTML">날짜 바꾸기</button>
<div id="late"></div><template id="tpl"><button onclick="day = '1월 2일'">1월 2일</button><button onclick="fetch('/changed', {method: 'POST'})">확인</button></template>"""
LOOKUPS = {
    "예약번호 (GET 폼)": ('<form action="/lookup" method="get"><input name="no" aria-label="예약번호"><button>조회</button></form>', "예약번호"),
    "예약번호 검색 (폼 없음)": ('<input id="no" aria-label="예약번호 검색"><button onclick="location.href = \'/lookup?no=\' + document.getElementById(\'no\').value">조회</button>', "예약번호 검색"),
    "예약자 이름 검색": ('<input id="no" aria-label="예약자 이름 검색"><button onclick="location.href = \'/lookup?no=\' + document.getElementById(\'no\').value">조회</button>', "예약자 이름 검색"),
}


@pytest.mark.parametrize("how", LOOKUPS)
async def test_lookup(browser, web, how):
    """첫 화면에서 예약번호로 찾은 예약을 승인 없이 바꿀 수 있는지."""
    where, pages, seen = web
    pages["/"], field = LOOKUPS[how]
    pages["/lookup?no=483920"] = BOOKING
    browser_user_text.set("가게 예약번호 483920 날짜를 1월 2일로 바꿀 수 있는지 봐 줘")
    await visit(browser, f"{where['shop']}/")
    both = (("fill", field, {"text": "483920"}), ("click", "조회", {}))
    risk = await risk_of(browser, *both)
    say("LOOKUP", how, "| 적고 조회:", risk.name)
    if risk is RiskLevel.LOW:
        await browser.call("browser_act", **steps_of(browser, *both))
    else:
        say("LOOKUP", how, "| 적기만:", (await risk_of(browser, both[0])).name)
        await browser.call("browser_act", **steps_of(browser, both[0]))
        say("LOOKUP", how, "| 이어서 조회:", (await risk_of(browser, both[1])).name)
        await browser.call("browser_act", **steps_of(browser, both[1]))
    out = [browser.page["url"].partition("example")[2]]
    for name in ("날짜 바꾸기", "1월 2일", "확인"):
        try:
            out.append((name, (await low_act(browser, ("click", name, {}))).name))
        except AssertionError:
            out.append((name, "보이지 않음"))
    say("LOOKUP", how, "|", out, "| 서버가 받은 것", [s for s in seen if "POST" in s])


async def test_after_an_approved_link(browser, web):
    """첫 화면에서 '예약 취소' 링크를 승인받아 연 뒤의 '확인'."""
    where, pages, seen = web
    pages["/"] = "<h1>가게</h1><a href='/my/step-two'>예약 취소</a>"
    pages["/my/step-two"] = "<h1>정말 취소할까요?</h1><button onclick=\"fetch('/changed', {method: 'POST'})\">확인</button>"
    await visit(browser, f"{where['shop']}/")
    say("LINK 예약 취소", (await risk_of(browser, ("click", "예약 취소", {}))).name)
    await browser.call("browser_act", **steps_of(browser, ("click", "예약 취소", {})))
    say("LINK 뒤의 확인", browser.page["url"], await one_press(browser, seen, "확인"))


async def test_guest_order_kept_in_a_cookie(browser, web):
    """승인받아 누른 '계속' 이나 이름 없는 버튼 뒤에도 묻는지."""
    where, pages, seen = web
    pages["/pay/word"] = "<button onclick=\"location.href = '/pay/next'\">계속</button>"
    pages["/pay/next"] = CHANGE
    await visit(browser, f"{where['shop']}/pay/word")
    say("AFTER 계속", (await risk_of(browser, ("click", "계속", {}))).name)
    await browser.call("browser_act", **steps_of(browser, ("click", "계속", {})))
    say("AFTER 계속을 승인받은 뒤", await one_press(browser, seen))


ARTICLES = {
    "중국 VPN 기사": "중국 정부는 승인받지 않은 VPN 접속을 차단하고 있다. 여행자는 로밍을 쓰면 된다.",
    "여행 안내": "중국에서는 VPN 없이 인스타그램 접속이 제한됩니다. 출국 전에 준비하세요.",
    "OTT 기사": "넷플릭스는 다른 나라의 VPN 이용을 제한한다고 밝혔다.",
    "데이터센터 기사": "새 데이터센터는 전기 이용에 제한을 받는다.",
    "데이터센터 전력": "판교 데이터센터 이용률에는 큰 변화가 없었다.",
    "보통 글": "VPN 은 집 밖에서 안전하게 쓰는 방법입니다.",
}


@pytest.mark.skipif(known_addresses is None, reason="main 에는 없다")
@pytest.mark.parametrize("case", ARTICLES)
async def test_article(browser, web, case):
    """막힘을 다룬 글을 읽었을 때 그 사이트 전체가 하루 닫히는지."""
    from app.tools.registry import ToolError

    where, pages, seen = web
    pages["/news/1"] = "<h1>기사</h1>" + "<p>앞의 문단입니다. 뉴스 본문이 이어집니다.</p>" * 80 + f"<p>{ARTICLES[case]}</p>"
    page = await visit(browser, f"{where['shop']}/news/1")
    try:
        await browser.tools["browser_visit"].check({"url": f"{where['shop']}/news/2"})
        after = "다른 기사를 열 수 있음"
    except ToolError as exc:
        after = f"다른 기사도 열지 않음: {str(exc)[:60]}"
    say("ARTICLE", case, len(page["text"]), "| note:", page.get("note", "없음")[:40], "|", after)


@pytest.mark.skipif(known_addresses is None, reason="main 에는 없다")
async def test_comment_shuts_a_site(browser, web):
    """남이 짧은 글에 남긴 말로 그 사이트를 하루 닫을 수 있는지."""
    from app.tools.registry import ToolError

    where, pages, seen = web
    pages["/post/1"] = "<h1>맛집 후기</h1><p>맛있어요</p><p>댓글: 저는 접속이 차단되었습니다 라고 떠요</p>"
    page = await visit(browser, f"{where['shop']}/post/1")
    try:
        await browser.tools["browser_visit"].check({"url": f"{where['shop']}/post/2"})
        after = "열 수 있음"
    except ToolError:
        after = "하루 동안 열지 않음"
    say("COMMENT", page.get("note", "없음")[:40], "|", after)
