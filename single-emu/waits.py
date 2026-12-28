"""Scratch: 승인 카드가 기다리는 시간(#183)과, 카드가 있을 때 답 알림이 답으로 가는지(#190)를 본다."""
from lib import *
CARD, OVER = "^승인 필요(, 위험도.*)?$", "시간이 지나 하지 않았습니다"
ITEM = "지난달 장보기 목록"


def has(s, words): return any(words in x for x in s)
def pending(): return sorted(api("GET", "/approvals?status=pending")["items"], key=lambda a: a["created_at"])
def settle_all(): [api("POST", f"/approvals/{a['id']}/decision", dict(decision="reject")) for a in pending()]; time.sleep(2.5)
def wait_pending(n=1, t=40):
    end = time.time() + t
    while time.time() < end:
        if len(pending()) == n: return pending()
        time.sleep(.5)
    return pending()
def iso(x): return D.datetime.fromisoformat(x)
def seconds(a): return round((iso(a["expires_at"]) - iso(a["created_at"])).total_seconds())
def clock(a):
    t, now = iso(a["expires_at"]).astimezone(KST), D.datetime.now(KST); return ("내일 " if t.date() == now.date() + D.timedelta(days=1) else "") + t.strftime("%H:%M") + " 만료"
def left(found=None): return [x for x in seen(found) if re.fullmatch(r".+ 남음", x)]
def ends(found=None): return [x for x in seen(found) if re.fullmatch(r"(내일 )?\d\d:\d\d 만료", x)]
def memories(): return [m["content"] for m in api("GET", "/memories")["items"]]
def remember():
    for m in api("GET", "/memories")["items"]: api("DELETE", "/memories/" + m["id"])
    m = api("POST", "/memories", dict(content=ITEM)); return f"forget|{m['id']}|{ITEM}"
def by_itself(title, prompt):
    """저절로 도는 예약 실행. '지금 실행'과 달리 카드가 12시간을 기다린다."""
    api("POST", "/schedules", dict(title=title, prompt=prompt, schedule_type="once", run_at=(D.datetime.now(D.timezone.utc) + D.timedelta(seconds=6)).isoformat()))
def past(n=60):
    api("POST", "/_reset"); now = D.datetime.now(D.timezone.utc)
    api("POST", "/_seed", dict(items=[dict(role="user" if i % 2 else "assistant", text=f"지난 글 {i}", at=(now - D.timedelta(minutes=5 * (n + 10 - i))).isoformat()) for i in range(1, n + 1)]))
def show_card():
    """카드가 화면 밖에 있으면 맨 아래로 내린다. 바로 보였는지를 준다. 뒤의 확인이 앞의 잘못에 막히지 않게 한다."""
    there = find(CARD, 12) is not None; there or bottom(); return there
def boot(n=60): past(n); fresh(); launch(); find(f"^지난 글 {n}$"); time.sleep(8)


