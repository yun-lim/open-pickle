"""첫 글자를 기다리는 동안 하는 일을 알리고, 모델 서버와의 연결을 이어 쓴다 (#47 P0-4)."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.config import Settings
from app.router import Capability, ModelRequest, ProviderError, ToolSpec, build_default_router
from app.schemas import RiskLevel
from app.tools.registry import Tool

from .conftest import TOKEN
from .test_agent import KEY, chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import decide, receive_until, wait_for_task


def register(client, risk):
    async def handler(arguments):
        return "본문"

    client.app.state.runtime.tools.register(
        Tool(ToolSpec("open_page", "열기"), risk, handler, title="웹페이지 읽기", url_argument="url")
    )


@pytest.mark.parametrize(
    ("url", "text"),
    [
        ("https://search.example/?q=비밀", "웹페이지 읽기 · search.example"),
        ("https://[잘못", "웹페이지 읽기"),
    ],
)
def test_the_app_is_told_what_is_running_before_the_first_text(deepseek, url, text):  # noqa: F811
    client, _ = deepseek([tool_reply("open_page", json.dumps({"url": url})), text_reply("답")])
    register(client, RiskLevel.LOW)
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client)
        events = receive_until(ws, "chat.completed")
    started = next(e["data"] for e in events if e["type"] == "tool.started")
    assert started == {
        "conversation_id": accepted["conversation_id"],
        "task_id": accepted["task_id"],
        "tool_name": "open_page",
        "text": text,
        "seq": 1,
    }
    types = [e["type"] for e in events]
    assert types.index("tool.started") < types.index("chat.delta")


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_tool_that_needs_approval_starts_only_after_it(deepseek, decision):  # noqa: F811
    client, _ = deepseek([tool_reply("open_page", "{}"), text_reply("답")])
    register(client, RiskLevel.HIGH)
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client)
        waiting = receive_until(ws, "approval.requested")
        decide(client, waiting[-1]["data"]["approval"]["id"], decision)
        status = "completed" if decision == "approve" else "canceled"
        wait_for_task(client, accepted["task_id"], status)
        ws.send_json({"type": "ping"})
        later = receive_until(ws, "pong")
    assert "tool.started" not in [e["type"] for e in waiting]
    assert ("tool.started" in [e["type"] for e in later]) == (decision == "approve")


async def ask(router):
    request = ModelRequest(
        capability=Capability.TOOL_CALLING, messages=[{"role": "user", "content": "안녕"}]
    )
    return "".join([chunk.text async for chunk in router.stream(request) if chunk.text])


async def model_server(answer):
    """answer(연결 번호, 그 연결의 요청 번호) 가 False 면 응답하지 않고 연결을 끊는다."""
    connections = 0

    async def serve(reader, writer):
        nonlocal connections
        connections += 1
        number, asked = connections, 0
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode().lower()
                length = int(head.split("content-length: ")[1].split("\r\n")[0])
                await reader.readexactly(length)
                asked += 1
                if not answer(number, asked):
                    break
                body = text_reply("답").content
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    settings = Settings(
        _env_file=None,
        force_stub_models=False,
        DEEPSEEK_API_KEY=KEY,
        deepseek_base_url=f"http://127.0.0.1:{port}",
    )
    return server, build_default_router(settings), lambda: connections


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (lambda connection, asked: True, 1),
        (lambda connection, asked: asked == 1, 3),
    ],
    ids=["kept-open", "closed-while-idle"],
)
async def test_model_calls_share_a_connection(answer, expected):
    server, router, connections = await model_server(answer)
    async with server:
        assert [await ask(router) for _ in range(3)] == ["답"] * 3
        await router.close()
    assert connections() == expected


async def test_a_server_that_never_answers_is_asked_only_twice():
    server, router, connections = await model_server(lambda connection, asked: False)
    async with server:
        with pytest.raises(ProviderError, match="연결하지 못했습니다"):
            await ask(router)
        await router.close()
    assert connections() == 2
