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


FIXED = os.environ.get("BUILD", "plain") == "fixed"


def edge():
    """제목 왼쪽 끝에서 얼마나 떨어진 곳까지 눌러도 안 열리는지. 배너 모양의 줄에서 가로와 세로로 옮기며 누른다."""
    k = 100
    for title_of in (lambda k: f"n{k}", lambda k: f"note{k} with a much longer title here"):
        for dx, dy in ((4, 0), (30, 0), (58, 0), (68, 0), (90, 0), (30, -60), (30, 60), (30, 85)):
            k += 1; title = title_of(k); ctl_clear(); leave(); clear_log(); sh("am broadcast -n tap.ctl/.Post --es title '" + title + "' --es how plain"); up = alerted(title); time.sleep(.5); open_shade("cmd"); r = row(title, 6)
            if r is None: log(f"[{API}] 자리 {dx},{dy}", False, "알림을 찾지 못했다"); continue
            t = r[2][title]; shape = "배너 모양" if t[1] - r[1][1] < 70 else "보통 모양"; x, y = t[0] + dx, (t[1] + t[3]) // 2 + dy; clear_log(); press(x, y, 80); time.sleep(1.5)
            hit = "notification_clicked" in events(); R.append(dict(check=f"[{API}] 자리", ok=True, note=dict(dx=dx, dy=dy, long="longer" in title, shape=shape, opened=hit, title=t, row=r[1]))); print(f"EDGE [{API}] dx={dx} dy={dy} {'긴' if 'longer' in title else '짧은'} 제목 {shape} -> {'열림' if hit else '안 열림'} title={t} row={r[1]}", flush=True)
    # 배너와 상관없는, 접힌 채 두 번째에 있는 알림. 다른 앱(shell)의 알림을 위에 둔다.
    for dx in (30, 68, 200):
        k += 1; title = f"n{k}"; ctl_clear(); leave(); ctl_post(title, "plain"); time.sleep(12); sh("cmd notification post -t above" + str(k) + " tag" + str(k) + " body"); time.sleep(8); open_shade("cmd"); r = row(title, 6)
        if r is None: print("EDGE second: none", flush=True); continue
        t = r[2][title]; shape = "접힌 모양" if r[1][3] - r[1][1] < 260 else "펼친 모양"; clear_log(); shot(f"second-{dx}"); press(t[0] + dx, (t[1] + t[3]) // 2, 80); time.sleep(1.5); s = events(); hit = "notification_clicked" in s
        R.append(dict(check=f"[{API}] 두 번째 줄", ok=True, note=dict(dx=dx, shape=shape, opened=hit))); print(f"EDGE [{API}] 두 번째 줄 dx={dx} {shape} title={t} row={r[1]} -> {'열림' if hit else '안 열림'}", flush=True)
    ctl_clear(); leave(); json.dump(R, open(f"{OUT}/results.json", "w"), ensure_ascii=False, indent=1, default=str)


def at_answer(name, title, extra=None):
    """앱이 앞에 있고 그 답이 화면에 보이는지. 답 뒤에는 글 40개가 더 있어, 옮겨 가지 않으면 보이지 않는다."""
    text = f"{title} 결과가 나왔습니다."; ok = find("^" + re.escape(text) + "$", 14) is not None; s = seen(); COUNT[0] += 1; shot("%02d-seen" % COUNT[0]); log(f"[{API}] {name}", ok, dict(front=front(), seen=s[:9], **(extra or {}))); return ok
def tap_row(title, body, where="body", by="cmd"):
    open_shade(by); r = row(title, 8)
    if r is None: open_shade("cmd"); r = row(title, 8)
    if r is None: return None
    x, y = spot(r, title, body, where); clear_log(); press(x, y, 80); time.sleep(1.5); s = events(); return [l.split("notification_clicked:")[1].strip()[:60] for l in s.splitlines() if "notification_clicked:" in l]
def body_of(title): return f"{title} 결과가 나왔습니다."
def scroll_up(n=5):
    for _ in range(n): sh("input", "swipe", str(W // 2), str(int(H * .35)), str(W // 2), str(int(H * .75)), "200"); time.sleep(.3)


def states():
    """앱의 상태마다: 닫은 때, 프로세스가 죽은 때, 보고 있는 때, 창이 떠 있는 때, 화면이 잠긴 때."""
    fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8)
    for by in ("banner", "shade"):
        t = f"s-closed-{by}"; close_app(); app_note(t); up = alerted(t, 3)
        if by == "banner": time.sleep(.3); clear_log(); press(700, 262, 80); c = "banner"
        else: time.sleep(9); c = tap_row(t, body_of(t))
        at_answer(f"화면을 닫은 앱, {by}", t, dict(clicked=c, banner=up)); leave()
    # 배너가 뜬 뒤 프로세스가 죽는다. 최근 앱에는 남아 있다.
    t = "s-killed"; launch(); home(); app_note(t); time.sleep(8); adb("root"); time.sleep(3); adb("wait-for-device"); [adb("reverse", f"tcp:{p}", f"tcp:{p}") for p in (8000, 8001)]; old = sh("pidof", PKG).strip(); sh("kill", "-9", old); time.sleep(1); now = sh("pidof", PKG).strip()
    c = tap_row(t, body_of(t)); at_answer("프로세스가 죽은 앱", t, dict(clicked=c, pid=(old, now))); leave()
    # 앱을 보고 있고 지난 글을 읽는 중
    for by in ("banner", "shade"):
        t = f"s-front-{by}"; launch(); time.sleep(1); scroll_up(); app_note(t); up = alerted(t, 3)
        if by == "banner": time.sleep(.3); clear_log(); press(700, 262, 80); c = "banner"
        else: time.sleep(9); c = tap_row(t, body_of(t))
        at_answer(f"보고 있는 앱, {by}", t, dict(clicked=c, banner=up)); leave()
    # 설정 창이 떠 있는 채로
    t = "s-dialog"; launch(); tap("^서버 연결 설정$"); time.sleep(1.5); app_note(t); up = alerted(t, 3); time.sleep(9); c = tap_row(t, body_of(t)); at_answer("설정 창이 떠 있는 앱", t, dict(clicked=c)); sh("input", "keyevent", "4"); time.sleep(1); print("뒤로 누른 뒤:", seen()[:8], flush=True); leave()
    # 화면이 잠긴 때
    sh("settings", "put", "secure", "lock_screen_allow_private_notifications", "1"); sh("settings", "put", "secure", "lock_screen_show_notifications", "1")
    for pin in (False, True):
        t = "s-pin" if pin else "s-lock"; launch(); home()
        if pin: sh("locksettings", "set-pin", "1111")
        sh("input", "keyevent", "223"); time.sleep(2); app_note(t); time.sleep(3); sh("input", "keyevent", "224"); time.sleep(3); shot(f"lock-{pin}"); r = row(t, 8); locked = "mShowingLockscreen=true" in sh("dumpsys", "window") or "isKeyguardShowing=true" in sh("dumpsys", "window")
        if r is None: log(f"[{API}] 잠긴 화면(PIN {pin})", False, dict(locked=locked, texts=[label(n) for n in raw_nodes() if label(n)][:14]))
        else:
            clear_log(); press(*spot(r, t, body_of(t), "body"), 80); time.sleep(2.5); shot(f"lock-{pin}-tapped")
            if pin: sh("input", "text", "1111"); time.sleep(.5); sh("input", "keyevent", "66"); time.sleep(2.5)
            c = [l.split("notification_clicked:")[1].strip()[:60] for l in events().splitlines() if "notification_clicked:" in l]; at_answer(f"잠긴 화면(PIN {pin})", t, dict(clicked=c, locked=locked))
        if pin: sh("locksettings", "clear", "--old", "1111")
        sh("input", "keyevent", "224"); sh("wm", "dismiss-keyguard"); time.sleep(1); leave()


def notes():
    """이 앱의 알림: [(tag, 묶음인지, 그룹, 제목)]"""
    out = []
    for rec in sh("dumpsys", "notification", "--noredact").split("NotificationRecord(")[1:]:
        if f"pkg={PKG}" not in rec[:200]: continue
        tag, title, flags, group = re.search(r"tag=(\S+)", rec), re.search(r"android.title=String \((.*)\)", rec), re.search(r"flags=(\S+)", rec), re.search(r"groupKey=(\S+)", rec); out.append((tag[1] if tag else "", title[1] if title else "", flags[1][:60] if flags else "", group[1][-40:] if group else ""))
    return out
def bundle_row(names, t=8):
    """이름이 둘 이상 든 줄이 접힌 묶음이다."""
    end = time.time() + t
    while time.time() < end:
        for r in rows_of(tree()):
            text = " ".join(r[0])
            if sum(n in text for n in names) >= 2: return r
        time.sleep(.4)
    return None
def many():
    """알림이 여러 개인 때: 묶음을 누르고, 펼쳐서 오래된 것을 누르고, 끊겼다 한꺼번에 온 것을 누른다."""
    fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8)
    def pile(prefix, n, together=False):
        names = [f"{prefix}-{i}" for i in range(1, n + 1)]; ids = [schedule(x) for x in names]; home()
        if together: target(1); time.sleep(3)
        for i, x in zip(ids, names): run_schedule(i); time.sleep(4 if together else 1); None if together else wait_note(x); newer(x, 40)
        if together: target(8000); wait_note(names[-1], 90)
        time.sleep(10); return names
    def wipe(): sh("cmd", "statusbar", "expand-notifications"); time.sleep(1.5); [press(*center(n), 80) for n in raw_nodes() if label(n) in ("Clear all", "모두 지우기")][:1]; time.sleep(1.5); leave()
    for n, together in ((2, False), (3, False), (5, False), (4, True)):
        names = pile("t" if together else f"b{n}", n, together); launch(); scroll_up(3); home(); before = notes(); open_shade("cmd"); shot(f"many-{n}{'-together' if together else ''}"); r = bundle_row(names)
        what = f"예약 알림 {n}개" + (" 한꺼번에" if together else "")
        if r is None: log(f"[{API}] {what}: 묶음이 있다", False, dict(rows=[x[0][:6] for x in rows_of(tree())], notes=before)); wipe(); continue
        clear_log(); press((r[1][0] + r[1][2]) // 2, r[1][3] - 25, 80); time.sleep(1.5); c = [l.split("notification_clicked:")[1].strip()[:70] for l in events().splitlines() if "notification_clicked:" in l]
        at_answer(f"{what}: 묶음을 누르면 가장 최근 답이 보인다", names[-1], dict(clicked=c, before=before, after=notes())); wipe()
    # 펼쳐서 가장 오래된 것
    names = pile("e", 3); open_shade("cmd"); r = bundle_row(names)
    if r is not None:
        find_expand = [n for n in raw_nodes() if (n.get("resource-id") or "").endswith("expand_button") and r[1][1] <= box(n)[1] <= r[1][3]]; press(*center(find_expand[0]), 80) if find_expand else None; time.sleep(2); shot("many-expanded")
        c = None; got = [x for x in rows_of(tree()) if names[0] in x[0]]
        if got: g = min(got, key=lambda x: x[1][3] - x[1][1]); clear_log(); press(g[1][0] + (g[1][2] - g[1][0]) * 65 // 100, (g[1][1] + g[1][3]) // 2, 80); time.sleep(1.5); c = [l.split("notification_clicked:")[1].strip()[:70] for l in events().splitlines() if "notification_clicked:" in l]
        at_answer("예약 알림 3개: 펼쳐서 오래된 것을 누르면 그 답이 보인다", names[0], dict(clicked=c, after=notes()))
    leave(); wipe()
    # 하나씩 눌러 다 없애면 빈 묶음이 남지 않는다
    names = pile("z", 2)
    for x in names:
        open_shade("cmd"); r = bundle_row(names, 3)
        if r is not None:
            b = [n for n in raw_nodes() if (n.get("resource-id") or "").endswith("expand_button") and r[1][1] <= box(n)[1] <= r[1][3]]; press(*center(b[0]), 80) if b else None; time.sleep(2)
        got = [g for g in rows_of(tree()) if x in g[0]]
        if got: g = min(got, key=lambda y: y[1][3] - y[1][1]); press(g[1][0] + (g[1][2] - g[1][0]) * 65 // 100, (g[1][1] + g[1][3]) // 2, 80); time.sleep(2.5)
        print("하나 누른 뒤", x, front(), notes(), flush=True); leave()
    left = [n for n in notes() if n[1] != "알림을 기다리고 있습니다"]; log(f"[{API}] 다 누르면 남는 알림이 없다", left == [], left); open_shade("cmd"); shot("many-empty"); wipe()
    # 답변 알림 둘
    for x in ("first-q", "second-q"): api("POST", "/chat/messages", dict(text=x)); time.sleep(5); newer(x, 40)
    time.sleep(6); launch(); home(); left = [n for n in notes() if n[1] == "답변이 왔어요"]; log(f"[{API}] 앱을 열면 답변 알림이 묶음까지 사라진다", left == [], notes())
    for x in ("third-q", "fourth-q"): api("POST", "/chat/messages", dict(text=x)); time.sleep(5); newer(x, 40)
    time.sleep(6); before = notes(); open_shade("cmd"); shot("many-answers"); r = bundle_row(["third-q", "fourth-q"])
    if r is None: log(f"[{API}] 답변 2개: 묶음이 있다", False, dict(rows=[x[0][:6] for x in rows_of(tree())], notes=before))
    else:
        clear_log(); press((r[1][0] + r[1][2]) // 2, r[1][3] - 25, 80); time.sleep(1.5); ok = find("^받은 글: fourth-q$", 14) is not None; shot("many-answers-opened"); log(f"[{API}] 답변 2개: 묶음을 누르면 가장 최근 답이 보인다", ok, dict(front=front(), seen=seen()[:9], before=before))


def tapped(): return [l.split("notification_clicked:")[1].strip()[:70] for l in events().splitlines() if "notification_clicked:" in l]
def expand(names):
    """묶음을 펼쳐 첫째 알림의 줄을 찾는다."""
    r = bundle_row(names)
    if r is None: return None
    b = [n for n in raw_nodes() if (n.get("resource-id") or "").endswith("expand_button") and r[1][1] <= box(n)[1] <= r[1][3]]
    if b: press(*center(b[0]), 80); time.sleep(2)
    got = [x for x in rows_of(tree()) if names[0] in x[0]]; return min(got, key=lambda x: x[1][3] - x[1][1]) if got else None
def wipe_all(): sh("cmd", "statusbar", "expand-notifications"); time.sleep(1.5); [press(*center(n), 80) for n in raw_nodes() if label(n) in ("Clear all", "모두 지우기")][:1]; time.sleep(1.5); leave()


def land():
    """맨 위에 날짜 줄이 보이던 채팅에서, 셋 가운데 가장 오래된 알림을 누른다. 세 번 본다."""
    for k in range(3):
        api("POST", "/_reset"); newer(f"old{k}", 45); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8)
        for _ in range(12): swipe(.3, .8, 80, .2)
        time.sleep(2); at_top = any("요일" in x for x in seen()); home()
        names = [f"g{k}-{i}" for i in (1, 2, 3)]; ids = [schedule(x) for x in names]
        for i, x in zip(ids, names): run_schedule(i); wait_note(x)
        newer(f"new{k}", 30); time.sleep(10); open_shade("cmd"); r = expand(names)
        if r is None: log(f"[{API}] 날짜 줄이 맨 위인 채팅 {k}", False, "알림을 찾지 못했다"); wipe_all(); continue
        clear_log(); press(r[1][0] + (r[1][2] - r[1][0]) * 65 // 100, (r[1][1] + r[1][3]) // 2, 80); time.sleep(1.5); c = tapped()
        at_answer(f"날짜 줄이 맨 위인 채팅 {k}: 가장 오래된 알림을 누르면 그 답이 보인다", names[0], dict(clicked=c, at_top=at_top)); leave(); wipe_all()


def alert():
    """알림마다 배너와 소리가 나는지, 묶음은 조용한지. 시스템이 적는 notification_alert 와 heads_up 기록으로 본다."""
    api("POST", "/_reset"); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8); home(); time.sleep(8)
    for i in range(1, 5):
        x = f"a-{i}"; s = schedule(x); clear_log(); run_schedule(s); wait_note(x); time.sleep(9); lines = [l for l in events().splitlines() if PKG in l]
        rang = [l.split("notification_alert:")[1].strip()[:110] for l in lines if "notification_alert:" in l]; up = [l.split("sysui_heads_up_status:")[1].strip()[:80] for l in lines if "sysui_heads_up_status:" in l and l.rstrip().endswith(",1]")]
        log(f"[{API}] 알림 {i}: 배너가 한 번 뜬다", len(up) == 1 and "|2002|" in up[0], dict(up=up, rang=rang)); print("ALERT", i, rang, flush=True)
    print("CHANNELS", [l.strip()[:240] for l in sh("dumpsys", "notification", "--noredact").splitlines() if "mId='reminder'" in l][:2], flush=True); wipe_all()


def locked_now(): w = sh("dumpsys", "window"); return "mShowingLockscreen=true" in w or "isKeyguardShowing=true" in w or "KeyguardShowing=true" in w
def lock():
    """PIN 없이 잠긴 화면에서 누르는 것과, 내용을 숨긴 잠금 화면에 글이 새는지."""
    api("POST", "/_reset"); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8)
    sh("locksettings", "set-disabled", "false"); sh("settings", "put", "secure", "lock_screen_show_notifications", "1"); sh("settings", "put", "secure", "lock_screen_allow_private_notifications", "1")
    t = "k-swipe"; home(); sh("input", "keyevent", "26"); time.sleep(8); app_note(t); time.sleep(3); sh("input", "keyevent", "224"); time.sleep(3); shot("lock-swipe"); is_locked = locked_now(); r = row(t, 8)
    if r is None or not is_locked: log(f"[{API}] PIN 없이 잠긴 화면", False, dict(locked=is_locked, row=r))
    else: clear_log(); press(*spot(r, t, body_of(t), "body"), 80); time.sleep(2.5); at_answer("PIN 없이 잠긴 화면", t, dict(clicked=tapped(), locked=is_locked))
    sh("wm", "dismiss-keyguard"); time.sleep(1); leave(); wipe_all()
    sh("settings", "put", "secure", "lock_screen_allow_private_notifications", "0"); sh("locksettings", "set-pin", "1111")
    launch(); home(); sh("input", "keyevent", "223"); time.sleep(8); names = ["h-1", "h-2", "h-3"]; ids = [schedule(x) for x in names]
    for i, x in zip(ids, names): run_schedule(i); wait_note(x)
    time.sleep(3); sh("input", "keyevent", "224"); time.sleep(3); shot("lock-hidden"); is_locked = locked_now(); words = [label(n) for n in raw_nodes() if label(n)]
    leak = [w for w in words if "h-" in w or "결과가" in w]; log(f"[{API}] 내용을 숨긴 잠금 화면에 글이 보이지 않는다", is_locked and not leak, dict(locked=is_locked, leak=leak, words=words[:16]))
    r = next((x for x in rows_of(tree()) if any("새 알림" in w for w in x[0])), None)
    if r is not None:
        sh("input", "swipe", str(W // 2), str((r[1][1] + r[1][3]) // 2), str(W // 2), str((r[1][1] + r[1][3]) // 2 + 500), "300"); time.sleep(2); shot("lock-hidden-pulled"); words = [label(n) for n in raw_nodes() if label(n)]; leak = [w for w in words if "h-" in w or "결과가" in w]; log(f"[{API}] 잠금 화면에서 묶음을 펼쳐도 글이 보이지 않는다", not leak, dict(leak=leak, words=words[:16]))
    sh("input", "keyevent", "224"); sh("wm", "dismiss-keyguard"); time.sleep(1.5); sh("input", "text", "1111"); sh("input", "keyevent", "66"); time.sleep(2); sh("locksettings", "clear", "--old", "1111"); leave(); wipe_all()


def closed():
    """화면을 닫은 앱의 배너를 바로 누른다. 배너가 화면에 있는 것을 본 뒤에 그 자리를 누른다."""
    api("POST", "/_reset"); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8); sh("settings", "put", "secure", "accessibility_interactive_ui_timeout_ms", "30000")
    for k in range(3):
        t = f"c{k}"; gone = close_app(); app_note(t); r = row(t, 12); shot(f"closed-{k}"); on_shade = "mExpandedFraction=1.0" in panel()
        if r is None: log(f"[{API}] 화면을 닫은 앱의 배너 {k}", False, "배너를 찾지 못했다"); continue
        clear_log(); press(*spot(r, t, body_of(t), "body"), 80); time.sleep(1.5); at_answer(f"화면을 닫은 앱의 배너 {k}: 누르면 그 답이 보인다", t, dict(clicked=tapped(), row=r[1], closed=gone[1], shade=on_shade)); leave()
    sh("settings", "delete", "secure", "accessibility_interactive_ui_timeout_ms")


def mine(): return [n for n in notes() if n[1] != "알림을 기다리고 있습니다"]
def pile(prefix, n, together=False):
    names = [f"{prefix}-{i}" for i in range(1, n + 1)]; ids = [schedule(x) for x in names]; home()
    if together: target(1); time.sleep(3)
    for i, x in zip(ids, names):
        run_schedule(i)
        end = time.time() + 20
        while body_of(x) not in server_texts(60) and time.time() < end: time.sleep(.3)
        time.sleep(.5)
        if not together: wait_note(x)
        newer(x, 40 if x == names[-1] or not together else 3)
    if together: target(8000); wait_note(names[-1], 120)
    time.sleep(10); return names
def press_bundle(names):
    r = bundle_row(names)
    if r is None: return None
    clear_log(); press((r[1][0] + r[1][2]) // 2, r[1][3] - 25, 80); time.sleep(1.5); return tapped()
def pull_off(r): y = (r[1][1] + r[1][3]) // 2; sh("input", "swipe", str(r[1][0] + 150), str(y), str(r[1][2] - 5), str(y), "200"); time.sleep(1.8)


def rev():
    """검토자가 더 보는 것."""
    fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8)

    names = pile("sw", 3); left = list(names)
    while left:
        x = left[-1]; open_shade("cmd"); r = expand([x] + left[:-1]) if len(left) > 1 else row(x, 8)
        if r is None: log(f"[{API}] 밀어서 지우기: {x} 를 찾지 못했다", False, dict(notes=mine(), rows=[q[0][:6] for q in rows_of(tree())])); shot(f"rev-swipe-lost-{x}"); break
        shot(f"rev-swipe-{x}"); pull_off(r); left.pop(); now = mine(); print("밀어서 지운 뒤", x, now, flush=True)
        log(f"[{API}] {x} 만 지워진다", not any(n[1] == x for n in now) and all(any(n[1] == y for n in now) for y in left), now); leave()
    log(f"[{API}] 하나씩 밀어 다 지우면 빈 묶음이 남지 않는다", mine() == [], mine()); wipe_all()

    names = pile("cl", 3); print("모두 지우기 전", mine(), flush=True); wipe_all(); log(f"[{API}] 모두 지우면 빈 묶음이 남지 않는다", mine() == [], mine())

    names = pile("nw", 3); open_shade("cmd"); r = expand([names[2], names[0], names[1]])
    if r is None: log(f"[{API}] 가장 최근 알림을 먼저 누르기", False, "찾지 못했다")
    else:
        clear_log(); press(r[1][0] + (r[1][2] - r[1][0]) * 65 // 100, (r[1][1] + r[1][3]) // 2, 80); time.sleep(1.5); at_answer("최근 알림을 먼저 누르면 그 답이 보인다", names[2], dict(clicked=tapped()))
        leave(); launch(); bottom(); home(); before = mine(); open_shade("cmd"); shot("rev-rest"); c = press_bundle(names[:2]); time.sleep(2); shot("rev-rest-opened"); s = seen(); after = mine()
        print(f"REST [{API}] clicked={c} seen={s[:9]} before={before} after={after}", flush=True)
        for x in names: print(f"REST [{API}] {x} 답이 보인다:", any(body_of(x) == t for t in s), "알림이 남았다:", any(n[1] == x for n in after), flush=True)
        log(f"[{API}] 남은 둘의 묶음을 누르면 남은 것 가운데 최근 답이 보인다", any(body_of(names[1]) == t for t in s), dict(seen=s[:9], after=after))
    leave(); wipe_all()

    api("POST", "/_reset"); launch(); home(); names = pile("mx", 2)
    for x in ("one-q", "two-q"): api("POST", "/chat/messages", dict(text=x)); time.sleep(6)
    api("POST", "/_approval", dict(summary="메일을 보냅니다")); wait_note("승인이 필요해요"); time.sleep(10); before = mine(); print("MIX", before, flush=True)
    open_shade("cmd"); shot("rev-mix"); everything = rows_of(tree()); print("MIX ROWS", [(q[0][:5], q[1]) for q in everything], flush=True); r = row("승인이 필요해요", 8)
    keys = {n[0]: n[3] for n in before}; ap = next((n for n in before if n[1] == "승인이 필요해요"), None)
    log(f"[{API}] 승인 알림은 예약 알림·답변의 묶음에 들지 않고 따로 보인다", r is not None and not any("mx-" in t or "답변" in t for t in r[0]), dict(row=r, approval=ap))
    if r is not None:
        clear_log(); press(r[1][0] + (r[1][2] - r[1][0]) * 65 // 100, (r[1][1] + r[1][3]) // 2, 80); time.sleep(2); ok = find("^승인$", 12) is not None; shot("rev-mix-opened"); log(f"[{API}] 승인 알림을 누르면 승인 카드가 보인다", ok, dict(clicked=tapped(), seen=seen()[:14])); after = mine()
        log(f"[{API}] 앱을 열면 승인과 답변은 사라지고 예약 알림은 남는다", {n[1] for n in after if "SUMMARY" not in n[2]} == set(names), after)
    leave(); open_shade("cmd"); shot("rev-mix-after"); c = press_bundle(names); time.sleep(2); shot("rev-mix-bundle"); s = seen()
    log(f"[{API}] 승인 카드가 있어도 묶음을 누르면 최근 답이 보인다", any(body_of(names[-1]) == t for t in s), dict(clicked=c, seen=s[:12]))
    leave(); wipe_all()

    api("POST", "/_reset"); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8)
    adb("logcat", "-b", "events,system,main", "-c"); names = pile("bt", 20, together=True); shed = [l[:200] for l in events().splitlines() if "enqueue rate" in l or "Shedding" in l or "throttl" in l.lower() and "otif" in l]
    before = mine(); print("BURST", len(before), "shed", len(shed), shed[:3], flush=True); launch(); scroll_up(3); home(); open_shade("cmd"); shot("rev-burst"); c = press_bundle(names)
    at_answer("알림 20개가 한꺼번에 와도 묶음을 누르면 가장 최근 답이 보인다", names[-1], dict(clicked=c, count=len(before), shed=len(shed), after=mine())); leave(); wipe_all()


def swipes():
    """하나씩 밀어서 지운다. 앞의 시험은 14·15 에서 밀기가 먹지 않아 다시 본다."""
    fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8)
    for order in ("new", "old"):
        names = pile("p" + order, 3); left = names[::-1] if order == "new" else list(names); ok = True
        while left:
            x, gone = left[0], False
            for ms in ("90", "160", "300", "600"):
                open_shade("cmd"); r = expand([x] + left[1:]) if len(left) > 1 else row(x, 8)
                if r is None: leave(); continue
                y = (r[1][1] + r[1][3]) // 2; sh("input", "swipe", str(r[1][0] + 60), str(y), str(r[1][2] - 5), str(y), ms); time.sleep(2); now = mine(); gone = not any(n[1] == x for n in now); shot(f"swipe-{x}-{ms}"); leave()
                if gone: break
            print("SWIPE", order, x, "ms", ms, "지워짐", gone, now, flush=True); left.pop(0)
            if not gone: ok = False; break
        log(f"[{API}] {'최근' if order == 'new' else '오래된'} 것부터 하나씩 밀어 다 지우면 빈 묶음이 남지 않는다", ok and mine() == [], mine()); wipe_all()


def cool():
    """알림이 잇달아 올 때 소리가 나는지. 묶음을 더한 앱과 더하기 전 앱을 같은 간격으로 견준다."""
    build = os.environ.get("BUILD"); api("POST", "/_reset"); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8); home()
    for gap, n in ((3, 5), (15, 4), (40, 3)):
        time.sleep(75); names = [f"q{gap}-{i}" for i in range(1, n + 1)]; ids = [schedule(x) for x in names]; clear_log(); start = time.time()
        for k, i in enumerate(ids):
            while time.time() < start + k * gap: time.sleep(.05)
            run_schedule(i)
        wait_note(names[-1]); time.sleep(5); lines = [l for l in events().splitlines() if "notification_alert:" in l and PKG in l]; child = [l for l in lines if "|2002|" in l]
        shown = [(l[6:18], l.split("|")[3], l.split("notification_alert:")[1].rsplit("]", 1)[0].split(",")[1:]) for l in lines]
        print(f"COOL [{API}] {build} {gap}초마다 {n}개: 소리 {sum(l.split(',')[2] == '1' for l in child)}번 / {len(child)}개", shown, flush=True)
        wipe_all()


def asks():
    """승인 알림이 다른 알림이나 다른 승인 뒤에 와도 소리와 배너가 나는지."""
    build = os.environ.get("BUILD"); api("POST", "/_reset"); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8); home()
    def see(name, steps):
        time.sleep(70); clear_log()
        for step in steps: step(); time.sleep(12)
        lines = [l for l in events().splitlines() if PKG in l]; rang = [l for l in lines if "notification_alert:" in l and "|2002|" in l]; up = [l for l in lines if "sysui_heads_up_status:" in l and l.rstrip().endswith(",1]")]
        shown = [(l[6:14], l.split("|")[3][:7], "소리" if l.split("notification_alert:")[1].split(",")[2] == "1" else "조용", l.rsplit("]", 1)[0].split(",")[-1]) for l in rang]
        print(f"ASK [{API}] {build} {name}: {shown} 배너 {len(up)}번 {[l.split('|')[3][:7] for l in up]}", flush=True); open_shade("cmd"); shot(f"ask-{COUNT[0]}"); COUNT[0] += 1; print("ASK NOTES", [(n[1], n[2], n[3]) for n in mine()], flush=True); wipe_all()
    def ask(): api("POST", "/_approval", dict(summary="메일을 보냅니다"))
    def remind(k=[0]): k[0] += 1; run_schedule(schedule(f"r{k[0]}"))
    see("승인 둘", [ask, ask]); see("승인 셋", [ask, ask, ask]); see("예약 알림 뒤 승인", [remind, ask]); see("예약 알림 둘 뒤 승인", [remind, remind, ask])


def loud():
    """묶음이 낸 소리와 배너."""
    lines = [l for l in events().splitlines() if PKG in l and "|2003|" in l]
    return [l[6:18] + " 소리" for l in lines if "notification_alert:" in l and l.split("notification_alert:")[1].split(",")[2] == "1"] + [l[6:18] + " 배너" for l in lines if "sysui_heads_up_status:" in l and l.rstrip().endswith(",1]")]
def tap_child(names):
    """names[0] 을 묶음에서 펼쳐 누른다."""
    open_shade("cmd"); r = expand(names) if len(names) > 1 else row(names[0], 8)
    if r is None: return None
    clear_log(); press(r[1][0] + (r[1][2] - r[1][0]) * 65 // 100, (r[1][1] + r[1][3]) // 2, 80); time.sleep(3.5); return tapped()


def renew():
    """새 head: 남은 묶음이 여는 답, 다시 띄운 묶음의 소리, 빈 묶음, 최근 앱에서 다시 열 때."""
    build = os.environ.get("BUILD"); fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8)
    for where in ("뒤", "앞"):
        n = pile("back" if where == "뒤" else "front", 3)
        if where == "앞": launch(); scroll_up(3)
        c = tap_child([n[2], n[0], n[1]]); quiet = loud(); left = mine(); at_answer(f"{build} 앱이 {where}에 있을 때 최근 알림을 누르면 그 답이 보인다", n[2], dict(clicked=c))
        log(f"[{API}] {build} {where}: 다시 띄운 묶음이 소리도 배너도 내지 않는다", quiet == [] and len(left) == 3, dict(loud=quiet, left=left))
        if where == "뒤": leave()
        open_shade("cmd"); shot(f"renew-{where == '뒤'}"); c = press_bundle(n[:2]); quiet = loud(); at_answer(f"{build} {where}: 남은 묶음을 누르면 남은 것 가운데 최근 답이 보인다", n[1], dict(clicked=c, after=mine())); time.sleep(1)
        log(f"[{API}] {build} {where}: 묶음을 누른 뒤 빈 묶음이 없다", mine() == [], mine()); leave(); wipe_all()
    n = pile("one", 3); launch()
    for k in (2, 1, 0): c = tap_child([n[k]] + n[:k]); at_answer(f"{build} 하나씩 누르면 그 답이 보인다 {k}", n[k], dict(clicked=c, left=mine(), loud=loud()))
    log(f"[{API}] {build} 하나씩 다 누르면 빈 묶음이 없다", mine() == [], mine()); leave(); wipe_all()
    n = pile("icon", 2); clear_log(); launch(); time.sleep(2); left = mine(); log(f"[{API}] {build} 아이콘으로 열면 예약 알림이 묶음과 함께 조용히 남는다", len(left) == 3 and loud() == [], dict(left=left, loud=loud())); home(); wipe_all()

    n = pile("first", 2); close_app(); open_shade("cmd"); c = press_bundle(n); at_answer(f"{build} 닫은 앱을 묶음으로 연다", n[1], dict(clicked=c)); sh("input", "keyevent", "4"); time.sleep(2); print("뒤로 누른 뒤", front(), flush=True)
    late = pile("late", 2); before = mine(); sh("input", "keyevent", "187"); time.sleep(3); shot("recents"); sh("input", "tap", str(W // 2), str(H // 2)); time.sleep(5); shot("recents-opened"); after = mine()
    intent = [l.strip()[:200] for l in sh("dumpsys", "activity", "activities").splitlines() if "OPEN." in l and "Intent" in l or "launchedFromHistory" in l][:3]
    log(f"[{API}] {build} 최근 앱에서 다시 열어도 아직 안 본 예약 알림이 남는다", all(any(x[1] == t for x in after) for t in late), dict(front=front(), before=before, after=after, intent=intent, seen=seen()[:6])); leave(); wipe_all()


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
