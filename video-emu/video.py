"""Scratch: 비서가 만든 영상의 카드를 에뮬레이터에서 본다. 영상, 글, 서버는 모두 지어낸 것이다."""
import asyncio, pathlib, re, subprocess, sys, tempfile, time
sys.path.insert(0, "android")
import chat_ui_smoke as smoke
from aiohttp import web
from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
TMP = pathlib.Path(tempfile.mkdtemp())


def paint(w, h, words, tone):
    img = Image.new("RGB", (w, h)); d = ImageDraw.Draw(img)
    for y in range(h): t = y / h; d.line([(0, y), (w, y)], fill=tuple(int(c - 70 * t) for c in tone))
    r = min(w, h) // 8
    for i in range(3): cx = w * (2 * i + 1) // 6; d.ellipse([cx - r, h * 3 // 4 - r, cx + r, h * 3 // 4 + r], fill=(176, 108, 48), outline=(120, 66, 24), width=6)
    size = min(w, h) // 5
    while d.textlength(words, font=ImageFont.truetype(FONT, size)) > w * 0.86: size -= 2
    f = ImageFont.truetype(FONT, size); d.text(((w - d.textlength(words, font=f)) / 2, h * 0.25), words, font=f, fill=(90, 45, 15)); return img


def clip(w, h, seconds=5, rate="4M"):
    """앞 1초는 FIRST, 그 뒤는 LATER 라고 쓰인 영상."""
    a, b, out = TMP / f"a{w}.png", TMP / f"b{w}.png", TMP / f"{w}x{h}.mp4"
    paint(w, h, "FIRST SCENE", (250, 222, 180)).save(a); paint(w, h, "LATER", (170, 200, 250)).save(b)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-loop", "1", "-t", "1", "-i", a, "-loop", "1", "-t", str(seconds - 1), "-i", b, "-filter_complex", "[0][1]concat=n=2,fps=24,noise=alls=12:allf=t", "-c:v", "libx264", "-b:v", rate, "-pix_fmt", "yuv420p", out], check=True)
    return out.read_bytes()


class Fixture(smoke.Fixture):
    def __init__(self):
        super().__init__(); self.files, self.open, self.down, self.gets = {}, asyncio.Event(), False, []; self.open.set()

    def file(self, fid, name, data, kind="video", mime="video/mp4", **more):
        self.files[fid] = (data, mime)
        return dict(id=fid, name=name, mime=mime, kind=kind, size=len(data), created_at="2026-12-28T00:00:00+00:00", **{"width": None, "height": None, **more})

    async def answer(self, mid, text, *files):
        row = self.add("assistant", text); row.update(id=mid, attachments=list(files))
        await self.emit("chat.completed", dict(conversation_id=smoke.CHAT, task_id="t" + mid, message_id=mid, text=text, attachments=list(files)))

    async def handle(self, req):
        if req.path.startswith("/api/v1/files/"):
            fid = req.path.rsplit("/", 1)[1]; self.gets.append(fid); data, mime = self.files[fid]
            if mime == "video/mp4": await self.open.wait()
            if self.down: raise web.HTTPServiceUnavailable()
            return web.Response(body=data, content_type=mime)
        return await super().handle(req)


