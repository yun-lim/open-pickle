"""넘겨받은 화면에서 끝내기를 누르고 바로 닫기, 돌리기, 서버 바꾸기. 가짜 서버(server.py)와 에뮬레이터 하나로 돈다.

python3 drive.py <결과 폴더> [done_close cancel_close done_rotate change_server]
8번의 single-emu 와 파일을 나눠 쓰지 않는다. 결과(results.json, 마지막 TOTAL 줄)의 꼴만 같다.
"""
import json, os, re, subprocess, sys, time, urllib.request, xml.etree.ElementTree as E

PKG, TOKEN, OUT = "com.openpickle.app", "hov-smoke-token-0123456789", sys.argv[1]
A, B = "https://localhost:8451", "https://localhost:8452"
PAGE, CARD, TELLING = "누른 자리가 그대로 눌립니다", "직접 확인 필요", "알리는 중…"
TOLD, GAVE_UP = "끝났다고 알렸습니다", "직접 확인을 그만두었습니다"
CALL_LIMIT = 25  # 앱이 요청 하나를 기다리는 시간. 이보다 오래 붙들면 앱이 스스로 포기해 다른 시험이 된다.
os.makedirs(OUT, exist_ok=True)
R = []


def adb(*a, data=None): return subprocess.run(["adb", *a], input=data, capture_output=True, timeout=90).stdout
def sh(*a): return adb("shell", *a).decode("utf8", "ignore")
def shot(name): open(f"{OUT}/{name}.png", "wb").write(adb("exec-out", "screencap", "-p"))
def check(name, ok, note=""):
    R.append(dict(check=name, ok=bool(ok), note=str(note)[:1200])); print("OK  " if ok else "FAIL", name, "|", str(note)[:1200], flush=True)
    json.dump(R, open(f"{OUT}/results.json", "w"), ensure_ascii=False, indent=1)
    if not ok: shot("fail-%02d" % len(R))