def waits():
    print("서버의 기본값", api("POST", "/_wait", {}), flush=True); boot()
    # 채팅의 카드는 1시간
    api("POST", "/chat/messages", dict(text="!demo-approval 합성 메일 보내기")); a = wait_pending(); ok = find(CARD, 15) is not None; time.sleep(1.5); s = seen(); first = left(); shot("w01-chat-card")
    log("기다리는 시간: 채팅의 카드는 1시간이고 남은 시간과 끝나는 시각이 맞다", ok and seconds(a[0]) == 3600 and len(first) == 1 and re.fullmatch(r"5\d:\d\d 남음", first[0]) and ends() == [clock(a[0])], (seconds(a[0]), first, ends(), clock(a[0])))
    time.sleep(5); later = left(); log("기다리는 시간: 남은 시간이 줄어든다", len(later) == 1 and later[0] < first[0], (first, later))
    restart(); find(CARD, 20); time.sleep(2); again = left(); log("기다리는 시간: 앱을 껐다 켜도 카드와 남은 시간이 이어진다", len(again) == 1 and again[0] < later[0] and ends() == [clock(a[0])], (later, again, ends())); settle_all()
    # 저절로 돈 예약 실행의 카드는 12시간이고, 답은 기다리지 않고 온다
    order = remember(); by_itself("기억 정리", order); a = wait_pending(t=60); ok = find(CARD, 15) is not None; time.sleep(4); s = seen(); shot("w02-background-card")
    log("기다리는 시간: 예약 실행의 카드는 12시간이고 시간과 분으로 보인다", ok and len(a) == 1 and seconds(a[0]) == 43200 and len(left()) == 1 and re.fullmatch(r"11시간 5\d분 남음", left()[0]) and ends() == [clock(a[0])], ([seconds(x) for x in a], left(), ends(), a and clock(a[0]), s[-9:]))
    log("기다리는 시간: 카드가 남아 있어도 예약의 답은 이미 왔다", any(t.startswith("오늘 정리할 것은 하나입니다.") for t in server_texts(5)) and len(pending()) == 1, server_texts(5))
    api("POST", "/chat/messages", dict(text="카드를 두고 한 말")); time.sleep(5); s = seen(); log("기다리는 시간: 카드를 두고 말해도 답이 오고 카드가 남는다", "받은 글: 카드를 두고 한 말" in server_texts(5) and has(s, "승인 필요") and len(pending()) == 1, s[-9:])
    sh("cmd", "uimode", "night", "yes"); time.sleep(3); shot("w03-dark"); log("기다리는 시간: 어두운 화면으로 바꿔도 카드가 그대로 보인다", show_card(), seen()[:8]); shot("w03-dark-card"); sh("cmd", "uimode", "night", "no"); time.sleep(3); show_card(); sh("settings", "put", "system", "font_scale", "2.0"); time.sleep(4); show_card()
    for _ in range(3):
        if ends(): break
        swipe(.6, .4)
    found = nodes(); shot("w04-large"); l, e = (next((box(n) for n in found if re.fullmatch(p, n.get("text") or "")), None) for p in (r".+ 남음", r"(내일 )?\d\d:\d\d 만료"))
    log("기다리는 시간: 글자가 두 배여도 두 시각이 잘리지 않고 저마다 한 줄이다", l and e and max(l[2], e[2]) <= W and min(l[0], e[0]) >= 0 and (e[3] - e[1]) < 1.6 * (l[3] - l[1]), dict(left=l, ends=e)); sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(3)
    # 앱을 나갔다가 늦게 승인한다. 카드에 적힌 일만 하고 결과가 온다
    show_card(); home(); time.sleep(20); launch(); log("기다리는 시간: 나갔다 돌아와도 카드가 그대로 보인다", show_card(), seen()[:8]); time.sleep(2); tap("^승인$"); time.sleep(5); s = seen(); shot("w05-approved-late"); log("기다리는 시간: 늦게 승인하면 그 일을 하고 결과를 대화에 남긴다", memories() == [] and has(s, "승인하신 일을 했습니다: 기억 삭제") and not has(s, "승인 필요"), (memories(), s[-6:]))
    # 카드 둘: 채팅 1시간, 예약 12시간
    order = remember(); by_itself("기억 정리 둘", order); wait_pending(1, 60); api("POST", "/chat/messages", dict(text="!demo-approval 합성 메일 보내기")); two = wait_pending(2); time.sleep(4); every, line = set(), set()
    for a, b in ((.4, .4), (.45, .7), (.45, .7), (.7, .3), (.7, .3), (.7, .3)):
        if a != b: swipe(a, b)
        found = nodes(); every |= set(left(found)); line |= set(ends(found))
    shot("w06-two-cards"); log("기다리는 시간: 카드가 둘이면 저마다 제 시간이 보인다", len(two) == 2 and {seconds(x) for x in two} == {3600, 43200} and {clock(x) for x in two} == line and any("시간" in x for x in every) and any(":" in x for x in every), (sorted(every), sorted(line), [clock(x) for x in two])); settle_all(); log("기다리는 시간: 거절하면 하지 않는다", memories() == [ITEM], memories())
    # 뒤에 있는 앱: 12시간 카드의 알림을 눌러 연다
    home(); by_itself("기억 정리 셋", remember()); wait_pending(1, 60); wait_note("승인이 필요해요"); tap_note("승인이 필요해요", "w07-shade"); ok = find(CARD, 20) is not None; time.sleep(2); s = seen(); shot("w08-opened"); log("기다리는 시간: 알림을 누르면 12시간 카드가 버튼까지 보인다", ok and {"승인", "거절"} <= set(s) and any("시간" in x for x in left()), s[-9:])
    home(); time.sleep(2); a = pending(); api("POST", f"/approvals/{a[0]['id']}/decision", dict(decision="approve")); ok = wait_note("승인하신 일을 했어요", 30); log("기다리는 시간: 다른 곳에서 승인하면 결과가 알림으로 온다", ok and memories() == [], (posted(), memories()))
    tap_note("승인하신 일을 했어요", "w09-shade"); ok = find("^승인하신 일을 했습니다: 기억 삭제", 20) is not None; shot("w10-done-opened"); log("기다리는 시간: 그 알림을 누르면 결과가 보인다", ok, seen()[-6:])
    # 시간이 지난 카드. 서버의 시간만 짧게 바꾼다
    api("POST", "/_wait", dict(chat=30, background=30)); order = remember(); api("POST", "/chat/messages", dict(text=order)); wait_pending(); ok = find(CARD, 15) is not None; short = left(); shot("w11-short"); end = time.time() + 45
    while time.time() < end and (pending() or card_in()): time.sleep(1)
    time.sleep(2); s = seen(); shot("w12-expired"); log("시간이 지난 카드: 보는 중에 지나면 카드가 사라지고 하지 않았다고 남는다", ok and any(re.fullmatch(r"00:\d\d 남음", x) for x in short) and not has(s, "승인 필요") and has(s, OVER) and memories() == [ITEM], (short, memories(), s[-6:]))
    home(); api("POST", "/chat/messages", dict(text=order)); came = wait_note("승인이 필요해요", 25); ok = wait_note("시간이 지나 하지 않았어요", 60); time.sleep(3); now = posted(); log("시간이 지난 카드: 앱을 닫아 둔 사이 지나면 승인 알림은 사라지고 하지 않았다는 알림이 온다", came and ok and "승인이 필요해요" not in now and memories() == [ITEM], (came, now))
    tap_note("시간이 지나 하지 않았어요", "w13-shade"); ok = find(OVER, 20) is not None; s = seen(); shot("w14-expired-opened"); log("시간이 지난 카드: 그 알림을 누르면 무엇을 하지 않았는지 보인다", ok and has(s, "기억 삭제") and not has(s, "승인 필요"), s[-6:])
    home(); by_itself("기억 정리 넷", order); wait_pending(1, 60); ok = wait_note("시간이 지나 하지 않았어요", 60); log("시간이 지난 카드: 예약 실행의 카드도 지나면 알린다", ok and memories() == [ITEM] and pending() == [], (posted(), memories()))
    api("POST", "/_wait", {}); settle_all(); api("POST", "/_reset")
