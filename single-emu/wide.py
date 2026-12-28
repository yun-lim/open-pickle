"""Scratch: 넘겨받은 화면을 가로로 든다(capy/handover-wide). 페이지 크기, 누른 자리, 글쓰기, 끝내기와 그림.
그림을 찍으려고 fix.patch 가 이 화면의 FLAG_SECURE 만 뺀 앱을 쓴다."""
from lib import *
from hands import PAGE, SHOP, area, ask, at, clicks, did, find, wait_waiting, waiting
from sheets import edits, has, hide_ime
FULL = "끝났어요"


def turn(way): sh("settings", "put", "system", "user_rotation", str(way)); time.sleep(5); return find(PAGE, 25) is not None
def scale(x): sh("settings", "put", "system", "font_scale", str(x)); time.sleep(5); return find(PAGE, 25) is not None
def size(): w, h = map(int, re.findall(r"cur=(\d+)x(\d+)", sh("dumpsys", "window", "displays"))[0]); return w, h
def spot(text): return next((box(n) for n in nodes() if n.get("text") == text), None)
def shown(b): w, h = size(); return b is not None and b[0] >= 0 and b[1] >= 0 and b[2] <= w and b[3] <= h and b[3] > b[1]
def whole(t, before=None):
    """주소가 잘리지 않았는지. 화면 글의 자리는 보이는 만큼만 나오므로 쓰기 전의 높이와 견준다."""
    b = t["site"]; return shown(b) and (before is None or b[3] - b[1] >= before["site"][3] - before["site"][1] - 3)
def look(name, what):
    """찍고, 페이지가 화면 높이의 얼마를 쓰는지와 늘 있어야 할 것이 보이는지 적는다."""
    shot(name); a, s = area(), seen(); w, h = size(); return dict(what=what, area=a, tall=a and round((a[3] - a[1]) / h, 2), done=spot(FULL), site=spot("shop.example"), field=[box(e) for e in edits()], seen=s[:16])


def wide():
    api("POST", "/_reset"); did(True); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(4); ask(); find("^직접 확인 필요$", 40); time.sleep(1); tap("^직접 하기$"); find(PAGE, 20); time.sleep(3)
    p = look("v01-portrait", "세로"); print("본 것", p, flush=True); log("세로: 페이지와 끝내기가 보인다", p["tall"] and p["tall"] > .4 and shown(p["done"]), p)
    click(edits()[0]); time.sleep(2.5); shot("v02-portrait-typing"); hide_ime(); time.sleep(2)
    ok = turn(1); l = look("v03-wide", "가로"); print("본 것", l, flush=True); log("가로: 페이지가 화면 높이를 거의 다 쓴다", ok and l["tall"] > .75, l); log("가로: 글을 쓰는 칸과 끝내기가 화면 안에 있다", shown(l["done"]) and l["field"] and shown(l["field"][0]), l)
    a = area(); did(True); sh("input", "tap", *map(str, at(210, 145, a))); time.sleep(3); got = clicks(); log("가로: 누른 자리가 페이지의 그 자리에 눌린다", len(got) == 1 and abs(got[0][0] - 210) <= 8 and abs(got[0][1] - 145) <= 8, (got, a))
    click(edits()[0]); time.sleep(2.5); t = look("v04-wide-typing", "가로에서 쓰는 중"); up = "mInputShown=true" in sh("dumpsys", "input_method"); log("가로에서 쓰는 중: 주소와 쓰는 칸이 보인다", up and whole(t) and t["field"] and shown(t["field"][0]), (up, t))
    sh("input", "text", "tester"); time.sleep(1); tap("^입력$"); time.sleep(3); log("가로: 쓴 글이 페이지에 들어간다", "id=tester" in did(), did()); hide_ime(); time.sleep(2.5); shot("v05-wide-typed"); log("가로: 키보드를 닫으면 끝내기가 다시 보인다", shown(spot(FULL)), seen()[:14])
    sh("cmd", "uimode", "night", "yes"); time.sleep(5); find(PAGE, 25); shot("v06-wide-dark"); sh("cmd", "uimode", "night", "no"); time.sleep(5); find(PAGE, 25)
    ok = scale(2.0); g = look("v07-wide-large", "가로, 글자 두 배"); print("본 것", g, flush=True); log("가로, 글자 두 배: 페이지가 크고 쓰는 칸과 끝내기가 화면 안에 있다", ok and g["tall"] > .75 and shown(g["done"]) and g["field"] and shown(g["field"][0]), g)
    was = spot("지우기"); w, h = size(); sh("input", "swipe", str(int(w * .8)), str(int(h * .42)), str(int(w * .8)), str(int(h * .12)), "500"); time.sleep(2); s = seen(); shot("v08-wide-large-scrolled"); last = spot("지우기"); log("가로, 글자 두 배: 옆을 밀면 마지막 페이지 단추에 닿는다", shown(last), (was, last, s))
    click(edits()[0]); time.sleep(2.5); t = look("v09-wide-large-typing", "가로, 글자 두 배로 쓰는 중"); log("가로, 글자 두 배: 쓰는 중에도 주소와 쓰는 칸과 페이지가 보인다", t["field"] and shown(t["field"][0]) and whole(t, g) and t["area"] and t["area"][3] - t["area"][1] > 80, t); hide_ime(); time.sleep(2)
    turn(0); p = look("v10-portrait-large", "세로, 글자 두 배"); log("세로, 글자 두 배: 끝내기가 보인다", shown(p["done"]), p); scale(1.0)
    # 가로로 들면 높이가 360dp 인 폰(갤럭시 S25 크기)
    sh("wm", "size", "1080x2340"); sh("wm", "density", "480"); time.sleep(6); find(PAGE, 25); turn(1)
    for x in (1.0, 1.3, 2.0):
        ok = scale(x); b = look(f"v11-low-{x}", f"낮은 폰 {x}배"); click(edits()[0]); time.sleep(2.5); t = look(f"v12-low-{x}-typing", f"낮은 폰 {x}배로 쓰는 중"); up = "mInputShown=true" in sh("dumpsys", "input_method")
        log(f"높이 360dp, 글자 {x}배: 페이지가 크고 끝내기가 보인다", ok and b["tall"] > .75 and shown(b["done"]), b); log(f"높이 360dp, 글자 {x}배: 쓰는 중에도 주소가 다 보이고 쓰는 칸과 페이지가 있다", up and whole(t, b) and t["field"] and shown(t["field"][0]) and t["area"] and t["area"][3] - t["area"][1] > 60, (up, t)); hide_ime(); time.sleep(2)
    turn_back(); scale(1.0); sh("wm", "size", "reset"); sh("wm", "density", "reset"); time.sleep(6); find(PAGE, 25)
    turn(1); tap(f"^{FULL}$"); ok = find("^로그인을 확인했습니다$|^로그인하지 않았습니다", 40) is not None; log("가로: 끝났어요를 누르면 끝난다", ok and waiting() == [], seen()[-6:]); turn_back()
def turn_back(): sh("settings", "put", "system", "user_rotation", "0"); time.sleep(2)
