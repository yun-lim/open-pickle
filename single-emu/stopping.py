"""Scratch: 답과 맡긴 일을 앱에서 멈춘다(#195). 멈춘 뒤 서버에 남은 것도 함께 본다."""
from lib import *
from waits import CARD, ITEM, boot, has, memories, pending, remember, settle_all, wait_pending
STOP, STOPPED, READY = "^답 멈추기$", "멈췄습니다.", "답을 준비하고 있습니다"


def send(text): return api("POST", "/chat/messages", dict(text=text))["task_id"]
def task(i): return api("GET", f"/tasks/{i}")
def ended(i, t=15):
    end = time.time() + t
    while time.time() < end:
        if task(i)["status"] in ("completed", "failed", "canceled"): break
        time.sleep(.3)
    return task(i)["status"]
def line(title, t=15): return find(f"^맡긴 일 {title}, ", t)
def rowed(s, title): return next((x for x in s if x.startswith(f"맡긴 일 {title}, ")), None)


def stopping():
    boot()
    # 쓰는 중
    i = send("slow one"); ok = find("2번째 문장", 30) is not None; s = seen(); shot("t01-writing"); log("멈추기: 답을 쓰는 중에 '답 멈추기'가 있다", ok and "답 멈추기" in s, s[-5:])
    tap(STOP); how = ended(i); time.sleep(1.5); s = seen(); shot("t02-stopped"); kept = [x for x in s if "1번째 문장" in x]; last = server_texts(1)[0]
    log("멈추기: 쓰던 글이 남고 멈췄다고 적힌다", how == "canceled" and kept and has(s, STOPPED) and "답 멈추기" not in s and "1번째 문장" in last and STOPPED in last and "다 썼습니다" not in last, (how, s[-4:], last[-60:]))
    time.sleep(8); again = [x for x in seen() if "1번째 문장" in x]; log("멈추기: 멈춘 뒤 글이 더 붙지 않는다", again == kept and server_texts(1)[0] == last, (kept, again))
    # 아직 한 글자도 쓰지 않은 때
    i = send("think one"); ok = find(READY, 15) is not None; time.sleep(2); s = seen(); shot("t03-thinking"); log("멈추기: 준비하는 중에도 '답 멈추기'가 있다", ok and "답 멈추기" in s, s[-4:])
    began = time.time(); tap(STOP); how = ended(i); took = round(time.time() - began, 1); time.sleep(1.5); s = seen(); shot("t04-stopped-thinking"); log("멈추기: 모델이 생각하는 중에도 바로 멈춘다", how == "canceled" and took < 8 and has(s, STOPPED) and not has(s, READY) and "답 멈추기" not in s, (how, f"{took}초", s[-4:]))
    i = send("멈춘 뒤 한 말"); ok = find("^받은 글: 멈춘 뒤 한 말$", 25) is not None; log("멈추기: 멈춘 뒤 보낸 말에 답이 온다", ok, seen()[-4:]); restart(); find("^받은 글: 멈춘 뒤 한 말$", 20); s = seen(); log("멈추기: 다시 열어도 멈춘 답이 그대로다", has(s, STOPPED) and not has(s, READY), s[-6:])
    # 말로 멈춘다
    i = send("slow two"); find("2번째 문장", 30); send("그만해"); how = ended(i, 8); time.sleep(2); s = seen(); shot("t05-said-stop"); log("멈추기: '그만해'라고 보내면 하던 답이 멈춘다", how == "canceled" and "답 멈추기" not in s and has(s, STOPPED), (how, s[-5:], server_texts(3)))
    # 승인을 기다리는 답
    order = remember(); i = send(order); wait_pending(); find(CARD, 15); time.sleep(1.5); s = seen(); shot("t06-approval"); log("멈추기: 승인을 기다리는 동안에도 멈출 수 있다", "답 멈추기" in s and has(s, "승인을 기다리고 있습니다"), s[-9:])
    if "답 멈추기" in s: tap(STOP)
    how = ended(i, 10); time.sleep(2); s = seen(); shot("t07-approval-stopped"); log("멈추기: 카드가 닫히고 그 일을 하지 않는다", how == "canceled" and pending() == [] and not has(s, "승인 필요") and memories() == [ITEM], (how, len(pending()), memories(), s[-5:])); settle_all()


