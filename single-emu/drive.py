"""Scratch: 채팅창 하나로 바꾼 앱을 실제 서버(가짜 모델)에 붙여 에뮬레이터에서 써 본다."""
import datetime as D, json, os, re, subprocess, sys, time, urllib.request, xml.etree.ElementTree as E
PKG, TOKEN, OUT = "com.openpickle.app", "single-smoke-token-0123456789", sys.argv[1]
KST = D.timezone(D.timedelta(hours=9))
EMPTY, INPUT, LOADING = "메시지를 입력해 대화를 시작하세요.", "오픈 피클에게 메시지", "앞의 대화를 불러오는 중…"
OLD = "지금 서버에서는 채팅을 열 수 없습니다. 서버를 업데이트한 뒤 다시 연결해 주세요."
os.makedirs(OUT, exist_ok=True); R = []


def adb(*a, data=None): return subprocess.run(["adb", *a], input=data, capture_output=True, timeout=90).stdout
def sh(*a): return adb("shell", *a).decode("utf8", "ignore")
def shot(n): open(f"{OUT}/{n}.png", "wb").write(adb("exec-out", "screencap", "-p"))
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
        sh("rm", "-f", "/sdcard/u.xml"); sh("uiautomator", "dump", "/sdcard/u.xml"); x = adb("exec-out", "cat", "/sdcard/u.xml")
        if x.startswith(b"<?xml"):
            found = list(E.fromstring(x).iter("node"))
            stuck = next((n.get("text") for n in found if "isn't responding" in (n.get("text") or "")), None)
            if stuck is None: return found
            print("dialog:", stuck, flush=True)
            if "ickle" in stuck or "피클" in stuck: log("우리 앱이 멈추지 않는다", False, stuck)
            click(next(n for n in found if n.get("text") == "Wait"))
        time.sleep(1)
    return []
def box(n): return list(map(int, re.findall(r"\d+", n.get("bounds"))))
def center(n): a, b, c, e = box(n); return (a + c) // 2, (b + e) // 2
def click(n): sh("input", "tap", *map(str, center(n))); time.sleep(1.2)
def label(n): return n.get("text") or n.get("content-desc") or ""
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
def fresh(extra=None):
    sh("pm", "clear", PKG); sh("pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS"); sh("dumpsys", "deviceidle", "whitelist", "+" + PKG); adb("reverse", "tcp:8001", "tcp:8001")
    sh("run-as", PKG, "mkdir", "-p", "shared_prefs")
    for name, values in {"connection": dict(runtime_url="http://127.0.0.1:8001", api_token=TOKEN), **(extra or {})}.items():
        xml = "<map>" + "".join(f'<string name="{k}">{v}</string>' for k, v in values.items()) + "</map>"
        adb("shell", "-T", "run-as", PKG, "tee", f"shared_prefs/{name}.xml", data=xml.encode())
def server_texts(n=200): return [m["text"] for m in api("GET", f"/conversations/conv_main/messages?limit={n}")["items"] if m["role"] in ("user", "assistant")]
def top(found, start): return next((box(n)[1] for n in found if (n.get("text") or "").startswith(start)), None)
def posted():
    out = {}
    for rec in sh("dumpsys", "notification", "--noredact").split("NotificationRecord(")[1:]:
        if f"pkg={PKG}" not in rec[:200]: continue
        title, text = re.search(r"android.title=String \((.*)\)", rec), re.search(r"android.text=String \((.*)\)", rec)
        if title: out[title[1]] = text[1] if text else ""
    return out
def wait_note(title, t=40):
    end = time.time() + t
    while time.time() < end:
        if title in posted(): return True
        time.sleep(.5)
    return False
def schedule(title):
    s = api("POST", "/schedules", dict(title=title, prompt=f"[예약:{title}] 알려 줘", schedule_type="daily", daily_time="09:00")); return s["id"]
def run_schedule(i): return api("POST", f"/schedules/{i}/run")
def newer(name, n=70): api("POST", "/_seed", dict(items=[dict(role="user" if i % 2 else "assistant", text=f"{name} 뒤에 쌓인 글 {i}") for i in range(1, n + 1)]))
def tap_note(title, name):
    # 앱을 켠 지 10초쯤 뒤 연결 알림이 끼어들어 알림 창이 바뀐다. 바뀐 뒤에 누른다.
    wait_note("알림을 기다리고 있습니다", 20); time.sleep(2)
    sh("cmd", "statusbar", "expand-notifications"); time.sleep(2.5); shot(name); n = find(f"^{title}$", 20, True)
    if n is None: log(f"알림 창에 '{title}' 가 있다", False, seen(nodes(True)))
    else: click(n)
    time.sleep(1.5); sh("cmd", "statusbar", "collapse"); time.sleep(1)


