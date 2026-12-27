"""Scratch: 실제 서버와 가짜 모델로 앱의 첨부를 에뮬레이터에서 처음부터 끝까지 써 본다."""
import io, json, os, re, subprocess, sys, time, urllib.request, xml.etree.ElementTree as E
from PIL import Image
PKG, TOKEN, OUT = "com.openpickle.app", "att-smoke-token-0123456789", sys.argv[1]
os.makedirs(OUT, exist_ok=True); R = []
def adb(*a, data=None): return subprocess.run(["adb", *a], input=data, capture_output=True, timeout=90).stdout
def sh(*a): return adb("shell", *a).decode("utf8", "ignore")
def shot(n): open(f"{OUT}/{n}.png", "wb").write(adb("exec-out", "screencap", "-p"))
def log(name, ok, note=""):
    R.append(dict(check=name, ok=bool(ok), note=str(note)[:900])); print("OK  " if ok else "FAIL", name, "|", str(note)[:900], flush=True)
    json.dump(R, open(f"{OUT}/results.json", "w"), ensure_ascii=False, indent=1)
def get(path, raw=False):
    q = urllib.request.Request("http://127.0.0.1:8000/api/v1" + path, headers={"Authorization": "Bearer " + TOKEN})
    with urllib.request.urlopen(q, timeout=10) as r: b = r.read(); return b if raw else json.loads(b)
def nodes():
    for _ in range(8):
        sh("uiautomator", "dump", "/sdcard/u.xml"); x = adb("exec-out", "cat", "/sdcard/u.xml")
        if x.startswith(b"<?xml"):
            found = list(E.fromstring(x).iter("node"))
            stuck = next((n.get("text") for n in found if "isn't responding" in (n.get("text") or "")), None)
            if stuck is None: return found
            # 느린 에뮬레이터의 다른 앱이 멈췄다는 창이다. 우리 앱이면 실패로 남긴다.
            print("dialog:", stuck, flush=True)
            if "Pickle" in stuck or "피클" in stuck: log("our app keeps responding", False, stuck)
            x, y = center(next(n for n in found if n.get("text") == "Wait")); sh("input", "tap", str(x), str(y))
        time.sleep(1)
    return []
def label(n): return n.get("text") or n.get("content-desc") or ""
def seen(): return [label(n) for n in nodes() if label(n)]
def find(pattern, t=20):
    end = time.time() + t
    while time.time() < end:
        for n in nodes():
            if re.search(pattern, n.get("text") or "") or re.search(pattern, n.get("content-desc") or ""): return n
        time.sleep(.5)
def center(n): a, b, c, d = map(int, re.findall(r"\d+", n.get("bounds"))); return (a + c) // 2, (b + d) // 2
def tap(pattern, t=20):
    n = find(pattern, t)
    if n is None: log(f"found {pattern}", False, seen()); shot("missing-" + re.sub(r"\W+", "", pattern)[:20]); return False
    x, y = center(n); sh("input", "tap", str(x), str(y)); time.sleep(1.2); return True
def say(text):
    tap("^오픈 피클에게 메시지$"); time.sleep(.6); sh("input", "text", text); time.sleep(.6); tap("^전송$"); time.sleep(.5)
    if "mInputShown=true" in sh("dumpsys", "input_method"): sh("input", "keyevent", "4")
def messages():
    out = []
    for c in reversed(get("/conversations")["items"]): out += [m for m in get(f"/chat/messages?conversation_id={c['id']}")["items"] if m["role"] in ("user", "assistant")]
    return out
def wait_messages(n, t=25):
    end = time.time() + t
    while time.time() < end:
        m = messages()
        if len(m) >= n: return m
        time.sleep(.5)
    return messages()

