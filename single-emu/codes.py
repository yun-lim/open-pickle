"""Scratch: 볼트에 맡긴 인증 앱 키로 승인한 로그인에 이어 코드를 넣는다(capy/otp-codes). 가게는 코드를 실제로 맞춰 본다."""
import lib
from lib import *
from hands import SHOP, did, waiting as handed
from logins import able, cards, clean, everything, items, open_sheet
from sheets import SECRET, black, edits, has, hide_ime, sheet, to_chat
from paying import type_in, fill
from paying import screen, inside, connect
NEED, BOTH, KEY = "^로그인 필요$", "저장하고 로그인", "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
ALSO, WARN = "이어서 인증번호를 물으면 이 키로 만든 인증 앱 코드도 넣습니다", "중요한 계정은 적지 않는 편이 좋습니다"


def ask(path, how="코드"): api("POST", "/chat/messages", dict(text=f"{how}로그인 {SHOP}{path}"))
def approvals(): return api("GET", "/approvals")["items"]
def waiting(): return api("GET", "/approvals?status=pending")["items"]
def write(key=KEY, name="tester", word=SECRET):
    for i, text in enumerate((name, word, key)):
        if text: fill(i, text)
def drag_up(): swipe(.6, .35, 500, 1.2)
def windows():
    """떠 있는 창을 모두 읽는다. 붙여넣기 메뉴는 앱의 창과 다른 창이라 보통의 dump 에는 없다."""
    sh("rm", "-f", "/sdcard/w.xml"); print("windows:", sh("uiautomator", "dump", "--windows", "/sdcard/w.xml")[-120:], flush=True)
    x = adb("exec-out", "cat", "/sdcard/w.xml"); return list(lib.E.fromstring(x).iter("node")) if x.startswith(b"<?xml") else []
def hold(i):
    """i 번째 칸을 길게 누르고, 떠 있는 모든 창의 글을 준다."""
    hide_ime(); x, y = center(edits()[i]); sh("input", "swipe", str(x), str(y), str(x), str(y), "900"); time.sleep(2); found = windows(); return found, seen(found)
def copy_key():
    tap(f"^{INPUT}$"); time.sleep(.8); type_in(KEY); sh("input", "keycombination", "113", "29"); time.sleep(.5); sh("input", "keycombination", "113", "31"); time.sleep(1); sh("input", "keyevent", "67"); time.sleep(.5); hide_ime()