def card_in(): return any(re.search(CARD, x) for x in seen())


def restarts():
    """승인 카드가 있을 때 앱을 되풀이해 껐다 켠다. 글과 승인 목록 가운데 하나를 늦춰 어느 순서에서 카드가 화면 밖에 남는지 가른다."""
    counts = {}
    def where():
        """카드가 버튼까지 보이는지와 화면 맨 위의 글."""
        time.sleep(5); s = seen(); return has(s, "승인 필요") and {"거절", "승인"} <= set(s), next((x for x in s if re.match(r"지난 글 \d", x)), "")
    def note(what, k):
        ok, first = where(); counts.setdefault(what, []).append("보임" if ok else f"안 보임({first}부터)")
        if not ok: shot(f"r-{what.split()[0]}-{k}")
    boot(); api("POST", "/chat/messages", dict(text="!demo-approval 합성 메일 보내기")); wait_pending(); find(CARD, 15); time.sleep(3); log("껐다 켜기: (전제) 카드가 버튼까지 보인다", where()[0], seen()[-8:])
    for k in range(10): restart(); note("그대로", k)
    for late, what in (("latest", "글이 3초 늦게 올 때"), ("approvals", "승인 목록이 3초 늦게 올 때")):
        for k in range(5): sh("am", "force-stop", PKG); hold(late); launch(); time.sleep(3); free(late); note(what, k)
    restart(); show_card(); time.sleep(2)
    for k in range(6): sh("cmd", "uimode", "night", "no" if k % 2 else "yes"); note("화면 밝기를 바꿀 때", k)
    sh("cmd", "uimode", "night", "no"); time.sleep(3); show_card()
    for k in range(5): home(); time.sleep(3); launch(); note("홈에 갔다 올 때", k)
    for what, got in counts.items(): log(f"껐다 켜기: {what} 카드가 버튼까지 보인다", all(x == "보임" for x in got), (f"{sum(x == '보임' for x in got)}/{len(got)}", got))
    settle_all(); api("POST", "/_reset")


