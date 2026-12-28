"""임시: 영상 붙여 보내기를 에뮬레이터에서 진짜 서버로 본다."""
import io, json, pathlib, re, sys, time, urllib.request
sys.path.insert(0, "android")
import chat_ui_smoke as smoke
from PIL import Image

HERE = pathlib.Path(__file__).parent
API = int(sys.argv[3])
QUICK = len(sys.argv) > 4


def get(path, raw=False):
    request = urllib.request.Request(f"http://127.0.0.1:{smoke.PORT}/api/v1{path}", headers={"Authorization": f"Bearer {smoke.TOKEN}"})
    body = urllib.request.urlopen(request).read()
    return body if raw else json.loads(body)


class Phone(smoke.Device):
    def ok(self, good, what, **more):
        self.checks.append(bool(good)); print("OK  " if good else "FAIL", what, more or "", flush=True)

    def nodes(self):
        for _ in range(5):
            try: return super().nodes()
            except Exception: time.sleep(1)
        return []

    def labels(self): return [t for n in self.nodes() for t in (n.get("text"), n.get("content-desc")) if t]
    def bounds(self, n): return tuple(map(int, re.findall(r"\d+", n.get("bounds"))))

    def box(self, label, exact=False):
        for n in self.nodes():
            for t in (n.get("text") or "", n.get("content-desc") or ""):
                if t == label or (not exact and re.search(label, t)): return self.bounds(n)

    def wait(self, label, exact=False, tries=30):
        for _ in range(tries):
            if (b := self.box(label, exact)): return b
            for blocker in ("Close app", "Got it", "Dismiss"):
                if (b := self.box(blocker, True)): self.at(b)
            time.sleep(0.5)
        self.ok(False, "waited for " + label, labels=self.labels()[:40]); self.shot("98-waited"); return None

    def at(self, b): self.shell("input", "tap", str((b[0] + b[2]) // 2), str((b[1] + b[3]) // 2))

    def press(self, label, exact=True):
        if (b := self.wait(label, exact)): self.at(b)
        time.sleep(1)

    def top(self):
        said = self.shell("dumpsys", "activity", "activities")
        found = re.search(r"(?:topResumedActivity|mResumedActivity)[:=]\s*ActivityRecord\{\S+ \S+ (\S+)", said)
        return found[1] if found else ""

    def push(self, name):
        # 안드로이드 10 에뮬레이터의 고르는 화면에는 Downloads 만 나온다.
        if API < 30: self.adb("push", str(HERE / "clips" / f"{name}.mp4"), f"/sdcard/Download/{name}.mp4"); time.sleep(3); return
        self.shell("rm -f /sdcard/Movies/*.mp4"); self.adb("push", str(HERE / "clips" / f"{name}.mp4"), f"/sdcard/Movies/{name}.mp4"); self.scan(name)

    def scan(self, name):
        if API >= 30: self.shell("content call --uri content://media/ --method scan_volume --arg external_primary; true")
        else:
            path = f"/storage/emulated/0/Movies/{name}.mp4"
            self.shell(f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{path}; true"); time.sleep(4)
            known = self.shell("content query --uri content://media/external/video/media --projection _data; true"); print("known videos", known.strip(), flush=True)
            if path not in known:
                print(self.shell(f"content insert --uri content://media/external/video/media --bind _data:s:{path} --bind mime_type:s:video/mp4; true"), flush=True)
                print("after insert", self.shell("content query --uri content://media/external/video/media --projection _data; true").strip(), flush=True)
        time.sleep(4)

    def attach(self, name, how):
        before = len(self.videos()); self.push(name); self.press("파일 첨부"); time.sleep(1)
        if name == "walk": self.shot("01-sheet")
        self.press(how); time.sleep(4); self.shot(f"02-{name}-picker"); print("picker", self.top(), self.labels()[:30], flush=True)
        if "photopicker" in self.top().lower():
            self.press("^Video", False); time.sleep(1); self.press("^(Add|Done)", False)
        else:
            if self.box("No items", True):
                self.press("Show roots"); time.sleep(1); print("roots", self.labels(), flush=True); self.press("Downloads"); time.sleep(3); print("downloads", self.labels(), flush=True); self.shot(f"02-{name}-root")
            self.press(f"^{name}.mp4", False)
        began = time.monotonic(); uploading = False
        for _ in range(60):
            said = self.labels()
            if any(t.endswith(", 올림") or t == "올림" for t in said): break
            if (stuck := [t for t in said if "못했습니다" in t or "다시 골라" in t]): self.ok(False, "upload", said=stuck); return None
            if not uploading and "올리는 중" in said: uploading = True; self.shot(f"03-{name}-uploading")
            time.sleep(0.3)
        print(f"#### {name}: 올리기까지 약 {time.monotonic() - began:.1f}초", flush=True); self.shot(f"04-{name}-draft")
        self.press("전송"); time.sleep(4); self.shot(f"05-{name}-sent")
        found = self.videos(); self.ok(len(found) == before + 1, f"{name}: one file on the server", count=len(found) - before)
        return found[0]["file"] if found else None

    def stops(self):
        """4K 영상에서 장면을 뽑는 중에 뺀다. 서버에 아무것도 가지 않아야 한다."""
        self.push("big"); self.press("파일 첨부"); time.sleep(1); self.press("파일 고르기"); time.sleep(4); self.press("^big.mp4", False)
        seen = []
        for _ in range(200):
            seen += [t for t in self.labels() if "장면" in t and t not in seen]
            if len(seen) >= 2: break
            time.sleep(0.3)
        self.shot("20-counting"); print("counted", seen, flush=True); self.ok(len(seen) >= 2, "the count goes up", seen=seen)
        during = self.load(); print("load during", during, flush=True)
        began = time.monotonic(); self.press("^big.mp4 빼기", False); gone = self.box("big.mp4") is None
        self.ok(gone, "the tile is gone", seconds=round(time.monotonic() - began, 1)); self.shot("21-removed")
        after = [self.load() for _ in range(6)]; print("load after", after, flush=True)
        time.sleep(150); log = (HERE / "out" / "server.log").read_text(errors="replace"); sent = log.count("/api/v1/files/video")
        self.ok(sent == 0 and "GET /api/v1" in log, "nothing was sent", sent=sent); self.ok(sum(after[-1].values()) < sum(during.values()) / 4, "the phone stops working on it", during=round(sum(during.values()), 1), after=[round(sum(a.values()), 1) for a in after])

    def load(self):
        """앱과 영상을 푸는 시스템 프로세스들이 5초 동안 쓴 CPU(%)."""
        def ticks():
            said = self.shell("for p in $(ps -A -o PID,NAME | grep -iE 'media|codec|openpickle' | while read a b; do echo $a; done); do cat /proc/$p/stat 2>/dev/null; done; true"); found = {}
            for line in said.splitlines():
                if ")" in line: head, rest = line.rsplit(")", 1); part = rest.split(); found[head.replace(" (", " ", 1)] = int(part[11]) + int(part[12])
            return found
        began = time.monotonic(); a = ticks(); time.sleep(5); b = ticks(); spent = time.monotonic() - began
        return {k: round((v - a.get(k, 0)) / spent, 1) for k, v in b.items() if v > a.get(k, 0)}

    def videos(self): return get("/conversations/conv_main/files?kind=video")["items"]

    def check(self, file, name, seconds, size):
        self.ok(abs(file["duration_ms"] - seconds * 1000) < 200, f"{name}: the length", ms=file["duration_ms"])
        self.ok((file["width"], file["height"]) == size, f"{name}: the size", size=(file["width"], file["height"]), bytes=file["size"], name=file["name"])
        off = []
        for n, at in enumerate(file["scenes_ms"]):
            picture = Image.open(io.BytesIO(get(f"/files/{file['id']}/scenes/{n}", raw=True))).convert("L"); w, h = picture.size
            shade = picture.getpixel((w // 8, h * 7 // 8)); seen = shade / 6.986; print(n, at, round(seen, 2), end="; ")
            if not at / 1000 - 1.3 < seen < at / 1000 + 0.4: off.append((at, round(seen, 2)))
        print(); self.ok(not off, f"{name}: every scene is from its time", scenes=len(file["scenes_ms"]), off=off)

    def open(self, shot):
        """맨 아래의 영상을 연다. 앞의 영상들은 원본을 지웠다."""
        cards = [self.bounds(n) for n in self.nodes() if "영상 · 0:24" in (n.get("text") or "") + (n.get("content-desc") or "")]
        if not cards: self.ok(False, "no video on the screen", labels=self.labels()[:30]); return ""
        self.at(max(cards, key=lambda b: b[1])); time.sleep(9); top = self.top(); self.shot(shot); print("opened", top, self.labels()[:15], flush=True); return top

    def go(self):
        self.shell("pm", "clear", smoke.APP); self.adb("reverse", f"tcp:{smoke.PORT}", f"tcp:{smoke.PORT}")
        for k, v in (("accelerometer_rotation", "0"), ("user_rotation", "0"), ("font_scale", "1.0")): self.shell("settings", "put", "system", k, v)
        self.shell("cmd uimode night no; true"); self.shell("run-as", smoke.APP, "mkdir", "-p", "shared_prefs")
        self.shell(f"pm grant {smoke.APP} android.permission.POST_NOTIFICATIONS 2>/dev/null; true"); self.shell("dumpsys", "deviceidle", "whitelist", "+" + smoke.APP)
        prefs = f'<map><string name="runtime_url">http://127.0.0.1:{smoke.PORT}</string><string name="api_token">{smoke.TOKEN}</string></map>'
        self.adb("shell", "-T", "run-as", smoke.APP, "tee", "shared_prefs/connection.xml", data=prefs.encode())
        self.shell("mkdir -p /sdcard/Movies"); self.launch(); self.wait("파일 첨부", True); time.sleep(3)

        if "stop" in sys.argv or "stoponly" in sys.argv: self.stops()
        if "stoponly" in sys.argv: return
        for name, how, seconds, size in (
            ("short", "사진·영상 고르기", 3, (1024, 576)), ("turned", "사진·영상 고르기", 24, (576, 1024)),
            ("big", "파일 고르기", 24, (1024, 576)), ("walk", "사진·영상 고르기", 24, (1024, 576)),
        ):
            if QUICK and name != "walk": continue
            if (file := self.attach(name, how)): self.check(file, name, seconds, size)
            elif QUICK: return
        self.ok(smoke.APP not in self.open("10-opened"), "the original opens in another app", top=self.top())
        self.shell("am", "force-stop", self.top().split("/")[0]); self.shell("am", "force-stop", smoke.APP); time.sleep(2); self.launch(); self.wait("파일 첨부", True); time.sleep(4)
        self.ok(smoke.APP not in self.open("11-opened-after-restart"), "the original opens after the app was closed", top=self.top()); time.sleep(3); self.shot("12-later")
        self.shell("am", "force-stop", self.top().split("/")[0]); time.sleep(1)
        self.adb("install", "-r", str(HERE / "viewer" / "viewer.apk")); self.shell("pm disable-user --user 0 com.google.android.apps.photos; true"); self.shell("am", "force-stop", smoke.APP); time.sleep(1); self.adb("logcat", "-c")
        self.launch(); self.wait("파일 첨부", True); time.sleep(4); self.open("12-viewer"); said = self.shell("logcat -d -v raw -s VIEWER:I; true"); print("viewer said", said.split("\n"), flush=True)
        played = re.search(r"length (\d+) at (\d+)", said); self.ok(played and int(played[1]) > 23000 and int(played[2]) > 500, "another app reads and plays the original after a restart", said=said.strip()[-200:])
        self.shell("am", "force-stop", "test.viewer"); time.sleep(1); self.launch(); time.sleep(3)
        if API >= 30: self.shell("rm -f /sdcard/Movies/walk.mp4"); self.scan("walk")
        else: self.shell("rm -f /sdcard/Download/walk.mp4")
        self.open("13-scenes"); self.ok(self.box("원본을 열 수 없어"), "without the original the scenes are shown")
        w, h = tuple(map(int, re.findall(r"(\d+)x(\d+)", self.shell("wm", "size"))[-1]))
        self.shell("input", "swipe", str(w * 4 // 5), str(h // 2), str(w // 5), str(h // 2), "300"); time.sleep(2)
        self.ok(self.box("장면 2/24"), "the next scene"); self.shot("14-next-scene"); self.shell("input", "keyevent", "KEYCODE_BACK"); time.sleep(1); self.ok(self.box("파일 첨부", True), "back to the chat")


out = pathlib.Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
phone = Phone(sys.argv[1], out)
try:
    phone.go()
except Exception as error:
    phone.shot("99-stopped"); print("FAIL stopped", repr(error), flush=True); raise
