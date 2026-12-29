"""Scratch: 폰을 가로로 들고 시트에 쓴다(capy/wide-sheets). 높이가 360dp 인 폰에서 키보드가 떠도 쓰는 칸과 버튼이 보이는지, 저장되는지 본다."""
from lib import *
from sheets import edits, has, hide_ime
from wide import shown, size, turn_back
RULE, FACT = "답 끝에 한 줄 요약을 붙인다", "매운 음식을 잘 못 먹는다"
DP = 3  # wm density 480


def ime_top():
    """키보드의 위 끝(px). 떠 있지 않으면 None."""
    got = re.findall(r"type=ime[^\n]*?frame=\[(\d+),(\d+)\]\[(\d+),(\d+)\][^\n]*?visible=true", sh("dumpsys", "window")); tops = [int(b) for a, b, c, d in got if int(d) > int(b)]; return min(tops) if tops else None
def slide(a, b): w, h = size(); sh("input", "swipe", str(int(w * .35)), str(int(h * a)), str(int(w * .35)), str(int(h * b)), "400"); time.sleep(1.2)
def reach(pattern):
    for _ in range(8):
        if (n := find(pattern, 2)) is not None and shown(box(n)) and box(n)[3] < size()[1] * .88: return n
        slide(.75, .45)
def into(name): tap("^설정$"); time.sleep(2); n = reach(f"^{name}$"); n is not None and click(n); time.sleep(3)
def spots(*names): return {t: next((box(n) for n in nodes() if n.get("text") == t), None) for t in names}
def tall(b): return b is not None and b[3] - b[1]
def out():
    for _ in range(4):
        if INPUT in seen(): return
        sh("input", "keyevent", "4"); time.sleep(1.5)


def typed(name, what, i, *buttons):
    """i 번째 칸을 눌러 키보드를 띄우고, 그 칸과 버튼이 키보드 위에 있는지 본다."""
    before = spots(*buttons); shot(f"{name}-before"); found = edits(); i < len(found) and click(found[i]); time.sleep(3); top = ime_top(); shot(f"{name}-typing")
    field = next((box(n) for n in edits() if n.get("focused") == "true"), None); now = spots(*buttons)
    # 여러 줄을 쓰는 칸은 화면보다 커서 아래가 가려진다. 위에서부터 40dp 가 보이면 쓰는 줄이 보인다.
    ok = top is not None and field is not None and min(field[3], top) - field[1] >= 40 * DP and all(b is not None and b[3] <= top + 2 and tall(b) >= tall(before[t] or b) - 2 for t, b in now.items())
    log(f"{what}: 쓰는 동안 쓰는 칸과 버튼이 키보드 위에 보인다", ok, dict(ime=top, field=field, field_dp=field and top and round((min(field[3], top) - field[1]) / DP), buttons=now, before=before, size=size())); return ok


def low():
    api("POST", "/_reset"); [api("DELETE", "/rules/" + r["id"]) for r in api("GET", "/rules")["items"]]; [api("DELETE", "/memories/" + m["id"]) for m in api("GET", "/memories")["items"]]; [api("DELETE", "/schedules/" + x["id"]) for x in api("GET", "/schedules")["items"]]
    api("POST", "/_rules", dict(items=[RULE])); api("POST", "/memories", dict(content=FACT)); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(3)
    sh("wm", "size", "1080x2340"); sh("wm", "density", "480"); time.sleep(6); sh("settings", "put", "system", "user_rotation", "1"); time.sleep(6)
    for x in (1.0, 1.3, 2.0):
        sh("settings", "put", "system", "font_scale", str(x)); time.sleep(6); find(f"^{INPUT}$", 20)
        into("규칙"); shot(f"l-{x}-rules"); n = reach(f"^{RULE}$"); n is not None and click(n); time.sleep(2); typed(f"l-{x}-rule", f"글자 {x}배, 규칙 고치기", 0, "취소", "저장")
        if x == 1.0:
            sh("input", "text", "%sok"); time.sleep(1.5); shot("l-rule-typed"); tap("^저장$"); time.sleep(4); got = [r["instruction"] for r in api("GET", "/rules")["items"]]; log("가로: 키보드가 뜬 채 저장을 누르면 고친 규칙이 저장된다", got != [RULE] and len(got) == 1 and "ok" in got[0], got)
            n = reach("ok"); n is not None and click(n); time.sleep(2); n = reach("^이 규칙 지우기$"); n is not None and click(n); time.sleep(1.5); s = seen(); b = spots("그만두기", "지우기"); shot("l-rule-confirm"); log("가로: 지우기 전에 묻는 말과 버튼이 보인다", has(s, "이 규칙을 지울까요?") and all(map(shown, b.values())), (b, s)); tap("^그만두기$"); time.sleep(1)
            for r in api("GET", "/rules")["items"]: api("DELETE", "/rules/" + r["id"])
            api("POST", "/_rules", dict(items=[RULE]))
        else: hide_ime(); tap("^취소$")
        out()
        into("기억"); n = reach(f"^{FACT}$"); n is not None and click(n); time.sleep(2); typed(f"l-{x}-memory", f"글자 {x}배, 기억 고치기", 0, "취소", "저장"); hide_ime(); out()
        into("서버 연결"); typed(f"l-{x}-server", f"글자 {x}배, 서버 연결", 0, "취소", "저장"); hide_ime(); out()
    sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(5)
    into("스케줄"); tap("^추가$"); find("^스케줄 추가$"); time.sleep(1.5); typed("l-schedule", "스케줄 추가, 제목", 0, "취소", "저장"); hide_ime(); out()
    into("볼트"); tap("^추가$"); find("^볼트 보안 입력$"); time.sleep(1.5); typed("l-vault", "볼트 입력, 이름", 0, "닫기", "볼트에 저장"); hide_ime(); out()
    # 어두운 화면과, 처음 크기의 폰
    into("규칙"); n = reach(f"^{RULE}$"); n is not None and click(n); time.sleep(2); sh("cmd", "uimode", "night", "yes"); time.sleep(5); s = seen(); "규칙 고치기" in s or (out(), into("규칙"), click(reach(f"^{RULE}$")), time.sleep(2)); typed("l-dark", "어두운 화면, 규칙 고치기", 0, "취소", "저장"); hide_ime(); out(); sh("cmd", "uimode", "night", "no"); time.sleep(4)
    turn_back(); sh("wm", "size", "reset"); sh("wm", "density", "reset"); time.sleep(6); find(f"^{INPUT}$", 20); tap("^설정$"); time.sleep(2); shot("l-portrait-settings"); tap("^규칙$"); time.sleep(3); tap(f"^{RULE}$"); time.sleep(2); shot("l-portrait"); b = spots("취소", "저장"); f = box(edits()[0]); log("세로: 버튼은 본문 아래에 있다", b["취소"] is not None and b["취소"][1] >= f[3], (f, b)); out()
