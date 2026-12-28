"""임시: 펼친 맡긴 일을 에뮬레이터에서 손가락으로 민다. 서버는 가짜다."""
import asyncio, json, pathlib, re, sys, threading, time
sys.path.insert(0, "android")
import chat_ui_smoke as smoke
from aiohttp import web

NOW = smoke.datetime.now(smoke.timezone.utc)
STEPS = [f"웹 검색 {n}" for n in range(1, 10)]

class Fixture(smoke.Fixture):
    steps, state = [], "running"
    def task(self): return dict(id="j1", kind="background", status=self.state, conversation_id=smoke.CHAT, title="청소기 비교", steps=self.steps, created_at=self.asked)
    async def handle(self, req):
        if req.path == "/api/v1/tasks": return web.json_response(dict(items=[self.task()] if self.state == "running" else []))
        if req.path == "/api/v1/tasks/j1": return web.json_response(self.task())
        if req.path == "/api/v1/tasks/j1/cancel":
            self.state = "canceled"; await self.reply("맡기신 일을 멈췄습니다: 청소기 비교", task="j1"); await self.emit("task.updated", dict(task=self.task())); return web.json_response(self.task())
        try: return await super().handle(req)
        except web.HTTPNotFound: return web.json_response(dict(items=[]))
    async def finish(self):
        self.state = "completed"; await self.reply("맡기신 일을 마쳤습니다: 청소기 비교", task="j1"); await self.emit("task.updated", dict(task=self.task()))
    async def write(self, text):
        await self.emit("chat.delta", dict(conversation_id=smoke.CHAT, task_id="t9", message_id="a-t9", delta=text))
    async def step(self, text):
        self.steps = self.steps + [text]; await self.emit("tool.started", dict(conversation_id="work", task_id="j1", tool_name="tool", text=text))

