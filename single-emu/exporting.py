"""Scratch: 대화를 글과 JSON 으로 내보낸 파일을 열어 서버의 글과 견주고, 규칙과 대화 화면을 여러 모양으로 찍는다."""
from lib import *
from sheets import button, sheet, to_chat
from waits import has
LINK = "https://www.letskorail.com/ebizprd/prdMain.do?from=seoul&to=busan"
TALK = [("user", "2026-12-26T00:05:00+00:00", "내일 서울에서 부산 가는 기차 알아봐 줘"), ("tool", "2026-12-26T00:05:30+00:00", "web_search: 툴 결과 원문"),
    ("assistant", "2026-12-26T00:06:00+00:00", f"**KTX 101**이 가장 빠릅니다.\n\n- 08:00 출발, 10:38 도착\n- 요금 59,800원\n\n[코레일 예매]({LINK})에서 볼 수 있습니다."),
    ("user", "2026-12-27T05:20:00+00:00", "고마워. 돌아오는 표도 봐 줘"), ("assistant", "2026-12-27T05:21:00+00:00", "저녁 7시 표가 남아 있습니다.")]
WANT = ["──── 2026년 12월 26일 토요일 ────", "나 · 오전 9:05", TALK[0][2], "오픈 피클 · 오전 9:06", "KTX 101이 가장 빠릅니다.", "• 08:00 출발, 10:38 도착", f"코레일 예매 ({LINK})에서 볼 수 있습니다.",
    "──── 2026년 12월 27일 일요일 ────", "나 · 오후 2:20", TALK[3][2], "오픈 피클 · 오후 2:21", TALK[4][2]]
RULES = [("답 끝에 한 줄 요약을 붙인다", True, "앞으로 답 끝에 한 줄로 요약해 줘"), ("날씨를 알려 줄 때는 미세먼지와 우산이 필요한지도 함께 알려 준다", True, "날씨 알려 줄 때는 미세먼지랑 우산도 같이 말해 줘"),
    ("병원이나 가게를 찾아 줄 때는 지금 문을 열었는지, 점심시간이 언제인지, 주차가 되는지를 먼저 확인하고 걸어서 갈 수 있는 곳부터 알려 준다", True, "병원 찾을 때 이렇게 해 줘"), ("아침에는 존댓말로 짧게 답한다", False, "")]


def saved(): return [x for x in sh("ls", "/sdcard/Download").splitlines() if "대화-" in x]
def read(name): return adb("exec-out", "cat", f"/sdcard/Download/{name}").decode("utf8", "replace")
def save():
    """저장할 곳을 고르는 화면에서 그대로 저장한다. 그 화면의 글과 새 파일을 준다."""
    had = saved(); tap("^파일로 저장$"); n = find("^SAVE$", 20, True); time.sleep(1); picked = seen(nodes(True)); shot(f"x-picker-{len(had)}"); n is not None and click(n)
    ok = find("파일로 저장했습니다", 15) is not None; return ok, picked, [x for x in saved() if x not in had]
def seeded():
    api("POST", "/_reset"); api("POST", "/_seed", dict(items=[dict(role=r, at=at, text=t) for r, at, t in TALK])); api("POST", "/_photo")
    fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(4)


