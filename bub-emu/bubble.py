"""Scratch: 답을 준비하는 말풍선을 에뮬레이터에서 본다. 글과 서버는 모두 지어낸 것이다."""
import asyncio, hashlib, json, re, subprocess, sys, time
from datetime import datetime, timedelta, timezone
sys.path.insert(0, "android")
import chat_ui_smoke as smoke
from aiohttp import web

ANSWER = """토요일 제주는 **맑고 8도**, 일요일은 오후부터 비가 옵니다.

- **토요일:** 성산과 우도처럼 밖에서 걷는 곳이 좋습니다.
- **일요일:** 비가 오기 전에 오설록을 보고, 오후에는 실내로 옮기세요.

바람이 초속 9m 까지 불어 겉옷이 필요합니다."""


class Fixture(smoke.Fixture):
    def __init__(self):
        super().__init__()
        self.tasks, self.pending, self.down, self.n = {}, {}, False, 0

    async def task(self, tid, status, error=None):
        self.tasks[tid] = dict(id=tid, kind="chat", status=status, conversation_id=smoke.CHAT, error=error)
        await self.emit("task.updated", dict(task=self.tasks[tid]))

    async def step(self, tid, text, name="tool"):
        await self.emit("tool.started", dict(conversation_id=smoke.CHAT, task_id=tid, tool_name=name, text=text))

    async def write(self, tid, text, pause=0.12, size=7):
        mid = f"answer-{tid}"
        for i in range(0, len(text), size):
            await self.emit("chat.delta", dict(conversation_id=smoke.CHAT, task_id=tid, message_id=mid, delta=text[i:i + size]))
            await asyncio.sleep(pause)

    async def finish(self, tid, text, tell=True):
        row = self.add("assistant", text); row.update(id=f"answer-{tid}", task_id=tid)
        self.tasks[tid] = dict(id=tid, kind="chat", status="completed", conversation_id=smoke.CHAT)
        if tell:
            await self.emit("chat.completed", dict(conversation_id=smoke.CHAT, task_id=tid, message_id=row["id"], text=text))
            await self.task(tid, "completed")

    async def ask(self, text):
        """다른 기기에서 보낸 질문. adb 로는 한글을 칠 수 없다."""
        self.n += 1; tid = f"task-{self.n}"
        row = self.add("user", text); row["task_id"] = tid
        await self.emit("chat.accepted", dict(conversation_id=smoke.CHAT, task_id=tid, message_id=row["id"]))
        await self.task(tid, "running")
        return tid

    async def handle(self, req):
        if req.path == "/ws/chat" and self.down:
            raise web.HTTPServiceUnavailable()
        if req.path == "/api/v1/approvals":
            return web.json_response(dict(items=list(self.pending.values())))
        if req.path.startswith("/api/v1/tasks/"):
            task = self.tasks.get(req.path.rsplit("/", 1)[1])
            return web.json_response(task) if task else web.json_response({}, status=404)
        if req.path == "/api/v1/chat/messages" and req.method == "POST":
            payload = await req.json(); self.posts.append(payload)
            await asyncio.sleep(2)
            tid = await self.ask(payload["text"]); row = self.rows[-1]
            return web.json_response(dict(message_id=row["id"], conversation_id=smoke.CHAT, run_id="r", task_id=tid, status="queued", created_at=row["created_at"]), status=202)
        return await super().handle(req)


