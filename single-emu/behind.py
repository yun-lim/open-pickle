"""Scratch: 끊긴 사이 끝난 일의 알림, 직접 로그인으로 저절로 열리는 화면, 폰을 돌릴 때 남아야 하는 알림을 본다."""
from hands import *
from logins import ask as ask_login, clean, open_sheet, MYSELF, NEED
ASKED, CARD = "직접 확인해 주세요", "승인이 필요해요"


def pending(): return api("GET", "/approvals?status=pending")["items"]
def note_gone(title, t):
    end = time.time() + t
    while time.time() < end:
        if title not in posted(): return True
        time.sleep(1)
    return False
def tidy():
    for a in pending(): api("POST", f"/approvals/{a['id']}/decision", dict(decision="reject"))
    clean()
def boot(): tidy(); fresh(); launch(); find("^실시간 연결됨$", 30); wait_note("알림을 기다리고 있습니다", 20); time.sleep(8)
def turn(side): sh("settings", "put", "system", "user_rotation", str(side)); time.sleep(6)
def behind():
    for x in api("GET", "/schedules")["items"]: api("DELETE", "/schedules/" + x["id"])
    other = api("POST", "/schedules", dict(title="다른 확인", prompt=f"넘겨줘 {SHOP}/login", schedule_type="daily", daily_time="09:00"))["id"]
    for k in (1, 2):
        boot(); tap("^설정$"); time.sleep(2); run_schedule(other); wait_waiting(1, 60); api("POST", "/chat/messages", dict(text="!demo-approval 남아야 하는 일")); got = wait_note(ASKED, 40) and wait_note(CARD, 40); shot(f"u{k}-1-two"); log(f"끝난 일 {k}. (전제) 설정을 보는 동안 직접 확인과 승인 알림이 뜬다", got, posted())
        target(9); cut = wait_note("서버에 다시 연결하는 중입니다", 30)
        for h in waiting(): api("POST", f"/browser/handovers/{h['id']}/finish", dict(result="canceled"))
        time.sleep(5); now = posted(); log(f"끝난 일 {k}. (전제) 끊긴 사이 다른 기기에서 끝내도 폰은 모른다", cut and ASKED in now and CARD in now and waiting() == [], now)
        target(8000); back = wait_note("알림을 기다리고 있습니다", 90); gone = note_gone(ASKED, 20); time.sleep(3); now = posted(); s = seen(); shot(f"u{k}-2-back"); sh("cmd", "statusbar", "expand-notifications"); time.sleep(2.5); shot(f"u{k}-3-shade"); sh("cmd", "statusbar", "collapse"); time.sleep(1.5)
        log(f"끝난 일 {k}. 다시 연결되면 설정을 닫지 않아도 끝난 직접 확인의 알림만 없어진다", back and gone and CARD in now and len(pending()) == 1 and SETTINGS in s, dict(back=back, posted=now, seen=s[:4]))
    for k in range(1, 7):
        slow = k > 4; boot(); ask_login(); find(NEED, 40); open_sheet()
        if slow: hold("finish")
        tap(f"^{MYSELF}$"); time.sleep(3)
        if slow: free("finish")
        ok = find(PAGE, 20) is not None; s = seen(); shot(f"v{k}-direct"); log(f"직접 로그인 {k}. {'답이 이벤트보다 3초 늦어도' if slow else '누르면'} 넘겨받은 화면이 저절로 열린다", ok and len(waiting()) == 1, dict(page=ok, waiting=len(waiting()), seen=s[-6:]))
    for k in (1, 2):
        boot(); run_schedule(other); wait_waiting(1, 60); ok = open_page(); api("POST", "/chat/messages", dict(text="!demo-approval 아직 보지 못한 일")); got = wait_note(CARD, 40); shot(f"x{k}-1-page"); log(f"폰 돌리기 {k}. (전제) 넘겨받은 화면을 보는 동안 승인 알림이 뜬다", ok and got, posted())
        turn(1); page = find(PAGE, 20) is not None; now = posted(); shot(f"x{k}-2-turned"); log(f"폰 돌리기 {k}. 돌려도 보던 화면이 다시 열리고 승인 알림이 남는다", page and CARD in now, dict(page=page, posted=now))
        turn(0); page = find(PAGE, 20) is not None; tap("^대화로 돌아가기$"); time.sleep(3); s = seen(); now = posted(); log(f"폰 돌리기 {k}. 닫아서 채팅이 보이면 승인 알림이 없어진다", page and CARD not in now and INPUT in s and len(pending()) == 1, dict(posted=now, seen=s[-6:]))
    tidy(); api("DELETE", "/schedules/" + other)
