"""넘겨받기만 하는 가짜 서버. 주소 바꾸기를 보려고 A(8451)와 B(8452) 둘을 HTTPS 로 연다.

앱이 보낸 것을 온 순서대로 적고, 시키면 답을 붙들어 "아직 보내는 중"을 만든다. 조종은 http://127.0.0.1:8450 으로 한다.
  POST /ctl {"server": "A", "hold": ["input", "finish"], "new": true, "clear": true}   준 것만 바꾼다
  GET  /log  {"A": {"got": [{"t": 초, "what": "tap"}], "status": "waiting"}, "B": ...}
"""
import asyncio, datetime as D, json, os, sys, time
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocketDisconnect

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN = "hov-smoke-token-0123456789"
PAGE = open(HERE + "/page.jpg", "rb").read()
START = time.time()
now = lambda: D.datetime.now(D.timezone.utc)


class Fake:
    def __init__(self, name):
        self.name, self.got, self.hold, self.sockets, self.handover, self.count = name, [], set(), set(), None, 0

    def note(self, what): self.got.append(dict(t=round(time.time() - START, 2), what=what)); print(self.name, what, flush=True)

    async def emit(self, kind):
        event = json.dumps(dict(type=kind, ts=now().isoformat(), data=dict(handover=self.handover)))
        for ws in list(self.sockets):
            try: await ws.send_text(event)
            except Exception: self.sockets.discard(ws)

    async def new(self):
        self.count += 1
        self.handover = dict(id=f"hov_{self.name}{self.count}", site="shop.example", reason=f"{self.name} 서버의 로그인을 끝내 주세요", status="waiting", width=420, height=800,
                             expires_at=(now() + D.timedelta(minutes=10)).isoformat())
        await self.emit("browser.handover.requested")

    async def held(self, what):
        while what in self.hold: await asyncio.sleep(.05)

    async def http(self, req: Request):
        if req.headers.get("authorization") != "Bearer " + TOKEN: return JSONResponse({}, 401)
        path, h = req.url.path.removeprefix("/api/v1"), self.handover
        if path == "/conversations/main": return JSONResponse(dict(id="conv_main"))
        if path.endswith("/messages") or path in ("/approvals",) or path.endswith("/outbox"): return JSONResponse(dict(items=[], next_cursor=None))
        if path == "/browser/handovers": return JSONResponse(dict(items=[h] if h and h["status"] == "waiting" else []))
        if path.startswith("/browser/handovers/"):
            _, _, _, id, do = path.split("/")
            if h is None or h["id"] != id: self.note(f"unknown {do}"); return JSONResponse({}, 404)
            if do == "screen": return Response(PAGE, media_type="image/jpeg", headers={"X-Handover-Site": h["site"]}) if h["status"] == "waiting" else JSONResponse({}, 410)
            body = await req.json()
            if do == "input":
                self.note(" ".join([body["type"], *([body["key"]] if "key" in body else [])])); await self.held("input")
                return Response(status_code=204) if h["status"] == "waiting" else JSONResponse({}, 410)
            self.note("finish " + body["result"]); await self.held("finish")
            if await req.is_disconnected(): self.note("hung up"); return JSONResponse({}, 499)
            if h["status"] == "waiting": h["status"] = body["result"]; await self.emit("browser.handover.updated")
            return JSONResponse(h) if h["status"] == body["result"] else JSONResponse({}, 409)
        return JSONResponse({}, 200)

    async def ws(self, ws):
        await ws.accept(); self.sockets.add(ws); self.note("connected")
        await ws.send_text(json.dumps(dict(type="session.ready", ts=now().isoformat(), data={})))
        try:
            while True: await ws.receive_text()
        except WebSocketDisconnect: pass
        finally: self.sockets.discard(ws)

    def app(self): return Starlette(routes=[WebSocketRoute("/ws/chat", self.ws), Route("/{p:path}", self.http, methods=["GET", "POST"])])


FAKES = {n: Fake(n) for n in "AB"}


async def ctl(req):
    body = await req.json(); fake = FAKES[body["server"]]
    if body.get("clear"): fake.got.clear()
    if "hold" in body: fake.hold = set(body["hold"])
    if body.get("new"): await fake.new()
    return JSONResponse(dict(id=(fake.handover or {}).get("id")))


async def log(_): return JSONResponse({n: dict(got=f.got, status=(f.handover or {}).get("status"), sockets=len(f.sockets)) for n, f in FAKES.items()})


async def main():
    tls = dict(ssl_certfile=sys.argv[1], ssl_keyfile=sys.argv[2])
    run = lambda app, port, **more: uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", **more)).serve()
    await asyncio.gather(run(Starlette(routes=[Route("/ctl", ctl, methods=["POST"]), Route("/log", log)]), 8450), run(FAKES["A"].app(), 8451, **tls), run(FAKES["B"].app(), 8452, **tls))
asyncio.run(main())
