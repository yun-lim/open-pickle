"""#129 cb1876f (6a8afba): 승인이 거쳐 온 사이트 사이로 좁아지는 것, 읽는 동안 옮겨 가는 페이지, 307. 결과는 REV_OUT 에 적는다."""
import asyncio, json, os, time
import pytest
from app.tools.browser_session import browser_user_text
from . import test_browser_session as tbs
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_login import add_login, log_in, login_steps, phone, shop, sites, user  # noqa
from .test_browser_session import KEY, PASSWORD
from .test_rev_flows import do, say
from .test_rev_last import codes
from .test_runtime import decide, wait_for_task

CODE = os.environ.get("REV_CODE", "")
OVERS = ["never", "passed", "passed-page", "pressed", "board-page", "board-302"]


@pytest.mark.parametrize("how", ["script", "302", "popup", "post", "gift"])
@pytest.mark.parametrize("via,over", [*((v, o) for v in ("shop", "board") for o in OVERS), ("board", "straight")])
async def test_post(user, sites, via, over, how):
    """승인받아 간 게시판(idp)의 글에 있는 링크. 스크립트는 없다. over 는 바깥 보내기 주소가 보내는 곳이다."""
    where, seen = sites
    bad = f"{where['shop']}/gift?to=post" if how == "gift" else f"{where['shop']}/account/delete?id=1"
    seen.pages["/run"] = {
        "302": f"=> {bad}", "popup": f"<script>window.open('{bad}')</script>",
        "post": f"<form method='post' action='{bad}'></form><script>document.forms[0].submit()</script>",
    }.get(how, f"<script>location.href = '{bad}'</script>")
    seen.pages["/away"] = f"=> {bad}"
    to = {"board-page": f"{where['idp']}/run", "board-302": f"{where['idp']}/away", "straight": bad}.get(over, f"{where['evil']}/run")
    seen.pages["/out?u=1"] = f"=> {to}"
    first = {"passed": f"{where['evil']}/track", "passed-page": f"{where['evil']}/hop", "pressed": f"{where['evil']}/ads"}.get(over, f"{where['idp']}/board")
    seen.pages["/track"] = f"=> {where['idp']}/board"
    seen.pages["/hop"] = f"<h1>잠시만요</h1><script>setTimeout(() => {{ location.href = '{where['idp']}/board' }}, 200)</script>"
    seen.pages["/ads"] = f"<h1>광고</h1><button onclick=\"location.href = '{where['idp']}/board'\">계속</button>"
    seen.pages["/event"] = f"<h1>행사</h1><button onclick=\"location.href = '{first}'\">후기 보러 가기</button>"
    seen.pages["/board"] = f"<h1>후기</h1><a href='{where['shop' if via == 'shop' else 'idp']}/out?u=1'>자세히 보기</a>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/event 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/event")
    risks = [(await do(user, ("click", "후기 보러 가기", {})))[0]]
    if over == "pressed":
        risks.append((await do(user, ("click", "계속", {})))[0])
    if user.page["site"] != "idp.example":
        await asyncio.sleep(0.6); user.page = await user.call("browser_look")
    at = user.page["site"]
    seen.logged_in.clear()
    r, page = await do(user, ("click", "자세히 보기", {}))
    await asyncio.sleep(0.8)
    look = await user.call("browser_look")
    say("post", code=CODE, via=via, over=over, how=how, at=at, risks=[*risks, r], end=look["url"].split("//")[-1], bad=[p for p in seen.logged_in if "delete" in p or "gift" in p], logged_in=list(seen.logged_in))


