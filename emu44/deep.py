"""Scratch: chat_ui_smoke 를 이어 쓰되 멈추지 않고 모든 확인을 기록하고, 스크롤 중 승인 도착을 더 본다."""
import asyncio, datetime, json, re, sys, threading, time
from pathlib import Path
sys.path.insert(0, "android")
import chat_ui_smoke as smoke
from aiohttp import web

HAS_GUIDE = sys.argv[3] != "base"
CARD = "승인 필요, 위험도 high"

class Deep(smoke.Device):
    def check(self, condition, label, **more):
        self.checks.append(dict(ok=bool(condition), check=label, **more)); print("OK  " if condition else "FAIL", label, more, flush=True)
    def rows(self):
        out = {}
        for n in self.nodes():
            t = n.get("text") or ""
            if t.startswith("history-row-") or t.startswith("reply-") or t == "fixture-tail-arrival":
                out[t] = int(re.findall(r"\d+", n.get("bounds"))[1])
        return out
    def card(self):
        return any(CARD in ((n.get("content-desc") or "") + (n.get("text") or "")) or "거절" == n.get("text") for n in self.nodes())
    def swipe(self, a, b, ms):
        self.shell("input", "swipe", str(self.w // 2), str(int(self.h * a)), str(self.w // 2), str(int(self.h * b)), str(ms))
    def bottom(self):
        for _ in range(12):
            self.swipe(.75, .25, 60)
        time.sleep(2)
    def run(self, fx, loop):
        def emit(kind, data): asyncio.run_coroutine_threadsafe(fx.emit(kind, data), loop).result(5)
        def approval(i, status="pending"):
            ends = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=290)).isoformat()
            return dict(id=i, task_id="fake", tool_name="mail_send", summary="메일 발송 요청", risk="high", arguments={"to": "a@example.com"}, status=status, expires_at=ends)
        self.shell("pm", "clear", smoke.APP); self.adb("reverse", f"tcp:{smoke.PORT}", f"tcp:{smoke.PORT}"); self.shell("pm", "grant", smoke.APP, "android.permission.POST_NOTIFICATIONS"); self.shell("dumpsys", "deviceidle", "whitelist", "+" + smoke.APP)
        for k, v in (("accelerometer_rotation", "0"), ("user_rotation", "0")): self.shell("settings", "put", "system", k, v)
        self.shell("cmd", "uimode", "night", "no"); self.shell("run-as", smoke.APP, "mkdir", "-p", "shared_prefs")
        prefs = f'<map><string name="runtime_url">http://127.0.0.1:{smoke.PORT}</string><string name="api_token">{smoke.TOKEN}</string></map>'
        self.adb("shell", "-T", "run-as", smoke.APP, "tee", "shared_prefs/connection.xml", data=prefs.encode())
        self.w, self.h = map(int, re.findall(r"(\d+)x(\d+)", self.shell("wm", "size"))[-1])
        self.launch()
        if HAS_GUIDE: self.find(smoke.EMPTY)
        self.tell("history-smoke"); self.find("reply-history-smoke"); self.shell("am", "force-stop", smoke.APP); self.launch(); self.find("history-row-160")
        # 1. 위로 올려 읽는 중에 새 답이 온다
        self.swipe(.3, .7, 400); time.sleep(2); before = self.rows()
        asyncio.run_coroutine_threadsafe(fx.reply("chat-1", "fixture-tail-arrival"), loop).result(5); time.sleep(2); after = self.rows()
        shared = sorted(set(before) & set(after)); moved = {after[r] - before[r] for r in shared}
        self.check("fixture-tail-arrival" not in after and shared and moved == {0}, "reader position is unchanged by a new message", lost=sorted(set(before) - set(after)), gained=sorted(set(after) - set(before)), moved=sorted(moved))
        self.shot("11-reading")
        # 2. 멈춰서 읽는 중에 승인이 온다
        emit("approval.requested", dict(approval=approval("a-idle"))); time.sleep(2)
        self.check(self.card(), "approval that arrives while reading is shown"); self.shot("12-approval-idle")
        emit("approval.resolved", dict(approval=approval("a-idle", "rejected"))); time.sleep(2); now = self.rows()
        same = {r: now[r] - after[r] for r in set(now) & set(after)}
        self.check(len(same) > 5 and max(map(abs, same.values())) < 60, "reader returns to the same rows after the approval", rows=sorted(now)[:4], before=sorted(after)[:4], moved=sorted(set(same.values())))
        self.bottom(); self.swipe(.45, .6, 60); time.sleep(4); self.check(True, "where the same fling ends without an approval", rows=sorted(self.rows())[:3])
        # 3. 손을 뗀 뒤 목록이 아직 미끄러지는 중에 승인이 온다
        for n in range(3):
            self.bottom(); start = self.rows()
            self.swipe(.45, .6, 60); emit("approval.requested", dict(approval=approval(f"a-fling-{n}"))); time.sleep(4)
            self.check(self.card(), f"approval that arrives during a fling is shown ({n + 1})", start=sorted(start)[-1:], rows=sorted(self.rows())[:2])
            if n == 0: self.shot("13-approval-fling")
            emit("approval.resolved", dict(approval=approval(f"a-fling-{n}", "rejected"))); time.sleep(1)
        # 4. 손가락으로 끄는 중에 승인이 온다
        for n, (a, b) in enumerate(((.3, .7), (.7, .3))):
            self.bottom(); t = threading.Thread(target=self.swipe, args=(a, b, 3000)); t.start(); time.sleep(1.8)
            emit("approval.requested", dict(approval=approval(f"a-drag-{n}"))); t.join(); time.sleep(3)
            self.check(self.card(), f"approval that arrives during a drag is shown ({n + 1})", rows=sorted(self.rows())[:2])
            emit("approval.resolved", dict(approval=approval(f"a-drag-{n}", "rejected"))); time.sleep(1)
        # 5. 맨 아래에서 승인을 처리하면 최신 글로 돌아온다
        self.bottom(); emit("approval.requested", dict(approval=approval("a-tail"))); time.sleep(2); shown = self.card()
        emit("approval.resolved", dict(approval=approval("a-tail", "rejected"))); time.sleep(2)
        self.check(shown and "fixture-tail-arrival" in self.rows(), "latest message returns after an approval seen from the bottom")
        # 5-1. 카드를 두고 지난 글을 읽는데 승인이 끝난다 (만료, 다른 기기에서 처리)
        for n, ups in enumerate((1, 3)):
            self.bottom(); emit("approval.requested", dict(approval=approval(f"a-away-{n}"))); time.sleep(2)
            for _ in range(ups): self.swipe(.75, .25, 300)
            time.sleep(2); before = self.rows(); shown = self.card()
            emit("approval.resolved", dict(approval=approval(f"a-away-{n}", "expired"))); time.sleep(2); now = self.rows()
            same = {r: now[r] - before[r] for r in set(now) & set(before)}
            self.check(not shown and len(same) > 5 and max(map(abs, same.values())) < 60, f"reader who scrolled away from the card stays put when it ends ({n + 1})", card=shown, before=sorted(before)[:3], rows=sorted(now)[:3], moved=sorted(set(same.values())))
        self.shot("13-away-ended")
        # 5-2. 카드가 있는 동안 맨 아래로 내려간 뒤 승인이 끝나면 새 답을 따라간다
        self.bottom(); self.swipe(.3, .7, 400); time.sleep(2); emit("approval.requested", dict(approval=approval("a-down"))); time.sleep(2); self.bottom()
        emit("approval.resolved", dict(approval=approval("a-down", "rejected"))); time.sleep(1)
        asyncio.run_coroutine_threadsafe(fx.reply("chat-1", "reply-follow"), loop).result(5); time.sleep(2)
        self.check("reply-follow" in self.rows(), "a new answer is followed after scrolling down to the end past a card", rows=sorted(self.rows())[-3:])
        # 6. 원래 스크립트의 나머지
        self.tap("새 대화")
        if HAS_GUIDE: self.find(smoke.EMPTY)
        time.sleep(1); self.shot("14-new-chat"); self.tell("reject-smoke"); self.find("전송되지 않음"); self.shot("15-rejected"); self.tell("next-smoke"); self.find("reply-next-smoke")
        self.check([p["text"] for p in fx.posts] == ["history-smoke", "reject-smoke", "next-smoke"], "new input works after rejection; no automatic replay")
        self.tap("대화 목록"); self.shot("16-list"); self.tap("history-smoke"); self.find("fixture-tail-arrival")
        self.check(fx.requests[-1] == "chat-1", "chat-list selection reloaded original history"); self.shot("17-switched")

smoke.Device = Deep
sys.argv = sys.argv[:3]
asyncio.run(smoke.main())
