"""Scratch: 하는 일이 늘거나 글 길이가 바뀌는 동안 '멈추기' 단추가 제자리에 있는지 잰다(#224)."""
from lib import *
from stopping import line, send
from waits import boot
JOB = "청소기 비교"


def watch(name, words, t):
    """그 이름의 단추가 있는 동안 자리와 화면의 글을 되풀이해서 잰다."""
    got, end = [], time.time() + t
    while time.time() < end:
        found = nodes(); n = next((n for n in found if name in ((n.get("content-desc") or ""), (n.get("text") or ""))), None)
        if n is None:
            if got: break
            continue
        s = seen(found); got.append((box(n), tuple(w for w in words if any(w in x for x in s))))
    return got
def walked(title):
    """서버가 센, 그 일이 지금까지 한 일의 수."""
    return next((len(t.get("steps") or []) for t in api("GET", "/tasks?limit=20")["items"] if t.get("title") == title), 0)
def reach(title, n, t=60):
    end = time.time() + t
    while time.time() < end:
        if walked(title) >= n: return True
        time.sleep(.3)
    return False
def olds(): return {n.get("text"): box(n)[1] for n in nodes() if re.fullmatch(r"지난 글 \d+", n.get("text") or "")}
def spread(got): return [max(g[0][i] for g in got) - min(g[0][i] for g in got) for i in range(4)] if got else None


def steady():
    dp = int(re.findall(r"\d+", sh("wm", "density"))[-1]) / 160; words = ("웹 검색", "웹페이지 여러 곳을 읽고 견주기")
    # 맡긴 일을 펼쳐 둔 동안
    boot(); send(f"맡겨|{JOB}|[일] 걸음 {JOB}"); n = line(JOB, 30); click(n); time.sleep(1); shot("x01-open"); first = walked(JOB); got = watch(f"{JOB} 멈추기", words, 30); last = walked(JOB); shot("x02-later"); move = spread(got)
    log("맡긴 일: (전제) 펼친 동안 한 일이 셋 넘게 늘었다", len(got) >= 6 and last - first >= 3, (len(got), first, last)); log("맡긴 일: 한 일이 늘어도 멈추기 단추가 움직이지 않는다", bool(move) and max(move) <= 2, dict(움직인_px=move, dp=[round(x / dp, 1) for x in move or []], 자리=[g[0] for g in got][:12]))
    find(f"여기까지입니다: 비교", 60)
    # 답을 기다리는 동안
    boot(); send("걸음 답"); find("^답 멈추기$", 15); got = watch("답 멈추기", words, 45); shot("x03-waiting"); move = spread(got); both = {g[1] for g in got}
    log("답을 기다릴 때: (전제) 하는 일의 글이 짧았다 길었다 했다", len(got) >= 6 and len(both) >= 2, (len(got), both)); log("답을 기다릴 때: 글 길이가 바뀌어도 멈추기 단추가 움직이지 않는다", bool(move) and max(move) <= 2, dict(움직인_px=move, dp=[round(x / dp, 1) for x in move or []], 자리=[g[0] for g in got][:12]))
    find("여기까지입니다: 답", 60)
    # 한 일 위에서 끌어 옛 글을 보는 동안. 보는 사이에 일이 다 끝나지 않게 열네 번 쓴다.
    boot(); send(f"맡겨|{JOB}|[일] 걸음 오래 {JOB}"); click(line(JOB, 30)); reach(JOB, 4); before = olds(); n = line(JOB, 5); x, y = center(n)[0], box(n)[3] + 60; sh("input", "swipe", str(x), str(y), str(x), str(min(y + 900, H - 20)), "500"); time.sleep(1.2); a, was = olds(), walked(JOB); shot("x05-dragged")
    reach(JOB, was + 1, 15); time.sleep(1.5); b = olds(); shot("x06-one-more"); both = [k for k in a if k in b and k != min(a, key=a.get)]; went = [a[k] - before[k] for k in a if k in before]; log("맡긴 일: (전제) 한 일 위에서 끌면 옛 글이 내려온다", bool(went) and max(went) > 60, (went, len(a), was))
    log("맡긴 일: 옛 글을 보는 동안 한 일이 늘어도 보던 자리가 그대로다", walked(JOB) > was and len(both) >= 2 and all(abs(a[k] - b[k]) <= 4 for k in both), dict(한_일=(was, walked(JOB)), 움직인_px=sorted({b[k] - a[k] for k in both}))); find("여기까지입니다: 비교", 120)
    # 재는 자리를 눌러 정말 멈추는지
    boot(); i = send(f"맡겨|{JOB}|[일] 걸음 {JOB}"); click(line(JOB, 30)); time.sleep(1); b = watch(f"{JOB} 멈추기", words, 8); time.sleep(10)
    if b: sh("input", "tap", str((b[0][0][0] + b[0][0][2]) // 2), str((b[0][0][1] + b[0][0][3]) // 2)); time.sleep(4)
    left = [t["title"] for t in api("GET", "/tasks?unfinished=true")["items"]]; s = seen(); shot("x04-stopped"); log("맡긴 일: 처음 본 자리를 나중에 눌러도 그 일이 멈춘다", bool(b) and JOB not in left, (left, s[-5:]))