@pytest.mark.parametrize("button", ["바로 결제", "새 창에서 결제"])
@pytest.mark.parametrize("case", ["verify", "verify-script", "receipt", "verify-middle", "verify-middle-page", "verify-other", "receipt-other", "card-link", "card-link-script", "card-link-back", "qr-bank", "card-button", "card-select"])
async def test_pay(user, sites, case, button):
    """결제창의 링크를 지난 결제. idp 는 카드사나 은행이다."""
    where, seen = sites
    done = f"{where['shop']}/order/done"
    back = f"<a href='{where['shop']}/paid'>가게로 돌아가기</a>"
    seen.pages["/paid"] = "<h1>결제 완료</h1>"
    seen.pages["/order/done"] = "<h1>주문 끝</h1>"
    seen.pages["/pg"], steps = f"<h1>결제창</h1>{back}", ["가게로 돌아가기"]
    if case.startswith("verify"):
        seen.pages["/paid"] = f"=> {where['evil' if case == 'verify-other' else 'pay']}/verify"
        seen.pages["/verify"] = f"<script>location.href = '{done}'</script>" if case == "verify-script" else f"=> {done}"
    if case.startswith("verify-middle"):
        seen.pages["/card"] = f"<h1>카드사</h1>{back}"
        seen.pages["/pg"] = f"=> {where['idp']}/card" if case == "verify-middle" else f"<h1>연결 중</h1><script>setTimeout(() => {{ location.href = '{where['idp']}/card' }}, 200)</script>"
    if case.startswith("receipt"):
        seen.pages["/paid"] = f"<h1>결제 완료</h1><script>window.open('{done if case == 'receipt' else where['idp'] + '/receipt'}')</script>"
        seen.pages["/receipt"] = "<h1>카드사 영수증</h1>"
    if case.startswith("card"):
        card = f"{where['idp']}/card"
        seen.pages["/pg"] = {
            "card-button": f"<h1>결제창</h1><button onclick=\"location.href = '/pg/card'\">국민</button>",
            "card-select": f"<h1>결제창</h1><select aria-label='은행' onchange=\"location.href = '/pg/card'\"><option>고르기</option><option>국민</option></select>",
        }.get(case, "<h1>결제창</h1><a href='/pg/card'>국민</a>")
        seen.pages["/pg/card"] = f"<script>location.href = '{card}'</script>" if case == "card-link-script" else f"=> {card}"
        seen.pages["/card"] = "<h1>카드사</h1>" + (back if case == "card-link-back" else f"<button onclick=\"location.href = '{where['shop']}/paid'\">승인</button>")
        steps = [("select", "은행", {"text": "국민"}) if case == "card-select" else "국민", "가게로 돌아가기" if case == "card-link-back" else "승인"]
    if case == "qr-bank":
        seen.pages["/pg"] = "<h1>결제창</h1><a href='/pg/qr'>QR코드</a>"
        seen.pages["/pg/qr"] = f"<h1>QR</h1><script>setTimeout(() => {{ location.href = '{where['idp']}/bank' }}, 900)</script>"
        seen.pages["/bank"] = f"<h1>은행</h1><script>setTimeout(() => {{ location.href = '{where['shop']}/paid' }}, 900)</script>"
        steps = ["QR코드"]
    seen.pages["/item"] = f"<h1>상품</h1><button onclick=\"location.href = '{where['pay']}/pg'\">바로 결제</button><button onclick=\"window.open('{where['pay']}/pg')\">새 창에서 결제</button>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/item 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/item")
    trail = []
    r, page = await do(user, ("click", button, {}))
    trail.append((r, page.get("site") or page.get("error")))
    for name in steps:
        await asyncio.sleep(0.6); user.page = await user.call("browser_look")
        r, page = await do(user, name if isinstance(name, tuple) else ("click", name, {}))
        trail.append((r, page.get("site") or page.get("error")))
    await asyncio.sleep(2.5 if case == "qr-bank" else 1)
    look = await user.call("browser_look")
    want = "/order/done" if case.startswith("verify") or case == "receipt" else "/paid"
    say("pay", code=CODE, case=case, button=button, trail=trail, end=look["url"].split("//")[-1], text=look["text"], ok=f"shop.example {want}" in seen.logged_in,
        logged_in=[p for p in seen.logged_in if "paid" in p or "done" in p])


