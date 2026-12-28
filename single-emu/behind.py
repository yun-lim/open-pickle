"""Scratch: 사진이나 설정이 채팅을 덮고 있을 때 온 일을 폰 알림으로 알리는지 본다."""
from hands import *
ASKED, CARD = "직접 확인해 주세요", "승인이 필요해요"
def clear():
    for h in waiting(): api("POST", f"/browser/handovers/{h['id']}/finish", dict(result="canceled"))
    for a in api("GET", "/approvals?status=pending")["items"]: api("POST", f"/approvals/{a['id']}/decision", dict(decision="reject"))
    time.sleep(4)
def approve(): api("POST", "/chat/messages", dict(text="!demo-approval 합성 메일 보내기"))
def gone(title, t=10):
    end = time.time() + t
    while time.time() < end:
        if title not in posted(): return True
        time.sleep(.5)
    return False
def behind():
    api("POST", "/_reset"); api("POST", "/_photo"); fresh(); launch(); find("^실시간 연결됨$", 30); wait_note("알림을 기다리고 있습니다", 20); time.sleep(8)
    # 채팅을 보고 있을 때는 전처럼 알리지 않는다
    ask(); ok = find("^직접 확인 필요$", 40) is not None; time.sleep(6); log("채팅을 보고 있으면 직접 확인 카드만 보이고 알림은 없다", ok and ASKED not in posted(), posted()); clear()
    tap("영수증.jpg"); time.sleep(2); ask(); got = wait_note(ASKED, 40); time.sleep(1); s = seen(); shot("b1-photo"); log("사진을 크게 보는 동안: 직접 확인 알림이 뜨고 화면에도 줄이 있다", got and "직접 확인을 기다리는 일이 있습니다" in s and "사진첩에 저장" in s, (posted(), s))
    home(); time.sleep(3); log("사진을 크게 보는 동안: 홈으로 나가도 알림이 남아 있다", ASKED in posted(), posted())
    launch(); time.sleep(3); s = seen(); log("사진을 크게 보는 동안: 돌아와도 사진이 그대로이고 알림도 남아 있다", "사진첩에 저장" in s and ASKED in posted(), (posted(), s))
    tap("^직접 확인을 기다리는 일이 있습니다$"); time.sleep(2); s = seen(); shot("b2-card"); log("사진을 크게 보는 동안: 줄을 누르면 카드가 보이고 알림은 없어진다", "직접 하기" in s and "사진첩에 저장" not in s and gone(ASKED), (posted(), s)); clear()
    tap("영수증.jpg"); time.sleep(2); approve(); got = wait_note(CARD, 40); s = seen(); shot("b3-approval"); log("사진을 크게 보는 동안: 승인도 알림과 줄로 알린다", got and "승인을 기다리는 일이 있습니다" in s, (posted(), s))
    tap_note(CARD, "b4-shade"); s = seen(); shot("b5-approval-card"); log("사진을 크게 보는 동안: 승인 알림을 누르면 사진이 닫히고 카드가 버튼까지 보인다", "사진첩에 저장" not in s and {"거절", "승인"} <= set(s) and gone(CARD), (posted(), s)); clear()
    tap("^설정$"); time.sleep(2); ask(); got = wait_note(ASKED, 40); shot("b6-settings"); log("설정을 보는 동안: 직접 확인 알림이 뜬다", got, posted())
    tap("^닫기$"); time.sleep(2); s = seen(); log("설정을 닫으면 카드가 보이고 알림은 없어진다", "직접 하기" in s and gone(ASKED), (posted(), s)); clear()
    # 사진을 연 채 화면 밝기가 바뀌어 화면을 다시 만들어도 보지 않은 알림은 남는다
    tap("영수증.jpg"); time.sleep(2); ask(); wait_note(ASKED, 40); sh("cmd", "uimode", "night", "yes"); time.sleep(4); s = seen(); shot("b7-dark"); log("사진을 연 채 어두운 화면으로 바꿔도 알림이 남아 있다", "사진첩에 저장" in s and ASKED in posted(), (posted(), s)); sh("cmd", "uimode", "night", "no"); time.sleep(3); clear()
    api("POST", "/_reset")
