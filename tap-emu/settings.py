"""Scratch: 설정 화면과 대화 내보내기, 모두 지우기를 손가락으로 끝까지 본다. drive.py 와 over.py 의 도구를 쓴다."""
HOME = "정해 둔 때에 알아서 할 일"
RULES = ["규칙"] if os.path.exists("../android/app/src/main/java/com/openpickle/app/ui/RuleSheet.kt") else []
ROWS = ["알림", "스케줄", "기억", *RULES, "Google 연결", "볼트", "대화", "서버 연결"]
WIPE = "^모두 지우기$"


def go(*names):
    tap("^설정$"); time.sleep(2.5)
    for n in names: tap(f"^{n}$"); time.sleep(2.5)
def look(dark=False, font="1.0"):
    sh("cmd", "uimode", "night", "yes" if dark else "no"); sh("settings", "put", "system", "font_scale", font); time.sleep(3)
def back(): sh("input", "keyevent", "4"); time.sleep(1.5)
def outside(): sh("input", "tap", str(W // 2), str(int(H * .06))); time.sleep(1.8)
def chat():
    for _ in range(4):
        s = seen()
        if INPUT in s and HOME not in s and "대화 모두 지우기" not in s: return
        back()
def files(): return [x for x in sh("ls", "/sdcard/Download").splitlines() if x.endswith(".json")]
def texts():
    try: return server_texts()
    except Exception as e: return repr(e)
def seeded():
    api("POST", "/_reset")
    for what in ("memories", "schedules"): [api("DELETE", f"/{what}/{x['id']}") for x in api("GET", f"/{what}")["items"]]
    [api("POST", "/memories", dict(content=t)) for t in THREE]; schedule("아침 브리핑"); newer("p", 8); boot()


def before():
    seeded(); tap("^서버 연결 설정$"); time.sleep(2.5); shot("old-home"); print(seen())


def pictures():
    seeded()
    for name, dark, font in (("light", False, "1.0"), ("dark", True, "1.0"), ("font15", False, "1.5"), ("font20", False, "2.0")):
        look(dark, font); restart(); find("^실시간 연결됨$", 30); time.sleep(2); tap("^설정$"); find("^3개$", 15); time.sleep(1); s = seen(); shot(f"pic-{name}-1-home")
        if font == "1.0": log(f"[{API}] {name}: 정한 차례로 있고 상태가 보인다", [x for x in s if x in ROWS] == ROWS and "1개" in s and "3개" in s and "연결됨" in s, s)
        if font != "1.0": swipe(.8, .35); s2 = seen(); shot(f"pic-{name}-1-home-b"); log(f"[{API}] {name}: 끝까지 내려가 서버 연결과 닫기가 보인다", "서버 연결" in s2 and "닫기" in s2, s2)
        tap("^대화$"); time.sleep(2); shot(f"pic-{name}-2-chat"); swipe(.8, .4) if font != "1.0" else None; tap("^대화 모두 지우기$"); time.sleep(1.5); s = seen(); shot(f"pic-{name}-3-confirm")
        log(f"[{API}] {name}: 묻는 말과 두 버튼이 보인다", all(any(w in x for x in s) for w in ("되돌릴 수 없습니다", "그만두기", "모두 지우기", "기억, 스케줄, 볼트")), s); chat()
    look()


def paths():
    """안과 밖으로 가는 길, 서버 주소가 보이는 곳."""
    seeded(); go(); s = seen(); log(f"[{API}] 설정에는 서버 주소와 토큰이 보이지 않는다", not any("localhost" in x or TOKEN in x or "토큰 표시" == x for x in s), s)
    for n in ROWS[1:]:
        tap(f"^{n}$"); time.sleep(3); s = seen(); inside = HOME not in s; back(); s2 = seen(); log(f"[{API}] {n}: 뒤로 가면 설정이다", inside and HOME in s2, dict(inside=s[:14], after=s2[:8]))
        if n == "서버 연결": log(f"[{API}] 서버 연결에는 주소가 보이고 토큰은 가려져 있다", any("localhost:8443" in x for x in s) and not any(TOKEN in x for x in s), s)
        if HOME not in s2: chat(); go()
        tap(f"^{n}$"); time.sleep(2.5); outside(); s = seen(); log(f"[{API}] {n}: 바깥을 누르면 채팅이다", INPUT in s and HOME not in s, s[:10]); chat(); go()
    outside(); s = seen(); log(f"[{API}] 설정: 바깥을 누르면 채팅이다", INPUT in s and HOME not in s, s[:10])


def first():
    """아직 연결하지 않은 앱."""
    api("POST", "/_reset"); fresh(); sh("run-as", PKG, "rm", "-f", "shared_prefs/connection.xml"); launch(); time.sleep(2); s = seen(); shot("first-open"); log(f"[{API}] 연결하지 않은 앱을 열면 서버 연결이 바로 뜬다", "서버 주소" in s or any("서버 주소" in x for x in s), s)
    back(); time.sleep(1); tap("^설정$"); time.sleep(2); s = seen(); log(f"[{API}] 연결하기 전에는 설정을 눌러도 서버 연결이다", any("서버 주소" in x for x in s) and HOME not in s, s)
    fill(0, APP_URL); fill(1, TOKEN); shot("first-typed"); tap("^저장$"); log(f"[{API}] 저장하면 이어진다", find("^실시간 연결됨$", 30) is not None, seen()[:8]); time.sleep(2); chat()
    go(); s = seen(); log(f"[{API}] 연결한 뒤에는 설정이 보인다", HOME in s, s)


def export():
    # 글로 내보내는 것은 single-emu 의 exporting 이 본다. 여기서는 JSON 을 고른다.
    seeded(); go("대화"); "JSON" in seen() and tap("^JSON$"); want = api("GET", "/conversations/conv_main/export"); sh("rm", "-rf", "/sdcard/Download/*.json")
    tap("^파일로 저장$"); n = find("^SAVE$", 20, True); shot("export-1-picker"); picked = seen(nodes(True)); log(f"[{API}] 저장할 곳을 고르는 화면에 파일 이름이 있다", n is not None and any("오픈피클-대화-" in x for x in picked), picked[:20])
    if n is not None: click(n)
    ok = find("파일로 저장했습니다", 15) is not None; shot("export-2-saved"); got = files(); data = adb("exec-out", "cat", *[f"/sdcard/Download/{x}" for x in got[:1]]) if got else b""
    try: body = json.loads(data)
    except Exception as e: body = repr(e)
    same = isinstance(body, dict) and [m["text"] for m in body["messages"]] == [m["text"] for m in want["messages"]]
    log(f"[{API}] 저장한 파일에 대화가 모두 있다", ok and same, dict(files=got, size=len(data), messages=len(body.get("messages", [])) if isinstance(body, dict) else body, want=len(want["messages"])))
    tap("^파일로 저장$"); find("^SAVE$", 20, True); back(); time.sleep(1); back() if find("^SAVE$", 2, True) else None; s = seen(); log(f"[{API}] 고르지 않고 돌아오면 저장했다고 하지 않는다", "대화 모두 지우기" in s and not any("저장했습니다" in x for x in s) and len(files()) == len(got), dict(seen=s, files=files()))
    tap("^다른 앱으로 보내기$"); time.sleep(5); s = seen(nodes(True)); shot("export-3-share"); log(f"[{API}] 다른 앱으로 보내기가 파일과 함께 뜬다", any("오픈피클-대화-" in x for x in s), s[:20]); back(); time.sleep(1.5); s = seen(); log(f"[{API}] 보내기를 그만두면 대화 화면이다", "대화 모두 지우기" in s, s)
    kept = lambda: sh("run-as", PKG, "find", "cache/exports", "-name", "*.json").split(); one = kept(); tap("^대화 모두 지우기$"); time.sleep(1.5); tap(WIPE); ok = find("대화를 모두 지웠습니다", 15) is not None; time.sleep(1.5); now = kept()
    log(f"[{API}] 모두 지워도 다른 앱으로 보낸 파일은 남아 있다", ok and len(one) == 1 and now == one and int(sh("run-as", PKG, "stat", "-c", "%s", one[0]).strip()) > 100, dict(before=one, after=now))
    api("POST", "/_reset"); chat()


def wipe():
    seeded(); app_note("d1"); had = posted(); time.sleep(3); launch(); time.sleep(2); home(); app_note("d2", 30); had = posted(); launch()
    def press_delete(): tap("^대화 모두 지우기$"); time.sleep(1.5); tap(WIPE)
    # 답하는 중
    api("POST", "/chat/messages", dict(text="slow")); time.sleep(4); go("대화"); press_delete(); ok = find("하고 있는 일이나 승인을 기다리는 일이 있어", 15) is not None; n = texts(); shot("wipe-1-busy"); log(f"[{API}] 답하는 중에는 지우지 않고 까닭을 알린다", ok and len(n) > 5, dict(seen=seen(), left=len(n))); chat()
    find("다 썼습니다", 60); time.sleep(3)
    # 승인을 기다리는 중
    ask(1); go("대화"); press_delete(); ok = find("하고 있는 일이나 승인을 기다리는 일이 있어", 15) is not None; n = texts(); shot("wipe-2-approval"); log(f"[{API}] 승인을 기다리는 중에는 지우지 않고 까닭을 알린다", ok and len(n) > 5 and len(pending()) == 1, dict(seen=seen(), left=len(n))); chat(); settle_all(); time.sleep(3)
    # 그만두기
    home(); app_note("d3"); had = posted(); launch(); time.sleep(2); count = len(texts()); go("대화"); tap("^대화 모두 지우기$"); time.sleep(1.5); tap("^그만두기$"); time.sleep(1.5); log(f"[{API}] 그만두면 그대로 남는다", len(texts()) == count and "대화 모두 지우기" in seen(), count)
    tap("^대화 모두 지우기$"); time.sleep(1.5); back(); s = seen(); log(f"[{API}] 묻는 중에 뒤로 가면 묻기만 그만둔다", "대화 모두 지우기" in s and "그만두기" not in s and len(texts()) == count, s)
    press_delete(); ok = find("대화를 모두 지웠습니다", 15) is not None; time.sleep(1.5); left = texts(); mem = len(api("GET", "/memories")["items"]); jobs = len(api("GET", "/schedules")["items"]); shot("wipe-3-done")
    log(f"[{API}] 모두 지우면 서버의 글이 없고 기억과 스케줄은 남는다", ok and not (isinstance(left, list) and left) and mem == 3 and jobs >= 1, dict(count=count, left=left, memories=mem, schedules=jobs, seen=seen()))
    now = posted(); log(f"[{API}] 답이 적힌 알림도 치운다", not any(k.startswith("d") for k in now) , dict(before=had, after=now))
    chat(); s = seen(); shot("wipe-4-empty"); log(f"[{API}] 채팅이 비어 있다", EMPTY in s, s)
    say("hello"); ok = find("^받은 글: hello$", 25) is not None; shot("wipe-5-next"); log(f"[{API}] 지운 뒤 바로 보낸 말에 답이 온다", ok, seen()); restart(); time.sleep(3); s = seen(); log(f"[{API}] 다시 켜도 새 글만 있다", "받은 글: hello" in s and not any("쌓인 글" in x for x in s), s)
    # 다른 기기에서 지운다
    newer("z", 6); restart(); find("^실시간 연결됨$", 30); time.sleep(2); c = api("GET", "/conversations/main")["id"]; api("DELETE", f"/conversations/{c}"); ok = find("^" + re.escape(EMPTY) + "$", 15) is not None; log(f"[{API}] 다른 기기에서 지워도 바로 비워진다", ok, seen())


READER = "com.google.android.marvin.talkback/com.google.android.marvin.talkback.TalkBackService"
def finger(points, gap=0.012):
    """진짜 손가락처럼 넣는다. input swipe 는 접근성 필터를 거치지 않아 TalkBack 의 손짓이 되지 않는다."""
    import socket
    c = socket.create_connection(("127.0.0.1", 5554), 5); c.settimeout(5)
    def read():
        got = b""
        while not (got.rstrip().endswith(b"OK") or b"KO" in got): got += c.recv(4096)
        return got.decode(errors="replace")
    read(); out = []
    for line in ["auth " + open(os.path.expanduser("~/.emulator_console_auth_token")).read().strip()]: c.sendall(line.encode() + b"\n"); read()
    for x, y, down in points: c.sendall(f"event mouse {int(x)} {int(y)} 0 {down}\n".encode()); out.append(read().strip()[-30:]); time.sleep(gap)
    c.close(); return out[-1]
KERNEL = []
def kernel(points):
    """콘솔이 듣지 않으면 커널의 터치 장치에 바로 쓴다."""
    if not KERNEL:
        adb("root"); time.sleep(4); adb("wait-for-device"); t = sh("getevent", "-pl"); d = re.search(r"add device \d+: (\S+)\s+name:\s+\"virtio_input_multi_touch_1\"", t); KERNEL.append(d[1] if d else "/dev/input/event2"); print("touch", KERNEL, d is not None, flush=True)
    e = "sendevent " + KERNEL[0]; r = [f"{e} 3 47 0", f"{e} 3 57 77", f"{e} 1 330 1"]
    for x, y, down in points: r += [f"{e} 3 53 {int(x * 32767 / W)}", f"{e} 3 54 {int(y * 32767 / H)}", f"{e} 3 58 1024", f"{e} 0 0 0"] if down else [f"{e} 3 57 -1", f"{e} 1 330 0", f"{e} 0 0 0"]
    return adb("shell", "; ".join(r)).decode("utf8", "ignore")[-200:]
WAY = [finger]
def next_item(): return WAY[0]([(W * (.3 + .045 * i), H * .62, 1) for i in range(10)] + [(W * .72, H * .62, 0)])
def picture(n): shot(n); return open(f"{OUT}/{n}.png", "rb").read()
def walk(name, count):
    was = picture(f"{name}-00")
    for i in range(count):
        try: r = next_item()
        except Exception as e: r = repr(e)
        time.sleep(1.5); now = picture(f"{name}-{i + 1:02d}"); print(name, i + 1, WAY[0].__name__, now != was, r, flush=True)
        if i == 1 and now == was and WAY[0] is finger: WAY[0] = kernel
        was = now
def reader():
    """TalkBack 을 켜고 오른쪽으로 쓸어 넘기며 초점이 가는 차례를 사진으로 남긴다."""
    have = "talkback" in sh("pm", "list", "packages"); print("talkback:", have, flush=True); seeded(); go(); s = seen(); log(f"[{API}] 접근성 트리의 차례", [x for x in s if x in ROWS] == ROWS, s)
    if not have: return
    row = center(find("^대화$", 5)); tap("^대화$"); time.sleep(2); print("대화 화면의 차례", seen()); ask = center(find("^대화 모두 지우기$", 5)); tap("^대화 모두 지우기$"); time.sleep(2); print("묻는 화면의 차례", seen(), flush=True); back()
    chat(); sh("settings", "put", "system", "screen_off_timeout", "1800000"); sh("pm", "grant", "com.google.android.marvin.talkback", "android.permission.POST_NOTIFICATIONS"); sh("settings", "put", "secure", "enabled_accessibility_services", READER); sh("settings", "put", "secure", "accessibility_enabled", "1"); time.sleep(12)
    for _ in range(3):
        if PKG in "".join(l for l in sh("dumpsys", "window").splitlines() if "mCurrentFocus" in l): break
        sh("input", "keyevent", "4"); time.sleep(2)
    x, y = str(int(W * .93)), str(int(H * .085)); sh("input", "tap", x, y); time.sleep(4); walk("tb-home", 14)
    sh("input", "tap", *map(str, row)); time.sleep(4); walk("tb-chat", 9)
    sh("input", "tap", *map(str, ask)); time.sleep(4); walk("tb-ask", 14)
    sh("settings", "put", "secure", "accessibility_enabled", "0"); sh("settings", "delete", "secure", "enabled_accessibility_services")
