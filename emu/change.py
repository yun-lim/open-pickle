import re, subprocess, sys, time
out = sys.argv[1]
def adb(*a, t=300): return subprocess.run(["adb", *a], capture_output=True, text=True, timeout=t).stdout
def sh(c, t=120): return adb("shell", c, t=t)
def shot(name): open(f"{out}/{name}.png", "wb").write(subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True).stdout)
def log(): return [l.split("REV174", 1)[1].lstrip(" :") for l in adb("logcat", "-d", "-s", "REV174").splitlines() if "REV174" in l]
def start(case):
    sh("am force-stop com.openpickle.app"); adb("logcat", "-c")
    sh(f"am start -W -n com.openpickle.app/com.openpickle.app.ui.RevActivity --es case {case}")
    for _ in range(15):
        if any("AT done" in l for l in log()): break
        time.sleep(1)
    return [l.split(" ", 5) for l in log() if re.match(r"AT \d", l)]
def press(points, hold=.9):
    (x, y), rest = points[0], points[1:]
    sh(f"input motionevent DOWN {x} {y}"); time.sleep(hold)
    for x, y in rest: sh(f"input motionevent MOVE {x} {y}"); time.sleep(.08)
    sh(f"input motionevent UP {x} {y}"); time.sleep(1)
def copied():
    before = len([l for l in log() if l.startswith("CLIP")]); sh("input keycombination 113 31"); time.sleep(1)
    new = [l for l in log() if l.startswith("CLIP")][before:]; return new[-1] if new else "CLIP 없음"
def handles():
    """손잡이(색이 #111318 쯤인 덩어리)의 가운데들."""
    from PIL import Image
    import io
    im = Image.open(io.BytesIO(subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True).stdout)).convert("RGB")
    dark = {(x // 4, y // 4) for y in range(130, 900, 4) for x in range(0, im.width, 4) if sum(im.getpixel((x, y))) < 75}
    found = []
    while dark:
        todo, blob = [dark.pop()], []
        while todo:
            p = todo.pop(); blob.append(p)
            for q in ((p[0] + a, p[1] + b) for a in (-1, 0, 1) for b in (-1, 0, 1)):
                if q in dark: dark.remove(q); todo.append(q)
        if len(blob) > 90: xs = [p[0] * 4 for p in blob]; ys = [p[1] * 4 for p in blob]; found.append((sum(xs) // len(xs), sum(ys) // len(ys)))
    return sorted(found)
def find(at, word):
    a = next(a for a in at if a[5].startswith(word)); return tuple(map(int, a[1:5]))
def menu():
    sh("uiautomator dump --windows /sdcard/u.xml || uiautomator dump /sdcard/u.xml"); ui = sh("cat /sdcard/u.xml")
    m = re.search(r'text="답장"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', ui)
    return m and tuple(map(int, m.groups()))
for name in ("head", "main"):
    adb("install", "-r", f"emu/{name}.apk")
    for case, word in (("table-only", "김**"), ("table-then-prose", "뒷글")):
        for when in ("메뉴가 뜬 뒤 바뀜", "바뀐 뒤 꾹 누름"):
            sh("settings put global rev174_turn 1"); at = start(case); l, t, r, b = find(at, word); y = (t + b) // 2
            if when.startswith("바뀐"): sh("settings put global rev174_turn 2"); time.sleep(1)
            press([(l + 20, y)]); m = menu()
            if when.startswith("메뉴"): sh("settings put global rev174_turn 3"); time.sleep(1); shot(f"change-{name}-{case}")
            if m: sh(f"input tap {(m[0] + m[2]) // 2} {(m[1] + m[3]) // 2}"); time.sleep(1)
            print("CHANGE", name, case, when, "메뉴", m, [l for l in log() if l.startswith("REPLY")], flush=True)