class Phone(smoke.Device):
    def nodes(self):
        for _ in range(6):
            try: return super().nodes()
            except Exception: time.sleep(1)
        return []
    def b(self, n): return tuple(map(int, re.findall(r"-?\d+", n.get("bounds"))))
    def state(self):
        said = self.nodes(); find = lambda f: [n for n in said if f((n.get("text") or "") + "|" + (n.get("content-desc") or ""))]
        stop = find(lambda t: "청소기 비교 멈추기" in t); steps = find(lambda t: re.match(r"웹 검색 \d+\||새 일|웹페이지", t)); rows = find(lambda t: t.startswith("옛 글"))
        return dict(stop=self.b(stop[0]) if stop else None, steps=[(n.get("text"), self.b(n)[1], self.b(n)[3]) for n in steps], rows=(rows[0].get("text"), rows[-1].get("text")) if rows else None,
                    scrolls=[self.b(n) for n in said if n.get("scrollable") == "true"])
    def say(self, what): s = self.state(); print("R224", what, json.dumps(s, ensure_ascii=False), flush=True); return s
    def swipe(self, x, y, by, ms="1500"): self.shell("input", "swipe", str(x), str(y), str(x), str(y + by), ms); time.sleep(2)
    def run(self, fixture, loop):
        def step(text): asyncio.run_coroutine_threadsafe(fixture.step(text), loop).result(5); time.sleep(2)
        self.shell("pm", "clear", smoke.APP); self.shell("pm", "grant", smoke.APP, "android.permission.POST_NOTIFICATIONS"); self.shell("dumpsys", "deviceidle", "whitelist", "+" + smoke.APP); self.adb("reverse", f"tcp:{smoke.PORT}", f"tcp:{smoke.PORT}")
        for k, v in (("accelerometer_rotation", "0"), ("user_rotation", "0"), ("font_scale", "1.0")): self.shell("settings", "put", "system", k, v)
        self.shell("run-as", smoke.APP, "mkdir", "-p", "shared_prefs")
        prefs = f'<map><string name="runtime_url">http://127.0.0.1:{smoke.PORT}</string><string name="api_token">{smoke.TOKEN}</string></map>'
        self.adb("shell", "-T", "run-as", smoke.APP, "tee", "shared_prefs/connection.xml", data=prefs.encode())
        def fresh(steps):
            fixture.steps = list(steps); self.shell("am", "force-stop", smoke.APP); time.sleep(1); self.launch(); time.sleep(6)
            for _ in range(20):
                found = [n for n in self.nodes() if (n.get("content-desc") or "").startswith("맡긴 일 청소기 비교")]
                if found: break
                time.sleep(1)
            else: self.shot("missing"); raise RuntimeError("no job row")
            row = found[0]; x1, y1, x2, y2 = self.b(row); self.shell("input", "tap", str(x1 + 60), str((y1 + y2) // 2)); time.sleep(3)
        for name, steps in (("많은 일", STEPS), ("적은 일", STEPS[:3])):
            fresh(steps); s = self.say(f"{name}: 펼침"); self.shot(f"{name}-1-open")
            y = s["steps"][-1][1] - 60 if s["steps"] else s["stop"][3] + 60
            for where, x in (("글 위", 190), ("글 오른쪽", 800)):
                if where == "글 오른쪽": fresh(steps); s = self.state(); y = s["steps"][-1][1] - 60
                self.swipe(x, y, 500); self.say(f"{name}, {where}에서 500px 끌어 내린 뒤"); self.shot(f"{name}-{where}-2")
                step("새 일 하나"); self.say(f"{name}, {where}: 한 일이 하나 늘어난 뒤"); self.shot(f"{name}-{where}-3")
        fresh(STEPS); s = self.state(); y = s["steps"][-1][1] - 60
        self.shell("input", "motionevent", "DOWN", "190", str(y))
        for n in range(1, 11): self.shell("input", "motionevent", "MOVE", "190", str(y + n * 40))
        self.say("손가락을 댄 채 400px"); step("새 일 하나"); self.say("손가락을 댄 채 한 일이 늘어난 뒤"); self.shot("held"); self.shell("input", "motionevent", "UP", "190", str(y + 400)); time.sleep(1)
        fresh(STEPS); s = self.state(); y = s["steps"][-1][1] - 60; self.swipe(190, y, 700, "120"); self.say("글 위에서 빠르게 튕긴 뒤"); step("새 일 하나"); self.say("튕긴 뒤 한 일이 늘어남")
        fresh(STEPS); self.shell("settings", "put", "system", "user_rotation", "1"); time.sleep(6); self.say("가로로 돌린 뒤"); self.shot("land"); self.shell("settings", "put", "system", "user_rotation", "0"); time.sleep(5)
        fresh(STEPS); self.shell("settings", "put", "system", "font_scale", "1.5"); time.sleep(6); self.say("글씨를 1.5배로 바꾼 뒤"); self.shot("font"); fresh(STEPS); self.say("1.5배에서 펼침"); self.shot("font-open"); self.shell("settings", "put", "system", "font_scale", "1.0"); time.sleep(5)
        fresh(STEPS); s = self.state(); x1, y1, x2, y2 = s["stop"]; self.shell("input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2)); time.sleep(3); self.say("멈춘 뒤"); self.shot("stopped")
        def do(what): asyncio.run_coroutine_threadsafe(what, loop).result(5); time.sleep(1.5)
        def tail(what):
            texts = [(n.get("text") or "")[:24] for n in self.nodes() if n.get("text")]
            seen = [t for t in texts if t.startswith(("새 답", "맡기신", "옛 글", "제품"))]
            long = [n for n in self.nodes() if "덧붙인 글" in (n.get("text") or "")]
            if long: seen.append("글의 자리 " + long[-1].get("bounds") + " 끝 " + long[-1].get("text").strip()[-9:])
            print("R224T", what, json.dumps(seen[-6:], ensure_ascii=False), flush=True); self.shot(re.sub(r"[ ,:]+", "-", what)[:40])
        def finger(x, y, dx, dy, held):
            self.shell("input", "motionevent", "DOWN", str(x), str(y))
            for n in range(1, 11): self.shell("input", "motionevent", "MOVE", str(x + dx * n // 10), str(y + dy * n // 10))
            held(); self.shell("input", "motionevent", "UP", str(x + dx), str(y + dy)); time.sleep(1)
        fixture.state = "running"; fresh(STEPS); s = self.state(); y = s["steps"][-1][1] - 60
        finger(190, y, 0, 60, lambda: do(fixture.finish())); tail("일 위에 손가락을 댄 채 끝남")
        for n in range(1, 21): do(fixture.reply(f"새 답 {n}", task=f"r{n}")) if n % 5 == 0 else asyncio.run_coroutine_threadsafe(fixture.reply(f"새 답 {n}", task=f"r{n}"), loop).result(5)
        time.sleep(2); tail("그 뒤 답 스무 개")
        fixture.state = "running"
        self.shell("am", "force-stop", smoke.APP); time.sleep(1); self.launch(); time.sleep(6)
        do(fixture.write("| 제품 | 무게 | 소음 | 배터리 | 가격 | 특징 |\n| --- | --- | --- | --- | --- | --- |\n| 제품 가 | 2.1kg | 72dB | 60분 | 390,000원 | 물걸레가 함께 있습니다 |\n| 제품 나 | 1.8kg | 70dB | 50분 | 420,000원 | 먼지통이 큽니다 |\n\n")); tail("표가 나옴")
        cell = [n for n in self.nodes() if (n.get("text") or "") == "제품 가"]
        if cell:
            x1, y1, x2, y2 = self.b(cell[0])
            def more():
                for n in range(8): do(fixture.write(f"덧붙인 글 {n}\n\n"))
            finger(700, (y1 + y2) // 2, -400, 0, more); tail("표를 옆으로 미는 동안 글이 늘어남")
            for n in range(8, 40): asyncio.run_coroutine_threadsafe(fixture.write(f"덧붙인 글 {n}\n\n"), loop).result(5)
            time.sleep(3); tail("그 뒤 글이 더 늘어남")
        else: print("R224T 표를 찾지 못함", flush=True); self.shot("no-table")

async def main():
    out = pathlib.Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True); fixture = Fixture()
    for n in range(40): fixture.add("assistant" if n % 2 else "user", f"옛 글 {n}")
    fixture.asked = smoke.datetime.now(smoke.timezone.utc).isoformat()
    app = web.Application(); app.router.add_route("*", "/{path:.*}", fixture.handle); runner = web.AppRunner(app); await runner.setup(); await web.TCPSite(runner, "127.0.0.1", smoke.PORT).start()
    await asyncio.to_thread(Phone(sys.argv[1], out).run, fixture, asyncio.get_running_loop()); await runner.cleanup()
asyncio.run(main())