def main():
    sh("pm", "clear", PKG); adb("reverse", "tcp:8000", "tcp:8000"); sh("run-as", PKG, "mkdir", "-p", "shared_prefs")
    sh("pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS"); sh("dumpsys", "deviceidle", "whitelist", "+" + PKG)
    prefs = f'<map><string name="runtime_url">http://127.0.0.1:8000</string><string name="api_token">{TOKEN}</string></map>'
    adb("shell", "-T", "run-as", PKG, "tee", "shared_prefs/connection.xml", data=prefs.encode())
    sh("am", "start", "-W", "-n", PKG + "/.MainActivity"); time.sleep(3); shot("01-empty")

    tap("^파일 첨부$"); time.sleep(1); shot("02-sheet"); tap("^사진 고르기$"); time.sleep(3); shot("03-picker")
    picks = [n for n in nodes() if re.search(r"taken on|Photo|Media", n.get("content-desc") or "")]; print(seen(), flush=True)
    for n in picks[:2]: x, y = center(n); sh("input", "tap", str(x), str(y)); time.sleep(.8)
    shot("04-picked"); tap(r"^(Add|Done|Select)( \(\d+\))?$"); time.sleep(5); shot("05-draft"); s = seen()
    log("chosen photos appear above the input", sum(", 올림" in x for x in s) == 2, s)
    say("what"); m = wait_messages(2); time.sleep(2); shot("06-sent"); a = m[0]["attachments"] if m else []
    log("both photos are sent with the text", len(a) == 2 and m[0]["text"] == "what" and "사진 2장" in m[1]["text"], m)
    for f in a:
        im = Image.open(io.BytesIO(get(f"/files/{f['id']}", raw=True))); ex = im.getexif()
        px = im.convert("RGB").getpixel((im.width // 2, im.height // 10))
        log(f"photo {f['name']} is a small upright JPEG without its location", im.format == "JPEG" and max(im.size) <= 2048 and not ex.get_ifd(0x8825) and (im.size[1] > im.size[0]) and px[0] > 180 and px[2] < 90, (im.format, im.size, dict(ex), px, f["size"]))
    print(seen(), flush=True)

    tap("^파일 첨부$"); tap("^파일 고르기$"); time.sleep(3); shot("07-files")
    if find("contract.pdf", 6) is None: tap("Show roots"); tap("^Downloads$"); time.sleep(2); shot("07b-downloads")
    tap("contract.pdf"); time.sleep(4); shot("08-pdf-draft"); s = seen(); log("a PDF is ready to send without any text", any("contract.pdf" in x for x in s), s)
    tap("^전송$"); m = wait_messages(4); time.sleep(2); shot("09-pdf-sent")
    log("a message can be only a file", len(m) >= 4 and m[2]["text"] == "" and m[2]["attachments"][0]["kind"] == "pdf", m[2:4]); s = seen()
    log("the card shows name, kind and size", any(x == "contract.pdf" for x in s) and any(x.startswith("PDF · ") for x in s), s)

    for name, reason in (("big.txt", "20MB"), ("report.docx", "만 올릴 수 있습니다")):
        tap("^파일 첨부$"); tap("^파일 고르기$"); time.sleep(3)
        if find(re.escape(name), 5) is None: tap("Show roots"); tap("^Downloads$"); time.sleep(2)
        tap(re.escape(name)); time.sleep(5); s = seen(); shot("10-" + name.split(".")[0]); log(f"{name} is refused with a reason", any(name in x and reason in x for x in s), s)
        n = find("^전송$"); log("nothing is sent while a file failed", n is not None and n.get("enabled") in ("false", "true"), (n is not None and n.get("enabled"), n is not None and n.get("clickable")))
        tap(re.escape(name) + " 빼기"); time.sleep(1)
    s = seen(); log("removed files leave the input", not any("빼기" in x for x in s), s)

    say("make"); m = wait_messages(6); time.sleep(3); shot("11-made"); s = seen()
    log("files made by the assistant are shown as cards", any("1월 가계부.xlsx" == x for x in s) and any(x.startswith("엑셀") for x in s) and any("장보기 목록.txt" == x for x in s), (m[4:6], s))
    tap("^장보기 목록.txt$"); time.sleep(4); shot("12-opened"); s = seen(); top = sh("dumpsys", "activity", "activities"); r = re.search(r"topResumedActivity=.*", top); log("a text file opens in another app", "두부" in " ".join(s) or (r and PKG not in r[0]), (r and r[0], s[:20])); sh("input", "keyevent", "4"); time.sleep(1)
    if find("^오픈 피클에게 메시지$", 4) is None: sh("am", "start", "-n", PKG + "/.MainActivity"); time.sleep(2)
    tap("^1월 가계부.xlsx$"); time.sleep(3); shot("13-no-viewer"); s = seen(); log("no viewer is explained", any("열 앱이 없습니다" in x for x in s), s)
    tap("가계부.xlsx 다른 앱으로 보내기"); time.sleep(4); shot("14-share"); s = seen(); log("the file can be sent to another app", any("가계부" in x or "Share" in x or "Sharing" in x for x in s) and find("^오픈 피클에게 메시지$", 2) is None, s[:25]); sh("input", "keyevent", "4"); time.sleep(1)

    tap("^파일 첨부$"); tap("^사진 찍기$"); time.sleep(6); shot("15-camera"); print(seen(), flush=True)
    for p in ("^(NEXT|Next)$", "(?i)^(allow|while using the app)$"):
        for _ in range(3):
            if find(p, 2) is None: break
            tap(p)
    tap("(?i)shutter|take photo|capture", 10); time.sleep(4); shot("16-taken"); print(seen(), flush=True); tap("(?i)^(done|ok|confirm|accept)$|done", 10); time.sleep(5); shot("17-camera-draft"); s = seen()
    ok = any("photo-" in x and ", 올림" in x for x in s); log("a new photo from the camera is attached", ok, s)
    if ok: say("camera"); m = wait_messages(8); log("the camera photo reaches the server", len(m) >= 8 and m[6]["attachments"][0]["kind"] == "image", m[6:8])

    sh("am", "force-stop", PKG); sh("run-as", PKG, "rm", "-rf", "cache/attachments"); sh("am", "start", "-W", "-n", PKG + "/.MainActivity"); time.sleep(6); shot("18-restored")
    for _ in range(4): sh("input", "swipe", "540", "700", "540", "1900", "300"); time.sleep(.6)
    time.sleep(2); shot("19-restored-top"); s = seen(); log("photos and files come back after a restart", any(x.startswith("사진 ") for x in s), s)
    sh("cmd", "uimode", "night", "yes"); time.sleep(3); shot("20-dark"); sh("cmd", "uimode", "night", "no"); sh("settings", "put", "system", "font_scale", "1.6"); time.sleep(4); shot("21-large-text"); sh("settings", "put", "system", "font_scale", "1.0")
try: main()
except Exception as e: log("script stopped", False, repr(e)); shot("99-stopped"); raise
