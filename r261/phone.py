import io, json, subprocess, sys, time
from PIL import Image

OUT = sys.argv[1]
SHORT, LONG = "accounts.shop.example", "accounts.google.com.secure-login.shop-payment.example"


def adb(*a, raw=False):
    p = subprocess.run(["adb", *a], capture_output=True, timeout=60)
    return p.stdout if raw else p.stdout.decode(errors="replace")


def sh(c):
    return adb("shell", c)


def logs():
    return [l.split("R261", 1)[1].split(": ", 1)[-1] for l in adb("logcat", "-d", "-v", "brief", "-s", "R261:I").splitlines() if "R261" in l]


def state(tries=20, ok=lambda s: "page" in s):
    """두 번 같으면 자리를 잡은 것으로 본다."""
    last = None
    for _ in range(tries):
        time.sleep(0.7)
        got = [l for l in logs() if l.startswith("STATE ")]
        now = json.loads(got[-1][6:]) if got else None
        if now and now == last and ok(now):
            return now
        last = now
    print("#### 자리를 잡지 못함", last)
    return last or {}


def sent():
    return [json.loads(l[5:]) for l in logs() if l.startswith("SENT ")]


def shot(name=None):
    im = Image.open(io.BytesIO(adb("exec-out", "screencap", "-p", raw=True))).convert("RGB")
    if name:
        im.save(f"{OUT}/{name}.png")
    return im


def show(s, name):
    n = s.get(name)
    if not n:
        return "-"
    seen, whole = (n["b"] - n["t"]) / s["d"], n["h"] / s["d"]
    return f"{seen:.0f}/{whole:.0f}" + ("!" if seen < whole - 1 else "")


def start(site, wide=True):
    sh("am force-stop com.openpickle.app"); sh(f"cmd window user-rotation lock {int(wide)}"); time.sleep(1)
    adb("logcat", "-c")
    sh(f"am start -W -n com.openpickle.app/.ui.ReviewActivity --es site {site}")
    return state(40, lambda s: "page" in s and (s["W"] > s["H"]) == wide)


def middle(n):
    return int((n["l"] + n["r"]) / 2), int((n["t"] + n["b"]) / 2)


def press(at):
    sh(f"input tap {at[0]} {at[1]}")


def keyboard(s):
    press(middle(s["field"]))
    return state(20, lambda s: s["ime"] > 0 and "page" in s)


def size(name, wh, density):
    sh(f"wm size {wh}"); sh(f"wm density {density}"); time.sleep(6)
    print("####", name, sh("wm size").split()[-1], sh("wm density").split()[-1])


def fonts(name):
    for f in (1.0, 1.15, 1.3, 1.5, 2.0):
        sh(f"settings put system font_scale {f}"); time.sleep(3)
        for site in (SHORT, LONG):
            what = "짧은" if site == SHORT else "긴"
            s = start(site)
            if "field" not in s:
                print("#### 칸이 없음", name, f, what); shot(f"{name}-{f}-{what}-none"); continue
            a = f"{show(s, 'site')}"
            s = keyboard(s)
            d = s.get("d", 1)
            print(f"#### {name} {s.get('W', 0) / d:.0f}x{s.get('H', 0) / d:.0f}dp x{f} {what} | 쓰기 전 주소 {a} | 자판 {s.get('ime', 0) / d:.0f}dp 상태줄 {s.get('bar', 0) / d:.0f}dp 주소 {show(s, 'site')} 입력칸 {show(s, 'field')} 페이지 {show(s, 'page')}", flush=True)
            shot(f"{name}-{f}-{what}")


def taps(name):
    """화면의 그 점에 그려진 색이 말하는 자리와, 서버로 간 자리를 견준다."""
    s = state()
    p = s["page"]
    high = p["b"] - p["t"]
    fit = min((p["r"] - p["l"]) / 420, s["H"] / 800)
    for fx, fy in ((0.5, 0.5), (0.4, 0.2), (0.6, 0.85), (0.5, 0.95)):
        x = int((p["l"] + p["r"]) / 2 + (fx - 0.5) * 420 * fit * 0.8)
        y = int(p["t"] + fy * high)
        time.sleep(2.5)
        r, g, _ = shot().getpixel((x, y))
        before = len(sent())
        press((x, y)); time.sleep(1.5)
        got = sent()[before:]
        want = (r / 255, g / 255)
        good = len(got) == 1 and abs(got[0].get("x", 9) - want[0]) < 0.02 and abs(got[0].get("y", 9) - want[1]) < 0.02
        print(f"#### 누름 {name} ({x},{y}) 그려진 자리 {want[0]:.3f},{want[1]:.3f} 보낸 것 {got} {'맞음' if good else '다름'}", flush=True)


def turn(to):
    sh(f"cmd window user-rotation lock {to}")


def rotating():
    sh("settings put system font_scale 1.0"); time.sleep(3)
    s = start(SHORT)
    shot("taps-wide"); taps("가로")
    s = keyboard(state()); taps("가로 쓰는 중"); shot("taps-typing")
    sh("input keyevent 4"); time.sleep(2); taps("가로 다시 닫음")
    turn(0); state(30, lambda s: s["W"] < s["H"]); taps("세로로 돌림")
    s = keyboard(state()); taps("세로 쓰는 중"); sh("input keyevent 4"); time.sleep(2)
    turn(1); state(30, lambda s: s["W"] > s["H"]); taps("다시 가로")
    for gap in (0, 0.05, 0.15, 0.3, 0.6):
        for to in (0, 1):
            s = state(); time.sleep(2)
            x, y = middle(s["page"]); before = len(sent())
            subprocess.run(["adb", "shell", f"input tap {x} {y}; sleep {gap}; cmd window user-rotation lock {to}"], timeout=60)
            time.sleep(5)
            print(f"#### 돌리며 누름 {gap}초 뒤 {'가로' if to else '세로'}로 | 보낸 것 {sent()[before:]}", flush=True)
            state(30, lambda s: (s["W"] > s["H"]) == bool(to))


sh("settings put system accelerometer_rotation 0"); turn(1); time.sleep(3)
print("#### 자판", sh("settings get secure default_input_method").strip())
size("s25", "1080x2340", 480); fonts("s25"); rotating()
turn(1); size("p411", "1080x2400", 420); fonts("p411")
