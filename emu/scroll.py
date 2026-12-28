import re, subprocess, sys, time
out = sys.argv[1]
def adb(*a, t=120): return subprocess.run(["adb", *a], capture_output=True, text=True, timeout=t).stdout
def sh(c, t=120): return adb("shell", c, t=t)
def shot(name): open(f"{out}/{name}.png", "wb").write(subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True).stdout)
def log(): return [l.split("REV174", 1)[1].lstrip(" :") for l in adb("logcat", "-d", "-s", "REV174").splitlines() if "REV174" in l]
def start(case):
    sh("am force-stop com.openpickle.app"); adb("logcat", "-c")
    sh(f"am start -W -n com.openpickle.app/com.openpickle.app.ui.RevActivity --es case {case}")
def until(word, most):
    for _ in range(most):
        if any(word in l for l in log()): return True
        time.sleep(2)
    return False
def press(points, hold=.9):
    (x, y), rest = points[0], points[1:]
    sh(f"input motionevent DOWN {x} {y}"); time.sleep(hold)
    for x, y in rest: sh(f"input motionevent MOVE {x} {y}"); time.sleep(.08)
    sh(f"input motionevent UP {x} {y}"); time.sleep(1)
def copied():
    before = len([l for l in log() if l.startswith("CLIP")]); sh("input keycombination 113 31"); time.sleep(1)
    new = [l for l in log() if l.startswith("CLIP")][before:]; return new[-1] if new else "CLIP 없음"
for turn in range(3):
    for name in (("main", "head"), ("head", "main"), ("main", "head"))[turn]:
        adb("install", "-r", f"emu/{name}.apk", t=300); sh("cmd package compile -m speed -f com.openpickle.app", t=300)
        start("scroll"); ok = until("SCROLL done", 120)
        for l in log():
            if l.startswith(("SCROLL", "HEIGHTS")): print(name, turn, l, flush=True)
        if not ok: print(name, turn, "끝나지 않음"); shot(f"scroll-{name}-{turn}")
for name in ("main", "head"):
    adb("install", "-r", f"emu/{name}.apk", t=300)
    for case, words in (("table-only", ("12월 29일", "이**님", "받는 분")), ("table-then-prose", ("가나", "뒷글"))):
        for i, word in enumerate(words):
            for how in ("꾹", "꾹 눌러 오른쪽 칸 사이까지", "꾹 눌러 아래로"):
                start(case); until("AT done", 10)
                at = [l.split(" ", 5) for l in log() if re.match(r"AT \d", l)]
                hit = next((a for a in at if a[5].startswith(word)), None)
                if not hit: print(name, case, word, "못 찾음", at); continue
                l, t, r, b = map(int, hit[1:5]); y = (t + b) // 2; x = l + 20
                end = {"꾹": [], "꾹 눌러 오른쪽 칸 사이까지": [(x + 40, y), (r - 4, y), (r + 13, y)], "꾹 눌러 아래로": [(x, y + 60), (x + 10, y + 120)]}[how]
                press([(x, y), *end]); shot(f"select-{name}-{case}-{i}-{len(end)}")
                print(name, case, word, how, copied(), flush=True)