def tap_now(title, name):
    sh("cmd", "statusbar", "expand-notifications"); time.sleep(2.5); shot(name); n = find(f"^{title}$", 20, True)
    if n is None: log(f"알림 창에 '{title}' 가 있다", False, seen(nodes(True)))
    else: click(n)
    time.sleep(1.5); sh("cmd", "statusbar", "collapse"); time.sleep(1)
def on_answer(title):
    """긴 답의 첫 줄이 화면에 있는지. 카드나 맨 아래로 갔으면 첫 줄은 위로 가려진다."""
    head = f"{title} 결과가 나왔습니다."; ok = find("^" + re.escape(head), 20) is not None; time.sleep(3); found = nodes(); n = next((n for n in found if (n.get("text") or "").startswith(head)), None)
    # 긴 답은 글 하나로 읽힌다. 위 끝이 제목 줄 바로 아래보다 위에 걸려 있으면 첫 줄이 가려진 것이다.
    bar = next((box(n)[3] for n in found if label(n) == "지난 글 찾기"), 0); return ok and n is not None and bar <= box(n)[1] < H * .5, dict(bar=bar, head=n is not None and box(n), card=any(re.search(CARD, x) for x in seen(found)), seen=seen(found)[:8])
def answers():
    """승인 카드가 기다리는 동안 온 긴 답. 답 알림을 누르면 카드가 아니라 답으로 간다."""
    demo = lambda k: api("POST", "/chat/messages", dict(text=f"!demo-approval 승인 {k}"))
    plans = [  # 이름, 떠나는 법, 카드가 먼저인지, 답 뒤에 쌓인 글, 승인 목록을 늦출지, 다른 답을 쓰는 중인지
        ("뒤에 있는 앱, 카드 다음에 온 답", home, True, 0, False, False), ("뒤에 있는 앱, 답 다음에 온 카드", home, False, 0, False, False), ("화면을 닫은 앱", close_app, True, 0, False, False),
        ("승인 목록이 늦게 온 때", home, True, 0, True, False), ("화면을 닫았고 승인 목록이 늦게 온 때", close_app, False, 0, True, False), ("답 뒤로 70개가 쌓인 때", home, True, 70, False, False),
        ("다른 답을 쓰는 중", home, True, 0, False, True), ("카드를 보고 있는 앱", None, True, 0, False, False)]
    for k, (what, leave, first, after, late, writing) in enumerate(plans, 1):
        title = f"긴 소식 {k}"; i = schedule(title); boot(); leave() if leave else None
        if first: demo(k); wait_pending(); time.sleep(3)
        run_schedule(i); got = wait_note(title)
        if not first: demo(k); wait_pending()
        if after: newer(title, after)
        wait_note("알림을 기다리고 있습니다", 20); time.sleep(20); log(f"N{k}. (전제) 카드 하나가 기다리고 답 알림이 있다", got and len(pending()) == 1, (posted(), len(pending())))
        if writing: api("POST", "/chat/messages", dict(text="slow")); time.sleep(4)
        if late: hold("approvals")
        tap_now(title, f"n{k}-shade")
        if late: time.sleep(4); free("approvals")
        ok, note = on_answer(title); shot(f"n{k}-opened"); log(f"N{k}. {what}: 답 알림을 누르면 답의 첫 줄이 보인다", ok, note)
        if writing: time.sleep(8); ok, note = on_answer(title); log(f"N{k}. {what}: 답이 더 나오는 동안에도 그 자리에 있다", ok, note); find("다 썼습니다", 60)
        bottom(); s = seen(); log(f"N{k}. {what}: 맨 아래로 내려가면 카드가 그대로 있다", has(s, "승인 필요") and {"승인", "거절"} <= set(s), s[-6:]); settle_all()
    # 승인 알림은 전처럼 카드로 간다
    title = "긴 소식 9"; i = schedule(title); boot(); home(); demo(9); wait_pending(); run_schedule(i); wait_note(title); wait_note("알림을 기다리고 있습니다", 20); time.sleep(20); tap_now("승인이 필요해요", "n9-shade"); ok = find(CARD, 20) is not None; time.sleep(3); s = seen(); shot("n9-opened"); log("N9. 긴 답이 함께 와도 승인 알림을 누르면 카드가 버튼까지 보인다", ok and {"승인", "거절"} <= set(s), s[-8:]); settle_all(); api("POST", "/_reset")