def exporting():
    sh("rm", "-f", "/sdcard/Download/*대화-*"); seeded(); want = api("GET", "/conversations/conv_main/export"); people = [m for m in want["messages"] if m["role"] in ("user", "assistant")]
    sheet("대화"); s = seen(); shot("x01-sheet"); picked = [n for n in nodes() if label(n) in ("글 (.txt)", "JSON")]; log("내보내기: 처음에는 글(.txt)이 골라져 있다", has(s, "말한 사람을 적은 글입니다") and not has(s, "다른 프로그램에 넣을 때"), (s, [(label(n), n.get("checked"), n.get("selected")) for n in picked]))
    ok, picker, got = save(); s = seen(); shot("x02-saved"); body = read(got[0]) if got else ""; open(f"{OUT}/saved.txt", "w").write(body); log("내보내기: 저장할 때 파일 이름이 .txt 이고 그 파일이 생긴다", ok and has(picker, ".txt") and len(got) == 1 and got[0].endswith(".txt"), (got, picker[:12], s[-4:]))
    at = [body.find(w) for w in WANT]; log("내보내기: 날짜, 시각, 말한 사람, 글이 온 차례대로 있다", -1 not in at and at == sorted(at), dict(zip(WANT, at)))
    log("내보내기: 표시와 툴 기록은 없고 링크 주소는 모두 있다", "**" not in body and "](" not in body and "툴 결과 원문" not in body and LINK in body, body[:700]); log("내보내기: 글의 수가 맞고 사진은 이름만 있다", f"글 {len(people)}개." in body and re.search(r"\[사진[^\]]*\] 영수증\.jpg", body) is not None, (len(people), body[-160:]))
    kept = sh("run-as", PKG, "find", "cache", "-name", "*대화-*").split(); log("내보내기: 저장한 뒤 앱 안에는 남기지 않는다", kept == [], kept)
    # 폰에서 그 파일을 눌러 연다
    sh("am", "start", "-a", "android.intent.action.VIEW_DOWNLOADS"); time.sleep(5); n = find("대화-.*\\.txt", 15, True); shot("x03-files"); n is not None and click(n); time.sleep(4); v = find("^HTML Viewer$", 8, True); v is not None and click(v); o = find("^Just once$", 4, True); o is not None and click(o); time.sleep(5); s = seen(nodes(True)); shot("x04-opened"); top = sh("dumpsys", "activity", "activities"); log("내보내기: 폰의 파일 앱에서 누르면 글이 그대로 읽힌다", n is not None and re.search(r"ResumedActivity[:=].*HTMLViewer", top) is not None and any("대화-" in x for x in s) and (has(s, "나 · 오전 9:05") and has(s, "내일 서울에서 부산") or inked() > 6000), (s[:14], inked()))
    for _ in range(3): sh("input", "keyevent", "4"); time.sleep(1)
    launch(); time.sleep(2); "글 (.txt)" in seen() or sheet("대화")
    # 다른 앱으로 보내기
    tap("^다른 앱으로 보내기$"); time.sleep(6); s = seen(nodes(True)); shot("x05-share"); log("내보내기: 다른 앱으로 보낼 때도 .txt 이다", has(s, ".txt"), s[:16]); sh("input", "keyevent", "4"); time.sleep(2); "글 (.txt)" in seen() or sheet("대화")
    # JSON
    tap("^JSON$"); time.sleep(1); s = seen(); shot("x06-json"); log("내보내기: JSON 을 고르면 무엇인지 알려 준다", has(s, "다른 프로그램에 넣을 때") and not has(s, "말한 사람을 적은 글입니다"), s); ok, picker, got = save()
    try: data = json.loads(read(got[0]))
    except Exception as e: data = repr(e)
    log("내보내기: JSON 은 서버가 준 그대로다", ok and got and got[0].endswith(".json") and isinstance(data, dict) and data["messages"] == want["messages"], (got, str(data)[:300]))
    # 서버에 닿지 않으면 파일을 만들지 않는다
    had = saved(); target(1); time.sleep(1); tap("^파일로 저장$"); ok = find("대화를 받지 못했습니다", 40) is not None; s = seen(); log("내보내기: 서버에 닿지 않으면 까닭을 알리고 파일을 만들지 않는다", ok and saved() == had and find("^SAVE$", 1, True) is None, s[-5:]); target(8000); to_chat()


def inked():
    """HTML Viewer 의 글은 화면 글로 나오지 않는다. 제목 아래에 그려진 어두운 점을 센다(빈 화면이면 0에 가깝다). 글은 x04-opened 사진으로 본다."""
    raw = adb("exec-out", "screencap"); w, h = int.from_bytes(raw[:4], "little"), int.from_bytes(raw[4:8], "little"); body = raw[len(raw) - w * h * 4:]
    return sum(1 for y in range(int(h * .13), int(h * .8), 2) for x in range(0, w, 2) if body[(y * w + x) * 4] < 110)


def looks():
    for name, dark, font in (("light", "no", "1.0"), ("dark", "yes", "1.0"), ("large", "no", "1.5"), ("huge", "no", "2.0")):
        seeded(); sh("cmd", "uimode", "night", dark); sh("settings", "put", "system", "font_scale", font); time.sleep(3); restart(); find("^실시간 연결됨$", 30); [api("DELETE", "/rules/" + r["id"]) for r in api("GET", "/rules")["items"]]
        api("POST", "/_rules_said", dict(items=[dict(text=t, on=on, said=said) for t, on, said in RULES])); tap("^설정$"); find("^3개$", 15); time.sleep(1); s = seen(); shot(f"y-{name}-1-home"); log(f"{name}: 설정에 규칙 줄과 켜 둔 수가 보인다", "규칙" in s and "3개" in s, s)
        tap("^규칙$"); find("한 줄 요약", 15); time.sleep(1); s = seen(); shot(f"y-{name}-2-rules"); log(f"{name}: 규칙 목록에 켠 것과 끈 것이 보인다", RULES[0][0] in s and "켜짐" in s and "닫기" in s, s)
        tap(f"^{RULES[0][0]}$"); time.sleep(1.5); shot(f"y-{name}-3-edit")
        for _ in range(6):
            if "이 규칙 지우기" in seen(): break
            swipe(.6, .4, 300, .8)
        tap("^이 규칙 지우기$"); time.sleep(1.5); s = seen(); shot(f"y-{name}-4-confirm"); log(f"{name}: 지울지 묻는 말과 두 버튼이 보인다", has(s, "이 규칙을 지울까요?") and {"그만두기", "지우기"} <= set(s), s); button("그만두기"); tap("^취소$"); time.sleep(1); to_chat(); sheet("대화"); s = seen(); shot(f"y-{name}-5-chat"); log(f"{name}: 대화 화면에 두 가지 모양이 보인다", {"글 (.txt)", "JSON"} <= set(s), s); to_chat()
    sh("cmd", "uimode", "night", "no"); sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(3)
    # 규칙이 없던 때의 서버
    open("no-rules", "w").close(); restart(); find("^실시간 연결됨$", 30); tap("^설정$"); time.sleep(4); s = seen(); shot("y-old-server"); log("규칙이 없던 때의 서버면 규칙 줄이 없고 다른 줄은 그대로다", "규칙" not in s and {"기억", "볼트", "대화", "서버 연결"} <= set(s), s); os.remove("no-rules"); to_chat()
