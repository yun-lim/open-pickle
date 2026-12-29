"""Scratch: 새로 들어올 기능을 볼 때만 쓰는 가짜들. 메일을 받는 우체통, 천천히 도는 툴, 개선 요청을 받는 쪽. 그 기능이 없는 커밋에서는 건너뛴다."""
import asyncio, json, os

import httpx
from app.main import app
from app.schemas import RiskLevel
from app.tools.registry import Line, Plain, Tool, ToolSpec
from fastapi import Request

rt = app.state.runtime
TEXT = {"type": "string"}


def spec(name, *args): return ToolSpec(name, name, {"type": "object", "properties": {a: TEXT for a in args}, "required": list(args)})


# 보내줘|받는 사람|내용. lose 만큼은 보내고 나서 답을 잃는다.
MAILS, LOSE = [], [0]


async def mail(arguments):
    MAILS.append(arguments)
    if LOSE[0] > 0:
        LOSE[0] -= 1; raise ConnectionError("응답 끊김")
    return "보냈습니다"


rt.tools.register(Tool(spec("test_mail", "to", "body"), RiskLevel.HIGH, mail, title="메일 보내기", describe=lambda a: f"{a['to']}에게 메일 보내기",
    plain=lambda a: Plain(("메일이 바로 나감",), (Line("받는 사람", a["to"], ("to",)), Line("내용", a["body"], ("body",), long=True)))))


@app.post("/_mail")
async def mails(req: Request):
    body = await req.json()
    if body.get("clear"): MAILS.clear()
    if "lose" in body: LOSE[0] = body["lose"]
    return {"sent": list(MAILS), "lose": LOSE[0]}


# 걸음: 상태 줄에 짧은 이름과 긴 이름이 번갈아 나오게 한다.
def walker(name, title):
    async def walk(arguments): await asyncio.sleep(7); return f"{title} 끝"
    rt.tools.register(Tool(spec(name), RiskLevel.LOW, walk, title=title))


walker("test_short", "웹 검색"); walker("test_long", "웹페이지 여러 곳을 읽고 견주기")

# 개선 요청을 받는 쪽
SENT, ANSWER = [], [202]


def receive(request):
    if request.method == "GET": return httpx.Response(200, json=[])  # 이슈와 PR 을 보는 요청
    SENT.append({"key": request.headers.get("Idempotency-Key"), "body": json.loads(request.content)}); return httpx.Response(ANSWER[0], json={"status": "accepted"})


if getattr(rt, "improvements", None) is not None: rt.improvements.transport = httpx.MockTransport(receive)


@app.post("/_improve")
async def improve(req: Request):
    body = await req.json()
    if body.get("clear"): SENT.clear()
    if "answer" in body: ANSWER[0] = body["answer"]
    return {"sent": list(SENT)}


@app.post("/_rules")
async def rules(req: Request):
    """규칙을 확인 없이 넣는다."""
    for text in (await req.json())["items"]: await rt.rules.save({"instruction": text, "quote": text})
    return {}


@app.post("/_dialog")
async def dialog():
    """넘긴 화면에 그려진 창의 글. 폰에서는 그림이라 글로 읽히지 않는다."""
    found = getattr(rt.handovers, "_handovers", None) if getattr(rt, "handovers", None) is not None else None
    items = list(found.values()) if isinstance(found, dict) else list(found or [])
    now = asyncio.get_running_loop().time()
    # 폰이 창을 본 것으로 친 지 몇 초인지. 0.7초가 지나야 서버가 단추를 받는다. 아직 보지 않았으면 None 이다.
    ages = [None if h.dialog_seen_at is None else round(now - h.dialog_seen_at, 2) for h in items if h.dialogs]
    return {"dialogs": [d.message for h in items for d in h.dialogs], "seen": ages}
