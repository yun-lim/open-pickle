"""맥헙 Control Plane 과의 웹소켓 연결 하나 (JSON-RPC 2.0, 텍스트 프레임).

끊기면 간격을 늘려 가며 다시 붙는다. 보낸 요청은 다시 보내지 않는다. 보내지 못한 것(NotConnected)과
보냈지만 답을 모르는 것(OutcomeLost)을 나눠 알려, 부르는 쪽이 같은 일을 두 번 시키지 않게 한다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from . import jcs

logger = logging.getLogger("open_pickle.machub")
# websockets 는 DEBUG 에서 요청 헤더를 적는다. 헤더에 페어링 토큰이 있으므로 그 기록은 남기지 않는다.
_wire_logger = logging.getLogger("open_pickle.machub.wire")
_wire_logger.setLevel(logging.WARNING)

PROTOCOL_VERSION = "2.0"
SUBPROTOCOL = "machub.v2"
DEVICE_NAME = "오픈 피클 서버"
CONNECT_TIMEOUT_SECONDS = 10
CALL_TIMEOUT_SECONDS = 20
CLOSE_TIMEOUT_SECONDS = 3
MAX_FRAME_BYTES = 4 * 1024 * 1024
BACKOFF_FIRST_SECONDS = 1.0
BACKOFF_MAX_SECONDS = 60.0
METHOD_NOT_FOUND = -32601
INTERNAL_ERROR = -32603
NODE_OFFLINE = -32004


class RpcError(Exception):
    """맥헙이 거절한 요청. 앱에 그대로 넘길 수 있는 세 값만 담는다."""

    def __init__(self, error: dict[str, Any]) -> None:
        data = error.get("data")
        data = data if isinstance(data, dict) else {}
        self.code = error.get("code")
        self.symbol = data.get("symbol")
        self.detail = data.get("detail")
        super().__init__(f"{self.symbol or self.code} ({self.detail})")


class NotConnected(Exception):
    """연결이 없어 보내지 않았다."""


class OutcomeLost(Exception):
    """보냈지만 답을 받지 못했다. 맥헙이 처리했을 수도 있다."""


class _Connect(connect):
    """다른 주소로 넘어가지 않는다. 넘어간 곳에도 페어링 토큰이 가기 때문이다."""

    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


Dial = Callable[[str, str], Any]
OnRequest = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any] | None]]
OnNotification = Callable[[str, dict[str, Any]], Awaitable[None]]


def open_socket(url: str, token: str) -> _Connect:
    # 맥헙은 헤더로 인증한 연결에 하위 프로토콜을 되돌려 주지 않으므로 선택됐는지 확인하지 않는다.
    return _Connect(
        url,
        subprotocols=[SUBPROTOCOL],  # type: ignore[list-item]
        additional_headers={"Authorization": f"Bearer {token}"},
        origin=None,
        proxy=None,
        compression=None,
        open_timeout=CONNECT_TIMEOUT_SECONDS,
        close_timeout=CLOSE_TIMEOUT_SECONDS,
        max_size=MAX_FRAME_BYTES,
        logger=_wire_logger,
    )


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def timestamp(ms: int) -> str:
    whole = datetime.fromtimestamp(ms // 1000, UTC).strftime("%Y-%m-%dT%H:%M:%S")
    return f"{whole}.{ms % 1000:03d}Z"


def uuid7() -> str:
    value = now_ms() << 80 | int.from_bytes(os.urandom(10), "big")
    value = value & ~(0xF << 76) | 7 << 76
    value = value & ~(0x3 << 62) | 0x2 << 62
    return str(UUID(int=value))


class ControlPlaneClient:
    def __init__(
        self,
        *,
        url: str,
        token: str,
        node_id: str,
        app_version: str,
        on_request: OnRequest,
        on_notification: OnNotification,
        dial: Dial = open_socket,
    ) -> None:
        self.node_id = node_id
        self._url = url
        self._token = token
        self._app_version = app_version
        self._on_request = on_request
        self._on_notification = on_notification
        self._dial = dial
        self._socket: ClientConnection | None = None
        self._registered = asyncio.Event()
        self._waiting: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._task: asyncio.Task[None] | None = None

    @property
    def connected(self) -> bool:
        return self._registered.is_set()

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def wait_connected(self, timeout: float) -> bool:
        with suppress(TimeoutError):
            async with asyncio.timeout(timeout):
                await self._registered.wait()
        return self.connected

    def registration(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "role": "commander",
            "device_name": DEVICE_NAME,
            "app_version": self._app_version,
        }

    async def call(
        self, method: str, payload: dict[str, Any], *, key: str | None = None
    ) -> dict[str, Any]:
        if not self.connected:
            raise NotConnected
        return await self._request(method, payload, key)

    async def notify(self, method: str, payload: dict[str, Any]) -> None:
        if not self.connected or self._socket is None:
            raise NotConnected
        try:
            await self._send(self._socket, {"method": method, "params": _params(payload)})
        except ConnectionClosed:
            raise NotConnected from None

    # --- 연결 ---

    async def _run(self) -> None:
        delay = BACKOFF_FIRST_SECONDS
        loop = asyncio.get_running_loop()
        while True:
            started = loop.time()
            try:
                async with self._dial(self._url, self._token) as socket:
                    await self._session(socket)
                logger.info("맥헙 연결이 닫혔습니다")
            except Exception as exc:
                logger.warning("맥헙 연결이 끊겼습니다: %s", _reason(exc))
            # 붙자마자 끊기는 일이 되풀이되면(같은 이름의 다른 접속 등) 간격을 줄이지 않는다.
            if loop.time() - started > BACKOFF_MAX_SECONDS:
                delay = BACKOFF_FIRST_SECONDS
            await asyncio.sleep(delay * random.uniform(0.8, 1.0))
            delay = min(delay * 2, BACKOFF_MAX_SECONDS)

    async def _session(self, socket: ClientConnection) -> None:
        self._socket = socket
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(self._read(socket))
                await self._request("node.register", self.registration())
                self._registered.set()
                logger.info("맥헙에 연결했습니다")
        except asyncio.CancelledError:
            await socket.close()
            raise
        finally:
            self._registered.clear()
            self._socket = None

    async def _read(self, socket: ClientConnection) -> None:
        try:
            async for text in socket:
                try:
                    frame = jcs.parse(text) if isinstance(text, str) else None
                except jcs.JcsError as exc:
                    logger.warning("맥헙이 보낸 프레임을 읽을 수 없어 버렸습니다: %s", exc.code)
                    continue
                if isinstance(frame, dict):
                    await self._dispatch(socket, frame)
        finally:
            self._registered.clear()
            for waiting in self._waiting.values():
                if not waiting.done():
                    waiting.set_exception(OutcomeLost())

    async def _dispatch(self, socket: ClientConnection, frame: dict[str, Any]) -> None:
        rpc_id, method = frame.get("id"), frame.get("method")
        if not isinstance(method, str):
            waiting = self._waiting.get(rpc_id) if isinstance(rpc_id, str) else None
            if waiting is not None and not waiting.done():
                waiting.set_result(frame)
            return
        params = frame.get("params")
        payload = params.get("payload") if isinstance(params, dict) else None
        payload = payload if isinstance(payload, dict) else {}
        try:
            if rpc_id is None:
                await self._on_notification(method, payload)
                return
            result = await self._on_request(method, payload)
        except Exception:
            # 처리 하나가 실패해도 연결은 유지한다.
            logger.exception("맥헙 메시지를 처리하지 못했습니다: %s", method)
            return
        await self._send(
            socket,
            {"id": rpc_id, "result": result}
            if result is not None
            else {"id": rpc_id, "error": _unknown_method(method)},
        )

    async def _request(
        self, method: str, payload: dict[str, Any], key: str | None = None
    ) -> dict[str, Any]:
        if self._socket is None:
            raise NotConnected
        rpc_id = uuid7()
        waiting: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiting[rpc_id] = waiting
        try:
            async with asyncio.timeout(CALL_TIMEOUT_SECONDS):
                await self._send(
                    self._socket, {"id": rpc_id, "method": method, "params": _params(payload, key)}
                )
                frame = await waiting
        except (TimeoutError, ConnectionClosed):
            raise OutcomeLost from None
        finally:
            self._waiting.pop(rpc_id, None)
        if isinstance(frame.get("error"), dict):
            raise RpcError(frame["error"])
        result = frame.get("result")
        return result if isinstance(result, dict) else {}

    async def _send(self, socket: ClientConnection, frame: dict[str, Any]) -> None:
        await socket.send(
            json.dumps({"jsonrpc": "2.0", **frame}, ensure_ascii=False, separators=(",", ":"))
        )


def _params(payload: dict[str, Any], key: str | None = None) -> dict[str, Any]:
    idempotency = {"idempotency_key": key} if key else {}
    return {"protocol_version": PROTOCOL_VERSION, **idempotency, "payload": payload}


def _unknown_method(method: str) -> dict[str, Any]:
    return {
        "code": METHOD_NOT_FOUND,
        "message": "ERR_METHOD_NOT_FOUND",
        "data": {"symbol": "ERR_METHOD_NOT_FOUND", "detail": "unknown_method", "method": method},
    }


def _reason(exc: BaseException) -> str:
    """로그에 남길 까닭. 예외의 글에는 주소나 헤더가 있을 수 있어 종류만 적는다."""
    while isinstance(exc, BaseExceptionGroup):
        exc = exc.exceptions[0]
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(exc, RpcError):
        return str(exc)
    return f"{type(exc).__name__}{f' {status}' if status else ''}"
