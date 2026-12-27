"""Scratch: 실제 서버에 지난 글 넣기와 앞의 글 늦추기만 더한다."""
import asyncio, os
from datetime import datetime
from app.main import app
from app.store import MAIN_CONVERSATION_ID as MAIN
from fastapi import Request

HOLD = os.environ["EMU_DIR"] + "/hold"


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


class Hold:
    def __init__(self, inner): self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and b"cursor=" in scope["query_string"]:
            while os.path.exists(HOLD): await asyncio.sleep(.1)
        await self.inner(scope, receive, send)


app.add_middleware(Hold)
