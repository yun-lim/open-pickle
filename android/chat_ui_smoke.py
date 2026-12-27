#!/usr/bin/env python3
"""Synthetic API-35 chat UI smoke. Requires aiohttp and a disposable APK/emulator.

Run: python3 android/chat_ui_smoke.py emulator-5554 /tmp/chat-ui-evidence
This script clears the installed debug app's data on the named emulator only.
It never contacts an external backend or uses a real token.
"""
import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
import time
from xml.etree import ElementTree

from aiohttp import web

APP = "com.openpickle.app"
ACTIVITY = f"{APP}/.MainActivity"
PORT = 18745
CHAT = "conv_main"
TOKEN = "synthetic-ui-smoke-only"
EMPTY = "메시지를 입력해 대화를 시작하세요."


class Fixture:
    def __init__(self):
        self.rows = []
        self.sockets = set()
        self.posts = []
        self.requests = []
        self.older_allowed = asyncio.Event()

    def add(self, role, text, days_ago=0):
        sent = datetime.now(timezone.utc) - timedelta(days=days_ago)
        row = dict(id=f"msg-{len(self.rows) + 1}", conversation_id=CHAT, role=role, text=text, created_at=sent.isoformat())
        self.rows.append(row)
        return row

    def page(self, limit, cursor):
        end = next((i for i, row in enumerate(self.rows) if row["id"] == cursor), len(self.rows))
        start = max(0, end - limit)
        items = self.rows[start:end]
        return dict(items=items, next_cursor=items[0]["id"] if start else None)

    async def emit(self, event, data):
        for socket in tuple(self.sockets):
            if not socket.closed:
                await socket.send_json(dict(type=event, ts=datetime.now(timezone.utc).isoformat(), data=data))

    async def reply(self, text, task="fake"):
        row = self.add("assistant", text)
        await self.emit("chat.completed", dict(conversation_id=CHAT, task_id=task, message_id=row["id"], text=text))

    async def result_during_answer(self):
        """A scheduled result lands while an answer is still being written."""
        for delta in ("half-", "answer"):
            await self.emit("chat.delta", dict(conversation_id=CHAT, task_id="fake", message_id="writing", delta=delta))
        await self.emit("chat.delta", dict(conversation_id="conv_schedule", task_id="s", message_id="hidden", delta="hidden-draft"))
        await self.reply("scheduled-result", task="s")

    async def handle(self, req):
        if req.headers.get("Authorization") != f"Bearer {TOKEN}":
            raise web.HTTPUnauthorized()
        if req.path == "/ws/chat":
            socket = web.WebSocketResponse()
            await socket.prepare(req)
            self.sockets.add(socket)
            try:
                await socket.send_json(dict(type="session.ready", data={}))
                async for _ in socket:
                    pass
            finally:
                self.sockets.discard(socket)
            return socket
        if req.path == "/api/v1/approvals":
            return web.json_response(dict(items=[]))
        if req.path == "/api/v1/conversations/main":
            return web.json_response(dict(id=CHAT))
        if req.path == f"/api/v1/conversations/{CHAT}/messages":
            cursor = req.query.get("cursor")
            self.requests.append(cursor or "latest")
            if cursor:
                await self.older_allowed.wait()
            return web.json_response(self.page(int(req.query["limit"]), cursor))
        if req.path == "/api/v1/chat/messages" and req.method == "POST":
            payload = await req.json()
            self.posts.append(payload)
            text = payload["text"]
            if text == "reject-smoke":
                return web.json_response(dict(error=dict(code="validation_error", message="synthetic rejection")), status=422)
            if payload.get("conversation_id") != CHAT:
                raise web.HTTPNotFound()
            if text == "history-smoke":
                for i in range(1, 161):
                    self.add("assistant" if i % 2 else "user", f"history-row-{i:03d}", days_ago=1 if i <= 60 else 0)
            row = self.add("user", text)
            # REST acceptance can be broadcast before the REST receipt (Capy #42).
            await self.emit("chat.accepted", dict(conversation_id=CHAT, task_id="fake", message_id=row["id"]))
            async def send_reply():
                await asyncio.sleep(0.4)
                await self.reply(f"reply-{text}")
            asyncio.create_task(send_reply())
            return web.json_response(dict(
                message_id=row["id"], conversation_id=CHAT, run_id="fake", task_id="fake", status="queued", created_at=row["created_at"],
            ), status=202)
        raise web.HTTPNotFound()