def old_server():
    target(8002); fresh(); launch()
    n = find(re.escape(OLD)); s = seen(); shot("01-old-server")
    log("옛 서버면 서버를 업데이트하라고 알린다", n is not None and "실시간 연결됨 · 서버 업데이트 필요" in s and "다시 연결" in s, s)
    say("before-update"); s = seen(); shot("02-old-server-send")
    log("옛 서버에서는 보내지 않고 그렇다고 말한다", any("채팅을 열지 못해 보내지 않았습니다" in x for x in s), s)
    tap("^삭제$"); target(8000); ok = find("^실시간 연결됨$", 60) is not None; s = seen(); shot("03-after-update")
    log("서버를 업데이트하면 다시 연결되며 채팅이 열린다", ok and not any("업데이트" in x for x in s), s)
    log("보내지 않은 글은 서버에 없다", server_texts() == [], server_texts())


def one_chat():
    fresh({"chat_session": dict(server_url="http://127.0.0.1:8001", conversation_id="conv_gone_long_ago", recent_conversations="[{&quot;id&quot;:&quot;conv_gone_long_ago&quot;,&quot;title&quot;:&quot;지난 대화&quot;}]")})
    launch(); n = find(re.escape(EMPTY)); s = seen(); shot("04-first-open")
    log("예전 저장값이 있어도 처음 여는 빈 채팅이 보인다", n is not None, s)
    log("새 대화와 대화 목록 버튼이 없다", not set(s) & {"새 대화", "대화 목록"} and "서버 연결 설정" in s, s)
    prefs = sh("run-as", PKG, "ls", "shared_prefs"); log("예전에 저장한 대화 id 를 지웠다", "chat_session" not in prefs and "connection" in prefs, prefs.split())
    say("hello"); ok = find("^받은 글: hello$") is not None; shot("05-hello"); log("글을 보내고 답을 받는다", ok, seen())
    restart(); find("^받은 글: hello$"); s = seen(); shot("06-reopened"); log("앱을 껐다 켜도 같은 글이 보인다", "hello" in s and "받은 글: hello" in s, s)
    say("again"); find("^받은 글: again$"); home(); launch(); s = seen(); log("홈에 갔다 와도 이어진다", {"hello", "again", "받은 글: again"} <= set(s), s)
    c = api("GET", "/conversations")["items"]; log("서버에 대화는 하나뿐이고 글이 모두 그 안에 있다", [x["id"] for x in c] == ["conv_main"] and server_texts() == ["hello", "받은 글: hello", "again", "받은 글: again"], ([x["id"] for x in c], server_texts()))


def days(found, got):
    """날짜 줄 바로 아래에 있는 글의 번호를 적는다."""
    line = sorted((box(n)[1], n.get("text")) for n in found if re.fullmatch(r"\d+월 \d+일 .요일|\d{3}번째 글.*", n.get("text") or "", re.S))
    for (_, a), (_, b) in zip(line, line[1:]):
        if a.endswith("요일") and not b.endswith("요일"): got[a] = int(b[:3])