def jobs():
    boot(); send("맡겨|영화관 비교|[일] 영화관 비교 길게"); n = line("영화관 비교", 30); time.sleep(20); s = seen(); shot("j01-row"); row = rowed(s, "영화관 비교")
    log("맡긴 일: 제목과 지금 하는 일이 한 줄로 보이고, 펼치기 전에는 멈추기가 없다", n is not None and row and "지금 " in row and "영화관 비교 멈추기" not in s, (row, s[-5:]))
    unfinished = api("GET", "/tasks?unfinished=true"); unfinished = unfinished.get("items", unfinished) if isinstance(unfinished, dict) else unfinished; log("맡긴 일: (전제) 서버에서 도는 중이다", [t["title"] for t in unfinished if t["kind"] == "background"] == ["영화관 비교"], [(t.get("title"), t["status"]) for t in unfinished])
    click(line("영화관 비교")); time.sleep(1.5); s = seen(); shot("j02-open"); log("맡긴 일: 누르면 지금까지 한 일과 멈추기가 보인다", "영화관 비교 멈추기" in s and len(s) > 0, s[-8:])
    send("맡긴 동안 한 말"); ok = find("^받은 글: 맡긴 동안 한 말$", 20) is not None; log("맡긴 일: 도는 동안 다른 말에 답이 온다", ok, seen()[-5:])
    restart(); n = line("영화관 비교", 25); time.sleep(2); s = seen(); shot("j03-reopened"); log("맡긴 일: 앱을 껐다 켜도 그 줄이 있다", n is not None, s[-6:])
    if n is not None: click(line("영화관 비교")); time.sleep(1.5); tap("^영화관 비교 멈추기$")
    job = next(t for t in api("GET", "/tasks?limit=20")["items"] if t.get("title") == "영화관 비교")["id"]; how = ended(job, 12); time.sleep(2); s = seen(); shot("j04-stopped"); log("맡긴 일: 멈추면 끝나고 줄이 도는 모습으로 남지 않는다", how == "canceled" and not (rowed(s, "영화관 비교") or "").count("지금 ") and "영화관 비교 멈추기" not in s, (how, s[-6:], server_texts(2)))
    time.sleep(30); log("맡긴 일: 멈춘 뒤 결과가 오지 않는다", not has(server_texts(10), "조사 결과입니다: 영화관 비교"), server_texts(4))
    # 둘 가운데 하나만
    send("맡겨|첫째 조사|[일] 첫째 조사 길게"); line("첫째 조사", 30); send("맡겨|둘째 조사|[일] 둘째 조사 길게"); line("둘째 조사", 30); time.sleep(3); shot("j05-two"); click(line("첫째 조사")); time.sleep(1.5); s = seen(); log("맡긴 일: 펼친 일에만 멈추기가 있다", "첫째 조사 멈추기" in s and "둘째 조사 멈추기" not in s, s[-8:]); tap("^첫째 조사 멈추기$"); time.sleep(4)
    by = {t.get("title"): t["status"] for t in api("GET", "/tasks?limit=20")["items"]}; s = seen(); shot("j06-one-left"); log("맡긴 일: 고른 것만 멈추고 다른 것은 계속한다", by.get("첫째 조사") == "canceled" and by.get("둘째 조사") == "running" and rowed(s, "둘째 조사"), (by, s[-6:]))
    ok = find("조사 결과입니다: 둘째 조사", 200) is not None; time.sleep(2); s = seen(); shot("j07-done"); log("맡긴 일: 끝나면 결과가 오고 줄이 사라진다", ok and not rowed(s, "둘째 조사"), s[-5:])
    # 승인을 기다리는 맡긴 일
    order = remember(); send(f"맡겨|기억 청소|[일] {order}"); a = wait_pending(1, 40); find(CARD, 15); time.sleep(2); s = seen(); shot("j08-card"); row = rowed(s, "기억 청소"); log("맡긴 일: 승인을 기다린다고 보이고 카드가 있다", len(a) == 1 and row and "승인을 기다리고 있습니다" in row and has(s, "승인 필요"), (row, s[-9:]))
    if row: click(line("기억 청소")); time.sleep(1.5); shot("j09-card-open"); tap("^기억 청소 멈추기$")
    time.sleep(4); s = seen(); shot("j10-card-stopped"); log("맡긴 일: 멈추면 카드가 닫히고 그 일을 하지 않는다", pending() == [] and not has(s, "승인 필요") and memories() == [ITEM], (len(pending()), memories(), s[-5:])); settle_all()
    # 앱이 뒤에 있는 동안 끝난다
    send("맡겨|셋째 조사|[일] 셋째 조사"); line("셋째 조사", 30); home(); ok = wait_note("맡긴 일을 마쳤어요", 100); time.sleep(2); log("맡긴 일: 앱을 닫아 둔 사이 끝나면 알림이 온다", ok and "셋째 조사" in posted().get("맡긴 일을 마쳤어요", ""), posted()); launch(); ok = find("조사 결과입니다: 셋째 조사", 20) is not None; s = seen(); shot("j11-back"); log("맡긴 일: 돌아오면 결과가 있고 도는 줄은 없다", ok and not rowed(s, "셋째 조사"), s[-5:])
    # 모양
    name = "아주 긴 이름을 가진 동네 도서관 휴관일과 주차 비교 조사"; send(f"맡겨|{name}|[일] 넷째 조사 길게"); line(name, 30); send("slow three"); find("1번째 문장", 30); sh("cmd", "uimode", "night", "yes"); time.sleep(3); shot("j12-dark"); sh("cmd", "uimode", "night", "no"); sh("settings", "put", "system", "font_scale", "2.0"); time.sleep(4); n = line(name, 10); click(n) if n is not None else None; time.sleep(1.5); found = nodes(); shot("j13-large")
    stop = next((box(n) for n in found if "비교 조사 멈추기" in (n.get("content-desc") or "")), None); log("맡긴 일: 글자가 두 배이고 이름이 길어도 멈추기가 화면 안에 있다", stop is not None and stop[2] <= W and stop[2] - stop[0] >= 60, (stop, seen(found)[-6:])); sh("settings", "put", "system", "font_scale", "1.0"); time.sleep(3); api("POST", "/_reset")


