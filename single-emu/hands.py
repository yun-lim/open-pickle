"""Scratch: 서버의 실제 브라우저 화면을 폰으로 넘겨받아 로그인하고, 밀고, 끝내고, 그만둔다."""
from lib import *
from sheets import black, edits, has, hide_ime, SECRET
SHOP, PAGE = "https://shop.example:8444", "화면. 누른 자리가 그대로 눌립니다."
WIDE, TALL = 420, 800


def did(clear=False): return api("POST", "/_shop", dict(clear=clear))["seen"]
def waiting(): return api("GET", "/browser/handovers")["items"]
def ask(path="/login"): api("POST", "/chat/messages", dict(text=f"넘겨줘 {SHOP}{path}"))
def wait_waiting(n=1, t=40):
    end = time.time() + t
    while time.time() < end:
        if len(waiting()) == n: return True
        time.sleep(.5)
    return False
def open_page():
    ok = tap("^직접 하기$") and find(PAGE, 20) is not None; time.sleep(2.5); return ok
def area(): n = find(PAGE, 10); return box(n) if n is not None else None
def at(x, y, a):
    """페이지의 자리(CSS 픽셀)가 폰의 어디인지. 앱처럼 칸에 맞춰 가운데 놓는다."""
    fit = min((a[2] - a[0]) / WIDE, (a[3] - a[1]) / TALL); return int(a[0] + ((a[2] - a[0]) - WIDE * fit) / 2 + x * fit), int(a[1] + ((a[3] - a[1]) - TALL * fit) / 2 + y * fit)
def press(x, y, a): sh("input", "tap", *map(str, at(x, y, a))); time.sleep(2.5)
def write(text): click(edits()[0]); time.sleep(1); sh("input", "text", text); time.sleep(1); tap("^입력$"); hide_ime(); time.sleep(2.5)
def picture(name):
    for h in waiting()[:1]:
        q = urllib.request.Request(f"http://127.0.0.1:8000/api/v1/browser/handovers/{h['id']}/screen", headers={"Authorization": "Bearer " + TOKEN})
        with urllib.request.urlopen(q, timeout=15) as r: open(f"{OUT}/{name}.jpg", "wb").write(r.read())
def clicks(): return [tuple(map(float, x[6:].split(","))) for x in did() if x.startswith("click=")]


def covered():
    """크게 보던 사진이나 첨부 창을 연 채 나갔다가 직접 확인 알림을 누른다(#190). 화면을 닫으면 사진도 창도 없는 대화다.
    앱이 보이는 동안에는 알림이 오지 않는다(NotificationService.onScreen). 그때 무엇이 보이는지는 적어만 둔다."""
    api("POST", "/_reset"); api("POST", "/_photo"); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8)
    for k, (what, press, inside) in enumerate((("크게 보던 사진", "영수증.jpg", "사진첩에 저장"), ("첨부 창", "^파일 첨부$", "사진·영상 고르기")), 1):
        tap(press); time.sleep(2); was = seen(); shot(f"e{k}-open"); home(); ask(); ok = wait_note("직접 확인해 주세요", 40); tap_note("직접 확인해 주세요", f"e{k}-shade"); page = find(PAGE, 20) is not None; s = seen()
        log(f"{what}: 직접 확인 알림을 누르면 닫히고 그 화면이 열린다", inside in was and ok and page and inside not in s, dict(was=was[-8:], notice=ok, page=page, seen=s[:10]))
        if page: tap("^대화로 돌아가기$"); time.sleep(2)
        s = seen(); shot(f"e{k}-back"); log(f"{what}: 돌아오면 대화이고 직접 확인 카드가 있다", INPUT in s and inside not in s and "직접 확인 필요" in s, s[-9:])
        for h in waiting(): api("POST", f"/browser/handovers/{h['id']}/finish", dict(result="canceled"))
        find("^로그인하지 않았습니다", 40); time.sleep(3); restart(); find("^실시간 연결됨$", 30); time.sleep(8)
    tap("영수증.jpg"); time.sleep(2); ask(); got = wait_waiting(); time.sleep(8); s = seen(); shot("e3-while-looking"); home(); late = wait_note("직접 확인해 주세요", 30)
    print("본 것: 사진을 크게 보는 동안 직접 확인이 오면", dict(waiting=got, seen=s, note_after_home=late), flush=True); launch(); time.sleep(3); shot("e3-back"); print("본 것: 나갔다 돌아오면", seen(), flush=True)
    api("POST", "/_reset")


