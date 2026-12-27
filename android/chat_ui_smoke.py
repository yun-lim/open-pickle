#!/usr/bin/env python3
"""Synthetic API-35 chat UI smoke. Requires aiohttp and a disposable APK/emulator.

Run: python3 android/chat_ui_smoke.py emulator-5554 /tmp/chat-ui-evidence
This script clears the installed debug app's data on the named emulator only.
It never contacts an external backend or uses a real token.
"""
import argparse
import asyncio
from collections import defaultdict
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
TOKEN = "synthetic-ui-smoke-only"
EMPTY = "메시지를 입력해 대화를 시작하세요."


class Fixture:
    def __init__(self):
        self.rows = defaultdict(list)
        self.sockets = set()
        self.posts = []
        self.requests = []

    def add(self, chat, role, text):
        row = dict(id=f"{chat}-{len(self.rows[chat]) + 1}", conversation_id=chat, role=role, text=text)
        self.rows[chat].append(row)
        return row

    async def emit(self, event, data):
        for socket in tuple(self.sockets):
            if not socket.closed:
                await socket.send_json(dict(type=event, data=data))

    async def reply(self, chat, text):
        row = self.add(chat, "assistant", text)
        await self.emit("chat.completed", dict(conversation_id=chat, task_id="fake", message_id=row["id"], text=text))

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
        if req.path == "/api/v1/chat/messages" and req.method == "GET":
            chat = req.query["conversation_id"]
            self.requests.append(chat)
            return web.json_response(dict(items=self.rows[chat][-int(req.query["limit"]):], next_cursor=None))
        if req.path == "/api/v1/chat/messages" and req.method == "POST":
            payload = await req.json()
            self.posts.append(payload)
            text = payload["text"]
            if text == "reject-smoke":
                return web.json_response(dict(error=dict(code="validation_error", message="synthetic rejection")), status=422)
            chat = payload.get("conversation_id") or f"chat-{len(self.rows) + 1}"
            row = self.add(chat, "user", text)
            if text == "history-smoke":
                for i in range(1, 161):
                    self.add(chat, "assistant" if i % 2 else "user", f"history-row-{i:03d}")
            # REST acceptance can be broadcast before the REST receipt (Capy #42).
            await self.emit("chat.accepted", dict(conversation_id=chat, task_id="fake", message_id=row["id"]))
            async def send_reply():
                await asyncio.sleep(0.4)
                await self.reply(chat, f"reply-{text}")
            asyncio.create_task(send_reply())
            return web.json_response(dict(message_id=row["id"], conversation_id=chat, run_id="fake", task_id="fake", status="queued"), status=202)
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
        self.find("history-row-160")
        self.shell("am", "force-stop", APP)
        self.launch()
        self.find("history-row-160")
        self.check(fixture.requests.count("chat-1") >= 2, "same long history restored after process restart")
        self.shell("settings", "put", "system", "user_rotation", "1")
        self.find("reply-history-smoke")
        self.check(fixture.requests.count("chat-1") >= 3, "same history loaded after rotation")
        self.shell("settings", "put", "system", "user_rotation", "0")
        self.find("history-row-160")
        self.shell("cmd", "uimode", "night", "yes")
        self.find("history-row-160")
        self.shot("02-restored-dark")
        width, height = map(int, re.findall(r"(\d+)x(\d+)", self.shell("wm", "size"))[-1])
        self.shell("input", "swipe", str(width // 2), str(height * 3 // 10), str(width // 2), str(height * 7 // 10), "400")
        time.sleep(2)  # Compare the settled viewport, not two frames of the same fling.
        before = self.reading_rows()
        self.check(bool(before) and "history-row-160" not in before, "moved up from latest in long history")
        asyncio.run_coroutine_threadsafe(fixture.reply("chat-1", "fixture-tail-arrival"), loop).result(5)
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
        self.tap("새 대화")
        self.find(EMPTY)
        self.shot("03-empty-dark")
        self.tell("reject-smoke")
        self.find("전송되지 않음")
        self.tell("next-smoke")
        self.find("reply-next-smoke")
        self.check([p["text"] for p in fixture.posts] == ["history-smoke", "reject-smoke", "next-smoke"], "new input works after rejection; no automatic replay")
        self.tap("대화 목록")
        self.tap("history-smoke")
        self.find("fixture-tail-arrival")
        self.check(fixture.requests[-1] == "chat-1", "chat-list selection reloaded original history")
        self.shot("04-switched-dark")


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
