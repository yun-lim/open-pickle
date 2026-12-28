"""Scratch: 맡긴 뒤에 글이 많이 쌓인 채팅을 위로 올릴 때, 앞의 글이 늦게 와도 맡긴 일의 줄과 읽던 자리가 맞는지 본다."""
from lib import *
JOB = "^맡긴 일 청소기 비교"
def jobrow():
    for turn in range(1, 4):
        free("older"); api("POST", "/_reset"); api("POST", "/chat/messages", dict(text="맡겨|청소기 비교|[일] 청소기 비교 아주 길게")); end = time.time() + 40
        while time.time() < end and "시작했습니다." not in server_texts(): time.sleep(1)
        api("POST", "/_seed", dict(items=[dict(role="user" if i % 2 else "assistant", text=f"{i:03d}번째 글입니다") for i in range(1, 121)]))
        fresh(); hold("older"); launch(); ok = find("^120번째 글", 30) is not None; time.sleep(2)
        for _ in range(14):
            swipe(.35, .8, 250, .6)
            if LOADING in seen(): break
        time.sleep(1.5); found = nodes(); s, before = seen(found), rows(found); shot(f"r{turn}-1-waiting")
        log(f"{turn}. 앞의 글을 기다리는 동안 다른 글 옆에 맡긴 일의 줄이 없다", ok and LOADING in s and 71 in before and not any(re.search(JOB, x) for x in s), (s[:8], before))
        free("older"); time.sleep(4); after = rows(); shot(f"r{turn}-2-arrived"); same, note = still(before, after)
        log(f"{turn}. 앞의 글이 와도 읽던 자리가 그대로다", same, note)
        for _ in range(40):
            swipe(.35, .8, 200, .5)
            if 1 in rows(): break
        time.sleep(1.5); found = nodes(); s = seen(found); place = next((box(n)[1] for n in found if re.search(JOB, label(n))), None); first = rows(found).get(1); shot(f"r{turn}-3-place")
        log(f"{turn}. 맡긴 일의 줄은 맡긴 말과 첫 글 사이에 있다", place is not None and first is not None and place < first, dict(job=place, first=first, seen=s[:8]))
        left = [t["status"] for t in api("GET", "/tasks?unfinished=true")["items"]]; log(f"{turn}. 그때까지 맡긴 일이 하는 중이다", bool(left), left)
        for t in api("GET", "/tasks?unfinished=true")["items"]: api("POST", f"/tasks/{t['id']}/cancel")
        time.sleep(3)
