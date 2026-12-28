"""Scratch: 실제 서버에 지난 글 넣기와 앞의 글 늦추기만 더한다."""
import asyncio, os
from datetime import datetime
from app.files import FileRecord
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


NORMAL = {}


@app.post("/_wait")
async def wait_for(req: Request):
    """승인 카드가 기다리는 시간(초)을 바꾼다. 적지 않은 것은 서버의 기본값으로 돌린다."""
    body, have = await req.json(), app.state.runtime.settings
    for key, name in (("chat", "approval_ttl_seconds"), ("background", "background_approval_ttl_seconds")):
        NORMAL.setdefault(name, getattr(have, name))
        setattr(have, name, body.get(key, NORMAL[name]))
    return NORMAL


@app.post("/_photo")
async def photo():
    """사용자가 보낸 사진 하나를 대화에 넣는다."""
    store, data = app.state.runtime.store, open(os.environ["EMU_DIR"] + "/../quote-emu/photo.jpg", "rb").read()
    await store.ensure_conversation(MAIN)
    file = FileRecord("file_photo_" + os.urandom(3).hex(), "영수증.jpg", "image/jpeg", "image", len(data), data=data)
    await store.add_file(file)
    await store.add_message(MAIN, "user", "", file_ids=[file.id])
    return {"id": file.id}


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
        if path.endswith("/settle"): return "settle"
        if path.startswith("/api/v1/vault/logins/") and path.endswith("/finish"): return "login"
        if path.startswith("/api/v1/rules/"): return "rule"
        if path == "/api/v1/files/video": return "video"
        if path == "/api/v1/memories" and scope["method"] == "POST": return "memory"
        if path.endswith("/messages") and scope["method"] == "GET": return "older" if b"cursor=" in scope["query_string"] else "latest"

    async def __call__(self, scope, receive, send):
        name = self.name(scope) if scope["type"] in ("http", "websocket") else None
        if name is None or (b"x-drive", b"1") in scope["headers"]: return await self.inner(scope, receive, send)

        if name == "video": open(os.environ["EMU_DIR"] + "/got-video", "a").write("x")  # 장면이 오기 시작했다
        async def wait():
            if name == "schedules" and os.path.exists(DELAY): await asyncio.sleep(int(open(DELAY).read() or 0) / 1000)
            while os.path.exists(HOLD + name): await asyncio.sleep(.1)
        # login 은 서버가 받기 전에 붙든다. 앱이 아직 답을 받지 못한 때를 본다.
        if name in ("ws", "login"): await wait(); return await self.inner(scope, receive, send)

        async def late(message):
            if message["type"] == "http.response.start": await wait()
            await send(message)
        await self.inner(scope, receive, late)


app.add_middleware(Hold)


@app.post("/_rules_said")
async def rules_said(req: Request):
    from datetime import timedelta
    from app import schemas as s
    from app.store import utcnow
    body, store, now = await req.json(), app.state.runtime.store, utcnow()
    await store.change_rules({f"rule_{i}": s.Rule(id=f"rule_{i}", instruction=x["text"], said=x["said"], enabled=x["on"], created_at=now, updated_at=now - timedelta(minutes=i)) for i, x in enumerate(body["items"])})
    return {}


class NoRules:
    def __init__(self, inner): self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/api/v1/rules") and os.path.exists(os.environ["EMU_DIR"] + "/no-rules"): scope = {**scope, "path": "/api/v1/none", "raw_path": b"/api/v1/none"}
        await self.inner(scope, receive, send)


app.add_middleware(NoRules)


@app.post("/_rules_said")
async def rules_said(req: Request):
    from datetime import timedelta
    from app import schemas as s
    from app.store import utcnow
    body, store, now = await req.json(), app.state.runtime.store, utcnow()
    await store.change_rules({f"rule_{i}": s.Rule(id=f"rule_{i}", instruction=x["text"], said=x["said"], enabled=x["on"], created_at=now, updated_at=now - timedelta(minutes=i)) for i, x in enumerate(body["items"])})
    return {}


class NoRules:
    def __init__(self, inner): self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/api/v1/rules") and os.path.exists(os.environ["EMU_DIR"] + "/no-rules"): scope = {**scope, "path": "/api/v1/none", "raw_path": b"/api/v1/none"}
        await self.inner(scope, receive, send)


app.add_middleware(NoRules)


def slow_handover():
    """hold-handover 가 있는 동안 화면을 넘기지 않는다. 직접 로그인을 고른 뒤 화면이 오기 전의 틈을 늘린다."""
    handovers = app.state.runtime.handovers; real = handovers.hand_over
    async def hand_over(*a, **k):
        while os.path.exists(HOLD + "handover"): await asyncio.sleep(.1)
        return await real(*a, **k)
    handovers.hand_over = hand_over
if getattr(app.state.runtime, "handovers", None) is not None: slow_handover()


if os.environ.get("EMU_SHOP"): import shop  # noqa: E402,F401
try: import fakes  # noqa: E402,F401
except ImportError as e: print("가짜를 켜지 않는다:", e, flush=True)
