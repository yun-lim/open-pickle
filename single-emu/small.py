"""Scratch: 맡긴 일과 규칙이 함께 있는 설정이 작은 폰, 두 배 글씨, 가로에서 끝까지 스크롤되는지 본다."""
import lib
from lib import *
from sheets import sheet, to_chat
from exporting import RULES
from stopping import send
ROWS = ["알림", "스케줄", "맡긴 일", "기억", "규칙", "Google 연결", "볼트", "대화", "서버 연결"]
# 이름, 화면(px), dpi, 글씨, 가로
CASES = [("small", "720x1280", 360, "1.0", 0), ("small-huge", "720x1280", 360, "2.0", 0), ("normal-huge", None, None, "2.0", 0), ("wide-huge", None, None, "2.0", 1), ("normal", None, None, "1.0", 0)]


def screen(size, dpi, font, wide):
    sh("wm", "size", size or "reset"); sh("wm", "density", str(dpi) if dpi else "reset"); sh("settings", "put", "system", "font_scale", font); sh("settings", "put", "system", "user_rotation", str(wide)); time.sleep(5)
    w, h = map(int, re.findall(r"(\d+)x(\d+)", sh("wm", "size"))[-1]); lib.W, lib.H = (h, w) if wide else (w, h)
    return int(re.findall(r"density: (\d+)", sh("wm", "density"))[-1]) / 160


def small():
    api("POST", "/_reset"); fresh(); launch(); find("^실시간 연결됨$", 30)
    [api("DELETE", "/rules/" + r["id"]) for r in api("GET", "/rules")["items"]]; api("POST", "/_rules_said", dict(items=[dict(text=t, on=on, said=said) for t, on, said in RULES]))
    send("맡겨|영화관 비교|[일] 영화관 비교")
    for _ in range(150):
        jobs = api("GET", "/jobs")["items"]
        if jobs and jobs[0]["status"] == "completed": break
        time.sleep(1)
    log("(전제) 끝난 맡긴 일 하나와 켜 둔 규칙 셋이 있다", len(jobs) == 1 and jobs[0]["status"] == "completed" and sum(r["enabled"] for r in api("GET", "/rules")["items"]) == 3, jobs)
    for name, size, dpi, font, wide in CASES:
        dp = screen(size, dpi, font, wide); restart(); find("^실시간 연결됨$", 30); tap("^설정$"); find("^닫기$", 15); time.sleep(3)
        order, spots, words, pages = [], {}, [], 0
        for page in range(30):
            ns = nodes(); shut = next((n for n in ns if n.get("text") == "닫기"), None); found = [n for n in ns if n.get("text") in ROWS]; now = [(n.get("text"), box(n)) for n in found]
            for t, b in now:
                if t not in order: order.append(t)
                spots[t] = b
            words += [x for x in seen(ns) if x not in words]; shot(f"s-{name}-{page}"); pages = page + 1
            if page and now == before: break
            before = now; swipe(.62 if not wide else .55, .45 if not wide else .4, 500, 1.2)
        last, foot = next((box(n) for n in ns if n.get("text") == "서버 주소와 토큰"), None), box(shut) if shut is not None else None
        log(f"{name}: 화면 {round(lib.W / dp)}x{round(lib.H / dp)}dp, 글씨 {font}: 아홉 줄이 정한 차례대로 모두 나온다", order == ROWS, (order, f"{pages}번"))
        log(f"{name}: 맡긴 일과 규칙의 지금 상태가 보인다", {"모두 끝남", "3개"} <= set(words), words)
        log(f"{name}: 맨 끝까지 밀면 서버 연결의 설명까지 닫기 위에 다 보인다", last and foot and last[3] <= foot[1] and last[3] - last[1] > 0, (last, foot))
        tap("^서버 연결$"); time.sleep(2); s = seen(); shot(f"s-{name}-server"); log(f"{name}: 맨 아래 줄을 누르면 서버 연결이 열린다", SETTINGS not in s and "취소" in s, s[:12])
        restart(); find("^실시간 연결됨$", 30); tap("^설정$"); find("^닫기$", 15); time.sleep(2)
        for _ in range(8):
            n = find("^규칙$", 1)
            if n is not None and box(n)[3] < box(find("^닫기$", 3))[1] - 20: break
            swipe(.6, .48, 400, 1)
        tap("^규칙$"); time.sleep(2.5); s = seen(); shot(f"s-{name}-rules"); log(f"{name}: 규칙을 누르면 규칙 목록이 열린다", RULES[0][0] in s and "닫기" in s, s[:12])
    screen(None, None, "1.0", 0)
