"""임시: 지난 글 찾기를 에뮬레이터에서 진짜 서버로 본다."""
import json, pathlib, re, subprocess, sys, time
sys.path.insert(0, "android")
import chat_ui_smoke as smoke

LAST, ROWS = 259, []
# 스케줄 창은 HTTPS 서버에서만 열린다. single-emu/proxy.py 가 8443 을 시험 서버(18745)로 잇는다.
URL, PORTS = "https://localhost:8443", (smoke.PORT, 8443)


class Phone(smoke.Device):
    def ok(self, good, what, **more):
        ROWS.append(dict(check=what, ok=bool(good), note=str(more)[:1200])); print("OK  " if good else "FAIL", what, more or "", flush=True)
        (out / "results.json").write_text(json.dumps(ROWS, ensure_ascii=False, indent=1))
        if not good: self.shot("fail-%02d" % len(ROWS))

    def nodes(self):
        for _ in range(5):
            try: return super().nodes()
            except Exception: time.sleep(1)
        return []

    def box(self, label, exact=False):
        for n in self.nodes():
            for t in (n.get("text") or "", n.get("content-desc") or ""):
                if t == label or (not exact and label in t): return tuple(map(int, re.findall(r"\d+", n.get("bounds"))))

    def wait(self, label, exact=False):
        for _ in range(25):
            if (b := self.box(label, exact)): return b
            if (b := self.box("Close app") if self.box("isn't responding") else self.box("Got it")): self.at(b)
            time.sleep(0.5)
        self.ok(False, "waited for " + label, labels=[n.get("content-desc") or n.get("text") for n in self.nodes() if n.get("content-desc") or n.get("text")]); return (0, 0, 1, 1)

    def at(self, b): self.shell("input", "tap", str((b[0] + b[2]) // 2), str((b[1] + b[3]) // 2))
    def press(self, label, exact=True): self.at(self.wait(label, exact))

    def rows(self):
        out = {}
        for n in self.nodes():
            m = re.fullmatch(r"글 (\d+)", n.get("text") or "")
            t = n.get("text") or ""
            number = int(m[1]) if m else 120 if t.startswith("KTX 부산") else 121 if t.startswith("KTX 는") else 230 if t.startswith("그때 KTX") else None
            if number is not None: out[number] = tuple(map(int, re.findall(r"\d+", n.get("bounds"))))
        return dict(sorted(out.items()))

    def drag(self, up=True, by=0.45):
        w, h = self.size; a, b = int(h * 0.75), int(h * (0.75 - by))
        if not up: a, b = b, a
        self.shell("input", "swipe", str(w // 2), str(a), str(w // 2), str(b), "700"); time.sleep(0.8)

    def keyboard(self): return "mInputShown=true" in self.shell("dumpsys", "input_method")

    def look(self, night, scale):
        self.shell("cmd uimode night " + ("yes" if night else "no") + "; true"); self.shell("settings", "put", "system", "font_scale", str(scale)); time.sleep(4)

    def through(self, first, last, up, label):
        seen, joined = set(), True
        for _ in range(60):
            if self.box("사이의 대화를"): time.sleep(1); continue
            now = list(self.rows()); 
            if now and now != list(range(now[0], now[-1] + 1)): joined = False; print("not joined", now)
            seen |= set(now)
            if (last if up else first) in seen: break
            self.drag(up)
        missing = sorted(set(range(first, last + 1)) - seen)
        self.ok(joined and not missing, label, missing=missing[:10])

    def korean(self):
        """폰의 말을 한국어로 바꾸고 다시 켠 뒤 고르기 창들을 본다."""
        self.shell("cmd", "locale", "set-app-locales", "com.openpickle.app", "--user", "0", "--locales", "ko-KR"); time.sleep(2)
        got = self.shell("cmd", "locale", "get-app-locales", "com.openpickle.app", "--user", "0")
        self.ok("ko" in got, "the app speaks Korean", got=got[:160])
        for name, night, scale in (("light", False, 1.0), ("dark", True, 1.0), ("large", False, 1.6)):
            self.look(night, scale); self.launch(); self.wait("지난 글 찾기", True); time.sleep(3)
            self.press("지난 글 찾기"); self.press("날짜로 가기"); time.sleep(2); self.shot(f"40-{name}-date")
            self.ok(self.box("취소", True) and self.box("확인", True) and not self.box("OK", True), f"{name}: the date window is in Korean")
            if name == "light":
                self.press("지난달"); time.sleep(2)
                # 날짜의 설명은 안드로이드의 달력이 붙인다("06 11월 2026"). 순서는 바꿀 수 없어 말만 본다.
                day = next((n for n in self.nodes() if re.fullmatch(r"0?6 \d+월 \d{4}|(\d{4}년 )?\d+월 0?6일.*", n.get("content-desc") or "")), None)
                self.ok(day is not None, "a day has a Korean name", said=day is not None and day.get("content-desc"))
                self.at(tuple(map(int, re.findall(r"\d+", day.get("bounds"))))); time.sleep(1); self.shot("41-picked"); self.press("확인"); time.sleep(4); self.shot("42-day")
                label = next((n.get("text") for n in self.nodes() if re.fullmatch(r"\d+월 \d+일 .요일", n.get("text") or "")), None)
                self.ok(label and " 6일" in label, "the picked day is at the top", label=label)
                self.press("지난 글 찾기"); self.press("날짜로 가기"); time.sleep(2)
                year = next(n for n in self.nodes() if (n.get("resource-id") or "").endswith("date_picker_header_year")); self.at(tuple(map(int, re.findall(r"\d+", year.get("bounds"))))); time.sleep(2); self.shot("43-year")
            for _ in range(3):
                if self.box("지난 글 찾기", True) and not self.box("대화로 돌아가기", True): break  # 찾기 화면의 제목도 같은 글이다
                self.shell("input", "keyevent", "KEYCODE_BACK"); time.sleep(1.5)
            home = "설정" if self.box("설정", True) else "서버 연결 설정"; self.press(home); self.press("스케줄" if home == "설정" else "저장된 서버의 스케줄"); time.sleep(2); self.press("추가"); time.sleep(2)
            self.ok(self.box("날짜", True) and self.box("시각", True) and not self.box("HTTPS 서버 연결이 필요"), f"{name}: the schedule window opens")
            for field, shot in (("날짜", "44"), ("시각", "45")):
                self.press(field); time.sleep(2); self.shot(f"{shot}-{name}-schedule")
                if field == "시각" and (keys := next((n for n in self.nodes() if (n.get("resource-id") or "").endswith("toggle_mode")), None)) is not None:
                    self.at(tuple(map(int, re.findall(r"\d+", keys.get("bounds"))))); time.sleep(2); self.shot(f"46-{name}-typed")
                self.press("취소"); time.sleep(1)
            self.shell("am", "force-stop", smoke.APP)

    def tunnel(self): [self.adb("reverse", f"tcp:{p}", f"tcp:{p}") for p in PORTS]

    def go(self):
        self.shell("pm", "clear", smoke.APP); self.tunnel()
        for k, v in (("accelerometer_rotation", "0"), ("user_rotation", "0"), ("font_scale", "1.0")): self.shell("settings", "put", "system", k, v)
        self.shell("cmd uimode night no; true"); self.shell("run-as", smoke.APP, "mkdir", "-p", "shared_prefs")
        self.shell(f"pm grant {smoke.APP} android.permission.POST_NOTIFICATIONS 2>/dev/null; true"); self.shell("dumpsys", "deviceidle", "whitelist", "+" + smoke.APP)
        prefs = f'<map><string name="runtime_url">{URL}</string><string name="api_token">{smoke.TOKEN}</string></map>'
        self.adb("shell", "-T", "run-as", smoke.APP, "tee", "shared_prefs/connection.xml", data=prefs.encode())
        self.size = tuple(map(int, re.findall(r"(\d+)x(\d+)", self.shell("wm", "size"))[-1]))
        self.launch(); self.wait(f"글 {LAST}"); time.sleep(2); self.shot("01-chat")

        self.press("지난 글 찾기"); self.wait("날짜로 가기"); time.sleep(4)
        self.ok(self.keyboard(), "the keyboard is open for typing"); self.shot("02-find")
        self.shell("input", "text", "KTX"); self.wait("그때 KTX"); time.sleep(1); self.shot("03-results")
        order = [self.box(t)[1] for t in ("그때 KTX", "KTX 는 오전", "KTX 부산") if self.box(t)]
        self.ok(len(order) == 3 and order == sorted(order), "newest first", tops=order)
        self.press("KTX 부산", False); time.sleep(0.9); self.shot("04-place-marked")
        time.sleep(3); self.shot("05-place"); rows = self.rows(); top = next(iter(rows), None)
        self.ok(self.box("찾을 말", True) is None and top in (119, 120) and 120 in rows and rows[120][1] < self.size[1] * 0.25, "the found message is at the top", top=top, at=rows.get(120))
        self.ok(not self.keyboard(), "the keyboard is closed")
        self.through(120, LAST, True, "scrolling down joins up with now")
        self.shot("06-now")

        self.press("지난 글 찾기"); self.wait("그때 KTX"); time.sleep(2); self.ok(not self.keyboard(), "opening it again keeps the results in view"); self.shot("07-again")
        self.press("찾을 말 지우기"); self.wait("날짜로 가기"); time.sleep(1)
        if self.keyboard(): self.shell("input", "keyevent", "KEYCODE_BACK"); time.sleep(1)
        self.ok(self.box("날짜로 가기") is not None, "back closes only the keyboard")
        self.shot("08-media"); self.press("파일"); self.wait("임대차 계약서.pdf"); time.sleep(1); self.shot("09-files")
        self.press("임대차 계약서.pdf"); time.sleep(4); rows = self.rows()
        self.ok(124 in rows and rows[124][1] < self.size[1] * 0.45, "a file opens its message", rows=list(rows)[:4]); self.shot("10-file-place")

        self.press("지난 글 찾기"); self.press("날짜로 가기"); time.sleep(2); self.shot("11-date")
        self.press("Previous month"); time.sleep(2)
        day = next(n for n in self.nodes() if re.fullmatch(r"0?6 \w+ \d{4}", n.get("content-desc") or "")); said = day.get("content-desc")
        self.at(tuple(map(int, re.findall(r"\d+", day.get("bounds"))))); self.press("OK"); time.sleep(4); self.shot("12-date-place")
        label = next((n.get("text") for n in self.nodes() if re.fullmatch(r"\d+월 \d+일 .요일", n.get("text") or "")), None)
        self.ok(label and " 6일" in label, "the day is at the top", picked=said, label=label)

        # 옛 자리에서 찾기와 날짜 고르기를 연 채 답 알림을 누른다.
        self.press("지난 글 찾기"); self.press("날짜로 가기"); time.sleep(2)
        self.shell("am", "start", "-n", smoke.ACTIVITY, "--es", "notice_id", "n1", "--es", "task_id", f"task_{LAST // 2}"); time.sleep(6); self.shot("13-from-notification")
        self.ok(LAST in self.rows() and self.box("OK", True) is None and self.box("찾을 말", True) is None, "a notification closes the finder and shows the newest answer", rows=list(self.rows())[-3:])
        self.through(130, LAST, False, "scrolling up from now joins up with the past")

        for name, night, scale in (("dark", True, 1.0), ("large", False, 1.6)):
            self.look(night, scale); self.launch(); time.sleep(2)
            self.press("지난 글 찾기"); self.wait("날짜로 가기"); time.sleep(2)
            if self.keyboard(): self.shell("input", "keyevent", "KEYCODE_BACK"); time.sleep(1)
            self.shot(f"20-{name}-find"); self.press("찾을 말"); time.sleep(2); self.shell("input", "text", "KTX"); self.wait("그때 KTX"); time.sleep(1); self.shot(f"21-{name}-results")
            self.press("KTX 부산", False); time.sleep(0.9); self.shot(f"22-{name}-place"); time.sleep(3)
            self.press("지난 글 찾기"); time.sleep(1); self.press("찾을 말 지우기"); time.sleep(1)
            for _ in range(3):
                if self.box("찾을 말", True): self.shell("input", "keyevent", "KEYCODE_BACK"); time.sleep(1)
        self.look(False, 1.0)
        cut = pathlib.Path("/tmp/no-tunnel"); cut.touch(); time.sleep(1.5)
        self.shell("svc wifi disable; svc data disable; true"); self.adb("reverse", "--remove-all"); time.sleep(2)
        self.press("지난 글 찾기"); time.sleep(3); self.shot("30-offline"); self.ok(self.box("다시 불러오기") is not None, "a failure offers a retry")
        cut.unlink(); self.tunnel(); self.shell("svc wifi enable; svc data enable; true"); time.sleep(5)


out = pathlib.Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
phone = Phone(sys.argv[1], out)
for part in (phone.go, phone.korean):
    try: part()
    except Exception as error: phone.shot("99-stopped"); phone.ok(False, f"{part.__name__} 가 멈췄다", error=repr(error))
bad = [r["check"] for r in ROWS if not r["ok"]]; print(f"TOTAL {len(ROWS)} FAIL {len(bad)} {bad}", flush=True)
