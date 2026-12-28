"""Scratch: 승인 알림을 누르면 그 카드가 보이는지, 알림을 누르면 설정·목록 창이 닫히는지. drive.py 의 도구를 쓴다."""
THREE = ("땅콩 알레르기가 있다", "매운 음식을 잘 못 먹는다", "사는 곳은 파주 운정이다")


def pending(): return sorted(api("GET", "/approvals?status=pending")["items"], key=lambda a: a["created_at"])
def settle(a): api("POST", f"/approvals/{a['id']}/decision", dict(decision="reject"))
def settle_all(): [settle(a) for a in pending()]; time.sleep(3)
def boot(): fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(8)
def ask(i):
    had = len(pending()); api("POST", "/chat/messages", dict(text=f"!demo-approval job {i}")); end = time.time() + 25
    while time.time() < end and len(pending()) <= had: time.sleep(.5)
    time.sleep(3)
def card(job):
    """그 승인의 이름과 승인 버튼이 모두 화면에 있는지."""
    found = nodes(); got = [(label(n), box(n)) for n in found]; name = [b for l, b in got if l == job]; yes = [b for l, b in got if l == "승인" and name and b[1] > name[0][1]]
    return bool(name and yes and yes[0][3] - yes[0][1] >= 50), dict(name=name, yes=yes, seen=seen(found)[:16])
def judge_card(name, job, shot_as, extra=None):
    ok, note = False, None; end = time.time() + 12
    while time.time() < end and not ok: ok, note = card(job); time.sleep(.5)
    shot(shot_as); log(f"[{API}] {name}", ok, dict(extra or {}, **(note or {}))); return ok
