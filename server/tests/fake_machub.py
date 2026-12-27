"""루프백 웹소켓으로 흉내 낸 맥헙 Control Plane 과 실행기. 키는 시험 벡터의 시험 전용 키다."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
from websockets.asyncio.server import ServerConnection, serve

from app.machub import crypto, jcs
from app.machub.client import open_socket, uuid7

VECTOR = json.loads(
    (Path(__file__).parent / "vectors" / "enroll-app-v3.json").read_text(encoding="utf-8")
)
ORIGIN = "https://mac.example.ts.net:8443"
CP_URL = "wss://mac.example.ts.net:9443/ws"
TOKEN = "pt_test_only_pairing_token"
COMMANDER = "nd_pixel"
EXECUTOR = "nd_macmini"
EXECUTOR_KEY = {
    "key_id": VECTOR["executor_key"]["key_id"],
    "public_key_x963_b64u": VECTOR["executor_key"]["x963_b64u"],
}
EXECUTOR_PRIVATE = VECTOR["executor_key"]["private_jwk_test_only"]["d"]
DEVICE_KEY = VECTOR["statement"]["device_key"]
DEVICE_PRIVATE = VECTOR["keys"]["device_key"]["private_jwk_test_only"]["d"]
SEALED_AT = 1798300020000


def config(**changes: Any) -> dict[str, Any]:
    return {
        "v": 1,
        "cp_url": CP_URL,
        "executor_key": EXECUTOR_KEY,
        "executor_node_id": EXECUTOR,
        "pwa_origin": ORIGIN,
        "rp_id": "mac.example.ts.net",
        "vapid_public_key_b64u": EXECUTOR_KEY["public_key_x963_b64u"],
        **changes,
    }


def seal(body: dict[str, Any], context: str, private: str = EXECUTOR_PRIVATE) -> dict[str, Any]:
    preimage = crypto.seal_preimage(context, EXECUTOR_KEY["key_id"], SEALED_AT, body)
    signature = crypto.sign(crypto.load_private(private), preimage)
    return {
        **body,
        "executor_seal": {
            "key_id": EXECUTOR_KEY["key_id"],
            "executor_time_ms": SEALED_AT,
            "p1363_b64u": signature,
        },
    }


class FakeMacHub:
    """받은 프레임을 모두 적어 두고, 시험이 시키는 대로 답하고 사건을 보낸다."""

    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []
        self.headers: list[Any] = []
        self.enrollment_status = "pending_local_confirmation"
        self.replies: dict[str, dict[str, Any]] = {}
        # task.submit 에 답하기 전에 보낼 사건, 답한 뒤에 보낼 사건
        self.before_answer: list[dict[str, Any]] = []
        self.after_answer: list[dict[str, Any]] = []
        self.answer_interrupts = True
        self.drop_on: str | None = None
        self.port = 0
        self._sockets: set[ServerConnection] = set()

    async def start(self) -> None:
        self._server = await serve(
            self._serve, "127.0.0.1", 0, select_subprotocol=lambda *_: None
        )
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        self._server.close()
        await self._server.wait_closed()

    async def disconnect(self) -> None:
        for socket in list(self._sockets):
            await socket.close()

    def sent(self, method: str) -> list[dict[str, Any]]:
        return [f for f in self.frames if f.get("method") == method]

    async def _serve(self, socket: ServerConnection) -> None:
        self.headers.append(socket.request.headers)
        self._sockets.add(socket)
        try:
            async for text in socket:
                frame = jcs.parse(text)
                self.frames.append(frame)
                if self.drop_on and frame.get("method") == self.drop_on:
                    self.drop_on = None
                    await socket.close()
                    return
                await self._answer(socket, frame)
        finally:
            self._sockets.discard(socket)

    async def _answer(self, socket: ServerConnection, frame: dict[str, Any]) -> None:
        method = frame.get("method")
        if method == "session.interrupt" and self.answer_interrupts:
            await self.notify(method, {**frame["params"]["payload"], "new_epoch_id": 20})
        if method is None or "id" not in frame:
            return
        reply: dict[str, Any] = {"result": {}}
        if method == "node.register":
            result = {"node_id": COMMANDER, "protocol_version": "2.0", "current_epoch_id": 19}
            if "app_enrollment" in frame["params"]["payload"]:
                result["enrollment_status"] = self.enrollment_status
            reply = {"result": result}
        elif method == "task.submit":
            for event in self.before_answer:
                await self.notify("task.event", event)
            reply = {"result": {"task_id": "tsk_1042", "status": "accepted"}}
        reply = self.replies.get(method, reply)
        await socket.send(json.dumps({"jsonrpc": "2.0", "id": frame["id"], **reply}))
        if method == "task.submit":
            for event in self.after_answer:
                await self.notify("task.event", event)

    async def _broadcast(self, frame: dict[str, Any]) -> None:
        for socket in list(self._sockets):
            await socket.send(json.dumps({"jsonrpc": "2.0", **frame}, ensure_ascii=False))

    async def notify(self, method: str, payload: dict[str, Any]) -> None:
        params = {"protocol_version": "2.0", "payload": payload}
        await self._broadcast({"method": method, "params": params})

    async def request(self, method: str, payload: dict[str, Any]) -> str:
        rpc_id = uuid7()
        params = {"protocol_version": "2.0", "payload": payload}
        await self._broadcast({"id": rpc_id, "method": method, "params": params})
        return rpc_id

    # --- 서버를 이 가짜에 붙인다 ---

    def attach(self, machub: Any, served: dict[str, Any] | None = None) -> None:
        def answer(request: httpx.Request) -> httpx.Response:
            assert str(request.url) == f"{ORIGIN}/config.json"
            return httpx.Response(200, json=served or config())

        def dial(url: str, token: str) -> Any:
            assert url == CP_URL
            return open_socket(f"ws://127.0.0.1:{self.port}/ws", token)

        machub.http_transport = httpx.MockTransport(answer)
        machub.dial = dial


def event(
    seq: int, kind: str, body: dict[str, Any], *, private: str = EXECUTOR_PRIVATE
) -> dict[str, Any]:
    payload = {
        "task_id": "tsk_1042",
        "seq": seq,
        "at": "2026-12-18T07:10:00.123Z",
        "kind": kind,
        "body": body,
    }
    return seal(payload, "task.event", private)


def answer(seq: int, text: str, **options: Any) -> dict[str, Any]:
    return event(seq, "log", {"text": text, "produced_by": "model"}, **options)


def prepare_body(**changes: Any) -> dict[str, Any]:
    return {
        "origin": ORIGIN,
        "pairing_token": TOKEN,
        "commander_node_id": COMMANDER,
        "executor_node_id": EXECUTOR,
        "executor_key_id": EXECUTOR_KEY["key_id"],
        **changes,
    }


def submit_body(agent_key: dict[str, str], /, **changes: Any) -> dict[str, Any]:
    """폰이 하는 일: 문장을 만들고 기기 키로 서명한다."""
    canonical = jcs.canonicalize({**VECTOR["statement"], "agent_key": agent_key, **changes})
    signature = crypto.sign(crypto.load_private(DEVICE_PRIVATE), crypto.enroll_preimage(canonical))
    return {
        "statement_canonical": canonical,
        "bind_tag": VECTOR["app_enrollment"]["bind_tag"],
        "device_sig": signature,
    }


def enroll_result(agent_key: str, **changes: Any) -> dict[str, Any]:
    body = {
        "enroll_id": VECTOR["statement"]["enroll_id"],
        "executor_node_id": EXECUTOR,
        "commander_node_id": COMMANDER,
        "status": "enrolled",
        "device_key_id": DEVICE_KEY["key_id"],
        "agent_key_id": agent_key,
        **changes,
    }
    return seal({k: v for k, v in body.items() if v is not None}, "node.enroll_result")


async def until(condition: Any, seconds: float = 5) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.01)
