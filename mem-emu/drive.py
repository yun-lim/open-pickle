"""Scratch: 실제 서버로 기억 관리 화면을 에뮬레이터에서 처음부터 끝까지 써 본다."""
import io, json, os, re, subprocess, sys, time, urllib.request, xml.etree.ElementTree as E
from PIL import Image
PKG, TOKEN, OUT = "com.openpickle.app", "att-smoke-token-0123456789", sys.argv[1]
os.makedirs(OUT, exist_ok=True); R = []
def adb(*a, data=None): return subprocess.run(["adb", *a], input=data, capture_output=True, timeout=90).stdout
def sh(*a): return adb("shell", *a).decode("utf8", "ignore")
def shot(n): open(f"{OUT}/{n}.png", "wb").write(adb("exec-out", "screencap", "-p"))
def log(name, ok, note=""):
    R.append(dict(check=name, ok=bool(ok), note=str(note)[:900])); print("OK  " if ok else "FAIL", name, "|", str(note)[:900], flush=True)
    json.dump(R, open(f"{OUT}/results.json", "w"), ensure_ascii=False, indent=1)
def get(path, raw=False):
    q = urllib.request.Request("http://127.0.0.1:8000/api/v1" + path, headers={"Authorization": "Bearer " + TOKEN})
    with urllib.request.urlopen(q, timeout=10) as r: b = r.read(); return b if raw else json.loads(b)
def nodes():
    for _ in range(8):
        sh("uiautomator", "dump", "/sdcard/u.xml"); x = adb("exec-out", "cat", "/sdcard/u.xml")
        if x.startswith(b"<?xml"):
            found = list(E.fromstring(x).iter("node"))
            stuck = next((n.get("text") for n in found if "isn't responding" in (n.get("text") or "")), None)
            if stuck is None: return found
            # 느린 에뮬레이터의 다른 앱이 멈췄다는 창이다. 우리 앱이면 실패로 남긴다.
            print("dialog:", stuck, flush=True)
            if "Pickle" in stuck or "피클" in stuck: log("our app keeps responding", False, stuck)
            x, y = center(next(n for n in found if n.get("text") == "Wait")); sh("input", "tap", str(x), str(y))
        time.sleep(1)
    return []
def label(n): return n.get("text") or n.get("content-desc") or ""
def seen(): return [label(n) for n in nodes() if label(n)]
def find(pattern, t=20):
    end = time.time() + t
    while time.time() < end:
        for n in nodes():
            if re.search(pattern, n.get("text") or "") or re.search(pattern, n.get("content-desc") or ""): return n
        time.sleep(.5)
def center(n): a, b, c, d = map(int, re.findall(r"\d+", n.get("bounds"))); return (a + c) // 2, (b + d) // 2
def tap(pattern, t=20):
    n = find(pattern, t)
    if n is None: log(f"found {pattern}", False, seen()); shot("missing-" + re.sub(r"\W+", "", pattern)[:20]); return False
    x, y = center(n); sh("input", "tap", str(x), str(y)); time.sleep(1.2); return True
def say(text):
    tap("^오픈 피클에게 메시지$"); time.sleep(.6); sh("input", "text", text); time.sleep(.6); tap("^전송$"); time.sleep(.5)
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4")
def messages():
    out = []
    for c in reversed(get("/conversations")["items"]): out += [m for m in get(f"/chat/messages?conversation_id={c['id']}")["items"] if m["role"] in ("user", "assistant")]
    return out
def wait_messages(n, t=25):
    end = time.time() + t
    while time.time() < end:
        m = messages()
        if len(m) >= n: return m
        time.sleep(.5)
    return messages()