def midway():
    """답을 쓰는 중에 화면이 다시 만들어지거나 앱을 다시 열면 앞부분이 남아 있는지. 서버는 다시 이은 앱에 앞에 쓴 글을 보내지 않으므로 본 대로 적기만 한다."""
    ways = {"어두운 화면으로 바꾼": lambda: sh("cmd", "uimode", "night", "yes"), "홈에 갔다 온": lambda: (home(), time.sleep(5), launch()), "껐다 켠": restart}
    def part():
        """지금 쓰고 있는 답. 앞서 다 쓴 답은 세지 않는다."""
        return next((x for x in seen() if "번째 문장" in x and "다 썼습니다" not in x), "")
    boot()
    for k, (how, act) in enumerate(ways.items()):
        i = send(f"slow again{k}"); end = time.time() + 40
        while "3번째 문장" not in part() and time.time() < end: time.sleep(.3)
        was = part(); act(); time.sleep(4); got = part(); shot(f"m{k}-writing"); print(f"본 것: 쓰는 중에 {how} 뒤", dict(전=was[:45], 뒤=got[:45], 쓰는_중="답 멈추기" in seen()), flush=True)
        how_ended = ended(i, 90); time.sleep(3); shown = [x.strip() for x in seen() if "번째 문장" in x]; shot(f"m{k}-done"); log(f"쓰는 중에 {how} 답: 다 쓰면 처음부터 끝까지 보인다", how_ended == "completed" and shown and shown[-1].startswith("1번째 문장") and "다 썼습니다" in shown[-1], dict(how=how_ended, shown=[x[:40] + " … " + x[-30:] for x in shown[-2:]]))
    sh("cmd", "uimode", "night", "no"); time.sleep(3)
