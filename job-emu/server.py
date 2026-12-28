"""임시: 진짜 서버를 메모리 저장소로 켜고, 글 300개와 맡긴 일들을 넣는다."""
import asyncio, sys
from datetime import timedelta
sys.path.insert(0, "server")
import uvicorn
from app.config import Settings
from app.main import create_app
from app.schemas import utcnow
from app.jobs import job_report

app = create_app(Settings(api_token="synthetic-ui-smoke-only", store="memory"))


async def fill(rt):
    store = rt.store
    main = await store.ensure_conversation("conv_main")
    start = utcnow() - timedelta(days=3)

    async def say(role, text, at, task_id=None):
        m = await store.add_message(main, role, text, task_id=task_id)
        store.messages[m.id] = store.messages[m.id].model_copy(update={"created_at": at})

    async def job(title, at, status, body="", **told):
        task = await store.create_task(kind="background", conversation_id=main, title=title)
        report = job_report(title, body, **told)
        fields = {"error": told["failure"]} if status == "failed" else {"result": report} if status == "completed" else {"error": "사용자가 취소했습니다"}
        await store.update_task(task.id, status=status, **fields)
        store.tasks[task.id] = store.tasks[task.id].model_copy(update={"created_at": at - timedelta(minutes=5), "updated_at": at})
        await say("assistant", report, at, task.id)

    for n in range(300):
        at = start + timedelta(minutes=14 * n)
        await say("user" if n % 2 == 0 else "assistant", f"글 {n}", at)
        soon = at + timedelta(minutes=2)
        if n == 40: await job("강릉 숙소 찾기", soon, "completed", "**세인트존스 호텔**이 2박 31만 원으로 가장 쌉니다.\n\n- 세인트존스: 31만 원\n- 스카이베이: 38만 원")
        if n == 120: await job("부모님 선물 고르기", soon, "completed", "", question="예산은 얼마까지인가요?")
        if n == 200: await job("이번 달 카드값 표로 정리", soon, "failed", failure="카드사 페이지가 열리지 않아 금액을 읽지 못했습니다.")
    task = await store.create_task(kind="background", conversation_id=main, title="무선 청소기 비교")
    task = await store.update_task(task.id, status="running")

    old = await store.create_task(kind="background", conversation_id=main, title="제주 항공권 지켜보기")
    old = await store.update_task(old.id, status="running")
    store.tasks[old.id] = old = store.tasks[old.id].model_copy(update={"created_at": start + timedelta(minutes=14 * 100 + 2)})

    async def work(job):
        rt.steps[job.id] = ["웹 검색", "웹페이지 읽기"]
        for n in range(3, 1000):
            await asyncio.sleep(8)
            rt.steps[job.id].append(f"웹 검색 {n}")

    rt.jobs.resume(task, work, doing="웹 검색", still_costs="")
    rt.jobs.resume(old, work, doing="웹 검색", still_costs="")
    print("filled", len(store.messages), flush=True)


async def go():
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=18745))
    run = asyncio.create_task(server.serve())
    while not server.started: await asyncio.sleep(0.1)
    await fill(app.state.runtime)
    await run

asyncio.run(go())
