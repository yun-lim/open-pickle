"""답과 질문이 떨어졌을 때의 인용, 꾹 눌러 답장, 합쳐진 말. 가짜 서버(server.py)와 에뮬레이터 하나로 돈다."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../single-emu"))
from lib import *
PREPARING, ADDING = "답을 준비하고 있습니다", "하던 답에 더하기"
waiting = lambda s: [x for x in s if PREPARING in x or ADDING in x]


def ask(path, body=None):
    q = urllib.request.Request("http://127.0.0.1:8001" + path, data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(q, timeout=10) as r: return json.loads(r.read())
def ctl(**b): return ask("/_ctl", b)
def got(): return ask("/_log")["got"]
def windows():
    """떠 있는 메뉴까지 모든 창의 노드."""
    for _ in range(5):
        sh("rm", "-f", "/sdcard/w.xml"); sh("uiautomator", "dump", "--windows", "/sdcard/w.xml"); x = adb("exec-out", "cat", "/sdcard/w.xml")
        if x.startswith(b"<?xml"): return list(E.fromstring(x).iter("node"))
        time.sleep(.6)
    return []
def seen(found=None):
    """글과 화면 읽기 프로그램용 설명을 모두 준다. 인용은 글과 설명이 다르다."""
    return [x for n in (nodes() if found is None else found) for x in dict.fromkeys((n.get("text"), n.get("content-desc"))) if x]
def asked(text, t=8):
    """인용이 아니라 말풍선인 글."""
    end = time.time() + t
    while time.time() < end:
        n = next((n for n in nodes() if n.get("text") == text and not n.get("content-desc")), None)
        if n is not None: return n
        time.sleep(.4)
def at(found, text): return next((n for n in found if text in (n.get("text") or "") or text in (n.get("content-desc") or "")), None)
def hold(n, x=None):
    a, b, c, d = box(n); x = x or a + 60; y = b + min(40, (d - b) // 2); sh("input", "swipe", str(x), str(y), str(x), str(y), "900"); time.sleep(1.5)
def choose(title):
    """꾹 눌러 뜬 메뉴에서 고른다."""
    w = windows(); n = next((n for n in w if (n.get("text") or "") == title or (n.get("content-desc") or "") == title), None)
    if n is None: log(f"메뉴에 '{title}' 가 있다", False, [label(x) for x in w if label(x)][-12:]); return False
    click(n); return True
def menu(): return [t for n in windows() for t in [label(n)] if t in ("복사", "답장", "모두 선택", "Copy", "Select all")]
def restart_with(*messages):
    ids = ctl(clear=True, fail=0, add=list(messages)); restart(); find("^실시간 연결됨$", 30); time.sleep(1.5); return ids
U = lambda text, task, **m: dict(role="user", text=text, task=task, **m)
A = lambda text, task, **m: dict(role="assistant", text=text, task=task, **m)
FLIGHT, BILL = "토요일 제주 가는 비행기 찾아 줘", "지난달 전기요금 얼마였지?"
FARES = "토요일 제주행은 아침 비행기가 가장 쌉니다.\n\n- 07:10 김포 출발, 52,000원\n- 08:25 김포 출발, 61,000원"


def quoting():
    ids = restart_with(U(FLIGHT, "t1", ago=9), U(BILL, "t2", ago=8), A("지난달 전기요금은 48,200원입니다.", "t2", ago=7), A(FARES, "t1", ago=6), U("오후 비행기는 없어?", "t3", ago=5), A("오후에는 14:30 출발이 73,000원입니다.", "t3", ago=4))
    found = nodes(); s = seen(found); shot("01-quote"); marks = [x for x in s if x.startswith("인용: ")]
    log("인용: 질문과 떨어진 답에만 질문 한 줄이 있다", marks == [f"인용: {FLIGHT}"], marks)
    q, a = at(found, "인용: "), at(found, "토요일 제주행은"); log("인용: 그 답 바로 위에 있다", q is not None and a is not None and 0 <= box(a)[1] - box(q)[3] < 60, (box(q), box(a)))
    # 멀리 있는 질문으로 간다
    filler = [A(f"{i}번째 소식입니다. 화면을 채우려고 조금 길게 씁니다. 읽던 자리가 그대로인지도 봅니다.", f"j{i}", ago=60 - i) for i in range(30)]
    restart_with(U(FLIGHT, "t1", ago=70), *filler, A(FARES, "t1", ago=5)); log("인용: 처음에는 질문이 화면에 없다", at(nodes(), "인용: ") is not None and asked(FLIGHT, 1) is None, seen()[:3])
    tap(f"^인용: {FLIGHT}$"); time.sleep(2); before = asked(FLIGHT); shot("02-jumped"); log("인용: 누르면 그 질문으로 간다", before is not None, seen()[:5])
    ctl(answer=dict(task="new", text="그사이 온 소식입니다.")); time.sleep(2); after = asked(FLIGHT)
    log("인용: 간 뒤에 새 글이 와도 그 자리에 있다", before is not None and after is not None and box(before)[1] == box(after)[1], (before is not None and box(before), after is not None and box(after)))


def replying():
    ids = restart_with(U(FLIGHT, "t1", ago=9), A(FARES, "t1", ago=8), U(BILL, "t2", ago=7), A("지난달 전기요금은 48,200원입니다.", "t2", ago=6)); fares, bill = ids[1], ids[2]
    hold(find("토요일 제주행은")); m = menu(); shot("10-menu"); log("답장: 답을 꾹 누르면 복사와 답장이 함께 있다", "답장" in m and len(m) >= 2, m)
    choose("답장"); time.sleep(1.5); s = seen(); shot("11-replying"); typing = "mInputShown=true" in sh("dumpsys", "input_method")
    log("답장: 고르면 입력 칸 위에 그 글의 첫 줄과 취소가 있고 바로 쓸 수 있다", "답장할 글: 토요일 제주행은 아침 비행기가 가장 쌉니다." in s and "답장 취소" in s and typing, (typing, s))
    log("답장: 고른 글이 풀리고 메뉴가 닫힌다", "답장" not in menu(), menu())
    rotate = lambda side: (sh("settings", "put", "system", "user_rotation", side), time.sleep(3)); rotate("1"); kept = any("답장할 글" in x for x in seen()); rotate("0"); log("답장: 화면을 돌려도 남는다", kept and any("답장할 글" in x for x in seen()), seen()[-6:])
    say("0710"); time.sleep(1.5); s = seen(); shot("12-replied"); body = got()[-1]
    log("답장: 고른 글의 id 를 함께 보낸다", body.get("reply_to_message_id") == fares and body["text"] == "0710", body)
    log("답장: 보낸 말풍선 위에 인용이 있고 입력 칸 위의 줄은 없다", "인용: 토요일 제주행은 아침 비행기가 가장 쌉니다." in s and not any("답장할 글" in x for x in s), s)
    restart(); find("^실시간 연결됨$", 30); time.sleep(1.5); s = seen(); log("답장: 다시 열어도 인용이 있다", "인용: 토요일 제주행은 아침 비행기가 가장 쌉니다." in s, s)
    hold(asked(BILL)); choose("답장"); time.sleep(1); tap("^답장 취소$"); say("1100"); time.sleep(1); body = got()[-1]
    log("답장: 내 글에도 답장할 수 있고, 취소하면 그냥 보낸다", body["text"] == "1100" and "reply_to_message_id" not in body, body)
    # 거절된 뒤 다시 보내도 답장이다
    hold(find("전기요금은 48,200원")); choose("답장"); time.sleep(1); ctl(fail=1); say("1200"); time.sleep(1.5); shot("13-rejected"); tap("^재시도$"); time.sleep(1.5); a, b = got()[-2:]
    log("답장: 거절된 뒤 다시 보내도 같은 글에 답장한다", a.get("reply_to_message_id") == b.get("reply_to_message_id") == ids[3] and a["client_message_id"] == b["client_message_id"], (a, b))


def copying():
    restart_with(U(FLIGHT, "t1", ago=9), A("Flight 0710 leaves Gimpo", "t1", ago=8)); hold(find("Flight 0710")); shot("20-copy"); m = menu(); choose("복사" if "복사" in m else "Copy"); shot("20-copied"); time.sleep(9)  # 복사하면 뜨는 Android 의 미리보기가 입력 칸을 가린다
    tap(f"^{INPUT}$"); time.sleep(1); sh("input", "keyevent", "279"); time.sleep(1.5); s = seen(); shot("21-pasted")
    field = next((n.get("text") for n in nodes() if n.get("class") == "android.widget.EditText"), None); log("복사: 고른 낱말만 복사된다", field in ("Flight", "0710", "leaves"), field)


def files():
    photo, pdf, clip = "영수증.jpg", "계약서.pdf", "소개 영상.mp4"
    ids = restart_with(dict(role="user", text="", task="t1", ago=9, files=[photo]), A("영수증을 읽었습니다. 합계는 32,000원입니다.", "t1", ago=8), dict(role="user", text="", task="t2", ago=7, files=[pdf]), A("계약서를 읽었습니다.", "t2", ago=6), A("영상을 만들었습니다.", "t3", ago=5, files=[clip]))
    time.sleep(2); shot("25-files"); n = find(photo); log("사진: 받아서 보인다", n is not None and "받지 못했습니다" not in "".join(seen()), seen())
    click(n); s = seen(); shot("25-large"); log("사진: 누르면 크게 보인다", "대화로 돌아가기" in s and "사진첩에 저장" in s and not any("답장할 글" in x for x in s), s); sh("input", "keyevent", "4"); time.sleep(1.5)
    for k, (name, at_id, line) in enumerate([(photo, 0, photo), (pdf, 2, pdf), (clip, 4, "영상을 만들었습니다.")]):
        hold(find(name)); time.sleep(1); s = seen(); shot(f"26-hold-{k}"); log(f"답장: 사진만 있는 글도 꾹 누르면 답장한다 ({name})", f"답장할 글: {line}" in s and "대화로 돌아가기" not in s, s)
        say(f"130{k}"); time.sleep(1); log(f"답장: 사진 글의 id 를 보낸다 ({name})", got()[-1].get("reply_to_message_id") == ids[at_id], got()[-1])
    ctl(files=False); ids = restart_with(dict(role="user", text="", task="t1", ago=9, files=[photo]), A("영수증을 읽었습니다.", "t1", ago=8)); n = find("사진을 받지 못했습니다"); hold(n); time.sleep(1); s = seen(); shot("27-hold-failed"); log("답장: 받지 못한 사진도 꾹 누르면 답장한다", f"답장할 글: {photo}" in s, s)
    ctl(files=True); sh("input", "keyevent", "4"); time.sleep(1); tap("사진을 받지 못했습니다"); time.sleep(2); s = seen(); shot("28-again"); log("사진: 받지 못한 사진을 누르면 다시 받는다", f"사진 {photo}" in s and not any("받지 못했습니다" in x for x in s), s)


def merging():
    restart_with(U("안녕", "t0", ago=9), A("안녕하세요.", "t0", ago=8)); say("2001"); time.sleep(1); one = "task_1"; ctl(task=dict(id=one, status="running")); say("2002"); time.sleep(1); two = "task_2"; ctl(task=dict(id=two, status="running"), tool=dict(task=two, name="add_to_answer", text=ADDING)); time.sleep(1); shot("29-two-waiting")
    before = seen(); second = next(m["id"] for m in ask("/_log")["msgs"] if m["text"] == "2002")
    ctl(set={second: dict(answered_by_task_id=one)}, merged=dict(task=two, message=second, by=one), task=dict(id=two, status="completed")); time.sleep(2.5); s = seen(); shot("30-merged")
    log("합쳐진 말: 조용히 끝나고, 하던 답은 계속 준비 중이다", len(waiting(before)) == 2 and len(waiting(s)) == 1 and PREPARING in waiting(s)[0] and not any("오류" in x or "못했" in x for x in s), (waiting(before), s[-8:]))
    ctl(write=dict(task=one, text="두 사람 표를 ")); time.sleep(1.5); w = seen(); ctl(answer=dict(task=one, text="두 사람 표를 찾았습니다."), task=dict(id=one, status="completed")); time.sleep(2); s = seen(); shot("31-merged-answer")
    log("합쳐진 말: 합쳐진 답에는 인용이 없다", "두 사람 표를 찾았습니다." in s and not any("인용: " in x for x in w + s) and not waiting(s), (w[-6:], s))
    # 합쳐지지 않은 두 질문
    say("2003"); time.sleep(1); say("2004"); time.sleep(1); ctl(write=dict(task="task_3", text="비가 ")); time.sleep(1.5); w = seen(); shot("32-live-quote"); ctl(answer=dict(task="task_3", text="비가 옵니다.")); time.sleep(1); ctl(answer=dict(task="task_4", text="다음 달입니다."), task=dict(id="task_4", status="completed")); time.sleep(2); s = seen(); shot("33-two-answers")
    log("두 질문: 쓰는 중에도 어느 질문의 답인지 보인다", "인용: 2003" in w, w); log("두 질문: 답마다 제 질문이 있다", "인용: 2003" in s and "인용: 2004" in s, s)
    say("2005"); time.sleep(1); say("2006"); time.sleep(1); ctl(task=dict(id="task_5", status="failed", error="시험 오류")); time.sleep(2); s = seen(); shot("34-failed"); log("두 질문: 끝내지 못한 답에도 어느 질문인지 보인다", "인용: 2005" in s and any("시험 오류" in x for x in s) and len(waiting(s)) == 1, s[-8:])


def reading():
    """제목, 표, 목록, 주소, 인용이 든 답. 서식 기호가 보이지 않고 표에서도 답장할 수 있는지, 모양은 사진으로 본다."""
    reply = "## 토요일 제주행\n\n**아침 비행기**가 가장 쌉니다.\n\n| 출발 | 항공사 | 요금 |\n|---|---|---|\n| 07:10 | 가상항공 | 52,000원 |\n| 08:25 | 시험항공 | 61,000원 |\n\n1. 표를 먼저 고릅니다.\n2. [예약 안내](https://example.com/book)를 엽니다.\n\n> 수하물 값은 따로 냅니다."
    ids = restart_with(U(FLIGHT, "t1", ago=9), A(reply, "t1", ago=8)); s = seen(); shot("45-reading"); every = "\n".join(s)
    log("읽기: 서식 기호가 보이지 않는다", not any(x in every for x in ("**", "|--", "## ", "](", "| 07")), s); log("읽기: 표의 칸이 모두 있다", all(x in every for x in ("출발", "가상항공", "52,000원", "시험항공", "61,000원")), s)
    hold(find("가상항공")); m = menu(); shot("46-table-menu"); log("읽기: 표를 꾹 눌러도 복사와 답장이 있다", "답장" in m and len(m) >= 2, m)
    choose("답장"); time.sleep(1.5); s = seen(); log("읽기: 표에서 고른 답장도 그 답에 한다", any(x.startswith("답장할 글: ") for x in s), s); say("1400"); time.sleep(1); log("읽기: 그 답의 id 를 보낸다", got()[-1].get("reply_to_message_id") == ids[1], got()[-1])
    sh("cmd", "uimode", "night", "yes"); time.sleep(2); shot("47-reading-dark"); sh("cmd", "uimode", "night", "no"); sh("settings", "put", "system", "font_scale", "1.6"); time.sleep(3); shot("48-reading-large"); sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(2)


def looks():
    restart_with(U(FLIGHT, "t1", ago=9), U(BILL, "t2", ago=8), A("지난달 전기요금은 48,200원입니다.", "t2", ago=7), a := A(FARES, "t1", ago=6)); m = ask("/_log")["msgs"][-1]["id"]; ctl(add=[U("07:10 걸로 예약해 줘", "t3", reply_to=m, ago=5)])
    restart(); find("^실시간 연결됨$", 30); time.sleep(1.5); shot("40-light"); hold(find("토요일 제주행은")); choose("답장"); time.sleep(1); sh("input", "keyevent", "4"); time.sleep(1); shot("41-light-replying")
    sh("cmd", "uimode", "night", "yes"); time.sleep(2); shot("42-dark"); sh("cmd", "uimode", "night", "no"); sh("settings", "put", "system", "font_scale", "1.6"); time.sleep(3); s = seen(); shot("43-large"); sh("settings", "put", "system", "font_scale", "1.0"); log("큰 글씨에서도 인용과 답장 줄이 있다", any("인용: " in x for x in s) and any("답장할 글" in x for x in s), s)


fresh(); sh("cmd", "locale", "set-app-locales", PKG, "--locales", "ko-KR"); launch()
for flow in [quoting, replying, copying, files, merging, reading, looks]:
    print("==", flow.__name__, flush=True)
    try: flow()
    except Exception as e: log(f"{flow.__name__} 가 멈췄다", False, repr(e))
bad = [r["check"] for r in R if not r["ok"]]; print(f"TOTAL {len(R)} FAIL {len(bad)} {bad}", flush=True)