def history():
    now, at = D.datetime.now(D.timezone.utc), {}
    for i in range(1, 121): at[i] = now - D.timedelta(minutes=30 + 27 * (120 - i))
    words = ["짧은 글입니다.", "조금 더 긴 글이라서 화면에서 두 줄로 넘어가는지도 함께 봅니다.", "답입니다. 여러 줄이 되도록 길게 씁니다. 읽던 자리가 그대로인지 보려고 줄 수를 다르게 했습니다. 끝입니다."]
    api("POST", "/_seed", dict(before=True, items=[dict(role="user" if i % 2 else "assistant", text=f"{i:03d}번째 글. {words[i % 3]}", at=at[i].isoformat()) for i in range(1, 121)]))
    hold("older"); restart(); ok = find("^받은 글: again$") is not None; r = rows(); shot("10-latest"); log("최근 글부터 보인다", ok and max(r, default=0) == 120, r)
    got = {}; days(nodes(), got)
    for _ in range(40):
        swipe(.3, .7); found = nodes(); days(found, got)
        if LOADING in seen(found): break
    before = rows(found); shot("11-loading-older"); log("위로 끝까지 올리면 앞의 글을 불러온다고 보인다", LOADING in seen(found), (sorted(before), seen(found)[:4]))
    free("older"); time.sleep(4); found = nodes(); after = rows(found); shot("12-loaded-older"); ok, note = still(before, after)
    log("앞의 50개가 이어져도 읽던 자리가 그대로다", ok and LOADING not in seen(found) and top(found, f"{min(before):03d}번째") >= before[min(before)], note)
    day = lambda i: (lambda t: f"{t.month}월 {t.day}일 {'월화수목금토일'[t.weekday()]}요일")(at[i].astimezone(KST))
    want = {day(i): i for i in range(120, 0, -1)}; gaps, wrong = [], []
    for _ in range(90):
        found = nodes(); line = []
        for n in found:
            t = n.get("text") or ""
            if re.fullmatch(r"(\d+년 )?\d+월 \d+일 .요일", t): line.append((box(n)[1], "day", t))
            elif re.match(r"\d{3}번째 글", t): line.append((box(n)[1], "row", int(t[:3])))
        line.sort(); nums = [v for _, k, v in line if k == "row"]
        if nums and nums != list(range(nums[0], nums[-1] + 1)): gaps.append(nums)
        for a, b in zip(line, line[1:]):
            if a[1] == "day" and b[1] == "row": 
                if a[2] not in got: shot(f"13-day-{len(got)}")
                got[a[2]] = b[2]
            if a[1] == b[1] == "row" and day(a[2]) != day(b[2]): wrong.append((a[2], b[2]))
        if nums and nums[0] == 1 and line[0][1] == "day": break
        swipe(.3, .7)
    shot("14-first-row"); log("처음 글까지 빠진 글 없이 이어진다", nums and nums[0] == 1 and not gaps, (nums, gaps))
    log("날짜가 바뀌는 곳마다 날짜 줄이 하나씩 있다", got == want and not wrong, dict(got=got, want=want, wrong=wrong))
    # 멈추지 않고 빠르게 올린다
    restart(); find("^받은 글: again$"); jumps = []
    for _ in range(14):
        swipe(.25, .8, 90, .5); nums = sorted(rows())
        if nums and nums != list(range(nums[0], nums[-1] + 1)): jumps.append(nums)
    log("빠르게 올려도 글이 빠지거나 섞이지 않는다", nums and not jumps and nums[0] < 60, (nums, jumps))
    bottom(); s = seen(); log("맨 아래로 돌아오면 최근 글이다", "받은 글: again" in s, s[-4:])


CARD = "^승인 필요, 위험도"
def approvals():
    api("POST", "/chat/messages", dict(text="!demo-approval 합성 메일 보내기")); find(CARD); time.sleep(1.5); found = nodes(); shot("20-approval")
    card, last, no, box_top = next((box(n) for n in found if re.search(CARD, n.get("content-desc") or "")), None), top(found, "!demo-approval"), next((box(n) for n in found if n.get("text") == "거절"), None), next((box(n)[1] for n in found if INPUT in label(n)), H)
    log("승인 카드가 최근 글 바로 아래에 있고 버튼까지 보인다", card and last and no and last < card[1] and no[3] <= box_top, dict(message=last, card=card, reject=no, input=box_top))
    api("POST", "/chat/messages", dict(text="카드가 있는 동안 온 글")); time.sleep(4); found = nodes(); shot("21-approval-new-message"); now = next((box(n) for n in found if n.get("text") == "거절"), None)
    log("카드가 있는 동안 글이 와도 버튼이 움직이지 않는다", now is not None and abs(now[1] - no[1]) <= 4, (no, now, seen(found)[-9:]))
    tap("^승인$"); time.sleep(3); s = seen(); shot("22-approved"); log("승인하면 카드가 사라지고 최근 글이 보인다", not any(re.search(CARD, x) for x in s) and "받은 글: 카드가 있는 동안 온 글" in s, s)
    for _ in range(4): swipe(.3, .7)
    time.sleep(1); before = rows(); api("POST", "/chat/messages", dict(text="읽는 동안 온 글")); time.sleep(4); ok, note = still(before, rows()); log("지난 글을 읽는 동안 글이 와도 자리가 그대로다", ok, note)
    api("POST", "/chat/messages", dict(text="!demo-approval 두 번째 합성 메일")); ok = find(CARD, 15) is not None; shot("23-approval-while-reading"); log("지난 글을 읽는 중에도 승인 카드가 보인다", ok, seen()[-6:])
    tap("^거절$"); time.sleep(3); found = nodes(); ok, note = still(before, rows(found)); shot("24-back-to-reading"); log("처리하면 읽던 자리로 돌아간다", ok, note)
    bottom()


