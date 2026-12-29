"""Scratch: 기억, 볼트, 스케줄 시트를 처음부터 끝까지 쓴다. 넣은 값이 서버에 닿았는지도 함께 본다."""
from lib import *
from PIL import Image
SECRET = "synthetic-pw-7788"


def edits(): return [n for n in nodes() if n.get("class") == "android.widget.EditText"]
def hide_ime():
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4"); time.sleep(1.2)
def fill(i, text, clear=0):
    """보이는 i 번째 칸에 쓴다. clear 는 먼저 지울 글자 수다."""
    found = edits()
    if len(found) <= i: log(f"{i + 1}번째 입력칸이 있다", False, seen()); return
    click(found[i]); sh("input", "keyevent", "KEYCODE_MOVE_END")
    if clear: sh("input", "keyevent", *["67"] * clear)
    sh("input", "text", text.replace(" ", "%s")); time.sleep(1); hide_ime()
def button(text, described=None, t=15):
    """같은 글의 버튼이 여럿일 수 있다. described 는 설명으로 고르고, 없으면 맨 아래(되묻는 자리)의 것을 누른다."""
    end = time.time() + t
    while time.time() < end:
        found = [n for n in nodes() if ((n.get("content-desc") or "") == described if described else n.get("text") == text)]
        if found: click(max(found, key=lambda n: center(n)[1])); return True
        time.sleep(.4)
    log(f"'{described or text}' 버튼이 있다", False, seen()); return False
def sheet(name):
    """설정에서 연다. 안쪽 창의 닫기는 설정으로 돌아오므로, 설정이 보이면 톱니는 누르지 않는다."""
    if SETTINGS not in seen(): tap("^설정$"); time.sleep(1.5)
    # 글자를 두 배로 키우면 아래 줄은 내려야 보인다.
    for _ in range(4):
        if find(f"^{name}$", 3) is not None: break
        swipe(.7, .45)
    tap(f"^{name}$"); time.sleep(3)
def to_chat():
    """안쪽 창이든 설정이든 닫기를 눌러 채팅까지 나온다."""
    for _ in range(3):
        if INPUT in seen(): return True
        tap("^닫기$", 5); time.sleep(1.5)
    return INPUT in seen()
def recover(what):
    """시트가 사라져 화면이 읽히지 않으면 실패로 남기고, 뒤로 가기로 풀리는지 보고, 앱을 다시 켜 다음 확인을 잇는다."""
    if nodes(): return
    sh("input", "keyevent", "4"); time.sleep(2); back = bool(nodes()); log(f"{what} 뒤에 시트가 남아 있다", False, dict(뒤로_누르면_풀림=back)); restart()
