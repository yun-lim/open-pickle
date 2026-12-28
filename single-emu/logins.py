"""Scratch: 비서가 로그인 화면에서 멈추고 띄우는 로그인 저장 카드(capy/save-login). 시험 가게에 실제로 로그인되는지까지 본다."""
from lib import *
from hands import SHOP, PAGE, did, waiting as handed
from sheets import SECRET, black, edits, fill, has, hide_ime, sheet
NEED, WRONG = "^로그인 필요$", "synthetic-pw-wrong"
BOTH, ONLY, MYSELF = "저장하고 로그인", "저장만 하기", "저장하지 않고 직접 로그인"


def items(): return api("GET", "/vault/items")["items"]
def cards(): return api("GET", "/vault/logins")["items"]
def clean():
    for c in cards(): api("POST", f"/vault/logins/{c['id']}/finish", dict(result="canceled"))
    for h in handed(): api("POST", f"/browser/handovers/{h['id']}/finish", dict(result="canceled"))
    time.sleep(2)
    for i in items(): api("DELETE", "/vault/items/" + i["id"])
    api("POST", "/_reset"); did(True)
def ask(page="/login"): api("POST", "/chat/messages", dict(text=f"로그인해 {SHOP}{page}"))
def able(text):
    """그 글이 든 버튼을 누를 수 있는지. 버튼이 없으면 None."""
    found = nodes(); n = next((n for n in found if n.get("text") == text), None)
    if n is None: return None
    x, y = center(n); around = [m for m in found if m.get("clickable") == "true" and box(m)[0] <= x <= box(m)[2] and box(m)[1] <= y <= box(m)[3]]
    return bool(around) and min(around, key=lambda m: (box(m)[2] - box(m)[0]) * (box(m)[3] - box(m)[1])).get("enabled") == "true"
def open_sheet(): ok = tap("^로그인 적기$") and find("이 사이트에서만 쓸 수 있게", 12) is not None; time.sleep(1.5); return ok
def write(name, word, first=0):
    if name: fill(first, name)
    fill(first + 1, word)
def everything(): return json.dumps([server_texts(20), items(), cards()], ensure_ascii=False)


