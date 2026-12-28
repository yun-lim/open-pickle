"""임시: 맡긴 일의 목록을 에뮬레이터에서 진짜 서버로 본다."""
import pathlib, re, sys, time
sys.path.insert(0, "android")
import chat_ui_smoke as smoke

HERE = pathlib.Path(__file__).parent


class Phone(smoke.Device):
    def ok(self, good, what, **more):
        self.checks.append(bool(good)); print("OK  " if good else "FAIL", what, more or "", flush=True)

    def nodes(self):
        for _ in range(5):
            try: return super().nodes()
            except Exception: time.sleep(1)
        return []

    def labels(self): return [t for n in self.nodes() for t in (n.get("text"), n.get("content-desc")) if t]

    def box(self, label, exact=False):
        for n in self.nodes():
            for t in (n.get("text") or "", n.get("content-desc") or ""):
                if t == label or (not exact and re.search(label, t)): return tuple(map(int, re.findall(r"\d+", n.get("bounds"))))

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
        time.sleep(1.5)

    def sheet(self): self.press("설정"); self.press("맡긴 일"); self.wait("끝난 일", True)

    def go(self):
        self.shell("pm", "clear", smoke.APP); self.adb("reverse", f"tcp:{smoke.PORT}", f"tcp:{smoke.PORT}")
        for k, v in (("accelerometer_rotation", "0"), ("user_rotation", "0"), ("font_scale", "1.0")): self.shell("settings", "put", "system", k, v)
        self.shell("cmd uimode night no; true"); self.shell("run-as", smoke.APP, "mkdir", "-p", "shared_prefs")
        self.shell(f"pm grant {smoke.APP} android.permission.POST_NOTIFICATIONS 2>/dev/null; true"); self.shell("dumpsys", "deviceidle", "whitelist", "+" + smoke.APP)
        prefs = f'<map><string name="runtime_url">http://127.0.0.1:{smoke.PORT}</string><string name="api_token">{smoke.TOKEN}</string></map>'
        self.adb("shell", "-T", "run-as", smoke.APP, "tee", "shared_prefs/connection.xml", data=prefs.encode())
        self.launch(); self.wait("파일 첨부", True); time.sleep(4)

        said = self.labels(); self.shot("00-chat"); self.ok(any("맡긴 일 무선 청소기 비교" in t for t in said) and not any("제주 항공권" in t for t in said), "the old job has no line in the chat yet", said=said[-12:])
        self.press("설정"); time.sleep(2); self.shot("01-settings"); self.ok(self.box("2개 남음", True), "the row says two are left", labels=self.labels()[:30])
        self.press("맡긴 일"); self.wait("끝난 일", True); self.shot("02-jobs"); said = self.labels(); print("sheet", said, flush=True)
        self.ok(any("맡긴 일 무선 청소기 비교" in t for t in said) and any("물어보고 멈춤" in t for t in said) and any("끝내지 못함" in t for t in said), "running and ended ones")
        self.press("강릉 숙소 찾기"); time.sleep(0.5); self.shot("03-result"); said = self.labels(); print("result", said, flush=True)
        self.ok(any("세인트존스: 31만 원" in t for t in said) and "끝난 일" not in said and "글 41" in said, "the old result is on the screen")
        time.sleep(3); self.shot("04-later"); self.ok(self.box("세인트존스: 31만 원"), "it stays there")

        self.sheet(); self.press("부모님 선물 고르기"); time.sleep(2); said = self.labels(); self.ok(any("예산은 얼마까지인가요" in t for t in said) and "글 121" in said, "another old result", said=said[:12]); self.shot("05-another")
        self.sheet(); self.press("맡긴 일 제주 항공권 지켜보기", False); self.shot("05b-old-open"); self.press("제주 항공권 지켜보기 멈추기"); time.sleep(3); self.shot("05c-old-stopped"); said = self.labels()
        self.ok(any(t.startswith("멈춤 · 오늘") for t in said) and not any("맡긴 일 제주 항공권" in t for t in said) and any("맡긴 일 무선 청소기 비교" in t for t in said), "the old job stops from the list alone", said=said[:20])
        self.press("닫기")
        self.sheet(); self.press("맡긴 일 무선 청소기 비교", False); self.wait("무선 청소기 비교 멈추기", True); self.shot("06-open"); before = self.labels(); time.sleep(12); after = self.labels()
        self.ok(before != after, "the steps go on while it is open"); self.shot("07-moves")
        self.press("무선 청소기 비교 멈추기"); time.sleep(3); self.shot("08-stopped"); said = self.labels(); self.ok(any(t.startswith("멈춤 · 오늘") for t in said) and "지금 하는 일" not in said, "stopped", said=said[:20])
        self.press("무선 청소기 비교"); time.sleep(2); self.shot("09-stop-result"); self.ok(self.box("맡기신 일을 멈췄습니다: 무선 청소기 비교"), "its result")

        self.sheet(); self.shell("am", "start", "-n", f"{smoke.APP}/.MainActivity", "--es", "task_id", "none"); time.sleep(3); said = self.labels(); print("extra", said[:10], flush=True); self.shot("10-notice")
        self.shell("input", "keyevent", "KEYCODE_BACK"); self.shell("am", "force-stop", smoke.APP)
        self.shell("cmd uimode night yes; true"); self.shell("settings", "put", "system", "font_scale", "1.6"); self.launch(); self.wait("파일 첨부", True); time.sleep(4)
        self.sheet(); self.shot("11-large-dark"); self.press("강릉 숙소 찾기"); time.sleep(2); self.shot("12-large-dark-result"); self.ok(self.box("세인트존스: 31만 원"), "with large letters too")


out = pathlib.Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
phone = Phone(sys.argv[1], out)
try:
    phone.go()
except Exception as error:
    phone.shot("99-stopped"); print("FAIL stopped", repr(error), flush=True); raise
print("done", sum(phone.checks), "of", len(phone.checks), flush=True)