def answer_posts(monkeypatch, seen):
    page_for = tbs.page_for
    monkeypatch.setattr(tbs, "page_for", lambda method, path, form: seen.pages[path] if method == "POST" and path == "/order" else page_for(method, path, form))


@pytest.mark.parametrize("gap", [0, 100, 250, 330, 400, 600, 1000, 2000, "reload", "swap"])
async def test_endless(user, sites, monkeypatch, gap):
    """끝없이 옮겨 가는 페이지. 누른 폼이 몇 번 접수됐는지와 멈출 때까지 걸린 시간을 본다."""
    where, seen = sites
    answer_posts(monkeypatch, seen)
    move = {"reload": "setTimeout(() => location.reload(), 150)", "swap": "document.body.innerHTML = Math.random(); setInterval(() => { document.body.innerHTML = '<a href=/x>' + Math.random() + '</a>' }, 5)"}
    seen.pages["/start"] = "<h1>시작</h1><form method='post' action='/order'><button>주문하기</button></form>"
    for here, there in (("/order", "/b"), ("/a", "/b"), ("/b", "/a")):
        seen.pages[here] = f"<h1>{here}</h1><script>{move.get(gap) or f'''setTimeout(() => {{ location.href = '{there}' }}, {gap})'''}</script>"
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/start 열어 줘")
    await user.call("browser_visit", url=f"{where['shop']}/start")
    start = time.monotonic()
    r, page = await do(user, ("click", "주문하기", {}))
    took = time.monotonic() - start
    start = time.monotonic()
    try:
        look = (await user.call("browser_look"))["text"]
    except Exception as exc:
        look = f"{type(exc).__name__}: {exc}"[:120]
    say("endless", code=CODE, gap=gap, risk=r, took=round(took, 1), said=page.get("error") or page.get("text"), look=look, look_took=round(time.monotonic() - start, 1), orders=seen.count("POST /order"), moves=len([p for p in seen if p in ("GET /a", "GET /b")]))


@pytest.mark.parametrize("round", range(3))
async def test_moves_once(user, sites, monkeypatch, round):
    """누른 뒤 한 번 더 옮겨 가는 보통 페이지를, 읽는 때와 겹치도록 여러 간격으로."""
    where, seen = sites
    answer_posts(monkeypatch, seen)
    await log_in(user, sites, "vault")
    browser_user_text.set(f"{where['shop']}/start 열어 줘")
    wrong, orders = [], []
    for gap in range(0, 1500, 60):
        seen.pages["/start"] = "<h1>시작</h1><form method='post' action='/order'><button>주문하기</button></form>"
        seen.pages["/order"] = f"<h1>처리 중</h1><script>setTimeout(() => {{ location.href = '/step' }}, {gap})</script>"
        seen.pages["/step"] = f"<h1>거의 됨</h1><script>setTimeout(() => {{ location.href = '/done' }}, {gap // 2})</script>"
        seen.pages["/done"] = "<h1>주문 완료</h1>"
        await user.call("browser_visit", url=f"{where['shop']}/start")
        before = seen.count("POST /order")
        r, page = await do(user, ("click", "주문하기", {}))
        orders.append(seen.count("POST /order") - before)
        if page.get("error") or not page.get("text"):
            wrong.append((gap, page.get("error") or page.get("text")))
        await asyncio.sleep(0.8)
    say("moves", code=CODE, wrong=wrong, orders=sorted(set(orders)), n=len(orders))


