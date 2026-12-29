"""Scratch: 비서가 결제 화면에서 멈추고 띄우는 카드 저장 카드(capy/save-pay-card). 시험 가게에서 실제로 결제되는지까지 본다."""
import lib
from lib import *
from hands import SHOP, PAGE, area, did, open_page, picture, press, write as put, waiting as handed
from logins import able, cards, clean, everything, items
from sheets import black, edits, has, hide_ime, sheet


def type_in(text):
    """느린 기계는 한꺼번에 넣은 키를 10초 안에 다 받지 못하고 버린다. 조금씩 넣고 받을 때까지 기다린다."""
    for at in range(0, len(text), 4): sh("input", "text", text[at:at + 4].replace(" ", "%s")); time.sleep(1.5)


def fill(i, text, clear=0):
    found = edits()
    if len(found) <= i: log(f"{i + 1}번째 입력칸이 있다", False, seen()); return
    click(found[i]); sh("input", "keyevent", "KEYCODE_MOVE_END")
    if clear: sh("input", "keyevent", *["67"] * clear)
    type_in(text); time.sleep(1); hide_ime()


NEED, BOTH, ONLY, MYSELF = "^카드 정보 필요$", "저장하고 넣기", "저장만 하기", "저장하지 않고 직접 적기"
NUMBER, DOUBT = "4111111111111111", "잘못 적은 숫자가 있는 것 같습니다"
FILLED = {"number=16", "month=08월", "year=2039년", "holder=3"}


def ask():
    """결제한 뒤에는 그 사이트에 로그인한 것으로 보아 결제 화면을 여는 데 승인을 받는다(전부터 그렇다). 카드 저장이 아니므로 바로 승인한다."""
    api("POST", "/chat/messages", dict(text=f"결제해 {SHOP}/pay")); end = time.time() + 20
    while time.time() < end and not cards():
        for a in api("GET", "/approvals?status=pending")["items"]: api("POST", f"/approvals/{a['id']}/decision", dict(decision="approve"))
        time.sleep(.5)
def open_sheet(): ok = tap("^카드 적기$") and find("이 사이트에서만 쓸 수 있게", 12) is not None; time.sleep(1.5); return ok
def fill_all(number=NUMBER, holder="KIM"):
    for i, text in enumerate((number, "8", "39", holder)):
        if text: fill(i, text)
def connect(): restart(); find("^실시간 연결됨$", 30); time.sleep(4)
def posts(): return [x for x in did() if x.startswith("POST")]
def inside(text):
    n = next((box(n) for n in nodes() if n.get("text") == text), None); return n is not None and n[0] >= 0 and n[2] <= lib.W and n[3] <= lib.H and n[3] - n[1] > 0, n