def codes():
    clean(); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(6)
    ask("/app"); ok = find(NEED, 40) is not None; open_sheet(); s = seen(); dark, note = black("o01-sheet-black"); log("시트: 키를 적는 칸과 중요한 계정은 적지 말라는 안내가 있고 캡처되지 않는다", ok and has(s, "인증 앱 설정 키 (선택)") and has(s, WARN) and dark, (s, note))
    log("시트: 키를 적기 전에는 코드를 넣는다고 하지 않는다", not has(s, "인증 앱 코드도"), s); write(); s = seen(nodes(True)); log("시트: 키를 적으면 코드도 넣는다고 적고, 값은 글로 보이지 않는다", has(s, ALSO) and not has(s, KEY) and not has(s, SECRET), s)
    did(True); before = len(approvals()); tap(f"^{BOTH}$"); ok = find("^로그인했습니다\\.", 60) is not None; got = did(); s = seen(); shot("o02-logged-in"); log("저장하고 로그인: 코드까지 넣어 로그인되고 카드를 또 띄우지 않는다", ok and got.count("CODE 맞음") == 1 and "CODE 틀림" not in got and len(approvals()) == before and handed() == [], (got, approvals(), s[-6:]))
    got = items(); log("볼트: 항목 하나에 키도 저장된다", [sorted(i["fields"]) for i in got] == [["password", "totp", "username"]], got)
    # 저장해 둔 것으로 다시 로그인
    did(True); ask("/app", "다시"); end = time.time() + 40
    while time.time() < end and not waiting(): time.sleep(.5)
    ids = {a["id"] for a in waiting()}; ok = find("^승인$", 20) is not None; time.sleep(1); s = seen(); shot("o03-approval"); log("승인 카드: 인증 앱 코드도 넣는다고 적혀 있다", ok and has(s, "인증 앱 코드도 넣음"), s)
    tap("^승인$"); time.sleep(1.5)
    if (n := find("^승인$", 3)) is not None and waiting(): click(n)
    ok = find("^로그인했습니다\\.", 60) is not None if len(server_texts(20)) else False; end = time.time() + 40
    while time.time() < end and "CODE 맞음" not in did(): ids |= {a["id"] for a in waiting()}; time.sleep(.3)
    time.sleep(4); ids |= {a["id"] for a in waiting()}; got = did(); s = seen(); shot("o04-again"); log("다시 로그인: 승인 한 번으로 코드까지 들어간다", ok and got.count("CODE 맞음") == 1 and len(ids) == 1 and waiting() == [], (got, len(ids), s[-6:]))
    # 문자로 보낸 번호
    did(True); ask("/sms", "다시"); end = time.time() + 40
    while time.time() < end and not waiting(): time.sleep(.5)
    for a in waiting(): api("POST", f"/approvals/{a['id']}/decision", dict(decision="approve"))
    ok = find("^직접 확인 필요$", 60) is not None; s = seen(); shot("o05-sms"); log("문자 번호: 넣지 않고 화면을 넘긴다", ok and len(handed()) == 1 and not any(x.startswith("CODE") for x in did()), (did(), s[-7:])); tap("^그만두기$"); time.sleep(4)
    # 기록
    sheet("볼트"); tap("^쓴 기록 보기$"); time.sleep(3); s = seen(); log("쓴 기록: 키가 아니라 코드를 넣었다고 보인다", has(s, "인증 앱 코드") and not has(s, "totp"), s); restart(); find("^실시간 연결됨$", 30); time.sleep(3)
    # 키만 지우기
    sheet("볼트"); tap("^shop\\.example 고치기$"); time.sleep(2); s = seen(); log("고치기: 저장해 둔 키를 지우는 버튼이 있다", "저장해 둔 설정 키 지우기" in s, s); tap("^저장해 둔 설정 키 지우기$"); s = seen(); log("고치기: 저장해야 지워진다고 알린다", has(s, "저장하면 인증 앱 설정 키를 지웁니다") and "설정 키를 지우지 않기" in s and "totp" in items()[0]["fields"], s)
    tap("^볼트에 저장$"); ok = find("^볼트에 저장했습니다\\.$", 20) is not None; log("고치기: 키만 지워지고 아이디와 비밀번호는 남는다", ok and [sorted(i["fields"]) for i in items()] == [["password", "username"]], items())
    # 읽을 수 없는 키
    tap("^닫기$"); time.sleep(2); tap("^shop\\.example 고치기$"); time.sleep(2); s = seen(); log("고치기: 키가 없는 항목에는 지우는 버튼이 없다", "저장해 둔 설정 키 지우기" not in s, s); fill(2, "123456"); tap("^볼트에 저장$"); ok = find("인증 앱 설정 키로 읽을 수 없어", 20) is not None; log("고치기: 앱에 나온 숫자를 적으면 까닭을 알리고 저장하지 않는다", ok and [sorted(i["fields"]) for i in items()] == [["password", "username"]], seen())
    # 붙여넣기
    restart(); find("^실시간 연결됨$", 30); clean(); restart(); find("^실시간 연결됨$", 30); time.sleep(3); copy_key(); ask("/app"); find(NEED, 40); open_sheet()
    paste = lambda s: has(s, "Paste") or has(s, "붙여넣기"); (_, a), (_, b) = hold(0), hold(1); found, c = hold(2); clip = sh("dumpsys", "clipboard"); print("clipboard:", KEY in clip, len(clip), flush=True); log("붙여넣기: 키 칸에만 메뉴가 뜬다", not paste(a) and not paste(b) and paste(c), dict(id=a[-6:], pw=b[-6:], key=c[-6:]))
    n = next((n for n in found if re.search("^(Paste|붙여넣기)$", n.get("text") or n.get("content-desc") or "")), None)
    if n is not None: click(n)
    time.sleep(1.5); s = seen(nodes(True)); log("붙여넣기: 키가 가려진 채 들어가고 복사는 없다", has(s, "•" * 32) and not has(s, KEY) and not (any(x in ("Copy", "Cut", "복사", "잘라내기") for x in c)), (s, c[-6:]))
    tap("^닫기$"); time.sleep(1); clean()
    log("키와 코드가 대화, 볼트 목록, 서버 기록에 없다", KEY not in everything() and "환영합니다 " not in json.dumps(server_texts(50), ensure_ascii=False) and KEY not in open("server.log", errors="ignore").read(), server_texts(12))


LOOKS = [("light", None, None, "1.0", "no"), ("dark", None, None, "1.0", "yes"), ("huge", None, None, "2.0", "no"), ("small", "720x1280", 360, "1.0", "no")]


def codelook():
    """캡처 막기를 끈 시험용 앱으로 모양을 찍는다. 값은 지어낸 것이다."""
    clean(); fresh(); launch(); find("^실시간 연결됨$", 30)
    for name, size, dpi, font, night in LOOKS:
        clean(); screen(size, dpi, font, night); connect(); ask("/app"); find(NEED, 40); open_sheet(); shot(f"r-{name}-sheet"); ok, b = inside(BOTH); log(f"{name}: 시트의 저장 버튼이 화면 안에 있다", ok, b); words = seen()
        if name in ("light", "dark"): write(); time.sleep(1.5); shot(f"r-{name}-filled")
        for page in range(6):
            was = seen(); drag_up(); s = seen(); words += [x for x in s if x not in words]; shot(f"r-{name}-down-{page}")
            if s == was: break
        log(f"{name}: 끝까지 밀면 키 칸과 안내, 직접 로그인까지 다 나온다", all(has(words, x) for x in ("인증 앱 설정 키 (선택)", WARN, "저장하지 않고 직접 로그인")), words); tap("^닫기$"); time.sleep(1); find("쓰던|닫을까요|버리", 2)
    screen(None, None, "1.0", "no"); clean(); restart(); find("^실시간 연결됨$", 30)
    api("POST", "/vault/items", dict(kind="login", label="github", domains=["github.com"], fields=dict(username="tester", password=SECRET, totp=KEY)))
    sheet("볼트"); shot("r-vault-list"); tap("^github 고치기$"); time.sleep(2); shot("r-vault-fix"); tap("^저장해 둔 설정 키 지우기$"); time.sleep(1); shot("r-vault-remove"); tap("^볼트에 저장$"); time.sleep(3); shot("r-vault-removed"); tap("^닫기$"); time.sleep(1); tap("^추가$"); time.sleep(2); shot("r-vault-add"); drag_up(); shot("r-vault-add-down"); log("볼트: 추가하는 시트에도 키 칸과 안내가 있다", has(seen(), "인증 앱 설정 키 (선택)") and has(seen(), WARN), seen())
    to_chat(); clean()
