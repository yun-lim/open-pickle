"""Scratch: 에뮬레이터 시험이 함께 쓰는 도구."""
import datetime as D, json, os, re, subprocess, sys, time, urllib.request, xml.etree.ElementTree as E
PKG, TOKEN, OUT = "com.openpickle.app", "single-smoke-token-0123456789", sys.argv[1]
# 시트와 넘겨받기는 HTTPS 서버에서만 열린다. 시험 빌드만 이 서버의 인증서를 믿는다.
APP_URL = os.environ.get("APP_URL", "http://127.0.0.1:8001")
KST = D.timezone(D.timedelta(hours=9))
EMPTY, INPUT, LOADING = "메시지를 입력해 대화를 시작하세요.", "오픈 피클에게 메시지", "앞의 대화를 불러오는 중…"
SETTINGS = "정해 둔 때에 알아서 할 일"  # 설정 첫 화면에만 있는 글
OLD = "지금 서버에서는 채팅을 열 수 없습니다. 서버를 업데이트한 뒤 다시 연결해 주세요."
os.makedirs(OUT, exist_ok=True); R = []


def adb(*a, data=None): return subprocess.run(["adb", *a], input=data, capture_output=True, timeout=90).stdout
def sh(*a): return adb("shell", *a).decode("utf8", "ignore")
def shot(n):
    open(f"{OUT}/{n}.png", "wb").write(adb("exec-out", "screencap", "-p")); return f"{OUT}/{n}.png"
def log(name, ok, note=""):
    R.append(dict(check=name, ok=bool(ok), note=str(note)[:1200])); print("OK  " if ok else "FAIL", name, "|", str(note)[:1200], flush=True)
    json.dump(R, open(f"{OUT}/results.json", "w"), ensure_ascii=False, indent=1)
    if not ok: shot("fail-%02d" % len(R))