def during_answer():
    i = schedule("아침 브리핑"); say("slow"); ok = find("1번째 문장", 20) is not None; shot("30-writing"); log("답이 나오는 중이다", ok, seen()[-5:])
    run_schedule(i); find("^아침 브리핑 결과가 나왔습니다", 15); found = nodes(); shot("31-schedule-during-answer")
    a, q, b = (top(found, x) for x in ("아침 브리핑 결과", "slow", "1번째 문장")); s = seen(found)
    log("예약 결과가 답 도중에 와도 질문, 예약 결과, 답 순서로 따로 보인다", None not in (a, q, b) and q < a < b, dict(question=q, result=a, answer=b, seen=s[-6:]))
    writing = [x for x in s if "번째 문장을 쓰고" in x]; log("쓰는 중인 답은 하나다", len(writing) == 1 and "다 썼습니다" not in writing[0], writing)
    ok = find("다 썼습니다", 60) is not None; time.sleep(1.5); found = nodes(); s = seen(found); shot("32-answer-done")
    log("답이 끝까지 이어진다", ok and len([x for x in s if "번째 문장을 쓰고" in x]) == 1 and s.count("아침 브리핑 결과가 나왔습니다.") == 1, s[-6:])
    server = server_texts(3); shown = [t for t in s if t in server]; log("서버에 저장된 순서와 같다", shown == server, (shown, server))
    restart(); find("다 썼습니다"); s = seen(); shot("33-after-reopen"); log("다시 열어도 같은 순서다", [t for t in s if t in server] == server, s[-6:])


def opened(title, name):
    text = f"{title} 결과가 나왔습니다."; ok = find("^" + re.escape(text) + "$", 25) is not None; time.sleep(1.5); found = nodes(); shot(name); return ok and text in seen(found), found
def notices():
    ids = {t: schedule(t) for t in ("점심 메뉴", "저녁 산책", "잠잘 시간")}
    home(); run_schedule(ids["점심 메뉴"]); log("앱을 닫아 둔 동안 예약 알림이 온다", wait_note("점심 메뉴"), posted()); newer("점심 메뉴")
    tap_note("점심 메뉴", "40-shade"); ok, found = opened("점심 메뉴", "41-opened-from-background"); log("알림을 누르면 70개 앞의 그 답이 보인다", ok, seen(found))
    before = {t: box(n)[1] for n in found for t in [n.get("text") or ""] if "뒤에 쌓인 글" in t}; api("POST", "/chat/messages", dict(text="알림을 보는 동안 온 글")); time.sleep(4); after = {t: box(n)[1] for n in nodes() for t in [n.get("text") or ""] if t in before}
    log("그 자리에서 새 글이 와도 움직이지 않는다", len(after) >= 3 and all(abs(after[t] - before[t]) <= 4 for t in after), sorted({after[t] - before[t] for t in after}))
    log("앱 화면을 닫았다", close_app()[1], close_app())
    run_schedule(ids["저녁 산책"]); log("화면을 닫은 뒤에도 알림이 온다", wait_note("저녁 산책"), posted()); newer("저녁 산책")
    tap_note("저녁 산책", "42-shade"); ok, found = opened("저녁 산책", "43-opened-cold"); log("닫힌 앱에서도 알림을 누르면 그 답이 보인다", ok, seen(found))
    for _ in range(6): swipe(.3, .7, 200, .5)
    run_schedule(ids["잠잘 시간"]); ok = wait_note("잠잘 시간"); log("앱을 보는 중에도 예약 알림이 온다", ok, posted()); s = seen(); log("지난 글을 읽는 중이면 끌어내리지 않는다", "잠잘 시간 결과가 나왔습니다." not in s, s[:5])
    tap_note("잠잘 시간", "44-shade"); ok, found = opened("잠잘 시간", "45-opened-in-app"); log("보던 중에 알림을 눌러도 그 답으로 간다", ok, seen(found)[-4:])
    home(); api("POST", "/chat/messages", dict(text="앱을 닫고 물은 것")); log("답변 알림이 온다", wait_note("답변이 왔어요"), posted()); tap_note("답변이 왔어요", "46-shade"); ok = find("^받은 글: 앱을 닫고 물은 것$", 20) is not None; shot("47-opened-answer"); log("답변 알림을 누르면 그 답이 보인다", ok, seen()[-4:])


