"""Scratch: 알림을 어디서 어떻게 누르면 앱이 열리지 않는지 가린다. 비교용 앱(tap.ctl)과 우리 앱을 같은 방법으로 누른다."""
from lib import *
CTL = "tap.ctl"
SYSUI = "com.android.systemui/.SystemUIService"
BUFFERS = ("NotifInteractionLog", "NotifHeadsUpLog", "ShadeLog", "ShadeTouchLog", "NotifLog")
API = int(sh("getprop", "ro.build.version.sdk").strip())
COUNT = [0]


def tree():
    for _ in range(6):
        sh("rm", "-f", "/sdcard/u.xml"); sh("uiautomator", "dump", "/sdcard/u.xml"); x = adb("exec-out", "cat", "/sdcard/u.xml")
        if x.startswith(b"<?xml"): return E.fromstring(x)
        time.sleep(.7)
    return None
def rows_of(root):
    """[(제목들, 줄의 자리, 글마다의 자리)]"""
    out = []
    if root is None: return out
    for n in root.iter("node"):
        if (n.get("resource-id") or "").endswith("/expandableNotificationRow"):
            texts = {m.get("text"): box(m) for m in n.iter("node") if m.get("text")}
            out.append((list(texts), box(n), texts))
    return out
def row(title, t=8):
    end = time.time() + t
    while time.time() < end:
        found = [r for r in rows_of(tree()) if title in r[0]]
        if found: return min(found, key=lambda r: r[1][3] - r[1][1])
        time.sleep(.3)
    return None
def spot(r, title, body, where):
    _, (a, b, c, d), texts = r
    if where == "title": x = texts[title]; return (x[0] + x[2]) // 2, (x[1] + x[3]) // 2
    if where == "body" and body in texts: x = texts[body]; return (x[0] + x[2]) // 2, (x[1] + x[3]) // 2
    if where == "low": return (a + c) // 2, d - 22
    return a + (c - a) * 65 // 100, (b + d) // 2
def press(x, y, ms):
    if ms: sh("input", "swipe", str(x), str(y), str(x), str(y), str(ms))
    else: sh("input", "tap", str(x), str(y))
def events(): return adb("logcat", "-d", "-b", "events,system,main").decode("utf8", "ignore")
def clear_log(): adb("logcat", "-b", "events,system,main", "-c")
def alerted(title, t=12):
    """배너가 실제로 떴는지. 시스템이 적는 heads_up 기록으로 본다."""
    end = time.time() + t
    while time.time() < end:
        s = events(); hit = [l for l in s.splitlines() if "sysui_heads_up_status" in l and l.rstrip().endswith(",1]")]
        if hit: return hit[-1][6:18]
        time.sleep(.15)
    return None
def shade_open(): return "mExpandedFraction=1.0" in panel() or any(t for t in rows_of(tree()))
def panel(): return sh("dumpsys", "activity", "service", SYSUI, "NotificationPanelViewController")[:20000]
def front(): m = re.search(r"mCurrentFocus=Window\{\S+ \S+ (\S+)\}", sh("dumpsys", "window")); return m[1] if m else ""
def buffers(name):
    s = "".join(f"\n##### {b}\n" + sh("dumpsys", "activity", "service", SYSUI, b)[-14000:] for b in BUFFERS); open(f"{OUT}/{name}.buffers.txt", "w").write(s); return s


