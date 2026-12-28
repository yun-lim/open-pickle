"""승인과 멈추기가 거의 같은 때 오면 맡긴 일이 '하는 중' 으로 남는지."""
import asyncio, time
import pytest
from app import main
from app.schemas import RiskLevel
from .test_agent import text_reply
from .test_background_jobs import START, ask, assistant, jobs, wait_for_job  # noqa: F401
from .test_stop import calling, counting, last_said, stop
from .test_background_jobs import add_tool  # noqa: F401


@pytest.mark.parametrize("n", range(160))
def test_stuck(assistant, n):  # noqa: F811
    client, _, _ = assistant([START, text_reply("시작했어요")], [calling("mail", "add"), text_reply("다 했습니다")])
    sent, added = counting(client, "mail", risk=RiskLevel.HIGH), counting(client, "add", changes=True)
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    rt = client.app.state.runtime
    held = rt.jobs.get(job["id"])

    async def both():
        first = asyncio.create_task(main._apply_approval_decision(rt, job["approval_id"], "approve", None))
        for _ in range(n % 40):
            await asyncio.sleep(0)
        second = asyncio.create_task(main._stop_task(rt, job["id"]))
        return await asyncio.gather(first, second, return_exceptions=True)

    found = client.portal.call(both)
    end = time.monotonic() + 3
    while jobs(client)[0]["status"] not in ("completed", "canceled", "failed") and time.monotonic() < end:
        time.sleep(0.02)
    status = jobs(client)[0]["status"]
    if status == "running":
        card = client.get(f"/api/v1/approvals/{job['approval_id']}").json()
        again = stop(client, job["id"])["status"]
        print("STUCK", n % 40, [repr(x)[:60] if isinstance(x, Exception) else type(x).__name__ for x in found], "run done", held.run.done(), "cancelled", held.run.done() and held.run.cancelled(),
              "still kept", rt.jobs.get(job["id"]) is not None, "card", card["status"], card.get("execution"), "sent", len(sent), "| stop again ->", again, repr(last_said(client)))
    else:
        print("ENDED", status)