def tap_job(job, others):
    open_shade("cmd"); shot(f"shade-{job[-1]}"); r = expand([job, *others]) or row(job, 6)
    if r is None: open_shade("cmd"); r = expand([job, *others]) or row(job, 6)
    if r is None: return None
    clear_log(); press(r[1][0] + (r[1][2] - r[1][0]) * 65 // 100, (r[1][1] + r[1][3]) // 2, 80); time.sleep(2.5); return tapped()


def cards():
    for k in range(3):
        api("POST", "/_reset"); newer(f"s{k}", 6); boot(); at_top = any("요일" in x for x in seen()); home()
        for i in (1, 2, 3): ask(i)
        settle(pending()[0]); time.sleep(3); launch()
        judge_card(f"{k}: 짧은 채팅에서 떠난 사이 승인 셋이 오고 첫째가 끝난 뒤 열면 둘째 카드가 보인다", "job 2", f"cards-{k}-rest", dict(at_top=at_top)); settle_all(); leave()
    for k in range(3):
        api("POST", "/_reset"); newer(f"t{k}", 6); boot(); home()
        for i in (1, 2, 3): ask(i)
        time.sleep(8); c = tap_job("job 3", ["job 1", "job 2"]); judge_card(f"{k}: 셋 가운데 셋째 승인의 알림을 누르면 셋째 카드가 보인다", "job 3", f"cards-{k}-third", dict(clicked=c)); settle_all(); leave()
    # 카드를 보다가 떠난 사이 다른 승인이 온다
    api("POST", "/_reset"); newer("u", 6); boot(); ask(1); judge_card("보고 있는 채팅에 온 카드가 보인다", "job 1", "cards-front"); home()
    for i in (2, 3, 4): ask(i)
    time.sleep(8); c = tap_job("job 4", ["job 2", "job 3"]); judge_card("보던 카드가 남아 있어도 누른 알림의 카드가 보인다", "job 4", "cards-more", dict(clicked=c)); settle_all(); leave()


def edits(): return [n for n in nodes() if n.get("class") == "android.widget.EditText"]
def fill(i, text):
    found = edits()
    if len(found) <= i: log(f"{i + 1}번째 입력칸이 있다", False, seen()); return
    click(found[i]); sh("input", "keyevent", "KEYCODE_MOVE_END"); sh("input", "text", text.replace(" ", "%s")); time.sleep(1)
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4"); time.sleep(1.2)
def go(*names):
    tap("^서버 연결 설정$"); time.sleep(1.5)
    for n in names: tap(f"^{n}$"); time.sleep(2.5)


def sheets():
    api("POST", "/_reset"); [api("POST", "/memories", dict(content=t)) for t in THREE]; boot(); k = 0
    windows = [  # 이름, 여는 길, 창에만 있는 글, 쓰는 글(칸, 글), 닫는 버튼들
        ("설정", (), "정해 둔 때에 알아서 할 일", None, ()), ("서버 연결", ("서버 연결",), "서버의 OPEN_PICKLE_API_TOKEN 값", None, ()), ("스케줄", ("스케줄",), "스케줄", None, ()), ("기억", ("기억",), "기억", None, ()), ("Google 연결", ("Google 연결",), "Google 연결", None, ()),
        ("볼트", ("볼트",), "볼트", None, ()), ("대화", ("대화",), "대화 모두 지우기", None, ()), ("지울지 묻는 대화", ("대화", "대화 모두 지우기"), "그만두기", None, ()), ("쓰지 않은 기억 추가", ("기억", "추가"), "기억 추가", None, ()), ("쓰지 않은 볼트 입력", ("볼트", "추가"), "볼트 보안 입력", None, ()),
        ("쓰던 주소", ("서버 연결",), "서버 연결", (0, "xyz"), ("취소", "닫기")), ("쓰던 기억", ("기억", "추가"), "기억 추가", (0, "likes tea"), ("취소", "닫기", "닫기")), ("쓰던 스케줄", ("스케줄", "추가"), "스케줄 추가", (0, "morning"), ("취소", "닫기", "닫기")), ("쓰던 볼트 입력", ("볼트", "추가"), "볼트 보안 입력", (0, "shop-main"), ("닫기", "닫기", "닫기"))]
    for name, path, title, typed, close in windows:
        for away in ((True, False) if typed is None and not k % 3 else (bool(k % 2),)):
            k += 1; t = f"o{k}"; where = "뒤에 있는 앱" if away else "보고 있는 앱"; launch(); go(*path); fill(*typed) if typed else None; was = title in seen(); shot(f"over-{k:02d}-a-open"); home() if away else None
            app_note(t); time.sleep(9); c = tap_row(t, body_of(t)); time.sleep(1); s = seen(); shot(f"over-{k:02d}-b-tapped")
            if typed is None:
                ok = find("^" + re.escape(body_of(t)) + "$", 10) is not None; s = seen(); log(f"[{API}] {name}, {where}: 창이 닫히고 그 답이 보인다", was and ok and title not in s, dict(clicked=c, was=was, seen=s[:9]))
            else:
                held = title in s and any(typed[1] in x for x in s); log(f"[{API}] {name}, {where}: 창과 쓰던 글이 남는다", was and held, dict(clicked=c, was=was, seen=s[:12]))
                for b in close: tap(f"^{b}$"); time.sleep(2)
                ok = find("^" + re.escape(body_of(t)) + "$", 10) is not None; log(f"[{API}] {name}, {where}: 창을 닫으면 그 답이 보인다", ok, seen()[:9])
            for _ in range(3):
                if INPUT in seen(): break
                sh("input", "keyevent", "4"); time.sleep(1)
            leave()
    # 승인 알림도 창을 닫는다
    launch(); go("기억"); home(); ask(7); time.sleep(8); c = tap_job("job 7", ["-"]); s = seen(); judge_card("기억 창을 연 채 떠난 뒤 승인 알림을 누르면 카드가 보인다", "job 7", "over-approval", dict(clicked=c)); settle_all(); leave()


SHOP, PAGE = "https://shop.example:8444", "화면. 누른 자리가 그대로 눌립니다."
def handed():
    """넘겨받은 화면에서 글을 쓰던 중에 답 알림을 누른다."""
    api("POST", "/_reset"); boot(); api("POST", "/chat/messages", dict(text=f"넘겨줘 {SHOP}/login")); find("^직접 확인 필요$", 40); time.sleep(1); tap("^직접 하기$"); find(PAGE, 20); time.sleep(2.5); fill(0, "half"); s = seen(); before = [x for x in s if "•" in x or "half" in x]
    t = "h1"; app_note(t); time.sleep(9); c = tap_row(t, body_of(t)); time.sleep(1.5); s = seen(); after = [x for x in s if "•" in x or "half" in x]
    log(f"[{API}] 넘겨받은 화면: 알림을 눌러도 화면과 쓰던 글이 남는다", any(PAGE in x for x in s) and before == after and before != [], dict(clicked=c, before=before, after=after, seen=s[:12])); tap("^대화로 돌아가기$"); time.sleep(2)
    log(f"[{API}] 넘겨받은 화면: 닫으면 그 답이 보인다", find("^" + re.escape(body_of(t)) + "$", 10) is not None, seen()[:9]); shot("handed-back")