class Bubble(smoke.Device):
    def check(self, condition, label, **more):
        self.checks.append(dict(ok=bool(condition), check=label, **more)); print("OK  " if condition else "FAIL", label, more or "", flush=True)

    def labels(self):
        return [n.get("content-desc") or n.get("text") for n in self.nodes() if n.get("text") or n.get("content-desc")]

    def seen(self, word):
        return any(word in x for x in self.labels())

    def crop(self, name):
        self.shot(name); return hashlib.md5((self.evidence / f"{name}.png").read_bytes()).hexdigest()

    def pill(self):
        """말풍선의 점이 있는 곳만 견준다."""
        n = next(x for x in self.nodes() if (x.get("content-desc") or "").startswith("답을 준비하고 있습니다")); x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds"))); raw = self.adb("exec-out", "screencap")
        w = int.from_bytes(raw[:4], "little"); head = len(raw) - w * int.from_bytes(raw[4:8], "little") * 4
        return b"".join(raw[head + (y * w + x1) * 4: head + (y * w + x1 + 70) * 4] for y in range(y1, y2))

    def record(self, name, seconds):
        return name, subprocess.Popen(["adb", "-s", self.serial, "shell", "screenrecord", "--bit-rate", "8000000", "--time-limit", str(seconds), f"/sdcard/{name}.mp4"])

    def save(self, rec):
        rec[1].wait(60); time.sleep(1); self.adb("pull", f"/sdcard/{rec[0]}.mp4", str(self.evidence / f"{rec[0]}.mp4"))

    def run(self, fx, loop):
        do = lambda c: asyncio.run_coroutine_threadsafe(c, loop).result(60)
        go = lambda c: asyncio.run_coroutine_threadsafe(c, loop)
        self.shell("pm", "clear", smoke.APP); self.adb("reverse", f"tcp:{smoke.PORT}", f"tcp:{smoke.PORT}")
        for k, v in (("accelerometer_rotation", "0"), ("user_rotation", "0")): self.shell("settings", "put", "system", k, v)
        self.shell("cmd", "uimode", "night", "no"); self.shell("run-as", smoke.APP, "mkdir", "-p", "shared_prefs")
        self.shell("pm", "grant", smoke.APP, "android.permission.POST_NOTIFICATIONS"); self.shell("dumpsys", "deviceidle", "whitelist", "+" + smoke.APP)
        prefs = f'<map><string name="runtime_url">http://127.0.0.1:{smoke.PORT}</string><string name="api_token">{smoke.TOKEN}</string></map>'
        self.adb("shell", "-T", "run-as", smoke.APP, "tee", "shared_prefs/connection.xml", data=prefs.encode())
        do(self.past(fx)); self.launch(); self.find("오픈 피클에게 메시지"); time.sleep(2)

        # 0. 애니메이션만 8배 늦춰 한 장씩 찍는다. 되돌려 붙이면 실제 속도의 움직임이 된다
        slow = 8; self.shell("settings", "put", "global", "animator_duration_scale", str(slow)); time.sleep(1.5)
        async def story():
            tid = await fx.ask("이번 주말 제주도 날씨 어때?"); await asyncio.sleep(11)
            await fx.step(tid, "날씨 조회"); await asyncio.sleep(8); await fx.step(tid, "웹페이지 읽기 · visitjeju.net"); await asyncio.sleep(9)
            await fx.write(tid, ANSWER, pause=0.7, size=9); await fx.finish(tid, ANSWER); await asyncio.sleep(2)
        (self.evidence / "slow").mkdir(exist_ok=True); told = go(story()); began = time.monotonic(); times = []
        while not told.done():
            at = time.monotonic() - began; raw = self.adb("exec-out", "screencap"); (self.evidence / "slow" / f"{len(times):04d}.raw").write_bytes(raw); times.append(at)
        told.result(5); (self.evidence / "slow" / "times.json").write_text(json.dumps(dict(slow=slow, times=times))); print("slow frames", len(times), flush=True)
        self.shell("settings", "put", "global", "animator_duration_scale", "1"); time.sleep(1.5)

        # 1. 보내기부터 답까지 녹화
        self.tap("오픈 피클에게 메시지"); time.sleep(1); self.shell("input", "text", "jeju%sthis%sweekend?"); self.find("jeju this weekend?")
        send = tuple(map(int, re.findall(r"\d+", self.find("전송").get("bounds"))))
        before = fx.n
        self.shell("input", "tap", str((send[0] + send[2]) // 2), str((send[1] + send[3]) // 2)); time.sleep(0.5); self.shot("01-just-sent"); self.check(fx.n == before, "the picture is from before the server accepted it")
        if "mInputShown=true" in self.shell("dumpsys", "input_method"): self.shell("input", "keyevent", "KEYCODE_BACK")
        time.sleep(3); tid = f"task-{fx.n}"
        do(fx.step(tid, "날씨 조회")); time.sleep(2); self.shot("02-step"); do(fx.step(tid, "웹 검색")); time.sleep(2.5)
        do(fx.step(tid, "웹페이지 읽기 · visitjeju.net")); time.sleep(3.5); self.shot("03-elapsed")
        w, h = map(int, re.findall(r"(\d+)x(\d+)", self.shell("wm", "size"))[-1])
        node = self.find("지금 웹페이지 읽기 · visitjeju.net"); b = tuple(map(int, re.findall(r"\d+", node.get("bounds"))))
        self.shell("input", "tap", str((b[0] + b[2]) // 2), str((b[1] + b[3]) // 2)); time.sleep(1); self.shot("04-steps-open")
        self.check(self.seen("날씨 조회") and self.seen("웹 검색"), "tapping the bubble opens the finished steps", labels=self.labels()[-6:])
        time.sleep(1); writing = go(fx.write(tid, ANSWER)); time.sleep(0.12); self.shot("05-first-letters"); time.sleep(1); self.shot("06-writing")
        writing.result(60); do(fx.finish(tid, ANSWER)); time.sleep(1); self.shot("07-answer")
        self.check(not self.seen("답을 준비하고") and self.seen("맑고 8도"), "the bubble became the answer")

        # 2. 잇달아 보낸 질문 둘, 하나는 하던 답에 합쳐진다
        one = do(fx.ask("다음 주 화요일에 치과 예약 있어?")); do(fx.step(one, "스케줄 목록 보기")); two = do(fx.ask("아, 몇 시인지도 알려 줘")); time.sleep(2); self.shot("08-two-questions")
        n = lambda: sum("답을 준비하고" in x or "스케줄 목록 보기" in x for x in self.labels())
        self.check(n() == 2, "one bubble per question")
        do(fx.task(two, "completed")); time.sleep(1); self.shot("09-merged"); self.check(n() == 1, "the merged question's bubble goes away")
        do(fx.write(one, "네, 화요일 오후 3시에 있습니다.")); do(fx.finish(one, "네, 화요일 오후 3시에 있습니다.")); time.sleep(1)

        # 3. 답을 쓰다가 도구를 쓰고 승인을 기다린다
        tid = do(fx.ask("회의 늦는다고 민수한테 메일 보내 줘")); do(fx.write(tid, "주소를 먼저 찾아볼게요.")); do(fx.step(tid, "지난 대화 찾기")); time.sleep(1); self.shot("10-step-under-text")
        approval = dict(id="apr", task_id=tid, tool_name="gmail_send", summary="메일 보내기", risk="high", status="pending",
                        arguments=dict(to="minsu@example.com", subject="회의에 늦습니다", body="10분 늦겠습니다."), expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat())
        fx.pending["apr"] = approval; do(fx.task(tid, "waiting_approval")); do(fx.emit("approval.requested", dict(approval=approval))); time.sleep(1.5); self.shot("11-approval")
        self.check(self.seen("승인을 기다리고 있습니다."), "the bubble waits for the approval")
        fx.pending.clear(); do(fx.emit("approval.resolved", dict(approval=dict(approval, status="rejected")))); do(fx.task(tid, "canceled")); time.sleep(1.5); self.shot("12-stopped")
        self.check(self.seen("하지 않고 멈췄습니다."), "a rejected task says it stopped")

        # 4. 실패
        tid = do(fx.ask("환율 알려 줘")); do(fx.step(tid, "웹 검색")); time.sleep(1)
        do(fx.task(tid, "failed", "모델 응답을 받지 못했습니다")); do(fx.emit("error", dict(code="provider_error", message="모델 응답을 받지 못했습니다", task_id=tid))); time.sleep(1.5); self.shot("13-failed")
        self.check(sum("모델 응답을 받지 못했습니다" in x for x in self.labels()) == 1, "a failure is told once, in the bubble's place")

        # 5. 끊김과 다시 연결 녹화
        tid = do(fx.ask("오늘 저녁 메뉴 추천해 줘")); do(fx.step(tid, "웹 검색")); time.sleep(1); time.sleep(1)
        fx.down = True
        async def drop():
            for s in tuple(fx.sockets): await s.close()
        do(drop()); time.sleep(4); self.shot("14-offline"); self.check(self.seen("서버에 연결하고 있습니다."), "the bubble says the connection is gone")
        do(fx.finish(tid, "날이 추우니 김치찌개는 어떠세요?", tell=False)); fx.down = False
        self.find("날이 추우니 김치찌개는 어떠세요?"); self.shot("15-reconnected")
        self.check(not self.seen("웹 검색") and not self.seen("서버에 연결"), "the answer saved while offline took the bubble's place")

        # 6. 앱을 새로 열어도 준비 중이 보인다
        tid = do(fx.ask("이번 달 카드값 정리해 줘")); time.sleep(1); self.shell("am", "force-stop", smoke.APP); time.sleep(12); self.launch(); self.find("답을 준비하고 있습니다"); time.sleep(1.5); self.shot("16-reopened")
        self.check(self.seen("답을 준비하고 있습니다"), "the bubble is back after a restart")

        # 7. 애니메이션을 껐을 때
        moving = {self.pill() for _ in range(3)}
        self.shell("settings", "put", "global", "animator_duration_scale", "0"); time.sleep(2)
        self.shell("cmd", "uimode", "night", "yes"); time.sleep(3)
        time.sleep(1); self.shot("18-dark-motion-off"); a = self.pill(); time.sleep(0.7); b = self.pill(); self.check(a == b, "the dots stay still with animations off")
        self.shell("settings", "put", "global", "animator_duration_scale", "1"); time.sleep(1)
        self.check(len(moving) > 1, "the dots move", frames=len(moving))
        self.shell("settings", "put", "system", "font_scale", "1.6"); time.sleep(4); do(fx.step(tid, "웹페이지에서 입력하고 누르기 · card.example.com")); time.sleep(1.5); self.shot("19-dark-large-text")
        self.shell("settings", "put", "system", "font_scale", "1.0"); self.shell("cmd", "uimode", "night", "no")

    async def past(self, fx):
        tid = await fx.ask("내일 아침 7시에 깨워 줘"); await fx.finish(tid, "내일(월) 오전 7시에 알려 드리겠습니다.", tell=False)


smoke.Device, smoke.Fixture = Bubble, Fixture
asyncio.run(smoke.main())