def order(found, *starts): return [s for _, s in sorted((top(found, s), s) for s in starts if top(found, s) is not None)]
def fixes():
    now = D.datetime.now(D.timezone.utc); api("POST", "/_reset")
    api("POST", "/_seed", dict(items=[dict(role="user" if i % 2 else "assistant", text="hello" if i == 57 else f"지난 글 {i}", at=(now - D.timedelta(minutes=5 * (70 - i))).isoformat()) for i in range(1, 61)]))
    # 응답을 30초 넘게 붙들면 앱이 포기하므로, 누를 자리를 미리 알아 두고 빨리 보낸다
    fresh(); launch(); field = center(find(f"^{INPUT}$")); sh("input", "tap", *map(str, field)); time.sleep(1.5); sh("input", "text", "hello"); time.sleep(1); button = center(find("^전송$")); restart(); find("^지난 글 60$"); sh("am", "force-stop", PKG)
    hold("latest"); hold("post"); launch(); began = time.time(); shot("60-first-loading"); s = seen(); log("6. 지난 대화를 읽는 동안 불러오는 중이라고 보인다", "지난 대화를 불러오는 중…" in s, s)
    # 처음 읽은 목록이 늦게 오고, 그 전에 보낸 같은 말의 접수 응답은 더 늦게 온다
    sh("input", "tap", *map(str, field)); time.sleep(1.5); sh("input", "text", "hello"); time.sleep(.8); sh("input", "tap", *map(str, button)); time.sleep(1); free("latest"); time.sleep(2); shot("61-same-words"); s = seen(); held = round(time.time() - began, 1); free("post")
    log("2. 예전에 같은 말을 했어도 방금 보낸 말풍선이 남는다", s.count("hello") == 2 and not any("확인하지 못했" in x or "불러오지 못" in x for x in s), (s.count("hello"), f"{held}초 붙듦", s[-9:]))
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4"); time.sleep(.8)
    find("^받은 글: hello$"); time.sleep(1); n = seen().count("hello"); log("2. 접수된 뒤에도 하나씩만 보인다", n == 2, (n, seen()[-9:]))
    # 앱으로 돌아오며 읽은 승인 목록이 늦게 온다
    home(); hold("approvals"); sh("am", "start", "-W", "-n", PKG + "/.MainActivity"); time.sleep(3); api("POST", "/chat/messages", dict(text="!demo-approval 돌아오자마자 온 승인")); ok = find(CARD, 15) is not None; free("approvals"); time.sleep(4); s = seen(); shot("62-approval-kept")
    log("1. 늦게 온 목록이 방금 온 승인 카드를 지우지 않는다", ok and any(re.search(CARD, x) for x in s), (ok, s[-9:]))
    for a in api("GET", "/approvals?status=pending")["items"]: api("POST", f"/approvals/{a['id']}/decision", dict(decision="reject"))
    time.sleep(2)
    # 답이 나오는 중에 다음 글을 보낸다
    say("slow-one"); find("1번째 문장", 20); say("next-one"); find("^받은 글: next-one$", 20); parts = ("slow-one", "next-one", "1번째 문장", "받은 글: next-one"); shot("63-next-while-answering"); writing = order(nodes(), *parts)
    find("다 썼습니다", 60); time.sleep(1.5); live = order(nodes(), *parts); shot("64-both-answered"); home(); launch(); swipe(.35, .5); again = order(nodes(), *parts); restart(); find("다 썼습니다"); reopened = order(nodes(), *parts); shot("65-order-after-reopen"); saved = [next(p for p in parts if t.startswith(p)) for t in server_texts(4)]
    log("3. 답 도중에 다음 글을 보내도 다시 읽을 때 순서가 같다", live == reopened == saved and len(live) == 4 and [p for p in live if p in again] == again and len(again) >= 2, dict(writing=writing, live=live, again=again, reopened=reopened, server=saved))
    # 끊긴 사이 70개가 쌓였고, 다시 연결되기 전에 글을 보낸다
    hold("ws"); open("cut", "w").close(); find("재연결|연결 중", 15); api("POST", "/_seed", dict(items=[dict(role="user" if i % 2 else "assistant", text=f"{i}번째 글. 끊긴 사이 쌓였습니다.") for i in range(201, 271)]))
    say("while-cut"); time.sleep(2); shot("66-sent-while-cut"); free("ws"); ok = find("^실시간 연결됨$", 60) is not None; time.sleep(3); got = set()
    for _ in range(30):
        found = nodes(); got |= set(rows(found))
        if any(re.match(r"(받은 글: next-one|지난 글)", x) for x in seen(found)): break
        swipe(.3, .7)
    miss = sorted(set(range(201, 271)) - got); shot("67-gap-filled"); log("5. 끊긴 사이 50개 넘게 쌓여도 못 본 글을 건너뛰지 않는다", ok and not miss, dict(missing=miss))
    # 앱이 답을 받아 둔 뒤 못 본 글이 쌓였을 때 그 답의 알림을 누른다
    restart(); i = schedule("약 먹기"); home(); run_schedule(i); wait_note("약 먹기"); newer("약 먹기"); tap_note("약 먹기", "68-shade"); ok, found = opened("약 먹기", "69-opened-far-answer"); log("7. 받아 둔 답 뒤로 70개가 쌓여도 알림을 누르면 그 답이 보인다", ok, seen(found)[:8])
    # 최근 50개가 모두 툴 기록이다
    api("POST", "/_seed", dict(items=[dict(role="tool", text=f"web_search: 결과 {i}") for i in range(60)])); restart(); time.sleep(3); s = seen(); shot("70-only-tool-records"); log("4. 최근 50개가 모두 툴 기록이어도 앞의 글이 보인다", EMPTY not in s and any("약 먹기 뒤에 쌓인 글" in x for x in s), s)
    api("POST", "/_reset")