def paying():
    clean(); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(6)
    ask(); ok = find(NEED, 40) is not None; time.sleep(1); s = seen(); shot("p01-card"); log("카드: 사이트, 남은 시간, 두 버튼이 있고 로그인이라고 하지 않는다", ok and "shop.example" in s and has(s, "남음") and {"그만두기", "카드 적기"} <= set(s) and not has(s, "로그인"), s[-9:]); log("카드: (전제) 서버에도 결제 카드의 카드 하나다", [c["kind"] for c in cards()] == ["card"], cards())
    ok = open_sheet(); s = seen(); dark, note = black("p02-sheet-black"); log("시트: 사이트, 바로 할 일, CVC 를 저장하지 않는다는 말이 있다", ok and "카드 저장" in s and "shop.example" in s and has(s, "CVC는 저장하지 않으니 결제할 때 직접 적어 주세요") and has(s, "'저장하고 넣기'를 누르면 저장한 뒤 바로 '카드번호', '월', '년', '명의' 칸에 넣습니다. 버튼은 누르지 않습니다"), s); log("시트: 캡처에 찍히지 않는다", dark, note); log("시트: 적는 칸은 넷이다", len(edits()) == 4, s)
    log("시트: 적기 전에는 저장할 수 없다", able(BOTH) is False and able(ONLY) is False, (able(BOTH), able(ONLY))); fill_all(NUMBER[:-1] + "2"); s = seen(nodes(True)); log("시트: 번호를 잘못 적은 것 같으면 알리고 막지는 않는다", has(s, DOUBT) and able(BOTH) is True, (able(BOTH), s)); fill(0, "1", clear=1); s = seen(nodes(True)); log("시트: 고치면 그 말이 사라지고, 적은 값은 글로 보이지 않는다", not has(s, DOUBT) and not has(s, "4111") and not has(s, "KIM") and able(BOTH) is True, s)
    did(True); tap(f"^{BOTH}$"); ok = find("^직접 확인 필요$", 40) is not None; time.sleep(1); s = seen(); got = did(); shot("p03-handed"); log("저장하고 넣기: 네 칸에 들어가고 버튼은 누르지 않은 채 화면을 넘긴다", ok and FILLED <= set(got) and posts() == [] and cards() == [] and has(s, "CVC 를 적고 결제하기를 눌러 주세요"), (got, s[-8:]))
    got = items(); log("저장하고 넣기: 볼트에 카드 하나가 저장되고 CVC 필드가 없다", [(i["kind"], i["label"], i["domains"], sorted(i["fields"])) for i in got] == [("card", "shop.example 카드", ["shop.example"], ["exp_month", "exp_year", "holder", "number"])], got)
    ok = open_page(); a = area(); picture("p04-page"); press(210, 335, a); put("737"); press(210, 405, a); time.sleep(2); log("넘겨받기: CVC 와 결제 버튼은 사용자가 한다", ok and posts() == ["POST /paid 16 08월 2039년 KIM 3"], did()); tap("^끝났어요$"); ok = find("^결제했습니다\\.", 40) is not None; s = seen(); shot("p05-paid"); log("넘겨받기: 끝내면 비서가 결제된 것을 보고 답한다", ok and handed() == [] and "직접 확인 필요" not in s, s[-6:])
    log("저장한 번호, 명의, CVC 가 대화와 볼트 목록에 없다", not any(x in everything() for x in (NUMBER, "4111", "KIM")) and not any("737" in t for t in server_texts(20)), server_texts(20))
    sheet("볼트"); s = seen(); log("볼트: 저장한 카드가 이름과 저장한 곳으로 보인다", has(s, "shop.example 카드") and has(s, "저장한 곳") and not has(s, "4111"), s)
    # 저장만
    clean(); connect(); ask(); find(NEED, 40); open_sheet(); fill_all(holder=""); did(True); tap(f"^{ONLY}$"); ok = find("^저장만 했습니다\\.", 40) is not None; log("저장만 하기: 명의 없이 저장되고 그 사이트에 넣지 않는다", ok and [sorted(i["fields"]) for i in items()] == [["exp_month", "exp_year", "number"]] and did() == [], (did(), items(), seen()[-5:]))
    # 닫기, 껐다 켜기, 직접 적기
    clean(); connect(); ask(); find(NEED, 40); open_sheet(); tap("^닫기$"); time.sleep(2); s = seen(); log("닫기: 시트를 닫아도 카드가 남는다", "카드 적기" in s and len(cards()) == 1, s[-7:]); restart(); ok = find(NEED, 30) is not None; s = seen(); log("카드: 앱을 껐다 켜도 다시 뜬다", ok and "shop.example" in s, s[-8:])
    open_sheet(); tap(f"^{MYSELF}$"); ok = find(PAGE, 40) is not None; s = seen(); log("직접 적기: 넘겨받은 화면이 바로 열린다", ok and len(handed()) == 1 and items() == [], s[:8]); tap("^그만두기$"); ok = find("^결제하지 않았습니다", 40) is not None; log("직접 적기: 그만두면 하지 않았다고 답한다", ok and posts() == [], seen()[-5:])
    # 카드에서 그만두기
    clean(); ask(); find(NEED, 40); time.sleep(1); tap("^그만두기$"); ok = find("^결제하지 않았습니다", 40) is not None; s = seen(); log("그만두기: 카드가 사라지고 저장하지 않는다", ok and cards() == [] and items() == [] and "카드 적기" not in s, s[-6:])
    # 알림
    clean(); home(); ask(); ok = wait_note("카드 정보가 필요해요", 40); note = posted(); log("알림: 앱을 닫아 둔 동안 오고 사이트만 적혀 있다", ok and "shop.example" in note.get("카드 정보가 필요해요", ""), note); tap_note("카드 정보가 필요해요", "p06-shade"); ok = find("이 사이트에서만 쓸 수 있게", 25) is not None; s = seen(); log("알림: 누르면 적는 시트가 바로 열린다", ok and "카드 저장" in s, s[:9]); tap("^닫기$"); time.sleep(1.5)
    # 지난 글 찾기를 연 동안
    clean(); connect(); tap("^지난 글 찾기$"); time.sleep(2); ask(); ok = find("^카드 정보를 기다리는 일이 있습니다$", 40) is not None; s = seen(); shot("p07-while-finding"); log("지난 글 찾기: 카드 정보를 기다린다고 보인다", ok and not has(s, "로그인을 기다리는"), s[:8]); tap("^카드 정보를 기다리는 일이 있습니다$"); ok = find(NEED, 12) is not None; log("지난 글 찾기: 누르면 닫히고 카드가 보인다", ok, seen()[-7:]); clean()


