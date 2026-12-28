"""Scratch: 직접 로그인을 고른 뒤 폰을 돌린다(#251). 넘겨받은 화면이 열리는지, 닫거나 끝낸 것이 돌리는 것만으로 다시 열리지 않는지 본다."""
from lib import *
from hands import waiting as handed, PAGE, ask as ask_handover
from sheets import has
from logins import MYSELF, NEED, ask, cards, clean, open_sheet
OPEN, SHEET, CARD = "^대화로 돌아가기$", "이 사이트에서만 쓸 수 있게", "^직접 확인 필요$"


def made(): return adb("shell", "logcat", "-b", "events", "-d").decode("utf8", "ignore").count("wm_on_create_called")
def turn(way, look=True):
    """폰을 돌린다. 화면을 새로 만들었는지 센다. look 이 아니면 화면의 글을 읽지 않고 바로 돌아온다."""
    n = made(); sh("settings", "put", "system", "user_rotation", str(way)); end = time.time() + 15
    while time.time() < end and made() == n: time.sleep(.3)
    if not look: time.sleep(2); return made() - n
    find("^실시간 연결됨$|" + OPEN, 20); time.sleep(2); return made() - n
def is_open(): return find(OPEN, 1) is not None
def stays_shut(t=8):
    """그 시간 동안 넘겨받은 화면이 한 번도 열리지 않는지."""
    end = time.time() + t
    while time.time() < end:
        if is_open(): return False
    return True
def start(): clean(); sh("settings", "put", "system", "user_rotation", "0"); restart(); find("^실시간 연결됨$", 30); time.sleep(4); ask(); ok = find(NEED, 40) is not None; time.sleep(1); return ok and open_sheet()


def turned():
    fresh(); launch(); find("^실시간 연결됨$", 30); time.sleep(4)
    # 알린 뒤, 화면이 오기 전에 돌린다
    ok = start(); log("(전제) 로그인 시트가 열린다", ok, seen()[:8]); hold("handover"); tap(f"^{MYSELF}$"); time.sleep(3); s = seen(); told = cards() == [] and handed() == []; n = turn(1); shot("t01-turned-before"); s2 = seen(); log("알린 뒤 돌리기: (전제) 화면이 오기 전에 앱이 화면을 새로 만들었다", told and n >= 1 and not is_open(), (told, n, s[-6:], s2[-8:]))
    free("handover"); ok = find(OPEN, 30) is not None; page = find(PAGE, 20); s = seen(); log("알린 뒤 돌리기: 넘겨받은 화면이 저절로 열린다", ok and len(handed()) == 1, (len(handed()), s[:10])); log("알린 뒤 돌리기: 가로로 든 화면에도 페이지가 그려진다", page is not None, page is not None and (box(page), W, H))
    # 닫은 것
    tap(OPEN); time.sleep(2); s = seen(); shot("t02-closed"); log("닫은 화면: (전제) 채팅에 카드가 남는다", not is_open() and "직접 확인 필요" in s, s[-9:])
    got = [(turn(w), stays_shut()) for w in (0, 1, 0)]; s = seen(); shot("t03-closed-turned"); log("닫은 화면: 세 번 돌려도 저절로 열리지 않고 카드만 있다", all(n >= 1 and shut for n, shut in got) and "직접 확인 필요" in s and len(handed()) == 1, (got, s[-9:]))
    # 보던 것
    tap("^직접 하기$"); find(PAGE, 20); n = turn(1); log("보던 화면: 돌리면 다시 열린다", n >= 1 and find(PAGE, 20) is not None, (n, seen()[:8])); n = turn(0); log("보던 화면: 세로로 돌려도 열려 있다", n >= 1 and find(PAGE, 20) is not None, (n, seen()[:8]))
    # 끝낸 것
    tap("^그만두기$"); ok = find("^로그인하지 않았습니다", 40) is not None; got = [(turn(w), stays_shut()) for w in (1, 0)]; s = seen(); shot("t04-ended-turned"); log("끝낸 화면: 돌려도 다시 열리지 않고 카드도 없다", ok and all(n >= 1 and shut for n, shut in got) and "직접 확인 필요" not in s and handed() == [], (ok, got, s[-7:]))
    # 답을 받기 전에 돌린다. 로그인 시트는 아직 끝나지 않았으므로 다시 열리는 것이 맞다
    ok = start(); hold("login"); at = time.time(); tap(f"^{MYSELF}$"); n = turn(1, look=False); early = len(cards()) == 1 and handed() == []; held = round(time.time() - at, 1); free("login"); log("답을 받기 전에 돌리기: (전제) 서버는 아직 모르고 앱은 아직 기다린다(20초)", ok and early and n >= 1 and held < 18, (early, n, held))
    ok = find(OPEN, 30) is not None and find(PAGE, 20) is not None; log("답을 받기 전에 돌리기: 넘겨받은 화면이 저절로 열린다", ok and len(handed()) == 1 and cards() == [], (len(handed()), seen()[:10]))
    for h in handed(): api("POST", f"/browser/handovers/{h['id']}/finish", dict(result="canceled"))
    time.sleep(3); got = [(turn(w), stays_shut()) for w in (0, 1)]; s = seen(); log("다른 곳에서 끝낸 화면: 돌려도 다시 열리지 않는다", all(n >= 1 and shut for n, shut in got) and "직접 확인 필요" not in s, (got, s[-7:]))
    # 로그인 시트
    ok = start(); tap("^닫기$"); time.sleep(2); got = [(turn(w), find(SHEET, 6) is None) for w in (1, 0)]; s = seen(); shot("t06-sheet-closed"); log("닫은 로그인 시트: 돌려도 다시 열리지 않고 카드만 있다", ok and all(n >= 1 and shut for n, shut in got) and "로그인 적기" in s, (got, s[-8:]))
    tap("^그만두기$"); find("^로그인하지 않았습니다", 40); n = turn(1); s = seen(); log("끝낸 로그인 카드: 돌려도 다시 보이지 않는다", n >= 1 and "로그인 적기" not in s and find(SHEET, 5) is None, (n, s[-7:])); turn(0)
    # 알림으로 연 것. 돌릴 때 처음의 인텐트를 다시 읽으면 닫은 것이 또 열린다
    clean(); home(); ask_handover(); ok = wait_note("직접 확인해 주세요", 40); tap_note("직접 확인해 주세요", "t07-shade"); ok = ok and find(PAGE, 20) is not None; tap(OPEN); time.sleep(2); got = [(turn(w), stays_shut()) for w in (1, 0)]; s = seen(); log("알림으로 연 화면: 닫은 뒤 돌려도 다시 열리지 않는다", ok and all(n >= 1 and shut for n, shut in got) and "직접 확인 필요" in s, (ok, got, s[-8:]))
    clean(); close_app(); ask_handover(); ok = wait_note("직접 확인해 주세요", 40); tap_note("직접 확인해 주세요", "t08-shade"); ok = ok and find(PAGE, 25) is not None; tap(OPEN); time.sleep(2); got = [(turn(w), stays_shut()) for w in (1, 0)]; s = seen(); log("앱을 닫아 둔 채 알림으로 연 화면: 닫은 뒤 돌려도 다시 열리지 않는다", ok and all(n >= 1 and shut for n, shut in got) and "직접 확인 필요" in s, (ok, got, s[-8:]))
    clean(); sh("settings", "put", "system", "user_rotation", "0")
