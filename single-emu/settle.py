"""Scratch: 승인받아 한 일이 됐는지 모르게 끝났을 때, 답 아래의 '됐음', '안 됐음' 과 말로 매듭짓는지 본다(#226)."""
from hands import SHOP, did
from lib import *
from plain import onto
from waits import CARD, boot, has, pending, settle_all, wait_pending
SAID = "이미 됐을 수 있어 다시 하지 않았습니다. 확인해 보고 됐는지 알려 주세요."
MAYBE, TOLD, UNTOLD = "앞의 것이 실제로는 됐을 수 있습니다", "됐다고 하셨습니다.", "안 됐다고 하셨습니다."
BODY = "내일 회의는 10시입니다"


def mails(**body): return api("POST", "/_mail", body)["sent"]
def told(who): return next((a["settled"] for a in api("GET", "/approvals?execution=unknown")["items"] if who in a["summary"]), "없음")
def under(who, s=None):
    """그 사람에게 보낸 답 바로 아래에 있는 것."""
    s = seen() if s is None else s; at = next((i for i, x in enumerate(s) if x.startswith(f"{who}에게 메일 보내기") and SAID in x), None)
    return None if at is None else s[at + 1:at + 3]
def lose(who):
    """메일이 가고 나서 답을 잃는다."""
    mails(clear=True, lose=1); api("POST", "/chat/messages", dict(text=f"보내줘|{who}|{BODY}")); wait_pending(); find(CARD, 15); time.sleep(1.5); n = onto("^승인$"); n is not None and click(n)
    ok = find("^됐음$", 30) is not None; time.sleep(1.5); return ok
def wait_told(who, want, t=15):
    end = time.time() + t
    while time.time() < end:
        if told(who) == want: return True
        time.sleep(.5)
    return False


def tap_twice(n, gap):
    """폰 안에서 두 번 누른다. click() 은 누른 뒤 1.2초를 쉬어 사람 손보다 느리다. 두 번 사이가 실제로 몇 초였는지 돌려준다."""
    x, y = center(n); t = sh(f"date +%s%N; input tap {x} {y}; sleep {gap}; date +%s%N; input tap {x} {y}; date +%s%N").split(); return round((int(t[1]) - int(t[0])) / 1e9, 2), int(t[0]) / 1e9
def card_after(first):
    """첫 누르기부터 서버가 새 카드를 만들 때까지의 초."""
    skew = float(sh("date +%s%N")) / 1e9 - time.time(); a = pending()
    return a and round(D.datetime.fromisoformat(a[0]["created_at"].replace("Z", "+00:00")).timestamp() - (first - skew), 2)
def twice():
    """'안 됐음'을 이어 두 번 누른다. 새 카드가 남고, 잠깐 뒤에는 그 카드의 단추가 눌린다(#253)."""
    boot()
    for who, gap in (("일과장", 0), ("이과장", .2), ("삼과장", .4), ("사과장", .6)):
        lose(who); n = find("^안 됐음$"); real, first = tap_twice(n, gap); time.sleep(4); a = pending(); s = seen(); took = card_after(first); no = next((box(m) for m in nodes() if m.get("text") == "거절"), None); shot(f"w{int(gap * 10)}-after")
        log(f"안 됐음을 {gap}초 두고 두 번: 새 카드가 그대로 남는다", len(a) == 1 and told(who) == "not_done" and "거절" in s, dict(real=real, card=took, first=center(n), reject=no, left=len(a)))
        n = onto("^거절$"); n is not None and click(n); time.sleep(2); log(f"안 됐음을 {gap}초 두고 두 번: 그 뒤 '거절'은 바로 눌린다", pending() == [] and len(mails()) == 1, (len(pending()), len(mails()))); settle_all()
    lose("오과장"); n = find("^안 됐음$"); real, first = tap_twice(n, 1.7); time.sleep(4); print("본 것: 1.7초 두고 누르면", dict(real=real, card=None if pending() == [] else card_after(first), left=len(pending())), flush=True); settle_all()
    # 새 카드의 '승인'은 0.7초 뒤에 눌린다
    lose("육과장"); tap("^안 됐음$"); wait_pending(1, 20); find(CARD, 15); time.sleep(1); n = onto("^승인$"); n is not None and click(n); time.sleep(4); log("새 카드의 '승인'도 잠깐 뒤에는 눌리고 한 번만 더 보낸다", len(mails()) == 2 and pending() == [], (len(mails()), len(pending()))); settle_all()