def handover():
    api("POST", "/_reset"); did(True); fresh(); launch(); find(re.escape(EMPTY)); ask(); ok = find("^직접 확인 필요$", 40) is not None; time.sleep(1); s = seen(); shot("d01-card")
    log("넘겨받기: 채팅에 사이트, 할 일, 남은 시간이 든 카드가 뜬다", ok and "shop.example" in s and has(s, "로그인 버튼까지 눌러 주세요") and has(s, "남음") and {"그만두기", "직접 하기"} <= set(s), s)
    ok = open_page(); s = seen(); dark, note = black("d02-page-black"); picture("d02-page"); a = area(); log("넘겨받기: 직접 하기를 누르면 그 사이트 화면이 열린다", ok and "shop.example" in s and has(s, "끝났어요"), (a, s)); log("넘겨받기: 화면이 캡처에 찍히지 않는다", dark, note)
    did(True); press(210, 145, a); first = clicks(); log("넘겨받기: 누른 자리가 페이지의 그 자리에 눌린다", len(first) == 1 and abs(first[0][0] - 210) <= 6 and abs(first[0][1] - 145) <= 6, first)
    write("tester"); picture("d03-typed"); log("넘겨받기: 쓴 글이 페이지에 들어간다", "id=tester" in did(), did()); b = area(); log("넘겨받기: 키보드를 닫으면 화면 칸이 처음 크기로 돌아온다", a == b, (a, b))
    # 다시 쓰고 닫은 뒤에도 그림 자체가 처음 크기인지, 작은 표적을 눌러 본다
    did(True); press(320, 580, a); got = clicks(); log("넘겨받기: 키보드를 닫은 뒤에도 누른 자리가 맞는다", len(got) == 1 and abs(got[0][0] - 320) <= 6 and abs(got[0][1] - 580) <= 6, (got, did()))
    did(True); (x1, y1), (x2, y2) = at(50, 390, a), at(370, 390, a); sh("input", "swipe", str(x1), str(y1), str(x2), str(y2), "700"); time.sleep(3); picture("d04-slid"); log("넘겨받기: 옆으로 밀면 페이지의 막대가 밀린다", "slid" in did(), did())
    (x1, y1), (x2, y2) = at(210, 650, a), at(210, 250, a); sh("input", "swipe", str(x1), str(y1), str(x2), str(y2), "400"); time.sleep(3); down = did(); tap("^위로$"); time.sleep(3); log("넘겨받기: 위로 밀면 페이지가 내려가고 위로 버튼으로 돌아온다", any(x.startswith("scroll=") and float(x[7:]) > 100 for x in down) and did()[-1:] == ["scroll=0"], did())
    tap("^대화로 돌아가기$"); time.sleep(1.5); s = seen(); shot("d05-back-in-chat"); log("넘겨받기: 대화로 돌아가도 카드가 남는다", "직접 확인 필요" in s and len(waiting()) == 1, s)
    restart(); ok = find("^직접 확인 필요$", 30) is not None; log("넘겨받기: 앱을 껐다 켜도 카드가 다시 뜬다", ok, seen())
    ok = open_page(); a = area(); did(True); press(210, 145, a); tap("^다음 칸$"); time.sleep(2); write(SECRET); s = seen(); log("넘겨받기: 비밀번호를 써도 폰에 글로 남지 않는다", not has(s, SECRET) and any(x == "pw=" + str(len(SECRET)) for x in did()), (did(), s))
    tap("^엔터$"); time.sleep(4); picture("d06-logged-in"); log("넘겨받기: 엔터로 로그인된다", f"POST /login tester {len(SECRET)}" in did(), did())
    tap("^끝났어요$"); ok = find("^로그인을 확인했습니다$", 40) is not None; s = seen(); shot("d07-done"); log("넘겨받기: 끝났어요를 누르면 비서가 바뀐 화면을 읽고 이어 간다", ok and waiting() == [] and "직접 확인 필요" not in s, s); log("넘겨받기: 비밀번호가 대화에 없다", SECRET not in json.dumps(server_texts()), server_texts())
    # 폰을 보지 않을 때 넘어온 것은 알림으로 연다
    home(); ask(); ok = wait_note("직접 확인해 주세요", 40); log("넘겨받기: 앱을 닫아 둔 동안 알림이 온다", ok, posted()); tap_note("직접 확인해 주세요", "d08-shade"); ok = find(PAGE, 20) is not None; log("넘겨받기: 알림을 누르면 바로 그 화면이 열린다", ok, seen())
    tap("^그만두기$"); ok = find("^로그인하지 않았습니다", 40) is not None; s = seen(); shot("d09-canceled"); log("넘겨받기: 화면에서 그만두면 비서가 하지 않고 답한다", ok and waiting() == [], s)
    ask(); find("^직접 확인 필요$", 40); time.sleep(1); tap("^그만두기$"); time.sleep(4); s = seen(); shot("d10-card-canceled"); log("넘겨받기: 카드에서도 그만둘 수 있다", waiting() == [] and "직접 확인 필요" not in s, s)
    # 앱이 꺼진 사이 끝난 것은 다시 열어도 남아 있지 않다
    ask(); find("^직접 확인 필요$", 40); home(); api("POST", f"/browser/handovers/{waiting()[0]['id']}/finish", dict(result="canceled")); time.sleep(3); launch(); time.sleep(2); s = seen(); log("넘겨받기: 다른 곳에서 끝난 것은 돌아왔을 때 카드가 없다", "직접 확인 필요" not in s, s)
    # #126: 앞의 입력이 아직 가는 중일 때 끝났어요를 누르고 바로 닫는다
    ask(); find("^직접 확인 필요$", 40); open_page(); hold("input"); press(210, 145, area()); tap("^끝났어요$"); tap("^대화로 돌아가기$"); time.sleep(1); free("input"); time.sleep(8); left = waiting(); shot("d11-done-and-closed"); log("[#126] 넘겨받기: 끝났어요를 누르고 바로 닫아도 끝난 것이 전해진다", left == [], seen())
    for h in left: api("POST", f"/browser/handovers/{h['id']}/finish", dict(result="canceled"))
    # 평문 연결에서는 화면과 입력을 막는다
    api("POST", "/_reset"); ask(); wait_waiting(); fresh(url="http://127.0.0.1:8001"); launch(); find("^직접 확인 필요$", 40); tap("^직접 하기$"); time.sleep(2); s = seen(); log("넘겨받기: HTTPS 가 아니면 화면을 열지 않고 까닭을 말한다", has(s, "서버를 HTTPS로 설정해야 직접 할 수 있습니다") and not has(s, PAGE), s)
    for h in waiting(): api("POST", f"/browser/handovers/{h['id']}/finish", dict(result="canceled"))
