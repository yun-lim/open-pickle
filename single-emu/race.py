"""Scratch: 스케줄 시트를 여러 번 열며 서버의 답이 오는 때를 8ms 씩 옮긴다. 시트가 다 열리는 순간에 답이 오면 어떻게 되는지 센다."""
from lib import *
from sheets import sheet
ROUNDS = 100


def look():
    """막이 있는지, 닫기 버튼의 아래 끝이 어디인지."""
    found = nodes(); shut = next((n for n in found if n.get("text") == "닫기"), None)
    return "Close sheet" in seen(found), box(shut)[3] if shut is not None else None, len(found)
def race():
    fresh(); launch(); find("^실시간 연결됨$", 30); sheet("저장된 서버의 스케줄"); usual = look(); shot("r00-usual")
    log("시트 여닫기: (전제) 시트가 제대로 열린 때의 모습을 안다", usual[0] and usual[1], usual)
    tap("^닫기$"); gear = center(find("^서버 연결 설정$")); sh("input", "tap", *map(str, gear)); time.sleep(2); link = center(find("^저장된 서버의 스케줄$")); tap("^취소$")
    odd, gone, stuck = [], [], []
    for i in range(ROUNDS):
        ms = i * 8; open("delay-ms", "w").write(str(ms))
        sh("input", "tap", *map(str, gear)); time.sleep(1.5); sh("input", "tap", *map(str, link)); time.sleep(2.2); now = look()
        if now[0] != usual[0] or now[1] is None or abs(now[1] - usual[1]) > 6:
            odd.append((ms, now[:2])); shot(f"r{i:02d}-odd"); print("odd", ms, now, flush=True)
            if tap("^새로고침$", 5): time.sleep(1.5)
            after = look(); shot(f"r{i:02d}-after"); print("after", after, flush=True)
            if after[2] == 0 or after[1] is None:
                gone.append(ms); sh("input", "keyevent", "4"); time.sleep(1.5)
                if not nodes(): stuck.append(ms)
            restart(); find("^실시간 연결됨$", 30); continue
        tap("^닫기$", 8); time.sleep(.3)
    os.remove("delay-ms")
    log(f"시트 여닫기: {ROUNDS}번 모두 제자리에 열린다", not odd, dict(어긋남=len(odd), 때=odd))
    log("시트 여닫기: 새로고침해도 시트가 사라지지 않는다", not gone, dict(사라짐=gone, 뒤로_눌러도_그대로=stuck))