def ime(): return "mInputShown=true" in sh("dumpsys", "input_method")
def type_text(text): click(find(f"^{INPUT}$")); time.sleep(1.5); sh("input", "text", text); time.sleep(1)
def hide_ime():
    if ime(): sh("input", "keyevent", "4"); time.sleep(1.2)
def card_in(found): return any(re.search(CARD, x) for x in seen(found))
def note_card(name, what):
    """승인 카드가 보일 때까지 보고, 안 보이면 목록 아래에 있는지도 확인한다."""
    ok = find(CARD, 12) is not None; time.sleep(3); found = nodes(); late = card_in(found); up = ime(); shot(name); buttons = [box(n) for n in found if n.get("text") in ("거절", "승인")]
    top_of_input = next((box(n)[1] for n in found if INPUT in label(n)), H); below = None
    if not late: swipe(.35, .15, 400); below = card_in(nodes()); shot(name + "-pulled")
    log(what, ok and late and len(buttons) == 2 and all(b[3] <= top_of_input for b in buttons), dict(first=ok, later=late, keyboard=up, buttons=buttons, input=top_of_input, found_below=below, seen=seen(found)[-7:]))
    for a in api("GET", "/approvals?status=pending")["items"]: api("POST", f"/approvals/{a['id']}/decision", dict(decision="reject"))
    time.sleep(2.5)
def ask(n): api("POST", "/chat/messages", dict(text=f"!demo-approval 승인 {n}"))
def seed_chat():
    api("POST", "/_reset"); now = D.datetime.now(D.timezone.utc)
    api("POST", "/_seed", dict(items=[dict(role="user" if i % 2 else "assistant", text=f"지난 글 {i}", at=(now - D.timedelta(minutes=5 * (70 - i))).isoformat()) for i in range(1, 61)]))