def unsure():
    boot(); ok = lose("김대리"); s = seen(); shot("u01-unsure"); log("됐는지 모를 때: 무슨 일인지와 '됐음', '안 됐음'이 답에 붙어 있다", ok and under("김대리", s) == ["됐음", "안 됐음"], s[-7:])
    log("됐는지 모를 때: [오류] 줄이 따로 없고 한 번만 보냈다", not has(s, "[오류]") and len(mails()) == 1 and pending() == [], (s[-7:], len(mails())))
    restart(); find("^됐음$", 25); time.sleep(2); s = seen(); log("됐는지 모를 때: 앱을 껐다 켜도 단추가 남는다", under("김대리", s) == ["됐음", "안 됐음"], s[-7:])
    tap("^됐음$"); ok = find("^" + re.escape(TOLD) + "$", 15) is not None; time.sleep(3); s = seen(); shot("u02-done"); log("됐음: 단추 자리에 그 말이 남고 다시 보내지 않는다", ok and "됐음" not in s and "안 됐음" not in s and told("김대리") == "done" and len(mails()) == 1 and pending() == [], (s[-6:], told("김대리"), len(mails())))
    restart(); ok = find("^" + re.escape(TOLD) + "$", 25) is not None; s = seen(); log("됐음: 다시 열어도 그대로다", ok and "됐음" not in s, s[-6:])
    # 안 됐음: 새 카드로 묻고, 승인해야 한 번 더 보낸다
    lose("박과장"); tap("^안 됐음$"); a = wait_pending(1, 20); ok = find(CARD, 15) is not None; time.sleep(2); s = seen(); shot("u03-asked-again"); before = len(mails())
    log("안 됐음: 같은 내용의 새 승인 카드가 뜬다", ok and len(a) == 1 and "박과장" in s and BODY in s and a[0]["arguments"] == dict(to="박과장", body=BODY), (a and a[0].get("card"), s[-14:]))
    lines = [x for x in s if x == MAYBE or x in ("박과장", BODY)]; log("안 됐음: 카드의 첫 줄이 앞의 것이 됐을 수 있다는 말이다", lines[:1] == [MAYBE], s[-14:])
    log("안 됐음: 승인하기 전에는 다시 보내지 않는다", before == 1 and told("박과장") == "not_done" and UNTOLD in s, (before, told("박과장"), s[-14:]))
    n = onto("^승인$"); n is not None and click(n); ok = find("^승인하신 일을 했습니다", 30) is not None; time.sleep(2); got = mails(); s = seen(); shot("u04-sent-again"); log("안 됐음: 승인하면 같은 내용으로 한 번만 더 보낸다", ok and got == [dict(to="박과장", body=BODY)] * 2 and pending() == [], (got, s[-6:]))
    # 거절하면 보내지 않는다
    lose("이사장"); tap("^안 됐음$"); wait_pending(1, 20); find(CARD, 15); time.sleep(1.5); n = onto("^거절$"); n is not None and click(n); time.sleep(5); s = seen(); log("안 됐음: 새 카드를 거절하면 보내지 않는다", len(mails()) == 1 and pending() == [] and not has(s, "승인 필요"), (len(mails()), s[-6:]))
    # 말로
    lose("최부장"); api("POST", "/chat/messages", dict(text="그거 갔어")); ok = wait_told("최부장", "done"); find("^알려 주신 대로 적었습니다", 20); time.sleep(2); s = seen(); shot("u05-said"); log("말로 알리면: 단추를 누르지 않아도 그 답의 단추가 사라진다", ok and "됐음" not in s and under("최부장", s) and under("최부장", s)[0] == TOLD, (told("최부장"), s[-8:]))
    # 서버에 닿지 않을 때
    lose("정대리"); target(1); time.sleep(2); tap("^됐음$"); ok = find("^알려 주신 것을 적지 못했습니다", 40) is not None; s = seen(); shot("u06-offline"); log("연결이 끊겼을 때: 적지 못했다고 알리고 단추가 남는다", ok and "됐음" in s and told("정대리") is None, (told("정대리"), s[-8:]))
    target(8000); find("^실시간 연결됨$", 60); time.sleep(3); tap("^됐음$"); ok = wait_told("정대리", "done"); log("연결이 끊겼을 때: 다시 이어진 뒤 누르면 적힌다", ok and find("^" + re.escape(TOLD) + "$", 10) is not None, (told("정대리"), seen()[-6:]))
    # 두 번 눌러도 한 번만. 서버의 답을 붙들어 둔 동안은 단추를 누를 수 없다
    lose("한과장"); hold("settle"); n = find("^안 됐음$"); tap_twice(n, .5); time.sleep(1); free("settle"); time.sleep(5); a = pending(); s = seen(); log("안 됐음: 두 번 눌러도 새 카드는 하나다", len(a) == 1 and told("한과장") == "not_done", (len(a), s[-8:])); settle_all()
    # 앱이 닫힌 사이
    mails(clear=True, lose=1); home(); api("POST", "/chat/messages", dict(text=f"보내줘|윤차장|{BODY}")); a = wait_pending(); api("POST", f"/approvals/{a[0]['id']}/decision", dict(decision="approve")); time.sleep(6); note = posted(); launch(); ok = find("^됐음$", 25) is not None; s = seen(); log("앱이 뒤에 있는 사이 모르게 끝난 일도 돌아오면 단추가 있다", ok and under("윤차장", s) == ["됐음", "안 됐음"], (note, s[-6:]))
    # 모양
    sh("cmd", "uimode", "night", "yes"); time.sleep(4); shot("u07-dark"); sh("cmd", "uimode", "night", "no"); sh("settings", "put", "system", "font_scale", "2.0"); time.sleep(4); found = nodes(); shot("u08-large"); b = [box(n) for w in ("됐음", "안 됐음") for n in found if n.get("text") == w]
    log("글자 두 배: 두 단추가 화면 안에 나란히 있다", len(b) == 2 and all(x[0] >= 0 and x[2] <= W and x[3] <= H for x in b) and abs(b[0][1] - b[1][1]) <= 4, (b, seen(found)[-6:])); sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(4)
    # 웹페이지에서 한 일: 가게가 답하지 않는다. 페이지를 다시 열어 누르기 전에 묻는다
    boot(); did(True); api("POST", "/chat/messages", dict(text=f"주문해 {SHOP}/stall")); wait_pending(1, 60); find(CARD, 20); time.sleep(1.5); n = onto("^승인$"); n is not None and click(n); ok = find("^안 됐음$", 100) is not None; time.sleep(1); s = seen(); shot("u09-page"); log("웹페이지에서 누른 일: 답이 없으면 단추가 나온다", ok and did() == ["POST /stall"], (did(), s[-6:]))
    tap("^안 됐음$"); a = wait_pending(1, 60); ok = find(CARD, 20) is not None; time.sleep(2); s = seen(); shot("u10-page-again"); log("웹페이지에서 누른 일: 페이지를 다시 열고 누르기 전에 묻는다", ok and MAYBE in s and did() == ["POST /stall"], (a and a[0].get("card"), did(), s[-12:])); settle_all()
    # 누른 직후 연결이 끊긴다. 고친 서버(#232)에서만 본다
    if "결과를 받지 못해" not in open("../server/app/tools/browser_session.py").read(): return
    boot(); did(True); api("POST", "/chat/messages", dict(text=f"주문해 {SHOP}/lost")); wait_pending(1, 60); find(CARD, 20); time.sleep(1.5); n = onto("^승인$"); n is not None and click(n); ok = find("^안 됐음$", 40) is not None; time.sleep(1); s = seen(); shot("u11-cut-off")
    log("웹페이지에서 누른 직후 끊기면: 실행됐다고 하지 않고 단추가 나온다", ok and "됐음" in s and not has(s, "승인 후 실행됨") and did() == ["POST /lost"], (did(), s[-8:])); tap("^됐음$"); time.sleep(4); s = seen(); log("웹페이지에서 누른 직후 끊기면: 됐다고 하면 다시 누르지 않는다", TOLD in s and did() == ["POST /lost"] and pending() == [], (did(), s[-6:])); settle_all()
