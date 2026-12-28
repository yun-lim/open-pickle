import subprocess, sys, time
out = sys.argv[1]
def adb(*a, t=300): return subprocess.run(["adb", *a], capture_output=True, text=True, timeout=t).stdout
def log(): return [l.split("REV174", 1)[1].lstrip(" :") for l in adb("logcat", "-d", "-s", "REV174").splitlines() if "REV174" in l]
for turn, names in enumerate((("main", "head", "steady"), ("steady", "main", "head"), ("head", "steady", "main"))):
    for name in names:
        adb("install", "-r", f"emu/{name}.apk"); adb("shell", "cmd package compile -m speed -f com.openpickle.app")
        for case in ("stream-long", "stream-small"):
            adb("shell", "am force-stop com.openpickle.app"); adb("logcat", "-c")
            adb("shell", f"am start -W -n com.openpickle.app/com.openpickle.app.ui.RevActivity --es case {case}")
            for _ in range(60):
                if any("STREAM done" in l for l in log()): break
                time.sleep(2)
            for l in log():
                if l.startswith("STREAM") and "done" not in l: print(name, turn, case, l, flush=True)