def api(method, path, body=None):
    q = urllib.request.Request("http://127.0.0.1:8000/api/v1" + path, method=method, data=json.dumps(body).encode() if body else None, headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    with urllib.request.urlopen(q, timeout=10) as r: b = r.read(); return json.loads(b) if b else None
def saved(): return [m["content"] for m in api("GET", "/memories")["items"]]
def start(token=TOKEN):
    prefs = f'<map><string name="runtime_url">http://127.0.0.1:8000</string><string name="api_token">{token}</string></map>'
    sh("am", "force-stop", PKG); adb("shell", "-T", "run-as", PKG, "tee", "shared_prefs/connection.xml", data=prefs.encode())
    sh("am", "start", "-W", "-n", PKG + "/.MainActivity"); time.sleep(3)
def hide():
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4"); time.sleep(.8)
def field(value):
    n = next((n for n in nodes() if n.get("class") == "android.widget.EditText"), None)
    if n is None: log("found a text field", False, seen()); return
    x, y = center(n); sh("input", "tap", str(x), str(y)); time.sleep(.8); sh("input", "keyevent", "KEYCODE_MOVE_END"); sh("input", "text", value); time.sleep(1); hide()
def opened(): tap("^서버 연결 설정$"); time.sleep(1.5); shot("01-settings"); tap("^기억 관리$"); time.sleep(3)
def main():
    sh("pm", "clear", PKG); adb("reverse", "tcp:8000", "tcp:8000"); sh("run-as", PKG, "mkdir", "-p", "shared_prefs"); sh("pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS"); sh("dumpsys", "deviceidle", "whitelist", "+" + PKG)
    start(); opened(); shot("02-empty"); s = seen(); log("an empty list says so", any("저장된 기억이 없습니다" in x for x in s), s); tap("^닫기$")
    for t in ("땅콩(Peanut) 알레르기가 있다", "매운 음식을 잘 못 먹는다", "사는 곳은 파주 운정이고 주로 자동차로 이동한다. 자동차 보험은 눈길 사고를 보장하지 않아서 눈이 오는 날에는 버스나 택시를 먼저 알려 주면 좋겠다. 병원은 점심시간과 주차 되는지를 꼭 같이 확인해 준다."): api("POST", "/memories", {"content": t}); time.sleep(1)
    opened(); shot("03-list"); s = seen(); log("saved memories are listed with their time", sum(bool(re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d$", x)) for x in s) >= 1 and any("땅콩" in x for x in s) and any("매운" in x for x in s), s)
    field("peanut"); shot("04-found"); s = seen(); log("finding ignores case and hides the rest", any("땅콩" in x for x in s) and not any("매운" in x for x in s), s)
    field("zzz"); shot("05-none"); s = seen(); log("nothing found is explained", any("찾은 기억이 없습니다" in x for x in s), s); tap("^닫기$"); opened()
    tap("^추가$"); time.sleep(1); shot("06-add"); before = saved(); tap("^저장$"); time.sleep(2); log("an empty memory cannot be saved", saved() == before and find("^기억 추가$", 3) is not None, seen()); field("likes%stea"); shot("07-typed"); tap("^저장$"); time.sleep(3); shot("08-added"); s = seen()
    log("an added memory reaches the server and the list", "likes tea" in saved() and any("likes tea" in x for x in s), (saved(), s))
    tap("^likes tea$"); time.sleep(1); field("%sand%scoffee"); tap("^저장$"); time.sleep(3); shot("09-edited"); s = seen(); log("an edited memory is saved", "likes tea and coffee" in saved() and any("likes tea and coffee" in x for x in s), (saved(), s))
    long = "긴 기억 " + "가" * 495; api("POST", "/memories", {"content": long}); tap("^새로고침$"); time.sleep(2)
    tap("^긴 기억 "); time.sleep(1); field("abcdef"); tap("^저장$"); time.sleep(3); shot("10-too-long"); s = seen(); log("a refusal shows the server's reason and keeps the text", long in saved() and any(x.endswith("abcdef") for x in s), [x[:120] for x in s]); tap("^취소$"); time.sleep(1)
    api("DELETE", "/memories/" + next(m["id"] for m in api("GET", "/memories")["items"] if m["content"] == long)); tap("^새로고침$"); time.sleep(2)
    tap("^likes tea and coffee$"); time.sleep(1); tap("^이 기억 지우기$"); time.sleep(1); shot("11-confirm"); log("deleting asks first", "likes tea and coffee" in saved() and find("되돌릴 수 없습니다", 3) is not None, saved()); tap("^지우기$"); time.sleep(3); shot("12-deleted"); s = seen(); log("a deleted memory is gone", "likes tea and coffee" not in saved() and len(saved()) == 3 and not any("likes tea" in x for x in s), (saved(), s))
    tap("매운 음식"); time.sleep(1); gone = next(m["id"] for m in api("GET", "/memories")["items"] if "매운" in m["content"]); api("DELETE", "/memories/" + gone); field("abc"); tap("^저장$"); time.sleep(3); shot("13-gone"); s = seen(); log("a memory removed elsewhere is explained", any("이미 지워졌습니다" in x for x in s), s)
    for n in range(25): api("POST", "/memories", {"content": f"긴 목록 확인용 기억 {n + 1}"})
    tap("^새로고침$"); time.sleep(3); sh("input", "swipe", "540", "1700", "540", "500", "300"); time.sleep(1.5); shot("14-scrolled"); s = seen(); log("a long list scrolls", any("긴 목록" in x for x in s) and not any("땅콩" in x for x in s), s)
    sh("cmd", "uimode", "night", "yes"); time.sleep(3); shot("15-dark"); sh("cmd", "uimode", "night", "no"); sh("settings", "put", "system", "font_scale", "1.6"); time.sleep(4); start(); opened(); shot("16-large"); sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(3)
    start("wrong-token-0123456789abcdef"); opened(); shot("17-bad-token"); s = seen(); log("a wrong token is explained", any("서버 주소와 토큰을 확인하세요" in x for x in s), s)
try: main()
except Exception as e: log("script stopped", False, repr(e)); shot("99-stopped"); raise