class Device:
    def __init__(self, serial, evidence):
        self.serial = serial
        self.evidence = evidence
        self.checks = []

    def adb(self, *args, data=None):
        return subprocess.run(["adb", "-s", self.serial, *args], input=data, capture_output=True, check=True, timeout=20).stdout

    def shell(self, *args):
        return self.adb("shell", *args).decode().strip()

    def check(self, condition, label):
        self.checks.append(dict(ok=bool(condition), check=label))
        if not condition:
            raise AssertionError(label)
        print(label, flush=True)

    def nodes(self):
        self.shell("uiautomator", "dump", "/sdcard/pickle-ui-smoke.xml")
        xml = self.adb("exec-out", "cat", "/sdcard/pickle-ui-smoke.xml")
        return list(ElementTree.fromstring(xml).iter("node"))

    def find(self, label):
        until = time.monotonic() + 35
        while time.monotonic() < until:
            for n in self.nodes():
                if label in (n.get("text"), n.get("content-desc")):
                    return n
        raise AssertionError(f"No visible node: {label}")

    def tap(self, label):
        n = self.find(label)
        x1, y1, x2, y2 = map(int, re.findall(r"\d+", n.get("bounds")))
        self.shell("input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))

    def launch(self):
        self.shell("am", "start", "-W", "-n", ACTIVITY)

    def tell(self, text):
        self.tap("오픈 피클에게 메시지")
        time.sleep(0.65)  # Wait for the input connection before injecting fixture text via ADB.
        self.shell("input", "text", text)
        self.find(text)  # Never submit truncated synthetic input.
        self.tap("전송")
        # Hide IME without backing out on devices that did not open a keyboard.
        if "mInputShown=true" in self.shell("dumpsys", "input_method"):
            self.shell("input", "keyevent", "KEYCODE_BACK")

    def reading_rows(self):
        return {
            n.get("text"): int(re.findall(r"\d+", n.get("bounds"))[1])
            for n in self.nodes()
            if (n.get("text") or "").startswith("history-row-")
        }

    def swipe_down(self):
        width, height = map(int, re.findall(r"(\d+)x(\d+)", self.shell("wm", "size"))[-1])
        self.shell("input", "swipe", str(width // 2), str(height * 3 // 10), str(width // 2), str(height * 7 // 10), "400")
        time.sleep(2)  # Compare the settled viewport, not two frames of the same fling.

    def shot(self, name):
        (self.evidence / f"{name}.png").write_bytes(self.adb("exec-out", "screencap", "-p"))

    def run(self, fixture, loop):
        self.check(self.shell("getprop", "ro.kernel.qemu") == "1", "named emulator, not a physical device")
        self.shell("pm", "clear", APP)
        # Otherwise the system permission dialogs cover the chat on first launch (#55).
        self.shell("pm", "grant", APP, "android.permission.POST_NOTIFICATIONS")
        self.shell("dumpsys", "deviceidle", "whitelist", f"+{APP}")
        self.adb("reverse", f"tcp:{PORT}", f"tcp:{PORT}")
        self.shell("settings", "put", "system", "accelerometer_rotation", "0")
        self.shell("settings", "put", "system", "user_rotation", "0")
        self.shell("cmd", "uimode", "night", "no")
        self.shell("run-as", APP, "mkdir", "-p", "shared_prefs")
        prefs = f'<map><string name="runtime_url">http://127.0.0.1:{PORT}</string><string name="api_token">{TOKEN}</string></map>'
        self.adb("shell", "-T", "run-as", APP, "tee", "shared_prefs/connection.xml", data=prefs.encode())
        self.launch()
        self.find(EMPTY)
        self.shot("01-empty-light")
        self.tell("history-smoke")
        self.find("reply-history-smoke")
        self.shell("am", "force-stop", APP)
        self.launch()
        self.find("history-row-160")
        self.check(fixture.requests.count("latest") >= 2, "same chat restored after process restart")
        self.check(set(fixture.requests) == {"latest"}, "older messages are not loaded before scrolling up")
        labels = {n.get("content-desc") for n in self.nodes()}
        self.check("서버 연결 설정" in labels and not labels & {"새 대화", "대화 목록"}, "there is only one chat")
        self.shell("settings", "put", "system", "user_rotation", "1")
        self.find("reply-history-smoke")
        self.check(fixture.requests.count("latest") >= 3, "same history loaded after rotation")
        self.shell("settings", "put", "system", "user_rotation", "0")
        self.find("history-row-160")
        self.shell("cmd", "uimode", "night", "yes")
        self.find("history-row-160")
        self.shot("02-restored-dark")
        self.swipe_down()
        before = self.reading_rows()
        self.check(bool(before) and "history-row-160" not in before, "moved up from latest in long history")
        asyncio.run_coroutine_threadsafe(fixture.reply("fixture-tail-arrival"), loop).result(5)
        after = self.reading_rows()
        shared = before.keys() & after.keys()
        self.check(bool(shared) and "history-row-160" not in after and all(before[row] == after[row] for row in shared),
                   "incoming message did not take over reader position")
        approval = dict(
            id="fixture-approval", task_id="fake", tool_name="fixture_tool", summary="합성 승인 확인",
            risk="high", arguments={}, status="pending", expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        )
        asyncio.run_coroutine_threadsafe(fixture.emit("approval.requested", dict(approval=approval)), loop).result(5)
        self.find("거절")
        self.shot("02b-approval-dark")
        approval = dict(approval, status="rejected")
        asyncio.run_coroutine_threadsafe(fixture.emit("approval.resolved", dict(approval=approval)), loop).result(5)
        self.find(sorted(shared)[len(shared) // 2])
        restored = self.reading_rows()
        shared = after.keys() & restored.keys()
        self.check(bool(shared) and all(abs(after[row] - restored[row]) <= 4 for row in shared),
                   "reader returns to the same rows after an approval")
        for _ in range(20):
            self.swipe_down()
            if any(n.get("text") == "앞의 대화를 불러오는 중…" for n in self.nodes()):
                break
        before = self.reading_rows()
        loop.call_soon_threadsafe(fixture.older_allowed.set)
        time.sleep(3)
        after = self.reading_rows()
        shared = before.keys() & after.keys()
        self.check(bool(shared) and all(abs(before[row] - after[row]) <= 4 for row in shared),
                   "reader stays on the same rows when older messages load")
        days = set()
        for _ in range(40):
            nodes = self.nodes()
            days |= {n.get("text") for n in nodes if re.fullmatch(r"(\d+년 )?\d+월 \d+일 .요일", n.get("text") or "")}
            rows = sorted(int(row[-3:]) for row in self.reading_rows())
            self.check(rows == list(range(rows[0], rows[-1] + 1)), f"no missing row between {rows[0]} and {rows[-1]}")
            if rows[0] == 1:
                break
            self.swipe_down()
        self.check(rows[0] == 1 and len(days) == 2, "the whole history opens with one line per day")
        self.shot("03-first-messages-dark")
        self.tell("reject-smoke")
        self.find("전송되지 않음")
        self.tell("next-smoke")
        self.find("reply-next-smoke")
        self.check([p["text"] for p in fixture.posts] == ["history-smoke", "reject-smoke", "next-smoke"], "new input works after rejection; no automatic replay")
        asyncio.run_coroutine_threadsafe(fixture.result_during_answer(), loop).result(5)
        top = {label: int(re.findall(r"\d+", self.find(label).get("bounds"))[1]) for label in ("scheduled-result", "half-answer")}
        self.check(top["scheduled-result"] < top["half-answer"], "a scheduled result does not split the answer being written")
        self.check(all(n.get("text") != "hidden-draft" for n in self.nodes()), "background drafts stay out of the chat")
        self.shell("input", "keyevent", "KEYCODE_HOME")
        time.sleep(2)  # Coming back before the activity stops is not a return to the app.
        fixture.add("assistant", "arrived-while-away")
        self.launch()
        self.find("arrived-while-away")
        self.shot("04-back-from-home-dark")


async def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("serial")
    cli.add_argument("evidence", type=Path)
    args = cli.parse_args()
    if not re.fullmatch(r"emulator-\d+", args.serial):
        cli.error("provide a disposable emulator serial, not a physical device")
    args.evidence.mkdir(parents=True, exist_ok=True)
    device, fixture = Device(args.serial, args.evidence), Fixture()
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", fixture.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", PORT).start()
    try:
        await asyncio.to_thread(device.run, fixture, asyncio.get_running_loop())
    except Exception as error:
        device.checks.append(dict(ok=False, check=f"smoke stopped: {error}"))
        raise
    finally:
        (args.evidence / "results.json").write_text(json.dumps(dict(checks=device.checks, posts=fixture.posts, history=fixture.requests), indent=2))
        for socket in tuple(fixture.sockets):
            await socket.close()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
