"""답장과 인용을 보려고 채팅만 하는 가짜 서버. 앱이 보낸 것을 적고, 시키는 대로 글과 이벤트를 보낸다. 조종은 /_ctl, 기록은 /_log."""
import datetime as D, json
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocketDisconnect

MSGS, GOT, TASKS, SOCKETS, S = [], [], {}, set(), dict(n=0, fail=0, files=True)
PHOTO = open("photo.jpg", "rb").read()
KINDS = dict(jpg=("image", "image/jpeg"), pdf=("pdf", "application/pdf"), mp4=("video", "video/mp4"))
now = lambda: D.datetime.now(D.timezone.utc)


def add(role, text, task=None, reply_to=None, answered_by=None, ago=0, files=()):
    S["n"] += 1; m = dict(id=f"msg_{S['n']}", conversation_id="conv_main", role=role, text=text, task_id=task, created_at=(now() - D.timedelta(minutes=ago)).isoformat(),
                          reply_to_message_id=reply_to, answered_by_task_id=answered_by, attachments=[dict(id=f"file_{S['n']}_{i}_{f[-3:]}", name=f, mime=KINDS[f[-3:]][1], size=len(PHOTO), kind=KINDS[f[-3:]][0]) for i, f in enumerate(files)])
    MSGS.append(m); return m
async def emit(kind, **data):
    for ws in list(SOCKETS):
        try: await ws.send_text(json.dumps(dict(type=kind, ts=now().isoformat(), data=dict(data))))
        except Exception: SOCKETS.discard(ws)
async def ctl(req: Request):
    b = await req.json(); out = []
    if b.get("clear"): MSGS.clear(); GOT.clear(); TASKS.clear()
    if "fail" in b: S["fail"] = b["fail"]
    if "files" in b: S["files"] = b["files"]
    for m in b.get("add", []): out.append(add(**m)["id"])
    for m in MSGS:
        if m["id"] in b.get("set", {}): m.update(b["set"][m["id"]])
    if t := b.get("write"): await emit("chat.delta", conversation_id="conv_main", task_id=t["task"], message_id="msg_w_" + t["task"], delta=t["text"])
    if t := b.get("answer"):
        m = add("assistant", t["text"], t["task"]); m["id"] = "msg_w_" + t["task"]; out.append(m["id"])
        await emit("chat.completed", conversation_id="conv_main", task_id=t["task"], message_id=m["id"], text=t["text"], attachments=[])
    if t := b.get("tool"): await emit("tool.started", conversation_id="conv_main", task_id=t["task"], tool_name=t["name"], text=t["text"])
    if t := b.get("merged"): await emit("chat.merged", conversation_id="conv_main", task_id=t["task"], message_id=t["message"], answered_by_task_id=t["by"])
    if t := b.get("task"): TASKS[t["id"]] = dict(kind="chat", conversation_id="conv_main", **t); await emit("task.updated", task=TASKS[t["id"]])
    return JSONResponse(out)
async def log(_): return JSONResponse(dict(got=GOT, msgs=MSGS))
async def http(req: Request):
    path = req.url.path.removeprefix("/api/v1")
    if path == "/conversations/main": return JSONResponse(dict(id="conv_main", updated_at=now().isoformat()))
    if path.endswith("/messages") and req.method == "GET":
        items = sorted(MSGS, key=lambda m: m["created_at"]); cut = req.query_params.get("cursor"); limit = int(req.query_params.get("limit", 50))
        if cut: items = items[:next(i for i, m in enumerate(items) if m["id"] == cut)]
        page = items[-limit:]; return JSONResponse(dict(items=page, next_cursor=page[0]["id"] if len(items) > limit else None))
    if path == "/chat/messages":
        b = await req.json(); GOT.append(b)
        if S["fail"]: S["fail"] -= 1; return JSONResponse(dict(error=dict(code="validation_error", message="시험")), 422)
        task = f"task_{len(GOT)}"; known = b.get("reply_to_message_id") if any(m["id"] == b.get("reply_to_message_id") for m in MSGS) else None
        m = add("user", b["text"], task, reply_to=known)
        TASKS[task] = dict(id=task, kind="chat", status="queued", conversation_id="conv_main")
        await emit("chat.accepted", conversation_id="conv_main", task_id=task, message_id=m["id"], run_id="r", status="queued", created_at=m["created_at"])
        return JSONResponse(dict(message_id=m["id"], conversation_id="conv_main", run_id="r", task_id=task, status="queued", created_at=m["created_at"]), 202)
    if path.startswith("/tasks/"): t = TASKS.get(path[7:]); return JSONResponse(t or dict(error=dict(code="not_found", message="없음")), 200 if t else 404)
    if path.startswith("/files/"): return Response(PHOTO, media_type="image/jpeg") if S["files"] and path.endswith("_jpg") else Response(status_code=404)
    return JSONResponse(dict(items=[], next_cursor=None))
async def ws(ws):
    await ws.accept(); SOCKETS.add(ws); await ws.send_text(json.dumps(dict(type="session.ready", ts=now().isoformat(), data={})))
    try:
        while True: await ws.receive_text()
    except WebSocketDisconnect: pass
    finally: SOCKETS.discard(ws)
uvicorn.run(Starlette(routes=[Route("/_ctl", ctl, methods=["POST"]), Route("/_log", log), WebSocketRoute("/ws/chat", ws), Route("/{p:path}", http, methods=["GET", "POST"])]), host="127.0.0.1", port=8001, log_level="warning")
