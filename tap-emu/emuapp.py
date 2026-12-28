"""Scratch: 실제 서버에 지난 글 넣기와 앞의 글 늦추기만 더한다."""
import asyncio, os
from datetime import datetime
from app.main import app
from app.store import MAIN_CONVERSATION_ID as MAIN
from fastapi import Request

HOLD = os.environ["EMU_DIR"] + "/hold-"
DELAY = os.environ["EMU_DIR"] + "/delay-ms"  # 스케줄 목록의 답을 이만큼 늦춘다
CHAT = "/api/v1/chat/messages"


@app.post("/_seed")
async def seed(req: Request):
    body, store = await req.json(), app.state.runtime.store
    await store.ensure_conversation(MAIN)
    ids = store.messages_by_conversation.setdefault(MAIN, [])
    old = list(ids)
    for item in body["items"]:
        m = await store.add_message(MAIN, item["role"], item["text"])
        if "at" in item:
            store.messages[m.id] = m.model_copy(update={"created_at": datetime.fromisoformat(item["at"])})
    if body.get("before"):
        ids[:] = ids[len(old):] + old
    return {"count": len(ids)}


@app.post("/_reset")
async def reset():
    store = app.state.runtime.store
    store.messages_by_conversation[MAIN] = []
    return {}


@app.post("/_approval")
async def approval(req: Request):
    from app import schemas as sc
    from app.main import _request_approval
    body, rt = await req.json(), app.state.runtime
    await rt.store.ensure_conversation(MAIN)
    task = await rt.store.create_task(kind="chat", conversation_id=MAIN, title=body["summary"])
    made, _ = await _request_approval(rt, task_id=task.id, conversation_id=MAIN, tool_name="demo.high_risk_action", summary=body["summary"], risk=sc.RiskLevel.HIGH, arguments={})
    return {"id": made.id}


class Hold:
    """앱의 요청을 처리한 뒤, 이름에 맞는 hold- 파일이 있는 동안 응답을 붙들어 늦게 온 것처럼 만든다."""
    def __init__(self, inner): self.inner = inner

    def name(self, scope):
        path = scope["path"]
        if scope["type"] == "websocket": return "ws"
        if path == CHAT and scope["method"] == "POST": return "post"
        if path == "/api/v1/approvals": return "approvals"
        if path == "/api/v1/schedules" and scope["method"] == "GET": return "schedules"
        if path.endswith("/input"): return "input"
        if path == "/api/v1/memories" and scope["method"] == "POST": return "memory"
        if path.endswith("/messages") and scope["method"] == "GET": return "older" if b"cursor=" in scope["query_string"] else "latest"

    async def __call__(self, scope, receive, send):
        name = self.name(scope) if scope["type"] in ("http", "websocket") else None
        if name is None or (b"x-drive", b"1") in scope["headers"]: return await self.inner(scope, receive, send)

        async def wait():
            if name == "schedules" and os.path.exists(DELAY): await asyncio.sleep(int(open(DELAY).read() or 0) / 1000)
            while os.path.exists(HOLD + name): await asyncio.sleep(.1)
        if name == "ws": await wait(); return await self.inner(scope, receive, send)

        async def late(message):
            if message["type"] == "http.response.start": await wait()
            await send(message)
        await self.inner(scope, receive, late)


app.add_middleware(Hold)


if os.environ.get("EMU_SHOP"): import shop  # noqa: E402,F401