class Videos(smoke.Device):
    def check(self, ok, label, **more):
        self.checks.append(dict(ok=bool(ok), check=label, **more)); print("OK  " if ok else "FAIL", label, more or "", flush=True)

    def bounds(self, label):
        b = next((n.get("bounds") for n in self.nodes() if label in (n.get("text") or "") or label in (n.get("content-desc") or "")), None)
        return b and tuple(map(int, re.findall(r"\d+", b)))

    def seen(self, label): return self.bounds(label) is not None

    def wait(self, label):
        for _ in range(20):
            if (b := self.bounds(label)): return b
            # 에뮬레이터가 느려 런처가 멈췄다는 창이나 처음 여는 앱의 안내가 화면을 가린다.
            if (b := self.bounds("Close app") if self.bounds("isn't responding") else self.bounds("Got it")): self.shell("input", "tap", str((b[0] + b[2]) // 2), str((b[1] + b[3]) // 2))
            time.sleep(0.5)
        self.check(False, "waited for " + label, labels=[n.get("content-desc") or n.get("text") for n in self.nodes() if n.get("content-desc") or n.get("text")]); return (0, 0, 1, 1)

    def press(self, label):
        x1, y1, x2, y2 = self.wait(label); self.shell("input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2)); time.sleep(1.5)

    def top(self): return [l.strip() for l in self.shell("dumpsys", "activity", "activities").splitlines() if "ResumedActivity" in l][:2]

    def card(self, name):
        """카드에서 누를 수 있는 바깥 칸."""
        want = self.wait(name); best = None
        for n in self.nodes():
            if n.get("clickable") != "true": continue
            b = tuple(map(int, re.findall(r"\d+", n.get("bounds"))))
            if b[0] <= want[0] and b[1] <= want[1] and b[2] >= want[2] and b[3] >= want[3] and (best is None or b[3] - b[1] < best[3] - best[1]): best = b
        return best or want

    def run(self, fx, loop):
        do = lambda c: asyncio.run_coroutine_threadsafe(c, loop).result(60)
        def gate(on): loop.call_soon_threadsafe(fx.open.set if on else fx.open.clear); time.sleep(0.2)
        self.shell("pm", "clear", smoke.APP); self.adb("reverse", f"tcp:{smoke.PORT}", f"tcp:{smoke.PORT}")
        for k, v in (("accelerometer_rotation", "0"), ("user_rotation", "0"), ("font_scale", "1.0")): self.shell("settings", "put", "system", k, v)
        self.shell("cmd uimode night no; true"); self.shell("run-as", smoke.APP, "mkdir", "-p", "shared_prefs")
        self.shell(f"pm grant {smoke.APP} android.permission.POST_NOTIFICATIONS 2>/dev/null; true"); self.shell("dumpsys", "deviceidle", "whitelist", "+" + smoke.APP)
        prefs = f'<map><string name="runtime_url">http://127.0.0.1:{smoke.PORT}</string><string name="api_token">{smoke.TOKEN}</string></map>'
        self.adb("shell", "-T", "run-as", smoke.APP, "tee", "shared_prefs/connection.xml", data=prefs.encode())
        dp = int(re.findall(r"\d+", self.shell("wm", "density"))[-1]) / 160
        w, h = map(int, re.findall(r"(\d+)x(\d+)", self.shell("wm", "size"))[-1])
        wide, tall, big = clip(1280, 720), clip(540, 960), clip(1280, 704, 9, "10500k")
        print("sizes", len(wide), len(tall), len(big), flush=True)

        # 화면 밖의 영상은 받지 않는다.
        fx.add("user", "옛 영상 만들어 줘"); fx.add("assistant", "옛 영상입니다.").update(attachments=[fx.file("v0", "옛 영상.mp4", big)])
        for i in range(24): fx.add("user" if i % 2 == 0 else "assistant", f"지난 글 {i + 1}")
        self.launch(); self.wait("오픈 피클에게 메시지"); time.sleep(5)
        self.check(fx.gets == [], "a video above the screen is not fetched", gets=list(fx.gets)); self.shot("00-start")

        # 받기 전과 뒤에 자리가 같다. 그 사이에도 사진은 온다.
        gate(False); do(fx.answer("m1", "빵집 소개 영상을 만들었습니다.", fx.file("v1", "빵집 소개.mp4", wide))); time.sleep(3)
        before, line = self.card("빵집 소개.mp4"), self.wait("빵집 소개 영상을 만들었습니다."); self.shot("01-waiting")
        buf = TMP / "p.png"; paint(1200, 600, "PHOTO", (190, 230, 190)).save(buf)
        do(fx.answer("m2", "사진도 있습니다.", fx.file("p1", "사진.png", buf.read_bytes(), kind="image", mime="image/png", width=1200, height=600))); time.sleep(3)
        self.shot("02-photo-does-not-wait"); self.check(fx.gets == ["v1", "p1"], "a photo does not wait for a video", gets=list(fx.gets))
        before, line = self.card("빵집 소개.mp4"), self.wait("빵집 소개 영상을 만들었습니다.")
        gate(True); time.sleep(4); after, line2 = self.card("빵집 소개.mp4"), self.wait("빵집 소개 영상을 만들었습니다."); self.shot("03-first-scene")
        self.check((before, line) == (after, line2) and after[3] - after[1] > 200 * dp, "nothing moves when the first scene arrives", card=after, dp=[round((after[2] - after[0]) / dp), round((after[3] - after[1]) / dp)])
        self.check(self.seen("영상 · "), "the label says it is a video")

        # 누르면 폰의 영상 앱으로 열고 다시 받지 않는다.
        x1, y1, x2, y2 = after; self.shell("input", "tap", str((x1 + x2) // 2), str(y1 + int(90 * dp))); time.sleep(5); top = self.top(); self.shot("04-opened")
        self.check(top and smoke.APP + "/" not in top[0], "a tap opens another app", top=top); self.check(fx.gets.count("v1") == 1, "opening does not fetch it again")
        if smoke.APP + "/" not in (self.top() or [""])[0]: self.shell("input", "keyevent", "KEYCODE_BACK"); time.sleep(2)
        if smoke.APP + "/" not in (self.top() or [""])[0]: self.launch(); time.sleep(2)

        # 사진첩
        saved = lambda: [r for r in self.shell("content", "query", "--uri", "content://media/external/video/media", "--projection", "_display_name:relative_path:is_pending:_size:mime_type").splitlines() if "Row" in r]
        old = saved(); self.press("빵집 소개.mp4 사진첩에 저장"); self.press("빵집 소개.mp4 사진첩에 저장"); time.sleep(1); self.shot("05-saved"); new = [r for r in saved() if r not in old]
        self.check(len(new) == 1 and "is_pending=0" in new[0] and f"_size={len(wide)}" in new[0] and "Movies/" in new[0], "the video is saved once, whole", rows=new)
        self.check(self.seen("사진첩에 저장했습니다."), "saving says it is done")
        self.press("빵집 소개.mp4 다른 앱으로 보내기"); time.sleep(3); self.shot("06-share"); self.check(any("hooser" in l or "esolver" in l for l in self.top()), "the share sheet opens", top=self.top()); self.shell("input", "keyevent", "KEYCODE_BACK"); time.sleep(2)

        do(fx.answer("m3", "세로 영상입니다.", fx.file("v2", "세로 영상.mp4", tall))); time.sleep(4); self.shot("07-tall")
        do(fx.answer("m4", "읽지 못하는 영상입니다.", fx.file("v3", "깨진 영상.mp4", b"\0\0\0\x18ftypisom" + bytes(4000)))); time.sleep(4); self.shot("08-unreadable")
        b = self.card("깨진 영상.mp4"); self.check(40 < (b[3] - b[1]) / dp < 90, "an unreadable video is a plain file card", height=round((b[3] - b[1]) / dp))
        fx.down = True; do(fx.answer("m5", "받지 못한 영상입니다.", fx.file("v4", "받지 못한 영상.mp4", wide))); time.sleep(4)
        b = self.card("받지 못한 영상.mp4"); self.check(40 < (b[3] - b[1]) / dp < 90, "a video that did not arrive is a plain file card", height=round((b[3] - b[1]) / dp))
        self.press("받지 못한 영상.mp4 다른 앱으로 보내기"); self.shot("09-not-fetched"); self.check(self.seen("파일을 받지 못했습니다"), "it says why"); fx.down = False

        # 위로 올리면 그때 받는다.
        for i in range(12):
            if "v0" in fx.gets: break
            self.shell("input", "swipe", str(w // 2), str(h * 3 // 10), str(w // 2), str(h * 6 // 10), "500"); time.sleep(1)
        time.sleep(5); self.shot("10-old-video"); self.check(fx.gets.count("v0") == 1 and self.seen("옛 영상.mp4"), "it is fetched when it is on the screen", gets=list(fx.gets))

        self.shell("cmd uimode night yes; true"); time.sleep(4); self.shot("11-dark")
        self.shell("settings", "put", "system", "font_scale", "1.6"); time.sleep(5); self.shot("12-dark-large"); self.shell("cmd uimode night no; true"); time.sleep(4); self.shot("13-large")
        self.shell("settings", "put", "system", "font_scale", "1.0"); time.sleep(2)


smoke.Device, smoke.Fixture = Videos, Fixture
asyncio.run(smoke.main())
