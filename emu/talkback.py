import os, re, socket, subprocess, sys, time
out = sys.argv[1]
def adb(*a, t=60): return subprocess.run(["adb", *a], capture_output=True, text=True, timeout=t).stdout
def sh(c, t=60): return adb("shell", c, t=t)
def shot(name): open(f"{out}/{name}.png", "wb").write(subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True).stdout)
print("== 접근성 서비스가 든 패키지"); print(sh("pm list packages | grep -iE 'talkback|marvin|accessibility'"))
found = sh("cmd package query-services --brief -a android.accessibilityservice.AccessibilityService"); print(found)
service = next((w for w in found.split() if "talkback" in w.lower() and "/" in w), None)
if not service: print("TalkBack 없음"); sys.exit(3)
pkg, cls = service.split("/"); cls = pkg + cls if cls.startswith(".") else cls
print("version", sh(f"dumpsys package {pkg} | grep versionName"))
sh(f"pm grant {pkg} android.permission.POST_NOTIFICATIONS")
sh(f"settings put secure enabled_accessibility_services {pkg}/{cls}"); sh("settings put secure accessibility_enabled 1"); time.sleep(12)
print(adb("root")); time.sleep(5); adb("wait-for-device"); adb("logcat", "-G", "16M")
prefs = f"/data/user_de/0/{pkg}/shared_prefs/{pkg}_preferences.xml"
def service_on(on):
    sh(f"settings put secure enabled_accessibility_services {pkg + '/' + cls if on else 'null'}"); sh(f"settings put secure accessibility_enabled {int(on)}"); time.sleep(10 if on else 3)
service_on(False); sh(f"am force-stop {pkg}")
print(sh(f"ls -la /data/user_de/0/{pkg}/shared_prefs"))
text = sh(f"cat {prefs}")
if "</map>" not in text: text = "<?xml version='1.0' encoding='utf-8' standalone='yes' ?>\n<map>\n</map>\n"
text = re.sub(r'.*name="(pref_log_level|pref_tts_overlay)".*\n', "", text)
text = text.replace("</map>", '<string name="pref_log_level">2</string>\n<boolean name="pref_tts_overlay" value="true" />\n</map>')
open("/tmp/prefs.xml", "w").write(text); adb("push", "/tmp/prefs.xml", "/data/local/tmp/prefs.xml")
sh(f"cat /data/local/tmp/prefs.xml > {prefs}; chown $(stat -c %u:%g /data/user_de/0/{pkg}/shared_prefs) {prefs}; restorecon {prefs}")
service_on(True); print(sh(f"cat {prefs}")); shot("after-enable")
con = socket.create_connection(("127.0.0.1", 5554)); con.settimeout(3)
def say(line):
    con.sendall((line + "\n").encode()); buf = b""
    while not re.search(rb"(OK|KO.*)\r?\n", buf): buf += con.recv(4096)
    return buf.decode()
time.sleep(.5); con.recv(4096); print(say("auth " + open(os.path.expanduser("~/.emulator_console_auth_token")).read().strip()).strip()[-3:])
w, h = map(int, re.findall(r"(\d+)x(\d+)", sh("wm size"))[-1]); print("size", w, h)
def swipe():
    y = int(h * .8)
    for i in range(12):
        say(f"event mouse {int(w * (.25 + .05 * i))} {y} 0 1"); time.sleep(.012)
    say(f"event mouse {int(w * .85)} {y} 0 0")
def tap(x, y):
    say(f"event mouse {x} {y} 0 1"); time.sleep(.05); say(f"event mouse {x} {y} 0 0")
def logs(): return adb("logcat", "-d").splitlines()
seen = [0]
def news():
    lines = logs(); new = lines[seen[0]:]; seen[0] = len(lines); got = []
    for l in new:
        if "REV174" in l and "AT " not in l: got.append("  APP " + l.split("REV174", 1)[1].lstrip(" :"))
        m = re.search(r'Speaking fragment text "(.*?)"(?: with|$)', l)
        if m: got.append("  말 " + m.group(1))
    return got
def double(x, y): tap(x, y); time.sleep(.08); tap(x, y)
def menu():
    x, y = int(w * .3), int(h * .75)
    for i in range(10): say(f"event mouse {x} {y - int(h * .03 * i)} 0 1"); time.sleep(.01)
    top = y - int(h * .27)
    for i in range(10): say(f"event mouse {x + int(w * .05 * i)} {top} 0 1"); time.sleep(.01)
    say(f"event mouse {x + int(w * .45)} {top} 0 0")
def start(case):
    sh("am force-stop com.openpickle.app"); adb("logcat", "-c"); seen[0] = 0
    sh(f"am start -W -n com.openpickle.app/com.openpickle.app.ui.RevActivity --es case {case}"); time.sleep(7)
def until(words, name, most=14):
    for n in range(most):
        got = news(); print(name, n, *got, sep="\n", flush=True)
        if any(re.search(words, g) for g in got): shot(name); return True
        swipe(); time.sleep(3)
    shot(name + "-missing"); return False
def up():
    x = w // 2
    for i in range(12): say(f"event mouse {x} {int(h * (.8 - .03 * i))} 0 1"); time.sleep(.012)
    say(f"event mouse {x} {int(h * .44)} 0 0")
adb("install", "-r", "emu/head.apk", t=300)
for case, act in (("mixed", "받는 분 김"), ("table-only", "받는 분 이"), ("quote-first", "답입니다"), ("blank-cells", None), ("blank-row", None), ("link-cell", None), ("code-only", "val a"), ("fewer-and-more", None)):
    print("=====", case, flush=True); start(case)
    for n in range(14):
        got = news(); print("--", n, *got, sep="\n", flush=True)
        if act and any(re.search(act, g) for g in got):
            up(); time.sleep(3); print("-- 위로 쓸면", *news(), sep="\n"); double(w // 2, h // 2); time.sleep(3); print("-- 두 번 두드리면", *news(), sep="\n", flush=True)
        if any("마지막" in g for g in got): break
        swipe(); time.sleep(2.5)
    shot(case)
