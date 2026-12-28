"""Scratch: 보고 있는 넘겨받은 화면의 알림이 뜨지 않는지, 다른 직접 확인의 알림을 눌러도 쓰던 글이 남는지 본다."""
from hands import *
from logins import ask as ask_login, clean, open_sheet, MYSELF, NEED
ASKED, NEXT = "직접 확인해 주세요", "이 화면을 닫으면 방금 누른 직접 확인이 열립니다."


def came(t):
    """t초 동안 직접 확인 알림이 한 번이라도 떴는지."""
    end, hit = time.time() + t, 0
    while time.time() < end: hit += ASKED in posted(); time.sleep(.3)
    return hit
def typed(): return next((n.get("text") or "" for n in edits()), None)
def behind():
    for x in api("GET", "/schedules")["items"]: api("DELETE", "/schedules/" + x["id"])
    other = api("POST", "/schedules", dict(title="다른 확인", prompt=f"넘겨줘 {SHOP}/login", schedule_type="daily", daily_time="09:00"))["id"]
    for k in (1, 2, 3):
        clean(); fresh(); launch(); find("^실시간 연결됨$", 30); wait_note("알림을 기다리고 있습니다", 20); time.sleep(8)
        ask_login(); find(NEED, 40); open_sheet(); tap(f"^{MYSELF}$"); hit = came(12); ok = find(PAGE, 20) is not None; shot(f"t{k}-1-opened"); log(f"{k}. 직접 로그인으로 저절로 열려 보고 있는 화면의 알림은 뜨지 않는다", ok and len(waiting()) == 1 and hit == 0, dict(page=ok, waiting=len(waiting()), hit=hit))
        click(edits()[0]); time.sleep(1); sh("input", "text", "abc123"); time.sleep(1); hide_ime(); was = typed(); run_schedule(other); two = wait_waiting(2, 90); got = wait_note(ASKED, 40); shot(f"t{k}-2-typed"); log(f"{k}. 다른 직접 확인이 오면 알림이 뜬다", two and got and find(PAGE, 5) is not None, dict(waiting=len(waiting()), posted=posted()))
        tap_note(ASKED, f"t{k}-3-shade"); time.sleep(2); s = seen(); now = typed(); shot(f"t{k}-4-tapped"); log(f"{k}. 그 알림을 눌러도 쓰던 화면과 글이 남는다", len(was or "") == 6 and now == was, dict(was=was, now=now)); log(f"{k}. 닫으면 누른 것이 열린다고 알린다", NEXT in s, s[:6])
        tap("^대화로 돌아가기$"); time.sleep(3); ok = find(PAGE, 15) is not None; now = typed(); shot(f"t{k}-5-next"); log(f"{k}. 닫으면 누른 직접 확인이 빈 칸으로 열린다", ok and len(now or "") != 6 and len(waiting()) == 2, dict(page=ok, now=now)); tap("^대화로 돌아가기$"); time.sleep(2); s = seen(); log(f"{k}. 한 번 더 닫으면 채팅이다", INPUT in s and "직접 하기" in s, s[-8:])
    clean(); api("DELETE", "/schedules/" + other)