def open_shade(how):
    if how == "cmd": sh("cmd", "statusbar", "expand-notifications")
    elif how == "swipe": sh("input", "swipe", str(W // 2), "5", str(W // 2), str(int(H * .75)), "300")
    elif how == "drag": sh("input", "swipe", str(W // 2), "250", str(W // 2), str(int(H * .8)), "300")
    time.sleep(1.2)
def leave():
    sh("cmd", "statusbar", "collapse"); time.sleep(.5); sh("input", "keyevent", "3"); time.sleep(1.2)


def judge(pkg, name, title, extra):
    """누른 뒤 무슨 일이 있었는지 로그와 앞에 있는 창으로 본다."""
    time.sleep(1.6); s = events(); lines = s.splitlines(); clicked = [l.split("notification_clicked:")[1].strip()[:70] for l in lines if "notification_clicked:" in l]
    started = [l[l.index("wm_"):][:110] for l in lines if ("wm_create_activity" in l or "wm_new_intent" in l) and pkg in l]; now = front(); ok = pkg + "/" in now
    COUNT[0] += 1; tag = "%02d-%s" % (COUNT[0], re.sub(r"[^a-zA-Z0-9]+", "-", name)[:60])
    log(f"[{API}] {name}", ok, dict(clicked=clicked, started=started, front=now, **extra))
    if not ok or COUNT[0] % 12 == 1: shot(tag); open(f"{OUT}/{tag}.log", "w").write(s); buffers(tag)
    return ok


def ctl_post(title, how):
    sh("am", "broadcast", "-n", f"{CTL}/.Post", "--es", "title", title, "--es", "how", how)
def ctl_clear(): sh("am", "broadcast", "-n", f"{CTL}/.Post")
def ctl_case(how, opened_by, where, ms, wait=0.0, k=[0]):
    k[0] += 1; title = f"note{k[0]}"; body = f"{title} body"; ctl_clear(); leave(); clear_log(); ctl_post(title, how); up = alerted(title); time.sleep(.7 + wait)
    name = f"비교용 앱({how}) {opened_by} 로 열고 {where} 를 {ms}ms" + (f", {wait:.0f}초 뒤" if wait else "")
    if opened_by == "banner":
        y = dict(title=231, body=290, blank=262)[where]; shot(f"b-{k[0]}") if k[0] < 4 else None; press(700 if where == "blank" else 230, y, ms); return judge(CTL, name, title, dict(banner=up))
    open_shade(opened_by); r = row(title, 6); tries = 1
    if r is None or len(rows_of(tree())) < 2: open_shade("cmd"); r = row(title, 6); tries = 2
    if r is None: log(f"[{API}] {name}", False, "알림 창에서 알림을 찾지 못했다"); return False
    x, y = spot(r, title, body, where); state = "배너 모양" if r[2][title][1] - r[1][1] < 70 else "보통 모양"
    clear_log(); press(x, y, ms); return judge(CTL, name, title, dict(banner=up, at=(x, y), row=r[1], title_at=r[2][title], shape=state, opened_in=tries))


def ctl():
    """비교용 앱. 여는 방법, 누르는 자리, 누르는 시간, 알림의 꾸밈을 하나씩 바꾼다."""
    for where in ("title", "body", "blank"): ctl_case("plain", "banner", where, 80)
    for by in ("swipe", "cmd", "drag"):
        for where in ("title", "body", "blank", "low"):
            for ms in (0, 80): ctl_case("plain", by, where, ms)
    for how in ("big", "once", "public", "big-once-public"):
        for where in ("title", "blank"): ctl_case(how, "swipe", where, 80)
    for where in ("title", "blank"): ctl_case("plain", "cmd", where, 80, wait=12)
    ctl_clear(); leave()


def app_note(title, seconds=30):
    """우리 앱에 예약 알림을 하나 띄운다. 그 뒤로 글을 쌓아, 답으로 옮겨 가야만 보이게 한다."""
    i = schedule(title); clear_log(); run_schedule(i); ok = wait_note(title, seconds); newer(title, 40); return ok
def app_judge(name, title, extra):
    ok = judge(PKG, name, title, extra)
    if ok:
        text = f"{title} 결과가 나왔습니다."; there = find("^" + re.escape(text) + "$", 12) is not None; s = seen(); log(f"[{API}] {name}: 그 답이 보인다", there, s[:9])
    return ok
def app_case(name, title, by, where, ms, prepare=home, wait=0.0):
    prepare(); sh("cmd", "statusbar", "collapse"); posted_ok = app_note(title); up = alerted(title, 3); time.sleep(.3 + wait)
    if by == "banner":
        press(700 if where == "blank" else 230, dict(title=231, body=290, blank=262)[where], ms); return app_judge(name, title, dict(posted=posted_ok, banner=up))
    open_shade(by); r = row(title, 6)
    if r is None: open_shade("cmd"); r = row(title, 6)
    if r is None: log(f"[{API}] {name}", False, "알림 창에서 알림을 찾지 못했다"); return False
    x, y = spot(r, title, f"{title} 결과가 나왔습니다.", where); clear_log(); press(x, y, ms)
    return app_judge(name, title, dict(posted=posted_ok, banner=up, at=(x, y), row=r[1], title_at=r[2][title]))


def app():
    """우리 앱. 배너를 바로, 배너가 떠 있을 때 알림창에서, 배너가 사라진 뒤에 누른다."""
    fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8); k = 0
    for by, wait in (("banner", 0), ("swipe", 0), ("cmd", 0), ("drag", 0), ("swipe", 12)):
        for where in ("title", "body", "blank"):
            k += 1; app_case(f"뒤에 있는 앱, {by} {where}" + (" 배너가 사라진 뒤" if wait else ""), f"n{k}", by, where, 80, wait=wait); leave()
    sh("cmd", "statusbar", "collapse")


sh("settings", "put", "global", "heads_up_notifications_enabled", "1")
for b in BUFFERS: sh("cmd", "statusbar", "echo", "-b", f"{b}:VERBOSE")
print("API", API, sh("getprop", "ro.build.fingerprint").strip(), (W, H), sh("wm", "density").strip(), flush=True)
target(8000)
for part in sys.argv[2:]:
    print("==", part, flush=True)
    try: globals()[part]()
    except Exception as e:
        import traceback; traceback.print_exc(); log(f"{part} 가 멈췄다", False, repr(e))
bad = [r["check"] for r in R if not r["ok"]]
print(f"TOTAL {len(R)} FAIL {len(bad)}", flush=True)