# --- 가짜 서버 ---
def ask(path, body=None):
    q = urllib.request.Request("http://127.0.0.1:8450" + path, data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(q, timeout=10) as r: return json.loads(r.read())
def ctl(server, **more): return ask("/ctl", dict(server=server, **more))
def got(server): return [x["what"] for x in ask("/log")[server]["got"] if x["what"] != "connected"]
def state(server): return ask("/log")[server]["status"]
def until(test, t=20):
    end = time.time() + t
    while time.time() < end:
        if test(): return True
        time.sleep(.2)
    return False


# --- 화면 ---
def nodes():
    for _ in range(8):
        sh("rm", "-f", "/sdcard/u.xml"); sh("uiautomator", "dump", "/sdcard/u.xml"); x = adb("exec-out", "cat", "/sdcard/u.xml")
        if x.startswith(b"<?xml"):
            found = list(E.fromstring(x).iter("node")); wait = [n for n in found if n.get("text") == "Wait"]
            if not wait: return [n for n in found if n.get("package") == PKG]
            print("dialog:", [n.get("text") for n in found if "responding" in (n.get("text") or "")], flush=True); sh("input", "tap", *map(str, center(wait[0])))
        time.sleep(1)
    return []
def box(n): return list(map(int, re.findall(r"\d+", n.get("bounds"))))
def center(n): a, b, c, d = box(n); return (a + c) // 2, (b + d) // 2
def words(n): return [n.get("text") or "", n.get("content-desc") or ""]
def seen(found=None): return [w for n in (nodes() if found is None else found) for w in words(n) if w]
def among(found, text): return next((n for n in found if any(text in w for w in words(n))), None)
def find(text, t=25):
    end = time.time() + t
    while time.time() < end:
        n = among(nodes(), text)
        if n is not None: return n
        time.sleep(.3)
def click(n): sh("input", "tap", *map(str, center(n))); time.sleep(1)
def tap(text, t=25):
    n = find(text, t)
    if n is None: check(f"'{text}' 가 있다", False, seen()); return False
    click(n); return True
def quick(*points):
    """화면을 다시 읽지 않고 이어서 누른다. 사람이 누르고 바로 닫는 빠르기다."""
    sh("; ".join(f"input tap {x} {y}" for x, y in points))
def rotate(side): sh("settings", "put", "system", "accelerometer_rotation", "0"); sh("settings", "put", "system", "user_rotation", str(side)); time.sleep(3)
def relaunched(): return sum("relaunch" in line and PKG in line for line in adb("logcat", "-d", "-b", "events").decode("utf8", "ignore").splitlines())


def start():
    """앱을 새로 깔린 것처럼 하고 A 서버에 넘겨받기 하나를 띄운다."""
    rotate(0)
    ctl("A", clear=True, hold=[], new=True); ctl("B", clear=True, hold=[])
    sh("pm", "clear", PKG); sh("pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS"); sh("dumpsys", "deviceidle", "whitelist", "+" + PKG)
    for port in (8451, 8452): adb("reverse", f"tcp:{port}", f"tcp:{port}")
    sh("run-as", PKG, "mkdir", "-p", "shared_prefs")
    xml = f'<map><string name="runtime_url">{A}</string><string name="api_token">{TOKEN}</string></map>'
    adb("shell", "-T", "run-as", PKG, "tee", "shared_prefs/connection.xml", data=xml.encode())
    sh("am", "start", "-W", "-n", PKG + "/.MainActivity"); time.sleep(3)
    return find(CARD, 40) is not None


def open_page():
    """화면을 열고 누를 자리를 미리 알아 둔다."""
    if not tap("직접 하기") or find(PAGE) is None: return None
    time.sleep(2.5); found = nodes()  # 첫 그림이 올 때까지
    spots = {name: among(found, text) for name, text in dict(page=PAGE, enter="엔터", done="끝났어요", cancel="그만두기", close="대화로 돌아가기").items()}
    if None in spots.values(): check("넘겨받은 화면에 버튼이 다 있다", False, seen(found)); return None
    return {name: center(n) for name, n in spots.items()}


def queue_and(finish, *then):
    """누르기 하나는 서버가 붙들고, 엔터는 줄을 세운 채 끝내기를 누른다. 붙들기 시작한 때를 돌려준다."""
    if not start(): check("카드가 뜬다", False, seen()); return None
    spots = open_page()
    if spots is None: return None
    ctl("A", hold=["input"]); began = time.time(); quick(spots["page"])
    if not until(lambda: got("A") == ["tap"], 10): check("누르기가 서버에 닿는다", False, got("A")); return None
    quick(spots["enter"], spots[finish], *(spots[name] for name in then)); return began


def let_go(began, label):
    """붙든 것을 놓는다. 너무 오래 붙들었으면 앱이 포기한 것이라 결과를 믿지 않는다."""
    took = time.time() - began; before = got("A"); ctl("A", hold=[])
    check(f"{label}: (전제) 답을 붙든 동안 앱이 기다렸다", took < CALL_LIMIT - 3 and before == ["tap"], f"{took:.1f}초, {before}")


def finished(label, sent, text):
    ok = until(lambda: state("A") != "waiting", 15); time.sleep(2); s = seen(); shot(label.replace(" ", ""))
    check(f"{label}: 서버에 간 것이 순서까지 맞다", got("A") == sent, got("A"))
    check(f"{label}: 카드가 없어지고 결과를 알려 준다", ok and CARD not in s and any(text in w for w in s) and not any(PAGE in w for w in s), s)


def done_close():
    label = "끝났어요 → 닫기"; began = queue_and("done", "close")
    if began is None: return
    s = seen(); check(f"{label}: 화면은 닫히고 카드에 알리는 중이 보인다", TELLING in s and CARD in s and not any(PAGE in w for w in s), s)
    let_go(began, label); finished(label, ["tap", "key Enter", "finish done"], TOLD)


def cancel_close():
    label = "그만두기 → 닫기"; began = queue_and("cancel", "close")
    if began is None: return
    s = seen(); check(f"{label}: 화면은 닫힌다", not any(PAGE in w for w in s), s)
    let_go(began, label); finished(label, ["tap", "finish canceled"], GAVE_UP)


def done_rotate():
    label = "끝났어요 → 회전"; adb("logcat", "-b", "events", "-c"); began = queue_and("done")
    if began is None: return
    before = relaunched(); rotate(1); n = relaunched() - before; s = seen()
    check(f"{label}: (전제) 돌리면 화면이 새로 만들어진다", n > 0, n)
    check(f"{label}: 돌린 뒤에도 알리는 중이다", TELLING in s, s)
    let_go(began, label); finished(label, ["tap", "key Enter", "finish done"], TOLD); rotate(0)
    check(f"{label}: 되돌려도 다시 보내지 않는다", got("A") == ["tap", "key Enter", "finish done"] and CARD not in seen(), got("A"))


def move_to(server, last):
    """설정에서 주소의 마지막 숫자를 바꾼다."""
    if not (tap("설정") and tap("서버 연결")): return False
    end, fields = time.time() + 15, []
    while not fields and time.time() < end: fields = [n for n in nodes() if n.get("class") == "android.widget.EditText"]
    if not fields: check("서버 주소 칸이 있다", False, seen()); return False
    click(fields[0]); sh("input", "keyevent", "KEYCODE_MOVE_END"); sh("input", "keyevent", "KEYCODE_DEL"); sh("input", "text", last); time.sleep(.5)
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4"); time.sleep(1)
    found = nodes(); save = next((n for n in found if n.get("text") == "저장"), None)
    if save is None or server not in seen(found): check("주소를 고쳐 쓴다", False, seen(found)); return False
    joins = lambda: sum(x["what"] == "connected" for x in ask("/log")["AB"[int(last) - 1]]["got"])
    before = joins(); click(save); return until(lambda: joins() > before, 20)


def change_server():
    """끝내기의 답을 붙들어 둔 채 서버를 바꾼다. 앱은 답이 없으면 27초마다 다시 알리므로, 바꾼 뒤에는 그것이 멎어야 한다."""
    label = "서버 바꾸기"
    if not start(): check("카드가 뜬다", False, seen()); return
    spots = open_page()
    if spots is None: return
    ctl("A", hold=["finish"]); quick(spots["done"], spots["close"]); began = time.time()
    if not until(lambda: "finish done" in got("A"), 10): check(f"{label}: 끝내기가 A 에 닿는다", False, got("A")); return
    ok = move_to(B, "2"); at = got("A").count("finish done"); took = time.time() - began
    check(f"{label}: (전제) 다시 알리기가 끝나기 전에 B 로 바꿨다", ok and took < 50, f"{took:.1f}초, A 에 간 끝내기 {at}번")
    if not ok: return
    time.sleep(max(0, began + 65 - time.time())); s = seen(); shot(label.replace(" ", ""))
    check(f"{label}: 바꾼 뒤에는 A 로 아무것도 보내지 않는다", got("A").count("finish done") == at, got("A"))
    check(f"{label}: B 에는 A 의 넘겨받기를 보내지 않는다", got("B") == [], got("B"))
    check(f"{label}: B 의 채팅에 A 의 카드와 안내가 없다", CARD not in s and TELLING not in s and not any("알리지 못했습니다" in w or TOLD in w for w in s), s)
    ctl("A", hold=[]); time.sleep(1)
    ok = move_to(A, "1") and find(CARD, 20) is not None; s = seen(); check(f"{label}: A 로 돌아오면 카드가 있고 다시 할 수 있다", ok and "직접 하기" in s and TELLING not in s, s)
    before = got("A")
    if ok and open_page() is not None: tap("끝났어요"); finished(f"{label} 뒤 다시 끝내기", [*before, "finish done"], TOLD)


FLOWS = [done_close, cancel_close, done_rotate, change_server]
for flow in FLOWS:
    if sys.argv[2:] and flow.__name__ not in sys.argv[2:]: continue
    print("==", flow.__name__, flush=True)
    try: flow()
    except Exception as e: check(f"{flow.__name__} 가 멈췄다", False, repr(e))
rotate(0)
bad = [r["check"] for r in R if not r["ok"]]
print(f"TOTAL {len(R)} FAIL {len(bad)} {bad}", flush=True)
