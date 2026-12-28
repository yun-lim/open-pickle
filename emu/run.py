import re, subprocess, sys, time
out = sys.argv[1]
def adb(*a, t=60): return subprocess.run(["adb", *a], capture_output=True, text=True, timeout=t).stdout
def sh(c, t=60): return adb("shell", c, t=t)
def shot(name): open(f"{out}/{name}.png", "wb").write(subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True).stdout)
def lines(): return [l.split("SELECT  :", 1)[-1].split("SELECT :", 1)[-1].strip() for l in adb("logcat", "-d", "-s", "SELECT").splitlines() if "SELECT" in l]
def start(answer):
    sh("am force-stop com.openpickle.app"); adb("logcat", "-c")
    sh(f"am start -W -n com.openpickle.app/com.openpickle.app.ui.SelectActivity --es answer {answer}"); time.sleep(6)
    at = {}
    for l in lines():
        m = re.search(r"POS (-?\d+) (-?\d+) (-?\d+) (-?\d+) (.*)", l)
        if m: at[m[5]] = tuple(map(int, m.groups()[:4]))
    return at
def drag(a, b):
    """a 를 꾹 눌러 b 까지 끈다."""
    steps = [(a[0] + (b[0] - a[0]) * i / 12, a[1] + (b[1] - a[1]) * i / 12) for i in range(1, 13)]
    moves = "; ".join(f"input motionevent MOVE {int(x)} {int(y)}" for x, y in steps)
    sh(f"input motionevent DOWN {a[0]} {a[1]}; sleep 1; {moves}; sleep 0.3; input motionevent MOVE {b[0]} {b[1]}; input motionevent UP {b[0]} {b[1]}")
    time.sleep(1)
def mid(box, line=None, x=None):
    l, t, r, b = box
    return (int(l + min((r - l) / 2, 60)) if x is None else x, (t + b) // 2 if line is None else int(t + line * 52.5 + 26))
adb("install", "-r", "emu/new.apk", t=180)
print(sh("wm size"), sh("wm density"))
cases = [
 ("table", "12월 31일", "김**", None), ("table", "12월 31일", "받는 분", None), ("table", "뒷글입니다.", "받는 분", None), ("table", "뒷글입니다.", "앞글입니다.", None),
 ("table", "김**", "12월 31일", None), ("table", "앞글입니다.", "뒷글입니다.", None), ("last", "앞글입니다.", "12월 31일", None),
 ("long", "짧음", "가나", None), ("long", "짧음", "아주 길어서 두 줄로 접히는 설명이 이 칸에 들어 있고 끝까지 읽어야 합니다", 0), ("long", "짧음", "아주 길어서 두 줄로 접히는 설명이 이 칸에 들어 있고 끝까지 읽어야 합니다", 1),
]
for n, (answer, a, b, line) in enumerate(cases):
    at = start(answer)
    if n in (0, 6, 7): print(answer, at)
    if a not in at or b not in at: print("못 찾음", a, b, at); continue
    drag(mid(at[a]), mid(at[b], line)); shot(f"{n}")
    sh("input keycombination 113 31"); time.sleep(1.5)
    print(f"{n} {a} -> {b}{'' if line is None else f' ({line + 1}째 줄)'} | ", [l for l in lines() if "COPIED" in l][-1:], flush=True)