def keyboard():
    seed_chat(); fresh(); launch(); find("^지난 글 60$"); hide_ime(); bottom()
    ask("A"); note_card("80-down", "A. 키보드가 내려가 있을 때 온 승인 카드가 보인다")
    for k in (1, 2, 3): ask(f"A{k}"); note_card(f"80-again-{k}", f"A{k}. 상태 줄이 있을 때 이어서 온 승인 카드가 보인다")
    click(find(f"^{INPUT}$")); time.sleep(2); ask("B"); note_card("81-up", "B. 키보드가 올라와 있을 때 온 승인 카드가 보인다")
    for k in (1, 2, 3): ask(f"B{k}"); note_card(f"81-again-{k}", f"B{k}. 키보드가 올라와 있을 때 이어서 온 승인 카드가 보인다")
    hide_ime(); type_text("!demo-approval"); click(find("^전송$")); note_card("82-typed", "C. 글을 보내고 키보드를 그대로 두어도 승인 카드가 보인다")
    hide_ime(); bottom(); ask("D"); find(CARD, 12); time.sleep(1); shot("83-before-keyboard"); click(find(f"^{INPUT}$")); time.sleep(1); note_card("84-raised", "D. 승인 카드가 있을 때 키보드를 올려도 카드가 보인다")
    hide_ime(); click(find(f"^{INPUT}$")); time.sleep(1.5); home(); launch(); ask("E"); note_card("85-returned", "E. 키보드를 올린 채 나갔다 돌아온 뒤 온 승인 카드가 보인다")
    hide_ime(); click(find(f"^{INPUT}$")); time.sleep(1.5); home(); hold("approvals"); launch(); ask("F"); find(CARD, 12); shot("86-held"); free("approvals"); note_card("87-freed", "F. 돌아온 뒤 목록이 늦게 와도 승인 카드가 보인다")
    # 카드를 두고 지난 글을 읽는 사람은 키보드를 올려도 카드로 끌려가지 않는다
    hide_ime(); bottom(); ask("G"); find(CARD, 12); time.sleep(1)
    for _ in range(3): swipe(.3, .7)
    time.sleep(1); shot("88-reading"); before = nodes(); away = not card_in(before); click(find(f"^{INPUT}$")); time.sleep(3); after = nodes(); shot("88-reading-keyboard")
    a, b = ({n.get("text"): box(n)[1] for n in f if (n.get("text") or "").startswith("지난 글")} for f in (before, after)); same = [k for k in a if k in b]
    log("G. 지난 글을 읽는 중에 키보드를 올리면 읽던 자리가 그대로다", away and ime() and not card_in(after) and len(same) >= 2 and all(abs(a[k] - b[k]) <= 4 or a[k] <= box(before[0])[1] + 200 for k in same), dict(away=away, before=a, after=b))
    # 승인 두 개가 함께 있을 때도 보던 카드의 버튼이 남는다
    for x in api("GET", "/approvals?status=pending")["items"]: api("POST", f"/approvals/{x['id']}/decision", dict(decision="reject"))
    time.sleep(2); hide_ime(); bottom(); ask("H1"); find(CARD, 12); time.sleep(2); ask("H2"); time.sleep(4); shot("89-two"); first = next((label(n) for n in nodes() if (n.get("text") or "") in ("승인 H1", "승인 H2")), None); click(find(f"^{INPUT}$")); time.sleep(3); found = nodes(); shot("89-two-keyboard"); lim = next((box(n)[1] for n in found if INPUT in label(n)), H); ok = [box(n) for n in found if n.get("text") == "거절"]
    log("H. 승인이 둘일 때 키보드를 올려도 보던 카드의 버튼이 보인다", first in seen(found) and ok and ok[0][3] <= lim, dict(watching=first, reject=ok, input=lim, seen=seen(found)[-9:]))
    for x in api("GET", "/approvals?status=pending")["items"]: api("POST", f"/approvals/{x['id']}/decision", dict(decision="reject"))
    time.sleep(2); hide_ime(); bottom()