def api(method, path, body=None):
    q = urllib.request.Request("http://127.0.0.1:8000" + ("" if path.startswith("/_") else "/api/v1") + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json", "X-Drive": "1"})
    with urllib.request.urlopen(q, timeout=15) as r: return json.loads(r.read() or b"{}")
def nodes(everything=False):
    """우리 앱의 노드만 준다. 알림 창이 덮고 있으면 비어 있다."""
    return [n for n in raw_nodes() if everything or n.get("package") == PKG]
def raw_nodes():
    for _ in range(8):
        sh("rm", "-f", "/sdcard/u.xml"); said = sh("uiautomator", "dump", "/sdcard/u.xml"); x = adb("exec-out", "cat", "/sdcard/u.xml")
        if x.startswith(b"<?xml"):
            found = list(E.fromstring(x).iter("node"))
            stuck = next((n.get("text") for n in found if "isn't responding" in (n.get("text") or "")), None)
            if stuck is None: return found
            print("dialog:", stuck, flush=True)
            if "ickle" in stuck or "피클" in stuck: log("우리 앱이 멈추지 않는다", False, stuck)
            click(next(n for n in found if n.get("text") == "Wait"))
        time.sleep(1)
    lost(said); return []
LOST = []
def lost(said):
    """화면의 글을 읽지 못할 때 무엇이 앞에 있는지 남긴다. 처음 두 번만 자세히 본다."""
    LOST.append(said); n = len(LOST)
    if n > 2: return
    shot(f"lost-{n}"); w = sh("dumpsys", "window", "windows"); open(f"{OUT}/lost-{n}.txt", "w").write(said + "\n" + "\n".join(l for l in sh("dumpsys", "window").splitlines() if "mCurrentFocus" in l or "mFocusedApp" in l) + "\n" + "\n".join(b[:2500] for b in w.split("  Window #") if PKG in b.split("\n")[0]) + "\n" + sh("dumpsys", "activity", "top")[-30000:])
    print("lost:", said.strip()[:200], flush=True)
def box(n): return list(map(int, re.findall(r"\d+", n.get("bounds"))))
def center(n): a, b, c, e = box(n); return (a + c) // 2, (b + e) // 2
def click(n): sh("input", "tap", *map(str, center(n))); time.sleep(1.2)
def label(n):
    """인용은 글이 질문과 같으므로 설명("인용: …")을 준다."""
    desc = n.get("content-desc") or ""; return desc if desc.startswith("인용: ") else n.get("text") or desc
def seen(found=None): return [label(n) for n in (nodes() if found is None else found) if label(n)]
def find(pattern, t=25, everything=False):
    end = time.time() + t
    while time.time() < end:
        for n in nodes(everything):
            if re.search(pattern, n.get("text") or "") or re.search(pattern, n.get("content-desc") or ""): return n
        time.sleep(.4)
def tap(pattern, t=25):
    n = find(pattern, t)
    if n is None: log(f"'{pattern}' 가 있다", False, seen()); return False
    click(n); return True
def say(text):
    tap(f"^{INPUT}$"); time.sleep(.8); sh("input", "text", text); find(f"^{text}$", 10); tap("^전송$")
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4"); time.sleep(.8)
def rows(found=None):
    """{번호: 위 끝}. 맨 위 줄은 잘려 보일 수 있어 자리를 견줄 때는 뺀다."""
    return {int(n.get("text")[:3]): box(n)[1] for n in (nodes() if found is None else found) if re.match(r"\d{3}번째 글", n.get("text") or "")}
def still(before, after):
    both = sorted((set(before) & set(after)) - {min(before, default=0), min(after, default=0)})
    moved = {n: after[n] - before[n] for n in both}
    return len(both) >= 3 and all(abs(v) <= 4 for v in moved.values()), dict(before=(min(before, default=0), max(before, default=0)), after=(min(after, default=0), max(after, default=0)), moved=sorted(set(moved.values())))
def swipe(a, b, ms=400, rest=1.6): sh("input", "swipe", str(W // 2), str(int(H * a)), str(W // 2), str(int(H * b)), str(ms)); time.sleep(rest)
def bottom():
    for _ in range(25): swipe(.7, .3, 70, .1)
    time.sleep(2)
def home(): sh("input", "keyevent", "3"); time.sleep(1.5)
def launch(): sh("am", "start", "-W", "-n", PKG + "/.MainActivity"); time.sleep(3)
def restart(): sh("am", "force-stop", PKG); launch()
def target(port): open("target", "w").write(str(port)); open("cut", "w").close(); time.sleep(1)
def hold(name): open("hold-" + name, "w").close()
def free(name): os.path.exists("hold-" + name) and os.remove("hold-" + name)
def close_app():
    """작업을 없애 화면을 닫는다. 알림 서비스는 남는다."""
    home(); acts = sh("dumpsys", "activity", "activities"); ids = set(re.findall(r"Task\{\S+ #(\d+) type=standard A=\d+:" + re.escape(PKG), acts))
    for i in ids: print("remove task", i, sh("am", "stack", "remove", i).strip(), flush=True)
    time.sleep(2); return ids, "ActivityRecord" not in "".join(l for l in sh("dumpsys", "activity", "activities").splitlines() if PKG + "/.MainActivity" in l)
def fresh(extra=None, url=None):
    sh("pm", "clear", PKG); sh("pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS"); sh("dumpsys", "deviceidle", "whitelist", "+" + PKG); [adb("reverse", f"tcp:{p}", f"tcp:{p}") for p in (8001, 8443)]
    sh("run-as", PKG, "mkdir", "-p", "shared_prefs")
    for name, values in {"connection": dict(runtime_url=url or APP_URL, api_token=TOKEN), **(extra or {})}.items():
        xml = "<map>" + "".join(f'<string name="{k}">{v}</string>' for k, v in values.items()) + "</map>"
        adb("shell", "-T", "run-as", PKG, "tee", f"shared_prefs/{name}.xml", data=xml.encode())
def server_texts(n=200): return [m["text"] for m in api("GET", f"/conversations/conv_main/messages?limit={n}")["items"] if m["role"] in ("user", "assistant")]
def top(found, start): return next((box(n)[1] for n in found if (n.get("text") or "").startswith(start)), None)
def posted():
    out = {}
    for rec in sh("dumpsys", "notification", "--noredact").split("NotificationRecord(")[1:]:
        if f"pkg={PKG}" not in rec[:200]: continue
        title, text = re.search(r"android.title=String \((.*)\)", rec), re.search(r"android.text=String \((.*?)\)\n", rec, re.S)
        if title: out[title[1]] = text[1] if text else ""
    return out
def wait_note(title, t=40):
    end = time.time() + t
    while time.time() < end:
        if title in posted(): return True
        time.sleep(.5)
    return False
def schedule(title):
    s = api("POST", "/schedules", dict(title=title, prompt=f"[예약:{title}] 알려 줘", schedule_type="daily", daily_time=time.strftime("%H:%M", time.gmtime(time.time() + 9 * 3600 - 600)))); return s["id"]
def run_schedule(i): return api("POST", f"/schedules/{i}/run")
def newer(name, n=70): api("POST", "/_seed", dict(items=[dict(role="user" if i % 2 else "assistant", text=f"{name} 뒤에 쌓인 글 {i}") for i in range(1, n + 1)]))
def tap_note(title, name):
    # 앱을 켠 지 10초쯤 뒤 연결 알림이 끼어들어 알림 창이 바뀐다. 바뀐 뒤에 누른다.
    # 배너가 떠 있는 동안 알림 창에서 누르는 것은 실제 폰에서 보므로, 배너가 들어간 뒤에 연다.
    wait_note("알림을 기다리고 있습니다", 20); time.sleep(20)
    sh("cmd", "statusbar", "expand-notifications"); time.sleep(2.5); shot(name); n = find(f"^{title}$", 20, True)
    if n is None: log(f"알림 창에 '{title}' 가 있다", False, seen(nodes(True)))
    else: click(n)
    time.sleep(1.5); sh("cmd", "statusbar", "collapse"); time.sleep(1)


W, H = map(int, re.findall(r"(\d+)x(\d+)", sh("wm", "size"))[-1])
sh("settings", "put", "system", "accelerometer_rotation", "0"); sh("cmd", "uimode", "night", "no")