# 이름, 화면(px), dpi, 글씨, 어두운 화면
LOOKS = [("light", None, None, "1.0", "no"), ("dark", None, None, "1.0", "yes"), ("huge", None, None, "2.0", "no"), ("small", "720x1280", 360, "1.0", "no"), ("small-huge", "720x1280", 360, "2.0", "no")]


def screen(size, dpi, font, night):
    sh("wm", "size", size or "reset"); sh("wm", "density", str(dpi) if dpi else "reset"); sh("settings", "put", "system", "font_scale", font); sh("cmd", "uimode", "night", night); time.sleep(5); lib.W, lib.H = map(int, re.findall(r"(\d+)x(\d+)", sh("wm", "size"))[-1])


def paylook():
    """캡처 막기를 끈 시험용 앱으로 시트의 모양을 찍는다. 값은 지어낸 것이다."""
    clean(); fresh(); launch(); find("^실시간 연결됨$", 30)
    for name, size, dpi, font, night in LOOKS:
        clean(); screen(size, dpi, font, night); connect(); ask(); find(NEED, 40); time.sleep(1.5); shot(f"q-{name}-card"); ok, b = inside("카드 적기"); log(f"{name}: 카드의 버튼이 화면 안에 있다", ok, (b, seen()[-7:])); open_sheet(); shot(f"q-{name}-sheet"); ok, b = inside(BOTH); log(f"{name}: 시트의 저장 버튼이 화면 안에 있다", ok, b)
        words = seen()
        if name in ("light", "dark"): fill_all(NUMBER[:-1] + "2"); time.sleep(2); shot(f"q-{name}-wrong"); fill(0, "1", clear=1); time.sleep(2); shot(f"q-{name}-filled")
        for page in range(6):
            before = seen(); swipe(.6, .35, 500, 1.2); s = seen(); words += [x for x in s if x not in words]; shot(f"q-{name}-down-{page}")
            if s == before: break
        log(f"{name}: 끝까지 밀면 네 칸의 이름과 남은 글, 직접 적기까지 다 나온다", all(has(words, x) for x in ("카드 번호", "만료 월", "만료 연도", "카드 명의 (선택)", "버튼은 누르지 않습니다", ONLY, MYSELF)), words); tap("^닫기$"); time.sleep(1)
        if find("쓰던|닫을까요|버리", 2) is not None: shot(f"q-{name}-closing"); print("닫기 전에 묻는 말", seen(), flush=True)
    screen(None, None, "1.0", "no"); clean()