def taps():
    """알림을 여러 번 눌러 앱이 열리지 않는 일이 언제 나는지 본다."""
    launch(); time.sleep(12)
    for k, (kind, again, rest) in enumerate([("앱을 다시 켠 직후", True, 2), ("앱을 다시 켠 직후", True, 2), ("앱을 다시 켜고 오래 뒤", True, 25), ("앱을 다시 켜고 오래 뒤", True, 25), ("켜 두던 앱", False, 2), ("켜 두던 앱", False, 2), ("켜 두던 앱에서 오래 뒤", False, 25), ("켜 두던 앱에서 오래 뒤", False, 25)], 1):
        name = f"알림 {k}"; i = schedule(name)
        if again: restart()
        else: launch()
        home(); run_schedule(i); wait_note(name); newer(name); wait_note("알림을 기다리고 있습니다", 20); time.sleep(rest)
        groups = re.findall(r"groupKey=(\S*openpickle\S*)", sh("dumpsys", "notification", "--noredact")); tries, ok, found, where = 0, False, [], []
        adb("logcat", "-b", "events,system,main", "-c"); sh("cmd", "statusbar", "expand-notifications"); time.sleep(2.5); shot(f"90-shade-{k}")
        while tries < 3 and not nodes():
            n = find(f"^{name}$", 10, True)
            if n is None: break
            where.append(box(n)); tries += 1; click(n); time.sleep(2); shot(f"91-after-tap-{k}-{tries}")
        text = adb("logcat", "-d", "-b", "events,system,main").decode("utf8", "ignore"); open(f"{OUT}/tap-{k}.log", "w").write(text)
        sh("cmd", "statusbar", "collapse"); time.sleep(1); ok, found = opened(name, f"92-opened-{k}")
        log(f"7. {kind} 알림 {k} 을 누르면 70개 앞의 그 답이 보인다", ok and tries == 1, dict(tries=tries, ok=ok, where=where, app=bool(found), clicked=[l[l.index("notification_clicked"):][:110] for l in text.splitlines() if "notification_clicked" in l], groups=sorted(set(groups))))


def fingers():
    """알림이 막 떴을 때 사람이 하듯 배너를 누르거나, 위에서 쓸어내려 알림 창을 열고 누른다."""
    fresh(); launch(); time.sleep(12)
    for k in range(1, 9):
        name, banner = f"손 {k}", k % 2 == 1; i = schedule(name); launch(); home(); run_schedule(i); wait_note(name); newer(name, 10)
        adb("logcat", "-b", "events,system,main", "-c"); shot(f"95-banner-{k}")
        if banner: sh("input", "tap", str(W // 2), "270"); time.sleep(2)
        else:
            sh("input", "swipe", str(W // 2), "5", str(W // 2), str(int(H * .7)), "350"); time.sleep(1.5); shot(f"96-pulled-{k}"); n = find(f"^{name}$", 10, True)
            if n is not None: click(n)
            time.sleep(1)
        text = adb("logcat", "-d", "-b", "events,system,main").decode("utf8", "ignore"); open(f"{OUT}/finger-{k}.log", "w").write(text)
        ok = bool(nodes()) and top(nodes(), f"{name} 결과가 나왔습니다.") is not None; shot(f"97-opened-{k}")
        log(f"{'배너를' if banner else '쓸어내린 알림 창에서'} 누르면 그 답이 열린다 ({k})", ok, dict(app=bool(nodes()), clicked=[l[l.index("notification_clicked"):][:110] for l in text.splitlines() if "notification_clicked" in l]))
        sh("cmd", "statusbar", "collapse"); time.sleep(1)
        if not ok: launch()
    api("POST", "/_reset")


def looks():
    bottom(); sh("cmd", "uimode", "night", "yes"); time.sleep(4); shot("50-dark"); api("POST", "/chat/messages", dict(text="!demo-approval 어두운 화면 확인")); find(CARD); time.sleep(1); shot("51-dark-approval"); tap("^거절$"); time.sleep(1)
    restart(); 
    for _ in range(60):
        if find(r"^\d+월 \d+일 .요일$", 2): break
        swipe(.25, .75, 150, .6)
    shot("52-dark-day"); sh("cmd", "uimode", "night", "no"); sh("settings", "put", "system", "font_scale", "1.6"); time.sleep(4); restart(); shot("53-large"); sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(3)
    log("화면 모양을 찍었다", True)


W, H = map(int, re.findall(r"(\d+)x(\d+)", sh("wm", "size"))[-1])
sh("settings", "put", "system", "accelerometer_rotation", "0"); sh("cmd", "uimode", "night", "no")
parts = [globals()[n] for n in sys.argv[2:]] or (keyboard, taps, fixes, old_server, one_chat, history, approvals, during_answer, notices, looks)
if parts[0] is not old_server: target(8000)
for part in parts:
    print("==", part.__name__, flush=True)
    try: part()
    except Exception as e: log(f"{part.__name__} 가 멈췄다", False, repr(e))
    for name in ("ws", "post", "latest", "older", "approvals"): free(name)
bad = [r["check"] for r in R if not r["ok"]]
print(f"TOTAL {len(R)} FAIL {len(bad)} {bad}", flush=True)