def logins():
    clean(); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(6)
    # 저장하고 바로 로그인
    ask("/login?google"); ok = find(NEED, 40) is not None; time.sleep(1); s = seen(); shot("g01-card"); log("로그인 카드: 사이트, 남은 시간, 두 버튼이 있다", ok and "shop.example" in s and has(s, "남음") and {"그만두기", "로그인 적기"} <= set(s) and has(s, "'Google로 계속하기'는 Google이 막습니다"), s[-9:]); log("로그인 카드: (전제) 서버의 카드도 하나다", len(cards()) == 1, cards())
    ok = open_sheet(); s = seen(); dark, note = black("g02-sheet-black"); log("로그인 시트: 사이트와 바로 할 일이 적혀 있다", ok and "로그인 저장" in s and "shop.example" in s and has(s, "'저장하고 로그인'을 누르면 저장한 뒤 바로 '아이디', '비밀번호' 칸에 넣고 '로그인' 을(를) 누릅니다"), s); log("로그인 시트: 캡처에 찍히지 않는다", dark, note)
    log("로그인 시트: 적기 전에는 저장할 수 없다", able(BOTH) is False and able(ONLY) is False, (able(BOTH), able(ONLY))); write("tester", SECRET); s = seen(nodes(True)); log("로그인 시트: 적은 아이디와 비밀번호가 글로 보이지 않는다", not has(s, SECRET) and not has(s, "tester") and able(BOTH) is True, (able(BOTH), s))
    did(True); tap(f"^{BOTH}$"); ok = find("^로그인했습니다\\.", 40) is not None; time.sleep(1); s = seen(); shot("g03-logged-in"); log("저장하고 로그인: 그 사이트에 로그인되고 카드가 사라진다", ok and f"POST /login tester {len(SECRET)}" in did() and cards() == [] and not has(s, "로그인 적기"), (did(), s[-6:]))
    got = items(); log("저장하고 로그인: 볼트에 하나 저장되고 값은 어디에도 없다", [(i["label"], i["domains"]) for i in got] == [("shop.example", ["shop.example"])] and SECRET not in everything(), got)
    # 볼트 목록에서 저장한 곳과 고치기
    sheet("볼트"); s = seen(); log("볼트: 로그인 카드로 저장한 항목에 저장한 곳과 고치기가 있다", has(s, "저장한 곳") and "shop.example 고치기" in s, s); tap("^shop\\.example 고치기$"); time.sleep(2); s = seen(); log("볼트 고치기: 이름과 호스트는 글로만 있고 적는 칸은 둘이다", "저장한 값 고치기" in s and has(s, "비워 두면 저장해 둔 값을 그대로") and len(edits()) == 2, (len(edits()), s)); write("", "synthetic-pw-new"); tap("^볼트에 저장$"); time.sleep(3); s = seen(); log("볼트 고치기: 저장되고 항목은 하나 그대로다", has(s, "저장했습니다") and len(items()) == 1, (s, items())); restart(); find("^실시간 연결됨$", 30)
    # 틀린 비밀번호
    clean(); restart(); find("^실시간 연결됨$", 30); time.sleep(4); ask(); find(NEED, 40); open_sheet(); write("tester", WRONG); tap(f"^{BOTH}$"); ok = find("^저장한 로그인 고치기$", 40) is not None; s = seen(); shot("g04-wrong"); log("틀린 비밀번호: 고치는 카드가 다시 뜬다", ok and "POST /login 틀림" in did(), (did(), s[-8:]))
    open_sheet(); s = seen(); log("틀린 비밀번호: 아이디를 비워도 된다고 적혀 있다", "저장한 로그인 고치기" in s and has(s, "비워 두면 저장해 둔 아이디를 그대로 씁니다"), s); write("", SECRET); tap(f"^{BOTH}$"); ok = find("^로그인했습니다\\.", 40) is not None; log("틀린 비밀번호: 비밀번호만 고쳐 로그인되고 항목은 하나다", ok and f"POST /login tester {len(SECRET)}" in did() and len(items()) == 1, (did(), items()))
    # 저장만
    clean(); restart(); find("^실시간 연결됨$", 30); time.sleep(4); ask(); find(NEED, 40); open_sheet(); write("tester", SECRET); tap(f"^{ONLY}$"); ok = find("^저장만 했습니다\\.", 40) is not None; log("저장만 하기: 저장되고 그 사이트에 넣지 않는다", ok and len(items()) == 1 and not any(x.startswith("POST") for x in did()), (did(), len(items()), seen()[-5:]))
    # 닫기, 껐다 켜기, 직접 로그인
    clean(); ask(); find(NEED, 40); open_sheet(); tap("^닫기$"); time.sleep(2); s = seen(); log("로그인 카드: Google 버튼이 없는 화면이면 막힌다고 하지 않는다", not has(s, "Google"), s[-7:]); log("닫기: 시트를 닫아도 카드가 남는다", "로그인 적기" in s and len(cards()) == 1, s[-7:]); restart(); ok = find(NEED, 30) is not None; s = seen(); shot("g05-reopened"); log("로그인 카드: 앱을 껐다 켜도 다시 뜬다", ok and "shop.example" in s, s[-8:])
    open_sheet(); tap(f"^{MYSELF}$"); ok = find(PAGE, 40) is not None; s = seen(); log("직접 로그인: 넘겨받은 화면이 바로 열린다", ok and len(handed()) == 1 and items() == [], s[:8]); tap("^그만두기$"); ok = find("^로그인하지 않았습니다", 40) is not None; log("직접 로그인: 그만두면 하지 않았다고 답한다", ok, seen()[-5:])
    # 카드에서 그만두기
    clean(); ask(); find(NEED, 40); time.sleep(1); tap("^그만두기$"); ok = find("^로그인하지 않았습니다", 40) is not None; s = seen(); shot("g06-canceled"); log("그만두기: 카드가 사라지고 저장하지 않는다", ok and cards() == [] and items() == [] and "로그인 적기" not in s, s[-6:])
    # 알림
    clean(); home(); ask(); ok = wait_note("로그인이 필요해요", 40); log("알림: 앱을 닫아 둔 동안 온다", ok, posted()); tap_note("로그인이 필요해요", "g07-shade"); ok = find("이 사이트에서만 쓸 수 있게", 25) is not None; s = seen(); log("알림: 누르면 적는 시트가 바로 열린다", ok and "shop.example" in s, s[:9]); tap("^닫기$"); time.sleep(1.5)
    home(); api("POST", f"/vault/logins/{cards()[0]['id']}/finish", dict(result="canceled")); time.sleep(3); log("알림: 다른 곳에서 끝나면 사라진다", "로그인이 필요해요" not in posted(), posted()); launch(); time.sleep(2); s = seen(); log("로그인 카드: 다른 곳에서 끝난 것은 돌아왔을 때 없다", "로그인 적기" not in s, s[-6:])
    # 지난 글 찾기를 연 동안
    clean(); restart(); find("^실시간 연결됨$", 30); time.sleep(3); tap("^지난 글 찾기$"); time.sleep(2); ask(); ok = find("^로그인을 기다리는 일이 있습니다$", 40) is not None; shot("g08-while-finding"); log("지난 글 찾기: 로그인을 기다린다고 보인다", ok, seen()[:8]); tap("^로그인을 기다리는 일이 있습니다$"); ok = find(NEED, 12) is not None; log("지난 글 찾기: 누르면 닫히고 카드가 보인다", ok, seen()[-7:])
    # 모양
    sh("cmd", "uimode", "night", "yes"); time.sleep(3); shot("g09-dark"); sh("cmd", "uimode", "night", "no"); sh("settings", "put", "system", "font_scale", "2.0"); time.sleep(4); found = nodes(); shot("g10-large"); n = next((box(n) for n in found if n.get("text") == "로그인 적기"), None); log("글자 두 배: 카드의 버튼이 화면 안에 있다", n is not None and n[2] <= W and n[3] <= H, (n, seen(found)[-8:]))
    if n: open_sheet(); s = seen(); b = next((box(m) for m in nodes() if m.get("text") == BOTH), None); log("글자 두 배: 시트의 저장 버튼이 화면 안에 있다", b is not None and b[2] <= W and b[3] <= H, (b, s))
    sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(3)
    # 사이트 없이
    clean(); restart(); find("^실시간 연결됨$", 30); time.sleep(4); api("POST", "/chat/messages", dict(text="볼트 열어")); ok = find("^어느 사이트의 로그인인지도 적어 주세요$", 40) is not None; shot("g11-any"); log("볼트 열어: 사이트도 적으라는 카드가 뜬다", ok, seen()[-7:]); open_sheet(); s = seen(); log("볼트 열어: 사이트 칸이 있고 직접 로그인은 없다", len(edits()) == 3 and MYSELF not in s and "사이트 주소" in s, (len(edits()), s))
    fill(0, "github"); write("tester", SECRET, 1); tap(f"^{ONLY}$"); time.sleep(3); s = seen(); log("볼트 열어: 주소가 아니면 서버의 까닭을 보인다", has(s, "github.com 처럼 주소로 적어 주세요") and items() == [], s); fill(0, "github.com", clear=8); tap(f"^{ONLY}$"); ok = find("^저장했습니다\\.", 40) is not None; log("볼트 열어: 고쳐 적으면 저장된다", ok and [i["domains"] for i in items()] == [["github.com"]], (items(), seen()[-5:]))
    # 평문 연결
    clean(); fresh(url="http://127.0.0.1:8001"); launch(); find("^실시간 연결됨$", 30); time.sleep(3); ask(); find(NEED, 40); open_sheet(); s = seen(); log("HTTPS 가 아니면 적지 못하고 까닭을 말한다", has(s, "서버를 HTTPS로 설정해야 저장할 수 있습니다") and able(BOTH) is False, (able(BOTH), s)); clean()
