"""#217 검토. 멈추라고 한 뒤에 새로 시작하는 일이 있는지, 겹쳐도 끝나는지."""
import asyncio, os, random, time
import pytest
from app import main
from app.schemas import RiskLevel
from .test_agent import text_reply, tool_reply
from .test_background_jobs import START, add_gate, add_tool, ask, assistant, jobs, wait_for_job  # noqa: F401
from .test_runtime import decide, wait_until_idle
from .test_stop import calling, counting, last_said, stop
from .test_turns import messages, until  # noqa: F401

R = int(os.environ.get("REPEAT", "20"))
DONE = ("completed", "canceled", "failed")


def test_order(assistant):  # noqa: F811
    """멈추기가 태스크를 읽는 동안 앞의 일이 끝나면 다음 일을 시작하는가."""
    client, _, _ = assistant([START, text_reply("시작했어요")], [calling("look", "add"), text_reply("끝")])
    ran, release = add_gate(client, "look")
    added = counting(client, "add", changes=True)
    ask(client)
    (job,) = wait_for_job(client, "running")
    until(lambda: ran)
    rt = client.app.state.runtime
    held, store = rt.jobs.get(job["id"]), rt.store
    read = store.get_task

    async def slow(task_id):
        if asyncio.current_task() in stoppers:
            release_now()
            for _ in range(200):
                if added or held.run.done():
                    break
                await asyncio.sleep(0.005)
        return await read(task_id)

    stoppers, gate = set(), release.__closure__
    def release_now():
        for cell in gate:
            if isinstance(cell.cell_contents, asyncio.Event):
                cell.cell_contents.set()

    async def go():
        stoppers.add(asyncio.current_task())
        store.get_task = slow
        try:
            await main._stop_task(rt, job["id"])
        finally:
            del store.get_task

    client.portal.call(go)
    wait_until_idle(client)
    print("ORDER", "started after stop:", len(added), jobs(client)[0]["status"], repr(last_said(client)))


@pytest.mark.parametrize("n", range(R))
def test_many(assistant, n):  # noqa: F811
    """승인이 필요 없는 일을 잇달아 하는 중에 아무 때나 멈춘다."""
    names = [f"t{i}" for i in range(12)]
    client, _, _ = assistant([START, text_reply("시작했어요")], [calling(*names), text_reply("끝")])
    began, ended = {}, {}
    def tool(name):
        async def run(arguments):
            began[name] = time.monotonic()
            await asyncio.sleep(0.004)
            ended[name] = time.monotonic()
            return "했음"
        add_tool(client, name, run, changes=True)
    for name in names: tool(name)
    ask(client)
    (job,) = wait_for_job(client, "running")
    until(lambda: began)
    rt, wait = client.app.state.runtime, random.random() * 0.07
    async def go():
        await asyncio.sleep(wait)
        at = time.monotonic()
        try: await main._stop_task(rt, job["id"])
        except Exception as e: print("RAISED", repr(e))
        return at
    at = client.portal.call(go)
    until(lambda: jobs(client)[0]["status"] in DONE)
    wait_until_idle(client)
    late = [x for x in began if began[x] > at]
    cut = [x for x in late if x not in ended]
    said = last_said(client)
    hidden = [x for x in began if x not in said] if jobs(client)[0]["status"] == "canceled" else []
    print("MANY", jobs(client)[0]["status"], "late", len(late), "cut", len(cut), "not told", len(hidden))


@pytest.mark.parametrize("n", range(R))
def test_both(assistant, n):  # noqa: F811
    client, _, _ = assistant([START, text_reply("시작했어요")], [calling("mail", "add"), text_reply("다 했습니다")])
    sent, added = counting(client, "mail", risk=RiskLevel.HIGH), counting(client, "add", changes=True)
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    rt = client.app.state.runtime
    async def both():
        first = asyncio.create_task(main._apply_approval_decision(rt, job["approval_id"], "approve", None))
        for _ in range(n % 7): await asyncio.sleep(0)
        if n % 3 == 2: await asyncio.sleep(random.random() * 0.03)
        return await asyncio.gather(first, asyncio.create_task(main._stop_task(rt, job["id"])), return_exceptions=True)
    client.portal.call(both)
    end = time.monotonic() + 5
    while jobs(client)[0]["status"] not in DONE and time.monotonic() < end: time.sleep(0.02)
    wait_until_idle(client) if jobs(client)[0]["status"] in DONE else None
    status, said = jobs(client)[0]["status"], last_said(client)
    told = "" if status != "canceled" else str(("전에 한 일: mail" in said, "mail, add." in said) == (bool(sent), bool(added)))
    print("BOTH", "STUCK" if status not in DONE else status, len(sent), len(added), told)
