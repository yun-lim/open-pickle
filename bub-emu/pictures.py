"""Scratch: 비서가 보낸 그림을 에뮬레이터에서 본다. 글, 그림, 서버는 모두 지어낸 것이다."""
import asyncio, io, re, sys, time
sys.path.insert(0, "android"); sys.path.insert(0, "bub-emu")
import chat_ui_smoke as smoke
from aiohttp import web
from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def paint(w, h, words):
    img = Image.new("RGB", (w, h)); d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h; d.line([(0, y), (w, y)], fill=(int(250 - 30 * t), int(222 - 70 * t), int(180 - 90 * t)))
    s = min(w, h)
    for i in range(max(1, round(w / h * 3))):
        cx = int((i + 0.5) * w / max(1, round(w / h * 3))); r = int(s * 0.12); d.ellipse([cx - r * 1.5, h * 0.78 - r, cx + r * 1.5, h * 0.78 + r], fill=(176, 108, 48), outline=(120, 66, 24), width=max(2, s // 120))
    d.rectangle([6, 6, w - 7, h - 7], outline=(90, 45, 15), width=max(4, s // 60))
    size = s // 5
    while d.textlength(words, font=ImageFont.truetype(FONT, size)) > w * 0.86: size -= 2
    f = ImageFont.truetype(FONT, size); d.text(((w - d.textlength(words, font=f)) / 2, h * 0.3), words, font=f, fill=(90, 45, 15))
    out = io.BytesIO(); img.save(out, "PNG"); return out.getvalue()


class Fixture(smoke.Fixture):
    def __init__(self):
        super().__init__(); self.files, self.open, self.down, self.gets = {}, asyncio.Event(), False, 0; self.open.set()

    def file(self, fid, name, w, h, words, sized=True):
        data = paint(w, h, words); self.files[fid] = data
        return dict(id=fid, name=name, mime="image/png", kind="image", size=len(data), created_at="2026-12-27T00:00:00+00:00", **(dict(width=w, height=h) if sized else {}))

    async def answer(self, mid, text, *files, role="assistant"):
        row = self.add(role, text); row.update(id=mid, attachments=list(files))
        if role == "user": await self.emit("chat.accepted", dict(conversation_id=smoke.CHAT, task_id="t" + mid, message_id=mid))
        else: await self.emit("chat.completed", dict(conversation_id=smoke.CHAT, task_id="t" + mid, message_id=mid, text=text, attachments=list(files)))

    async def handle(self, req):
        if req.path.startswith("/api/v1/files/"):
            self.gets += 1; await self.open.wait()
            if self.down: raise web.HTTPServiceUnavailable()
            return web.Response(body=self.files[req.path.rsplit("/", 1)[1]], content_type="image/png")
        return await super().handle(req)


class Pictures(smoke.Device):
    def check(self, ok, label, **more):
        self.checks.append(dict(ok=bool(ok), check=label, **more)); print("OK  " if ok else "FAIL", label, more or "", flush=True)

    def bounds(self, label):
        b = next((n.get("bounds") for n in self.nodes() if label in (n.get("text") or "") or label in (n.get("content-desc") or "")), None)
        return b and tuple(map(int, re.findall(r"\d+", b)))

    def seen(self, label): return self.bounds(label) is not None

    def wait(self, label):
        for _ in range(20):
            if (b := self.bounds(label)): return b
            time.sleep(0.5)
        self.check(False, "waited for " + label, labels=[n.get("content-desc") or n.get("text") for n in self.nodes() if n.get("content-desc") or n.get("text")]); return (0, 0, 1, 1)

    def press(self, label):
        x1, y1, x2, y2 = self.wait(label); self.shell("input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2)); time.sleep(1.5)

    def run(self, fx, loop):
        do = lambda c: asyncio.run_coroutine_threadsafe(c, loop).result(60)
        def gate(on): loop.call_soon_threadsafe(fx.open.set if on else fx.open.clear); time.sleep(0.2)
        self.shell("pm", "clear", smoke.APP); self.adb("reverse", f"tcp:{smoke.PORT}", f"tcp:{smoke.PORT}")
        for k, v in (("accelerometer_rotation", "0"), ("user_rotation", "0")): self.shell("settings", "put", "system", k, v)
        self.shell("cmd", "uimode", "night", "no"); self.shell("run-as", smoke.APP, "mkdir", "-p", "shared_prefs")
        self.shell("pm", "grant", smoke.APP, "android.permission.POST_NOTIFICATIONS"); self.shell("dumpsys", "deviceidle", "whitelist", "+" + smoke.APP)
        prefs = f'<map><string name="runtime_url">http://127.0.0.1:{smoke.PORT}</string><string name="api_token">{smoke.TOKEN}</string></map>'
        self.adb("shell", "-T", "run-as", smoke.APP, "tee", "shared_prefs/connection.xml", data=prefs.encode())
        for i in range(12): fx.add("user" if i % 2 == 0 else "assistant", f"지난 글 {i + 1}")
        self.launch(); self.wait("오픈 피클에게 메시지"); time.sleep(2)

        def arrives(shot, mid, text, file, ratio=None):
            """그림을 붙들어 둔 채 자리를 재고, 그림이 온 뒤와 견준다."""
            gate(False); do(fx.answer(mid, text, file)); time.sleep(2); before, line = self.wait("사진 " + file["name"]), self.wait(text); self.shot(shot + "-a-waiting")
            gate(True); time.sleep(3); after, line2 = self.wait("사진 " + file["name"]), self.wait(text); self.shot(shot + "-b-shown")
            self.check(line == line2, "the text does not move when the picture arrives", name=file["name"], text=line, icon=before, picture=after)
            w, h = after[2] - after[0], after[3] - after[1]; self.check(ratio is None or abs(w / h - ratio) < 0.03, "the whole picture is shown in its shape", size=(w, h), ratio=round(w / h, 3)); return after

        arrives("01-banner", "m1", "배너를 만들었습니다.", fx.file("f1", "빵집 오픈 배너.png", 1536, 512, "BAKERY OPEN  9 AM"), 3)
        arrives("02-tall", "m2", "포스터를 만들었습니다.", fx.file("f2", "세로 포스터.png", 768, 1344, "OPEN"), 768 / 1344)
        arrives("03-no-size", "m3", "크기를 모르는 그림입니다.", fx.file("f3", "옛 배너.png", 1536, 512, "OLD BANNER", sized=False))
        do(fx.answer("m4", "세 가지로 만들었습니다.", fx.file("f4", "하나.png", 1536, 512, "ONE"), fx.file("f5", "둘.png", 1024, 1024, "TWO"), fx.file("f6", "셋.png", 768, 1344, "THREE"))); time.sleep(3); self.shot("04-three")
        do(fx.answer("m5", "이 사진 배경을 바꿔 줘", fx.file("f7", "내 사진.png", 1536, 512, "MY PHOTO"), role="user")); time.sleep(3); self.shot("05-mine")

        fx.down = True; do(fx.answer("m6", "다시 만들었습니다.", fx.file("f8", "배너 2.png", 1536, 512, "GRAND OPEN"))); time.sleep(3); self.shot("06-failed"); self.check(self.seen("사진을 받지 못했습니다"), "a picture that did not arrive says so")
        fx.down = False; self.press("사진을 받지 못했습니다"); time.sleep(2); self.shot("07-again"); self.check(self.seen("사진 배너 2.png"), "tapping it fetches again")

        self.press("사진 배너 2.png"); self.shot("08-full"); self.check(self.seen("사진첩에 저장") and self.seen("다른 앱으로 보내기"), "a tap opens the picture")
        self.check(not self.seen("오픈 피클에게 메시지") and not self.seen("다시 만들었습니다."), "screen readers do not reach the chat underneath")
        x1, y1, x2, y2 = self.wait("사진 배너 2.png"); x, y = (x1 + x2) // 2, (y1 + y2) // 2
        self.shell(f"input tap {x} {y} & sleep 0.12; input tap {x} {y}; wait"); time.sleep(1.5); self.shot("09-zoomed"); self.shell("input", "swipe", str(x + 300), str(y), str(x - 300), str(y), "400"); time.sleep(1); self.shot("10-moved")
        photos = lambda: [r for r in self.shell("content", "query", "--uri", "content://media/external/images/media", "--projection", "_display_name:relative_path:is_pending:_size").splitlines() if "Row" in r]
        before = photos(); self.press("사진첩에 저장"); self.press("사진첩에 저장"); self.shot("11-saved"); new = [r for r in photos() if r not in before]
        self.check(len(new) == 1 and "is_pending=0" in new[0] and f"_size={len(fx.files['f8'])}" in new[0], "the picture is saved once, whole", rows=new); self.check(self.seen("사진첩에 저장했습니다."), "saving says it is done")
        self.press("다른 앱으로 보내기"); time.sleep(3); self.shot("12-share"); top = [l.strip() for l in self.shell("dumpsys", "activity", "activities").splitlines() if "ResumedActivity" in l][:2]; self.check(any("hooser" in l for l in top), "the share sheet opens", top=top)
        self.shell("input", "keyevent", "KEYCODE_BACK"); time.sleep(1.5)
        self.shell("settings", "put", "system", "user_rotation", "1"); time.sleep(4); self.shot("13-landscape"); self.check(self.seen("대화로 돌아가기"), "turning the phone keeps the picture open")
        self.check(self.seen("사진첩에 저장했습니다."), "turning keeps saying it is saved"); self.press("사진첩에 저장"); time.sleep(1); self.check(len(photos()) == len(before) + 1, "saving again after turning adds nothing", rows=photos())
        self.shell("input", "keyevent", "KEYCODE_BACK"); time.sleep(1.5); self.shot("14-landscape-chat"); self.check(not self.seen("대화로 돌아가기"), "back returns to the chat")
        self.shell("settings", "put", "system", "user_rotation", "0"); time.sleep(3)
        self.shell("cmd", "uimode", "night", "yes"); time.sleep(3); self.shot("15-dark"); self.press("사진 배너 2.png"); self.shot("16-dark-full"); self.press("대화로 돌아가기"); self.check(not self.seen("대화로 돌아가기"), "close returns to the chat")
        # 저장 공간이 모자라 쓰다 만 파일을 흉내 낸다. 진짜 그림의 앞 3분의 1만 남긴다.
        self.shell("am", "force-stop", smoke.APP); cut = fx.files["f8"][: len(fx.files["f8"]) // 3]; path = self.shell("run-as", smoke.APP, "find", "cache/attachments/f8", "-type", "f"); self.adb("shell", "-T", "run-as", smoke.APP, "tee", f"'{path}'", data=cut)
        gets = fx.gets; self.launch(); self.wait("사진을 받지 못했습니다"); time.sleep(1); self.shot("18-cut-file"); self.press("사진을 받지 못했습니다"); time.sleep(2); self.shot("19-fetched-again")
        self.check(self.seen("사진 배너 2.png") and not self.seen("사진을 받지 못했습니다"), "a cut file is thrown away and fetched again", asked=fx.gets - gets)
        w, h = map(int, re.findall(r"(\d+)x(\d+)", self.shell("wm", "size"))[-1])
        for i in range(3): self.shell("input", "swipe", str(w // 2), str(h * 3 // 10), str(w // 2), str(h * 7 // 10), "300")
        time.sleep(2); self.shot("17-scrolled-up"); self.shell("cmd", "uimode", "night", "no")


smoke.Device, smoke.Fixture = Pictures, Fixture
asyncio.run(smoke.main())