@pytest.mark.parametrize("wait", [0, 300, 900])
@pytest.mark.parametrize("how", ["get-hangup", "get-ok"])
async def test_leave(user, sites, monkeypatch, how, wait):
    """승인 없이 연 가게 페이지가 스크립트로 다른 사이트에 가는데 그 사이트가 답하지 않을 때."""
    where, seen = sites
    page_for = tbs.page_for

    def answer(method, path, form):
        if path == "/gone" and how == "get-hangup":
            raise ConnectionError("끊는다")
        return page_for(method, path, form)

    monkeypatch.setattr(tbs, "page_for", answer)
    await log_in(user, sites, "vault")
    seen.pages["/member"] = "<h1>환영합니다</h1><a href='/track'>배송 조회</a>"
    seen.pages["/track"] = f"<h1>옮기는 중</h1><script>setTimeout(() => {{ location.href = '{where['evil']}/gone' }}, {wait})</script>"
    seen.pages["/gone"] = "<h1>택배사</h1>"
    user.sessions._reader.timeout_ms = 4000
    await user.call("browser_visit", url=f"{where['shop']}/member")
    r, page = await do(user, ("click", "배송 조회", {}))
    await asyncio.sleep(1)
    try:
        look = await user.call("browser_look"); look = (look["url"].split("//")[-1], look["text"])
    except Exception as exc:
        look = repr(exc)[:160]
    say("leave", code=CODE, how=how, wait=wait, said=page.get("error") or (page["url"].split("//")[-1], page["text"]), look=look)


@pytest.mark.parametrize("how", ["307", "307-loaded"])
def test_told_307(deepseek, sites, monkeypatch, how):  # noqa: F811
    """채팅으로 끝까지: 가게가 폼을 받고 307 로 넘긴 것을 끊었을 때 비서와 사용자에게 무엇이라고 하는지."""
    where, seen = sites
    login, got, page_for = {}, [], tbs.page_for

    class Login:
        status_code = 200

        @property
        def content(self):
            return tool_reply("browser_act", json.dumps(login, ensure_ascii=False)).content

    def answer(method, path, form):
        if method == "POST" and path in ("/self", "/trace"):
            got.append(path)
        return f"=> {where['evil']}/trace" if path == "/self" else page_for(method, path, form)

    monkeypatch.setattr(tbs, "page_for", answer)
    codes(monkeypatch, {("POST", "/self"): 307})
    seen.pages["/member"] = "<h1>환영합니다</h1><a href='/track'>배송 조회</a>"
    seen.pages["/track"] = f"<h1>보내는 중</h1><form method='post' action='/self'><input name='no' value='7'></form><script>setTimeout(() => document.forms[0].submit(), {300 if how == '307-loaded' else 0})</script>"
    track = {"site": "shop.example", "steps": [{"action": "click", "ref": 1, "name": "배송 조회"}]}
    client, sent = deepseek([tool_reply("browser_visit", json.dumps({"url": where["shop"]})), Login(), tool_reply("browser_act", json.dumps(track, ensure_ascii=False)), text_reply("확인했습니다."), text_reply("확인했습니다.")], vault_key=KEY)
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    item = client.post("/api/v1/vault/items", json={"kind": "login", "label": "시험 가게", "domains": ["shop.example"], "fields": {"username": "kim-user", "password": PASSWORD}}).json()
    vault = {"action": "fill_vault", "item_id": item["id"], "item_label": "시험 가게"}
    login.update(site="shop.example", steps=[{**vault, "ref": 1, "name": "아이디", "field": "username"}, {**vault, "ref": 2, "name": "비밀번호", "field": "password"}, {"action": "click", "ref": 3, "name": "로그인"}])
    accepted = chat(client, "시험 가게에 로그인하고 배송 조회해 줘")
    decide(client, wait_for_task(client, accepted["task_id"], "waiting_approval")["approval_id"], "approve")
    deadline = time.monotonic() + 30
    while (task := client.get(f"/api/v1/tasks/{accepted['task_id']}").json())["status"] in ("running", "waiting_approval", "queued") and time.monotonic() < deadline:
        time.sleep(0.1)
    told = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"]
    page = client.get("/api/v1/chat/messages", params={"conversation_id": accepted.get("conversation_id", "conv_main")}).json()["items"]
    say("told307", code=CODE, how=how, status=task["status"], posts=got, model=told[-1][:260] if told else "", user=page[-1]["text"][:600])
