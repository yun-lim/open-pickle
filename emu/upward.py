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
for name in ("head", "main"):
    adb("install", "-r", f"emu/{name}.apk")
    for turn in range(2):
        for case, first, words in (("table-only", "12월 31일", ("받는 분", "김**")), ("table-then-prose", "뒷글", ("이름", "가나", "앞글"))):
            for word in words:
                at = start(case); l, t, r, b = find(at, first); L, T, R, B = find(at, word); y, Y = (t + b) // 2, (T + B) // 2
                press([(l + 20, y), (l + 10, (y + Y) // 2), (L + 30, Y), (L + 6, Y)]); one = copied(); shot(f"up-{name}-{case}-{word[0]}-drag")
                at = start(case); press([(l + 20, y)]); first_word = copied(); hs = handles()
                if hs:
                    x0, y0 = hs[0]; press([(x0, y0), (x0, y0 - 20), ((x0 + L) // 2, (y0 + B) // 2 + 20), (L + 20, B + 20), (L + 4, B + 20)], hold=.1)
                print(name, case, first, "→", word, "| 꾹 눌러 위로:", one, "| 왼쪽 손잡이를 위로:", first_word, "→", copied(), handles(), flush=True); shot(f"up-{name}-{case}-{word[0]}-handle")