def has(s, words): return any(words in x for x in s)
def black(name):
    """우리 앱의 보이는 창이 캡처를 막았는지 창 정보로 보고, 실제로 찍힌 사진도 남긴다."""
    im = Image.open(shot(name)).convert("L"); w, h = im.size; part = im.crop((w // 8, h // 5, w * 7 // 8, h * 9 // 10)); ours = [x for x in sh("dumpsys", "window", "windows").split("  Window #") if PKG in x.split("\n")[0] and "isOnScreen=true" in x]
    marked = [bool(re.search(r"fl=[^\n]*\bSECURE\b", x)) for x in ours]; return any(marked), dict(secure=marked, brightness=part.getextrema())


def connection():
    """서버 연결 창에서 주소를 고치고 저장을 손가락으로 누른다."""
    stored = lambda: re.search(r'name="runtime_url">([^<]*)', sh("run-as", PKG, "cat", "shared_prefs/connection.xml"))[1]
    fresh(); launch(); find("^실시간 연결됨$", 30); sheet("서버 연결"); before = stored(); fill(0, "http://127.0.0.1:8001", clear=len(before)); s = seen(); shot("s01-settings"); log("서버 연결: 새 주소를 쓸 수 있다", has(s, "http://127.0.0.1:8001") and before == APP_URL, (before, s))
    tap("^저장$"); time.sleep(4); ok = find("^실시간 연결됨$", 30) is not None; s = seen(); shot("s02-saved"); log("서버 연결: 저장을 누르면 새 주소로 저장되고 이어진다", stored() == "http://127.0.0.1:8001" and ok and "서버 연결" not in s, (stored(), s))

def memory():
    saved = lambda: [m["content"] for m in api("GET", "/memories")["items"]]
    fresh(); launch(); sheet("기억"); s = seen(); shot("a01-memory-empty"); log("기억: 비어 있으면 없다고 보인다", has(s, "저장된 기억이 없습니다"), s); tap("^닫기$")
    for t in ("땅콩(Peanut) 알레르기가 있다", "매운 음식을 잘 못 먹는다", "사는 곳은 파주 운정이고 주로 자동차로 이동한다. 병원은 점심시간과 주차 되는지를 꼭 같이 확인해 준다."): api("POST", "/memories", dict(content=t))
    sheet("기억"); s = seen(); shot("a02-memory-list"); log("기억: 저장된 것이 모두 보인다", all(has(s, x) for x in ("땅콩", "매운", "파주")), s)
    fill(0, "peanut"); s = seen(); shot("a03-memory-found"); log("기억: 찾으면 맞는 것만 남는다", has(s, "땅콩") and not has(s, "매운"), s)
    fill(0, "zzz"); s = seen(); log("기억: 찾은 것이 없으면 없다고 한다", has(s, "찾은 기억이 없습니다"), s); tap("^닫기$"); sheet("기억")
    tap("^추가$"); before = saved(); tap("^저장$"); time.sleep(1.5); log("기억: 빈 기억은 저장되지 않는다", saved() == before and find("^기억 추가$", 3) is not None, seen())
    fill(0, "likes tea"); shot("a04-memory-typed"); tap("^저장$"); time.sleep(3); s = seen(); log("기억: 추가한 것이 서버와 목록에 있다", "likes tea" in saved() and has(s, "likes tea"), (saved(), s))
    tap("^likes tea$"); time.sleep(1); fill(0, " and coffee"); tap("^저장$"); time.sleep(3); s = seen(); log("기억: 고친 것이 저장된다", "likes tea and coffee" in saved() and "likes tea" not in saved() and has(s, "likes tea and coffee"), (saved(), s))
    tap("^likes tea and coffee$"); time.sleep(1); tap("^이 기억 지우기$"); time.sleep(1); shot("a05-memory-confirm"); log("기억: 지우기 전에 묻는다", "likes tea and coffee" in saved() and find("되돌릴 수 없습니다", 3) is not None, saved())
    button("그만두기"); log("기억: 그만두면 남는다", "likes tea and coffee" in saved(), saved()); tap("^이 기억 지우기$"); time.sleep(1); button("지우기"); time.sleep(3); s = seen(); shot("a06-memory-deleted"); log("기억: 지운 것이 사라진다", "likes tea and coffee" not in saved() and len(saved()) == 3 and not has(s, "likes tea"), (saved(), s))
    tap("매운 음식"); time.sleep(1); api("DELETE", "/memories/" + next(m["id"] for m in api("GET", "/memories")["items"] if "매운" in m["content"])); fill(0, "abc"); tap("^저장$"); time.sleep(3); s = seen(); log("기억: 다른 곳에서 지워진 것을 고치면 알려 준다", has(s, "이미 지워졌습니다"), s); hide_ime()
    fresh(); launch(); api("POST", "/memories", dict(content="다시 켜도 남는 기억")); sheet("기억"); s = seen(); log("기억: 앱을 새로 깔아도 서버의 기억이 보인다", has(s, "다시 켜도 남는 기억"), s); tap("^닫기$")


def vault():
    items = lambda: api("GET", "/vault/items")["items"]
    fresh(); launch(); sheet("볼트"); s = seen(); log("볼트: 비어 있으면 없다고 보인다", has(s, "저장한 항목이 없습니다"), s)
    ok, note = black("b01-vault-empty-black"); log("볼트: 화면이 캡처에 찍히지 않는다", ok, note)
    tap("^추가$"); find("^볼트 보안 입력$"); s = seen(); ok, note = black("b02-vault-input-black"); log("볼트: 입력 화면이 열리고 캡처에 찍히지 않는다", has(s, "localhost 서버의 볼트에만 저장합니다") and ok, (note, s))
    fill(0, "shop-main"); fill(1, "bad_host"); fill(2, "tester"); fill(3, SECRET); s = seen(); log("볼트: 쓴 비밀번호가 글로 보이지 않는다", not has(s, SECRET) and not has(s, "tester"), s)
    tap("^볼트에 저장$"); time.sleep(2.5); s = seen(); log("볼트: 잘못된 호스트는 저장하지 않고 알려 준다", has(s, "필수 항목과 허용 호스트를 확인") and items() == [], (s, items()))
    fill(1, "shop.example", clear=12); tap("^볼트에 저장$"); time.sleep(3); s = seen(); got = items(); log("볼트: 저장되고 값은 서버도 돌려주지 않는다", has(s, "볼트에 저장했습니다") and [(x["label"], x["kind"], x["domains"], sorted(x["fields"])) for x in got] == [("shop-main", "login", ["shop.example"], ["password", "username"])] and SECRET not in json.dumps(got), (s, got))
    tap("^닫기$"); time.sleep(2.5); s = seen(); log("볼트: 저장한 항목이 이름, 유형, 호스트, 날짜와 함께 보인다", all(has(s, x) for x in ("shop-main", "웹 로그인", "shop.example", "만든 날")) and not has(s, "확인할 수 없음") and not has(s, SECRET), s)
    api("POST", "/vault/items", dict(label="shop-main", kind="secret", domains=["pay.example"], fields=dict(value=SECRET + "-2"))); tap("^새로고침$"); time.sleep(3); s = seen(); log("볼트: 이름이 같은 항목 둘이 구별된다", has(s, "pay.example") and has(s, "비밀 키") and sum(x == "shop-main" for x in s) == 2, s)
    first = items()[0]["domains"][0]; button("지우기", "shop-main 지우기"); time.sleep(1.2); s = seen(); log("볼트: 지우기 전에 어떤 항목인지 묻는다", has(s, "'shop-main' 항목을 지울까요?") and has(s, "되돌릴 수 없습니다") and len(items()) == 2, (first, s))
    button("그만두기"); time.sleep(1); log("볼트: 그만두면 남는다", len(items()) == 2, items()); before = {x["id"]: x["domains"][0] for x in items()}
    button("지우기", "shop-main 지우기"); time.sleep(1.2); asked = [x for x in seen() if "example" in x]; button("지우기"); time.sleep(3); s = seen(); left = {x["id"] for x in items()}; gone = [h for i, h in before.items() if i not in left]
    log("볼트: 고른 항목만 지워진다", len(left) == 1 and len(gone) == 1 and has(s, "'shop-main' 항목을 지웠습니다") and not any(x == gone[0] for x in s), (gone, asked, s))
    button("지우기", "shop-main 지우기"); time.sleep(1.2); api("DELETE", "/vault/items/" + left.pop()); button("지우기"); time.sleep(3); s = seen(); log("볼트: 다른 곳에서 지운 항목이면 알려 준다", has(s, "이미 지워진 항목입니다") and has(s, "저장한 항목이 없습니다"), s)
    recover("볼트: 다른 곳에서 지운"); tap("^닫기$"); target(1); time.sleep(1); sheet("볼트"); time.sleep(3); s = seen(); log("볼트: 서버에 닿지 않으면 비었다고 하지 않는다", has(s, "볼트 목록을 확인하지 못했습니다") and not has(s, "저장한 항목이 없습니다"), s); target(8000); tap("^새로고침$"); [shot(f"b03-refresh-{i}") for i in range(3)]; time.sleep(3); recover("볼트: 다시 이어 새로고침한"); s = seen() or (sheet("볼트") or seen()); log("볼트: 다시 이어지면 새로고침으로 읽는다", has(s, "저장한 항목이 없습니다"), s); tap("^닫기$")


def schedules():
    items = lambda: {x["title"]: x for x in api("GET", "/schedules")["items"]}
    for x in items().values(): api("DELETE", "/schedules/" + x["id"])
    api("POST", "/_reset"); fresh(); launch(); sheet("스케줄"); s = seen(); shot("c01-schedule-empty"); log("스케줄: 비어 있으면 없다고 보인다", has(s, "등록된 스케줄이 없습니다"), s)
    tap("^추가$"); [shot(f"c01-add-{i}") for i in range(4)]
    if not nodes(): recover("스케줄: 추가를 누른"); sheet("스케줄"); tap("^추가$")
    find("^스케줄 추가$"); fill(0, "morning"); tap("^저장$"); time.sleep(1.5); s = seen(); log("스케줄: 할 일이 비면 저장하지 않고 알려 준다", items() == {} and has(s, "스케줄 추가"), s)
    fill(1, "tell weather"); tap("^매일$"); shot("c02-schedule-add"); tap("^저장$"); time.sleep(3); got = items(); s = seen(); shot("c03-schedule-list"); log("스케줄: 매일 스케줄을 만든다", got.get("morning", {}).get("schedule_type") == "daily" and got["morning"]["daily_time"] == "09:00" and got["morning"]["prompt"] == "tell weather" and got["morning"]["enabled"] and has(s, "morning") and has(s, "켜짐") and has(s, "다음 실행"), (got.get("morning"), s))
    for kind, title in (("매주", "weekly"), ("매월", "monthly"), ("간격", "every")):
        tap("^추가$"); find("^스케줄 추가$"); fill(0, title); fill(1, "tell " + title); tap(f"^{kind}$"); shot("c04-" + title); tap("^저장$"); time.sleep(2.5); x = items().get(title, {})
        log(f"스케줄: {kind} 스케줄을 만든다", dict(weekly=x.get("weekdays") == [0, 1, 2, 3, 4] and x.get("daily_time") == "09:00", monthly=x.get("month_day") == 1, every=x.get("interval_seconds") == 3600)[title], x)
    tap("^추가$"); find("^스케줄 추가$"); fill(0, "once"); fill(1, "tell once"); shot("c04-once"); tap("^저장$"); time.sleep(2.5); x = items().get("once", {}); log("스케줄: 한 번 스케줄은 내일 9시로 만들어진다", x.get("schedule_type") == "once" and D.datetime.fromisoformat(x["run_at"]).astimezone(KST).strftime("%H:%M") == "09:00", x)
    for t in ("weekly", "monthly", "every", "once"): api("DELETE", "/schedules/" + items()[t]["id"])
    tap("^새로고침$"); time.sleep(2.5); button("끄기", "morning 끄기"); time.sleep(2.5); s = seen(); shot("c05-schedule-off"); log("스케줄: 끄면 서버에서도 꺼지고 다음 실행이 사라진다", items()["morning"]["enabled"] is False and has(s, "꺼짐") and not has(s, "다음 실행"), (items()["morning"]["enabled"], s))
    button("켜기", "morning 켜기"); time.sleep(2.5); s = seen(); log("스케줄: 다시 켠다", items()["morning"]["enabled"] is True and has(s, "켜짐"), s)
    tap("^morning$"); find("^스케줄 고치기$"); fill(0, "-brief"); tap("^저장$"); time.sleep(2.5); s = seen(); log("스케줄: 이름을 고친다", list(items()) == ["morning-brief"] and has(s, "morning-brief"), (list(items()), s))
    tap("^morning-brief$"); find("^스케줄 고치기$"); swipe(.7, .4); tap("^지금 한 번 실행$"); time.sleep(2); s = seen(); shot("c06-schedule-running"); log("스케줄: 지금 실행하면 시작했다고 알린다", has(s, "실행을 시작했습니다"), s)
    ok = find("^완료", 25) is not None; s = seen(); shot("c07-schedule-done"); log("스케줄: 실행이 끝나면 목록에 완료로 바뀐다", ok and items()["morning-brief"]["last_status"] == "completed", (items()["morning-brief"]["last_status"], s))
    tap("^morning-brief$"); find("^스케줄 고치기$"); swipe(.7, .3); tap("^이 스케줄 지우기$"); time.sleep(1); s = seen(); shot("c08-schedule-confirm"); log("스케줄: 지우기 전에 묻는다", has(s, "이 스케줄을 지울까요?") and "morning-brief" in items(), s)
    button("그만두기"); time.sleep(1); log("스케줄: 그만두면 남는다", "morning-brief" in items(), list(items())); tap("^이 스케줄 지우기$"); time.sleep(1); button("지우기"); time.sleep(3); s = seen(); shot("c09-schedule-deleted"); log("스케줄: 지우면 서버와 목록에서 사라진다", items() == {} and has(s, "등록된 스케줄이 없습니다"), (items(), s))
    api("POST", "/schedules", dict(title="ghost", prompt="x", schedule_type="daily", daily_time="09:00")); tap("^새로고침$"); time.sleep(2.5); api("DELETE", "/schedules/" + items()["ghost"]["id"]); button("끄기", "ghost 끄기"); time.sleep(3); s = seen(); log("스케줄: 다른 곳에서 지운 것을 끄면 알려 준다", has(s, "이미 지워진 스케줄입니다") and has(s, "등록된 스케줄이 없습니다"), s)
    tap("^닫기$"); time.sleep(1.5); s = seen(); log("스케줄: 닫으면 설정이고 한 번 더 닫으면 채팅이다", SETTINGS in s and to_chat(), s); s = seen(); shot("c10-schedule-result-in-chat"); log("스케줄: 실행한 결과가 채팅에 있다", has(s, "받은 글: tell weather"), s)
