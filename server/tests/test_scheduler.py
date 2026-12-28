from __future__ import annotations

import asyncio
import functools
import json
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.main import _BOLD, _recover_tasks, _run_chat
from app.postgres_store import PostgresStore, _Transaction
from app.router import ModelChunk, ProviderError, ToolCall
from app.scheduler import SchedulerService, compute_next_run_at
from app.schemas import Schedule, ScheduleType
from app.store import MAIN_CONVERSATION_ID, InMemoryStore
from app.tools.registry import ToolError
from app.tools.schedules import asked_at

from .conftest import build_client, needs_postgres
from .test_runtime import decide, wait_for_task, wait_until_idle

KST = ZoneInfo("Asia/Seoul")
SCHEDULES_URL = "/api/v1/schedules"
BROADCAST_OUTBOX_URL = "/api/v1/devices/broadcast/notifications/outbox"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def make_schedule(**overrides) -> Schedule:
    now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
    fields = {
        "id": "sch_unit",
        "title": "단위 테스트",
        "prompt": "확인해 줘",
        "schedule_type": ScheduleType.INTERVAL,
        "interval_seconds": 300,
        "created_at": now,
        "updated_at": now,
    }
    fields.update(overrides)
    return Schedule(**fields)


def schedule_body(**overrides) -> dict:
    body: dict = {
        "title": "아침 브리핑",
        "prompt": "오늘 일정 알려줘",
        "schedule_type": "interval",
        "interval_seconds": 3600,
    }
    body.update(overrides)
    return body


def create_schedule(client, **overrides) -> dict:
    response = client.post(SCHEDULES_URL, json=schedule_body(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


def call(client, func, *args, **kwargs):
    """TestClient 의 앱 이벤트 루프에서 코루틴 함수를 실행한다."""
    return client.portal.call(functools.partial(func, *args, **kwargs))


def wait_for_schedule(client, schedule_id: str, status: str, *, after=None, timeout=8) -> dict:
    deadline = time.monotonic() + timeout
    last: dict | None = None
    while time.monotonic() < deadline:
        last = client.get(f"{SCHEDULES_URL}/{schedule_id}").json()
        if last["last_status"] == status and (after is None or last["last_run_at"] != after):
            return last
        time.sleep(0.02)
    raise AssertionError(
        f"schedule {schedule_id} is {last and last.get('last_status')}, expected {status}"
    )


def outbox_items(client) -> list[dict]:
    return client.get(BROADCAST_OUTBOX_URL).json()["items"]


def wait_for_outbox(client, count: int, timeout=8) -> list[dict]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = outbox_items(client)
        if len(items) >= count:
            return items
        time.sleep(0.02)
    raise AssertionError(f"outbox has {len(outbox_items(client))} items, expected {count}")


def disconnect(store, times):
    """처음 times 번은 DB 연결이 끊긴다. Postgres 는 정말로 끊는다."""
    left = [None] * times

    async def drop():
        if left:
            left.pop()
            if isinstance(store, PostgresStore):
                await store.pool.execute("SELECT pg_terminate_backend(pg_backend_pid())")
            raise OSError("DB 연결이 끊김")

    return drop


def lose_answer(monkeypatch, store, then=None):
    """처음 묶어 저장한 것은 남지만, 저장했다는 답을 받기 전에 연결이 끊긴다."""
    atomic, drop = store.atomic, disconnect(store, times=1)
    lost = []

    @asynccontextmanager
    async def saved_then_dropped():
        async with atomic():
            yield
        if then is not None and not lost:
            await then()
        lost.append(True)
        await drop()

    monkeypatch.setattr(store, "atomic", saved_then_dropped)


def commit_late(monkeypatch, store):
    """처음 묶어 저장한 것은 연결이 끊긴 뒤, 다시 저장하는 동안에야 DB 에 남는다."""
    if not isinstance(store, PostgresStore):
        pytest.skip("메모리 저장소에는 늦게 남는 저장이 없다")
    atomic, late = store.atomic, []

    @asynccontextmanager
    async def saved_later():
        if late:
            async with atomic():
                yield
            return
        conn = await store._pool.acquire()
        transaction = conn.transaction()
        await transaction.start()
        token = store._transaction.set(_Transaction(conn))
        try:
            yield
        finally:
            store._transaction.reset(token)

        async def commit():
            await asyncio.sleep(0.2)
            await transaction.commit()
            await store._pool.release(conn)

        late.append(asyncio.create_task(commit()))
        raise OSError("DB 연결이 끊김")

    monkeypatch.setattr(store, "atomic", saved_later)


# ---------------------------------------------------------------------------
# 1. next_run_at 계산 (순수 함수)
# ---------------------------------------------------------------------------


def test_once_next_run_is_run_at_in_utc():
    run_at = datetime(2026, 12, 27, 0, 0, tzinfo=UTC)
    schedule = make_schedule(
        schedule_type=ScheduleType.ONCE, interval_seconds=None, run_at=run_at
    )
    assert compute_next_run_at(schedule, run_at - timedelta(hours=1)) == run_at


def test_interval_next_run_is_now_plus_interval():
    now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
    schedule = make_schedule(interval_seconds=90)
    assert compute_next_run_at(schedule, now) == now + timedelta(seconds=90)


def test_daily_next_run_uses_schedule_timezone():
    schedule = make_schedule(
        schedule_type=ScheduleType.DAILY,
        interval_seconds=None,
        daily_time="09:00",
        timezone="Asia/Seoul",
    )
    # KST 08:00 (UTC 12-25 23:00) → 같은 날 KST 09:00 = UTC 12-26 00:00
    assert compute_next_run_at(schedule, datetime(2026, 12, 25, 23, 0, tzinfo=UTC)) == datetime(
        2026, 12, 26, 0, 0, tzinfo=UTC
    )
    # KST 09:30 (UTC 12-26 00:30) → 이미 지났으니 다음 날 KST 09:00
    assert compute_next_run_at(schedule, datetime(2026, 12, 26, 0, 30, tzinfo=UTC)) == datetime(
        2026, 12, 27, 0, 0, tzinfo=UTC
    )
    # 정확히 그 시각이면 이미 지난 것으로 보고 다음 날
    assert compute_next_run_at(schedule, datetime(2026, 12, 26, 0, 0, tzinfo=UTC)) == datetime(
        2026, 12, 27, 0, 0, tzinfo=UTC
    )


def test_daily_next_run_respects_non_korean_timezone():
    schedule = make_schedule(
        schedule_type=ScheduleType.DAILY,
        interval_seconds=None,
        daily_time="09:00",
        timezone="America/New_York",
    )
    # 2026-12-26 은 EST(UTC-5): 09:00 EST = 14:00 UTC
    now = datetime(2026, 12, 26, 13, 0, tzinfo=UTC)
    assert compute_next_run_at(schedule, now) == datetime(2026, 12, 26, 14, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("weekdays", "now", "expected"),
    [
        ([0], "2026-12-27T12:00", "2026-12-28T09:00"),  # 일요일 → 월요일
        ([0], "2026-12-28T09:00", "2027-01-04T09:00"),  # 막 실행한 시각이면 다음 주
        ([0, 1, 2, 3, 4], "2026-12-25T10:00", "2026-12-28T09:00"),  # 금요일 뒤에는 주말을 건너뛴다
        ([5, 6], "2026-12-26T10:00", "2026-12-27T09:00"),
    ],
)
def test_weekly_next_run(weekdays, now, expected):
    schedule = make_schedule(
        schedule_type=ScheduleType.WEEKLY,
        interval_seconds=None,
        daily_time="09:00",
        weekdays=weekdays,
    )
    moment = datetime.fromisoformat(now).replace(tzinfo=KST)
    due = compute_next_run_at(schedule, moment.astimezone(UTC))
    assert due.astimezone(KST).strftime("%Y-%m-%dT%H:%M") == expected


@pytest.mark.parametrize(
    ("month_day", "now", "expected"),
    [
        (25, "2026-12-27T12:00", "2027-01-25T09:00"),
        (31, "2027-01-31T09:00", "2027-02-28T09:00"),  # 31일이 없는 달은 말일
        (31, "2028-02-01T00:00", "2028-02-29T09:00"),
        (1, "2026-12-01T08:00", "2026-12-01T09:00"),
    ],
)
def test_monthly_next_run(month_day, now, expected):
    schedule = make_schedule(
        schedule_type=ScheduleType.MONTHLY,
        interval_seconds=None,
        daily_time="09:00",
        month_day=month_day,
    )
    moment = datetime.fromisoformat(now).replace(tzinfo=KST)
    due = compute_next_run_at(schedule, moment.astimezone(UTC))
    assert due.astimezone(KST).strftime("%Y-%m-%dT%H:%M") == expected


def test_disabled_schedule_has_no_next_run():
    now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
    assert compute_next_run_at(make_schedule(enabled=False), now) is None


# ---------------------------------------------------------------------------
# 2. SchedulerService.run_once (메모리 저장소, sleep 없이 결정적)
# ---------------------------------------------------------------------------


async def test_run_once_claims_due_once_schedule_once_and_disables_it():
    store = InMemoryStore()
    now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
    due_at = now + timedelta(seconds=5)
    schedule = await store.create_schedule(
        title="한 번만",
        prompt="알려줘",
        schedule_type=ScheduleType.ONCE,
        run_at=due_at,
    )
    assert schedule.next_run_at == due_at
    fired: list[str] = []

    async def on_due(claimed: Schedule) -> None:
        fired.append(claimed.id)
        await store.finish_schedule_run(claimed.id, status="completed", result="끝")

    service = SchedulerService(store, on_due=on_due, poll_interval=0.01)
    assert await service.run_once(due_at - timedelta(seconds=1)) == []

    first = await service.run_once(due_at)
    second = await service.run_once(due_at)
    await service.wait_idle()

    assert [item.id for item in first] == [schedule.id]
    assert second == []
    assert fired == [schedule.id]
    done = await store.get_schedule(schedule.id)
    assert done.enabled is False
    assert done.next_run_at is None
    assert done.last_run_at == due_at
    assert done.last_status == "completed"
    assert done.last_result == "끝"


async def test_interval_schedule_advances_and_is_not_claimed_twice():
    store = InMemoryStore()
    now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
    schedule = await store.create_schedule(
        title="주기", prompt="체크", schedule_type=ScheduleType.INTERVAL, interval_seconds=60
    )
    await store.update_schedule(schedule.id, next_run_at=now - timedelta(seconds=1))
    fired: list[str] = []

    async def on_due(claimed: Schedule) -> None:
        fired.append(claimed.id)

    service = SchedulerService(store, on_due=on_due)
    first = await service.run_once(now)
    second = await service.run_once(now)
    await service.wait_idle()

    assert [item.id for item in first] == [schedule.id]
    assert second == []
    assert fired == [schedule.id]
    after = await store.get_schedule(schedule.id)
    assert after.enabled is True
    assert after.next_run_at == now + timedelta(seconds=60)
    assert after.last_status == "running"


async def test_concurrent_run_once_calls_claim_a_due_schedule_once():
    store = InMemoryStore()
    now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
    schedule = await store.create_schedule(
        title="동시", prompt="체크", schedule_type=ScheduleType.INTERVAL, interval_seconds=30
    )
    await store.update_schedule(schedule.id, next_run_at=now - timedelta(seconds=1))
    fired: list[str] = []

    async def on_due(claimed: Schedule) -> None:
        fired.append(claimed.id)

    service = SchedulerService(store, on_due=on_due)
    results = await asyncio.gather(service.run_once(now), service.run_once(now))
    await service.wait_idle()

    assert sum(len(result) for result in results) == 1
    assert fired == [schedule.id]


async def test_disabled_schedule_is_never_claimed():
    store = InMemoryStore()
    now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
    schedule = await store.create_schedule(
        title="꺼짐",
        prompt="체크",
        schedule_type=ScheduleType.INTERVAL,
        interval_seconds=60,
        enabled=False,
    )
    assert schedule.next_run_at is None
    await store.update_schedule(schedule.id, next_run_at=now - timedelta(seconds=1))
    service = SchedulerService(store, on_due=None)
    assert await service.run_once(now) == []


# ---------------------------------------------------------------------------
# 3. REST API: CRUD · 인증 가드 · 검증
# ---------------------------------------------------------------------------


def test_schedule_routes_require_auth(client):
    no_auth = {"Authorization": ""}
    body = schedule_body()
    assert client.get(SCHEDULES_URL, headers=no_auth).status_code == 401
    response = client.post(SCHEDULES_URL, json=body, headers=no_auth)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"
    assert client.get(f"{SCHEDULES_URL}/sch_x", headers=no_auth).status_code == 401
    assert client.patch(f"{SCHEDULES_URL}/sch_x", json={"title": "t"}, headers=no_auth).status_code == 401
    assert client.delete(f"{SCHEDULES_URL}/sch_x", headers=no_auth).status_code == 401
    assert client.post(f"{SCHEDULES_URL}/sch_x/run", headers=no_auth).status_code == 401


def test_create_list_patch_delete_daily_schedule(client):
    created = create_schedule(
        client,
        schedule_type="daily",
        daily_time="09:00",
        timezone="Asia/Seoul",
        silent_if_unchanged=True,
        interval_seconds=None,
    )
    assert created["id"].startswith("sch_")
    assert created["schedule_type"] == "daily"
    assert created["enabled"] is True
    assert created["silent_if_unchanged"] is True
    assert created["last_status"] is None and created["last_run_at"] is None
    next_run = datetime.fromisoformat(created["next_run_at"])
    assert next_run > datetime.now(UTC)
    assert next_run.astimezone(KST).strftime("%H:%M") == "09:00"

    listing = client.get(SCHEDULES_URL).json()["items"]
    assert [item["id"] for item in listing] == [created["id"]]
    assert client.get(f"{SCHEDULES_URL}/{created['id']}").json() == created

    patched = client.patch(
        f"{SCHEDULES_URL}/{created['id']}", json={"title": "저녁 브리핑", "enabled": False}
    ).json()
    assert patched["title"] == "저녁 브리핑"
    assert patched["enabled"] is False
    assert patched["next_run_at"] is None
    assert patched["daily_time"] == "09:00"  # 보내지 않은 필드는 유지

    reenabled = client.patch(f"{SCHEDULES_URL}/{created['id']}", json={"enabled": True}).json()
    assert reenabled["enabled"] is True
    assert datetime.fromisoformat(reenabled["next_run_at"]).astimezone(KST).strftime("%H:%M") == "09:00"

    assert client.delete(f"{SCHEDULES_URL}/{created['id']}").status_code == 204
    assert client.get(f"{SCHEDULES_URL}/{created['id']}").status_code == 404
    assert client.delete(f"{SCHEDULES_URL}/{created['id']}").status_code == 404
    assert client.patch(f"{SCHEDULES_URL}/{created['id']}", json={"title": "x"}).status_code == 404
    assert client.post(f"{SCHEDULES_URL}/{created['id']}/run").status_code == 404
    assert client.get(SCHEDULES_URL).json()["items"] == []


def test_weekly_and_monthly_schedules_are_stored_and_changed(client):
    weekly = create_schedule(
        client, schedule_type="weekly", interval_seconds=None, daily_time="08:30", weekdays=[4, 0, 0]
    )
    assert weekly["weekdays"] == [0, 4] and weekly["month_day"] is None
    due = datetime.fromisoformat(weekly["next_run_at"]).astimezone(KST)
    assert due.weekday() in (0, 4) and due.strftime("%H:%M") == "08:30"

    url = f"{SCHEDULES_URL}/{weekly['id']}"
    monthly = client.patch(url, json={"schedule_type": "monthly", "month_day": 25}).json()
    assert (monthly["month_day"], monthly["weekdays"], monthly["daily_time"]) == (25, None, "08:30")
    assert datetime.fromisoformat(monthly["next_run_at"]).astimezone(KST).day == 25
    assert client.get(url).json() == monthly

    missing = client.patch(url, json={"schedule_type": "weekly"})
    assert missing.status_code == 422 and "weekdays" in missing.json()["error"]["message"]


def test_once_schedule_next_run_is_run_at_and_naive_uses_timezone(client):
    run_at = datetime.now(UTC) + timedelta(hours=1)
    created = create_schedule(
        client, schedule_type="once", run_at=run_at.isoformat(), interval_seconds=None
    )
    assert datetime.fromisoformat(created["next_run_at"]) == run_at

    naive = create_schedule(
        client,
        title="서울 9시",
        schedule_type="once",
        run_at="2026-12-27T09:00:00",
        timezone="Asia/Seoul",
        interval_seconds=None,
    )
    assert datetime.fromisoformat(naive["next_run_at"]) == datetime(2026, 12, 27, 0, 0, tzinfo=UTC)


def test_interval_schedule_next_run_is_about_now_plus_interval(client):
    before = datetime.now(UTC)
    created = create_schedule(client, interval_seconds=600)
    after = datetime.now(UTC)
    next_run = datetime.fromisoformat(created["next_run_at"])
    assert before + timedelta(seconds=600) <= next_run <= after + timedelta(seconds=600)


def test_patch_changes_type_drops_old_fields_and_recomputes_next_run(client):
    created = create_schedule(client, interval_seconds=3600)
    patched = client.patch(
        f"{SCHEDULES_URL}/{created['id']}",
        json={"schedule_type": "daily", "daily_time": "07:30"},
    ).json()
    assert patched["schedule_type"] == "daily"
    assert patched["interval_seconds"] is None
    assert patched["daily_time"] == "07:30"
    assert datetime.fromisoformat(patched["next_run_at"]).astimezone(KST).strftime("%H:%M") == "07:30"

    # 새 유형에 필요한 값이 없으면 422
    missing = client.patch(f"{SCHEDULES_URL}/{created['id']}", json={"schedule_type": "once"})
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "validation_error"
    # 다른 유형 전용 필드를 함께 보내도 422
    mixed = client.patch(
        f"{SCHEDULES_URL}/{created['id']}",
        json={"schedule_type": "interval", "interval_seconds": 60, "daily_time": "07:30"},
    )
    assert mixed.status_code == 422
    # 실패한 PATCH 는 스케줄을 바꾸지 않는다
    assert client.get(f"{SCHEDULES_URL}/{created['id']}").json()["schedule_type"] == "daily"


@pytest.mark.parametrize(
    "body",
    [
        {"title": "t", "prompt": "p", "schedule_type": "once"},
        {"title": "t", "prompt": "p", "schedule_type": "interval"},
        {"title": "t", "prompt": "p", "schedule_type": "daily"},
        {"title": "t", "prompt": "p", "schedule_type": "daily", "daily_time": "25:00"},
        {"title": "t", "prompt": "p", "schedule_type": "daily", "daily_time": "9:00"},
        {
            "title": "t",
            "prompt": "p",
            "schedule_type": "daily",
            "daily_time": "09:00",
            "timezone": "Mars/Olympus",
        },
        {"title": "t", "prompt": "p", "schedule_type": "interval", "interval_seconds": 0},
        {"title": "t", "prompt": "p", "schedule_type": "interval", "interval_seconds": 59},
        {
            "title": "t",
            "prompt": "p",
            "schedule_type": "interval",
            "interval_seconds": 60,
            "daily_time": "09:00",
        },
        {
            "title": "t",
            "prompt": "p",
            "schedule_type": "once",
            "run_at": "2026-12-27T09:00:00Z",
            "interval_seconds": 60,
        },
        {"title": "   ", "prompt": "p", "schedule_type": "interval", "interval_seconds": 60},
        {"title": "t", "prompt": "", "schedule_type": "interval", "interval_seconds": 60},
        {"title": "t", "prompt": "p", "schedule_type": "cron"},
    ],
)
def test_create_schedule_rejects_invalid_body(client, body):
    response = client.post(SCHEDULES_URL, json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert client.get(SCHEDULES_URL).json()["items"] == []


def test_interval_seconds_below_minimum_is_rejected(client):
    # REST 의 최소 간격이 LLM 툴과 같은 60초인지 확인한다.
    response = client.post(SCHEDULES_URL, json=schedule_body(interval_seconds=59))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"

    created = create_schedule(client, interval_seconds=60)
    patched = client.patch(f"{SCHEDULES_URL}/{created['id']}", json={"interval_seconds": 30})
    assert patched.status_code == 422
    assert client.get(f"{SCHEDULES_URL}/{created['id']}").json()["interval_seconds"] == 60


# ---------------------------------------------------------------------------
# 4. 실행: 수동 /run · run_once · 비활성 스케줄 · 조건부 알림
# ---------------------------------------------------------------------------


def test_manual_run_executes_and_notifies(client):
    created = create_schedule(client, title="수동", prompt="안녕")
    response = client.post(f"{SCHEDULES_URL}/{created['id']}/run")
    assert response.status_code == 202
    run = response.json()
    assert run["task_id"].startswith("task_")
    assert run["schedule"]["id"] == created["id"]

    task = wait_for_task(client, run["task_id"], "completed")
    assert "스텁" in task["result"]
    done = wait_for_schedule(client, created["id"], "completed")
    assert done["last_run_at"] is not None
    assert done["last_result"] == task["result"]
    assert done["next_run_at"] == created["next_run_at"]  # 수동 실행은 예약 시각을 옮기지 않는다

    messages = client.get(
        "/api/v1/chat/messages", params={"conversation_id": run["conversation_id"]}
    ).json()["items"]
    assert [(m["role"], m["text"]) for m in messages] == [("assistant", task["result"])]

    items = wait_for_outbox(client, 1)
    assert items[0]["kind"] == "chat_completed"
    assert items[0]["payload"]["schedule_id"] == created["id"]
    assert items[0]["payload"]["task_id"] == run["task_id"]


def test_answer_and_notification_are_there_when_the_run_is_marked_done(client, monkeypatch):
    created = create_schedule(client, title="수동", prompt="안녕")
    store = client.app.state.runtime.store
    finish = store.finish_schedule_run
    seen = []

    async def record_then_finish(*args, **kwargs):
        messages, _ = await store.list_messages(MAIN_CONVERSATION_ID)
        notices, _ = await store.list_outbox("broadcast")
        seen.append(([m.text for m in messages], [n.body for n in notices]))
        return await finish(*args, **kwargs)

    monkeypatch.setattr(store, "finish_schedule_run", record_then_finish)
    client.post(f"{SCHEDULES_URL}/{created['id']}/run")
    done = wait_for_schedule(client, created["id"], "completed")
    assert seen == [([done["last_result"]], [done["last_result"]])]


def test_a_restart_does_not_fail_a_run_that_was_already_told(client, monkeypatch):
    """알림과 끝났다는 표시는 함께 남는다. 둘 다 남기기 전에 꺼졌으면 다시 켤 때 한 번 알린다."""
    created = create_schedule(client, title="수동", prompt="안녕")
    runtime = client.app.state.runtime
    stopped = asyncio.Event()

    async def hang(*args, **kwargs):
        stopped.set()
        await asyncio.Event().wait()

    with monkeypatch.context() as patch:
        patch.setattr(runtime.store, "finish_schedule_run", hang)
        client.post(f"{SCHEDULES_URL}/{created['id']}/run")
        client.portal.call(asyncio.wait_for, stopped.wait(), 5)
        client.portal.call(runtime.stop_background_tasks)
    assert outbox_items(client) == []
    client.portal.call(_recover_tasks, runtime)
    wait_for_schedule(client, created["id"], "completed")
    assert [n["title"] for n in outbox_items(client)] == ["스케줄 · 수동"]


def endings(client):
    log = client.portal.call(client.app.state.runtime.store.list_audit)
    return [entry["action"] for entry in log if entry["action"] == "schedule.completed"]


@pytest.mark.parametrize("cut", ["add_outbox", "finish_schedule_run", lose_answer, commit_late])
def test_a_run_is_told_once_even_if_the_database_drops_while_ending_it(client, monkeypatch, cut):
    monkeypatch.setattr("app.main.STORE_RETRY_SECONDS", 0.02)
    created = create_schedule(client, title="브리핑", prompt="안녕")
    runtime = client.app.state.runtime
    store, publish = runtime.store, runtime.publish
    live = []

    async def watched(kind, data):
        if kind in ("notification.created", "schedule.updated"):
            live.append((kind, data.get("notified")))
        await publish(kind, data)

    if callable(cut):
        cut(monkeypatch, store)
    else:
        step, drop = getattr(store, cut), disconnect(store, times=2)

        async def dropping(*args, **fields):
            await drop()
            return await step(*args, **fields)

        monkeypatch.setattr(store, cut, dropping)
    monkeypatch.setattr(runtime, "publish", watched)
    client.post(f"{SCHEDULES_URL}/{created['id']}/run")
    done = wait_for_schedule(client, created["id"], "completed")
    wait_until_idle(client)
    assert [item["body"] for item in outbox_items(client)] == [done["last_result"]]
    assert live == [("notification.created", None), ("schedule.updated", True)]
    assert len(endings(client)) == 1


@pytest.mark.parametrize(
    ("step", "status"),
    [
        ("get_task", "completed"),
        ("get_schedule", "completed"),
        ("move_task_messages", "completed"),
        ("list_messages", "completed"),
        ("delete_conversation", "completed"),
        ("add_message", "failed"),
        ("delete_conversation", "failed"),
    ],
)
def test_a_run_is_shown_and_told_once_even_if_the_database_drops_after_it(
    client, monkeypatch, step, status
):
    """running 으로 남으면 다시 켤 때까지 다음 실행도 하지 않는다."""
    monkeypatch.setattr("app.main.STORE_RETRY_SECONDS", 0.02)
    created = create_schedule(client, title="브리핑", prompt="안녕")
    runtime = client.app.state.runtime
    run, call_step, publish = _run_chat, getattr(runtime.store, step), runtime.publish
    drop = disconnect(runtime.store, times=1)
    live = []

    async def saved_then_dropped(*args, **fields):
        saved = await call_step(*args, **fields)
        await drop()
        return saved

    async def answered(*args, **fields):
        answer = await run(*args, **fields) if status == "completed" else None
        monkeypatch.setattr(runtime.store, step, saved_then_dropped)
        if answer is None:
            raise RuntimeError("답하지 못함")
        return answer

    async def watched(kind, data):
        if kind == "chat.completed" and data["conversation_id"] == MAIN_CONVERSATION_ID:
            live.append(data["text"])
        await publish(kind, data)

    monkeypatch.setattr("app.main._run_chat", answered)
    monkeypatch.setattr(runtime, "publish", watched)
    client.post(f"{SCHEDULES_URL}/{created['id']}/run")
    wait_until_idle(client)
    wait_for_schedule(client, created["id"], status)
    page = client.get(
        "/api/v1/chat/messages", params={"conversation_id": MAIN_CONVERSATION_ID}
    ).json()
    shown = [item["text"] for item in page["items"] if item["role"] == "assistant"]
    assert len(shown) == len(outbox_items(client)) == 1
    assert live == shown


def test_a_lost_answer_does_not_end_the_next_run(client, monkeypatch):
    monkeypatch.setattr("app.main.STORE_RETRY_SECONDS", 0.02)
    created = create_schedule(client, title="브리핑", prompt="안녕", interval_seconds=60)
    store = client.app.state.runtime.store

    async def next_run_starts():
        now = datetime.now(UTC)
        await store.update_schedule(created["id"], next_run_at=now)
        assert await store.claim_due_schedule(now)

    lose_answer(monkeypatch, store, next_run_starts)
    client.post(f"{SCHEDULES_URL}/{created['id']}/run")
    wait_for_outbox(client, 1)
    wait_until_idle(client)
    assert client.get(f"{SCHEDULES_URL}/{created['id']}").json()["last_status"] == "running"
    assert len(outbox_items(client)) == len(endings(client)) == 1


@pytest.mark.parametrize("step", ["move_task_messages", "add_outbox"])
def test_schedule_can_run_again_when_the_answer_could_not_be_shown(client, monkeypatch, step):
    created = create_schedule(client, title="수동", prompt="안녕")
    store = client.app.state.runtime.store

    async def broken(*args, **kwargs):
        raise RuntimeError("옮기지 못했다")

    with monkeypatch.context() as patch:
        patch.setattr(store, step, broken)
        client.post(f"{SCHEDULES_URL}/{created['id']}/run")
        first = wait_for_schedule(client, created["id"], "completed")
    assert outbox_items(client) == []
    assert client.post(f"{SCHEDULES_URL}/{created['id']}/run").status_code == 202
    wait_for_schedule(client, created["id"], "completed", after=first["last_run_at"])
    assert len(outbox_items(client)) == 1


def test_manual_run_rejects_disabled_schedule(client):
    created = create_schedule(client, title="꺼짐", enabled=False, interval_seconds=60)
    assert created["next_run_at"] is None
    response = client.post(f"{SCHEDULES_URL}/{created['id']}/run")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    assert client.get(SCHEDULES_URL).json()["items"][0]["last_status"] is None


def test_running_schedule_is_not_claimed_again_until_it_finishes(client):
    """이전 실행이 끝나기 전에는 다음 간격이 지나도 같은 스케줄을 다시 클레임하지 않는다."""
    created = create_schedule(client, title="진행 중", interval_seconds=60)
    runtime = client.app.state.runtime
    t0 = datetime.now(UTC)
    call(
        client,
        runtime.store.update_schedule,
        created["id"],
        next_run_at=t0 - timedelta(seconds=1),
    )
    first = call(client, runtime.store.claim_due_schedule, t0)
    assert first is not None and first.id == created["id"]
    assert first.last_status == "running"
    assert first.next_run_at == t0 + timedelta(seconds=60)

    # 다음 간격이 지났어도 running 인 동안에는 다시 가져오지 않는다
    later = t0 + timedelta(seconds=60)
    assert call(client, runtime.store.claim_due_schedule, later) is None
    assert len(client.get(SCHEDULES_URL).json()["items"]) == 1

    # 실행이 끝나면(next_run_at 은 이미 지난 상태) 다시 클레임할 수 있다
    call(client, runtime.store.finish_schedule_run, created["id"], status="completed", result="끝")
    again = call(client, runtime.store.claim_due_schedule, later)
    assert again is not None and again.id == created["id"]
    assert again.last_status == "running"


def test_manual_run_rejects_schedule_that_is_already_running(client):
    created = create_schedule(client, title="실행 중", interval_seconds=60)
    runtime = client.app.state.runtime
    t0 = datetime.now(UTC)
    call(
        client,
        runtime.store.update_schedule,
        created["id"],
        next_run_at=t0 - timedelta(seconds=1),
    )
    claimed = call(client, runtime.store.claim_due_schedule, t0)
    assert claimed is not None and claimed.last_status == "running"

    response = client.post(f"{SCHEDULES_URL}/{created['id']}/run")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    assert client.get("/api/v1/tasks").json()["items"] == []

    # 실행이 끝나면 다시 수동 실행할 수 있다
    call(client, runtime.store.finish_schedule_run, created["id"], status="completed", result="끝")
    retry = client.post(f"{SCHEDULES_URL}/{created['id']}/run")
    assert retry.status_code == 202
    assert retry.json()["task_id"].startswith("task_")
    wait_for_task(client, retry.json()["task_id"], "completed")
    wait_for_schedule(client, created["id"], "completed")


def test_recovered_running_schedule_can_be_claimed_again(client):
    """재시작 복구가 running 을 failed 로 바꾸면(재실행 없이) 다음 예약 시각에 다시 클레임된다."""
    created = create_schedule(client, title="재시작", interval_seconds=60)
    runtime = client.app.state.runtime
    t0 = datetime.now(UTC)
    call(
        client,
        runtime.store.update_schedule,
        created["id"],
        next_run_at=t0 - timedelta(seconds=1),
    )
    assert call(client, runtime.store.claim_due_schedule, t0).last_status == "running"

    call(client, _recover_tasks, runtime)
    recovered = client.get(f"{SCHEDULES_URL}/{created['id']}").json()
    assert recovered["last_status"] == "failed"
    assert client.get("/api/v1/tasks").json()["items"] == []  # 복구는 다시 실행하지 않는다

    again = call(client, runtime.store.claim_due_schedule, t0 + timedelta(seconds=60))
    assert again is not None and again.id == created["id"]
    assert again.last_status == "running"


def test_run_once_fires_due_once_schedule_then_disables_it(client):
    run_at = datetime.now(UTC) + timedelta(hours=2)
    created = create_schedule(
        client, title="한 번", prompt="한 번만", schedule_type="once", run_at=run_at.isoformat(),
        interval_seconds=None,
    )
    runtime = client.app.state.runtime
    before = len(client.get("/api/v1/tasks").json()["items"])

    assert call(client, runtime.scheduler.run_once, run_at - timedelta(seconds=1)) == []
    claimed = call(client, runtime.scheduler.run_once, run_at)
    assert [item.id for item in claimed] == [created["id"]]
    assert claimed[0].enabled is False and claimed[0].next_run_at is None
    assert call(client, runtime.scheduler.run_once, run_at + timedelta(minutes=1)) == []

    done = wait_for_schedule(client, created["id"], "completed")
    assert done["enabled"] is False
    assert done["next_run_at"] is None
    assert datetime.fromisoformat(done["last_run_at"]) == run_at
    tasks = client.get("/api/v1/tasks", params={"limit": 200}).json()["items"]
    assert len(tasks) == before + 1
    assert tasks[0]["title"].startswith("[스케줄]")
    assert "스텁" in tasks[0]["result"]
    wait_for_outbox(client, 1)


def test_run_once_skips_disabled_schedule_even_when_due(client):
    created = create_schedule(client, title="꺼짐", enabled=False, interval_seconds=60)
    runtime = client.app.state.runtime
    call(
        client,
        runtime.store.update_schedule,
        created["id"],
        next_run_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    assert call(client, runtime.scheduler.run_once, datetime.now(UTC)) == []
    assert client.get(f"{SCHEDULES_URL}/{created['id']}").json()["last_status"] is None
    assert client.get("/api/v1/tasks").json()["items"] == []


class SameAnswerRouter:
    """늘 같은 답을 하는 가짜 모델 라우터. 스텁은 보낸 시각까지 되돌려 줘서 분이 바뀌면 답도 바뀐다."""

    is_stub_only = True

    async def stream(self, request):
        yield ModelChunk(text="이상 없습니다.")


@pytest.mark.parametrize(
    ("before", "after", "same"),
    [
        ("**이상** 없습니다.", "이상 **없습니다**.", True),
        ("공식 계정은 **@tteuntteun** 입니다", "공식 계정은 @tteuntteun 입니다", True),
        ("계정은 **@a** 이고 값은 **3,000원**", "계정은 @a 이고 값은 3,000원", True),
        ("kim***@example.com, lee***@example.com", "kim@example.com, lee@example.com", False),
        ("- 우유 사기", "- ~~우유 사기~~", False),
        ("별점 ****", "별점 *****", False),
        ("2**10 과 3**4", "210 과 34", False),
        ("카드 1234-****-****-5678", "카드 1234---5678", False),
    ],
)
def test_only_bold_marks_are_ignored_when_results_are_compared(before, after, same):
    assert (_BOLD.sub(r"\1", before) == _BOLD.sub(r"\1", after)) is same


def test_silent_if_unchanged_notifies_only_when_result_changes(client):
    created = create_schedule(
        client, title="체크", prompt="상태 확인", silent_if_unchanged=True
    )
    runtime = client.app.state.runtime
    runtime.router = SameAnswerRouter()

    # 1회차: 결과가 새로움 → 알림 1건
    run1 = client.post(f"{SCHEDULES_URL}/{created['id']}/run").json()
    wait_for_task(client, run1["task_id"], "completed")
    first = wait_for_schedule(client, created["id"], "completed")
    assert len(wait_for_outbox(client, 1)) == 1

    # 2회차: 같은 결과 → 조용히 (알림 없음)
    run2 = client.post(f"{SCHEDULES_URL}/{created['id']}/run").json()
    wait_for_task(client, run2["task_id"], "completed")
    second = wait_for_schedule(client, created["id"], "completed", after=first["last_run_at"])
    assert len(outbox_items(client)) == 1

    # 굵게 쓴 곳만 다르면 같은 결과다
    call(client, runtime.store.update_schedule, created["id"], last_result="**이상** 없습니다.")
    again = client.post(f"{SCHEDULES_URL}/{created['id']}/run").json()
    wait_for_task(client, again["task_id"], "completed")
    second = wait_for_schedule(client, created["id"], "completed", after=second["last_run_at"])
    assert len(outbox_items(client)) == 1

    # 지난 결과와 달라지면 알림. 취소선은 뜻이 달라진 것이다
    call(client, runtime.store.update_schedule, created["id"], last_result="~~이상 없습니다.~~")
    run3 = client.post(f"{SCHEDULES_URL}/{created['id']}/run").json()
    wait_for_task(client, run3["task_id"], "completed")
    wait_for_schedule(client, created["id"], "completed", after=second["last_run_at"])
    items = wait_for_outbox(client, 2)
    assert len(items) == 2
    assert items[-1]["payload"]["schedule_id"] == created["id"]


def test_lifespan_starts_and_stops_scheduler_loop(make_client):
    client = make_client(scheduler_enabled=True, scheduler_poll_seconds=0.05)
    runtime = client.app.state.runtime
    assert runtime.scheduler.running is True
    run_at = datetime.now(UTC) + timedelta(milliseconds=150)
    created = create_schedule(
        client, title="곧", prompt="안녕", schedule_type="once", run_at=run_at.isoformat(),
        interval_seconds=None,
    )
    done = wait_for_schedule(client, created["id"], "completed", timeout=10)
    assert done["enabled"] is False
    assert "스텁" in done["last_result"]

    call(client, runtime.scheduler.stop)
    assert runtime.scheduler.running is False


# ---------------------------------------------------------------------------
# 5. LLM 툴 등록: create_schedule / list_schedules
# ---------------------------------------------------------------------------


def test_schedule_tools_are_registered_and_work(client):
    tools = client.app.state.runtime.tools
    create_tool = tools.get("create_schedule")
    list_tool = tools.get("list_schedules")
    assert create_tool is not None and list_tool is not None
    # create_schedule 은 MEDIUM: 승인 게이트를 거쳐야만 스케줄이 만들어진다
    assert create_tool.risk.value == "medium" and list_tool.risk.value == "low"

    created = json.loads(
        call(
            client,
            create_tool.handler,
            {
                "title": "툴 스케줄",
                "prompt": "매일 아침 알려줘",
                "schedule_type": "daily",
                "daily_time": "08:00",
                "timezone": "Asia/Seoul",
            },
        )
    )
    assert created["id"].startswith("sch_")
    assert created["schedule_type"] == "daily"
    assert datetime.fromisoformat(created["next_run_at"]).astimezone(KST).strftime("%H:%M") == "08:00"

    listing = json.loads(call(client, list_tool.handler, {}))
    assert [item["id"] for item in listing["items"]] == [created["id"]]
    assert [item["id"] for item in client.get(SCHEDULES_URL).json()["items"]] == [created["id"]]

    with pytest.raises(ToolError):
        call(
            client,
            create_tool.handler,
            {
                "title": "너무 잦음",
                "prompt": "p",
                "schedule_type": "interval",
                "interval_seconds": 5,
            },
        )
    with pytest.raises(ToolError):
        call(
            client,
            create_tool.handler,
            {
                "title": "과거",
                "prompt": "p",
                "schedule_type": "once",
                "run_at": "2020-01-01T00:00:00Z",
            },
        )
    with pytest.raises(ToolError):
        call(client, create_tool.handler, {"title": "빈 필드", "schedule_type": "daily"})
    assert len(client.get(SCHEDULES_URL).json()["items"]) == 1


class ScriptedRouter:
    """첫 스텝에서 툴 하나를 호출하고, 다음 스텝에서 정해진 문장으로 답하는 가짜 모델 라우터."""

    is_stub_only = True

    def __init__(self, tool_call: ToolCall, reply: str) -> None:
        self.tool_call = tool_call
        self.reply = reply
        self.steps = 0

    async def stream(self, request):
        self.steps += 1
        if self.steps == 1:
            yield ModelChunk(tool_calls=[self.tool_call])
        else:
            yield ModelChunk(text=self.reply)


def test_agent_tool_loop_creates_schedule_after_approval(client):
    runtime = client.app.state.runtime
    arguments = json.dumps(
        {
            "title": "아침 브리핑",
            "prompt": "오늘 일정 알려줘",
            "schedule_type": "daily",
            "daily_time": "09:00",
        }
    )
    runtime.router = ScriptedRouter(
        ToolCall(id="call_1", name="create_schedule", arguments=arguments),
        "매일 아침 9시 브리핑을 예약했습니다.",
    )
    accepted = client.post(
        "/api/v1/chat/messages", json={"text": "매일 아침 9시에 브리핑해줘"}
    ).json()
    # create_schedule 은 MEDIUM → 사용자 승인 전에는 스케줄이 만들어지지 않는다
    waiting = wait_for_task(client, accepted["task_id"], "waiting_approval")
    approval_id = waiting["approval_id"]
    approval = client.get(f"/api/v1/approvals/{approval_id}").json()
    assert (approval["tool_name"], approval["risk"]) == ("create_schedule", "medium")
    assert client.get(SCHEDULES_URL).json()["items"] == []

    assert decide(client, approval_id, "approve").status_code == 200
    task = wait_for_task(client, accepted["task_id"], "completed")
    assert "매일 아침 9시 브리핑을 예약했습니다." in task["result"]
    assert "스케줄 만들기: 승인 후 실행됨" in task["result"]
    schedules = client.get(SCHEDULES_URL).json()["items"]
    assert [(item["title"], item["daily_time"]) for item in schedules] == [
        ("아침 브리핑", "09:00")
    ]
    audit = call(client, runtime.store.list_audit)
    assert {
        "tool_name": "create_schedule",
        "ok": True,
        "approval_id": approval_id,
    } in [e["detail"] for e in audit]


REMINDER = {"title": "빨래", "prompt": "빨래 꺼내기", "schedule_type": "once"}


@pytest.mark.parametrize(
    ("asked_ago", "minutes", "expected"),
    # 부탁한 때부터 센다. 늦게 승인해 이미 지났으면 바로 알린다.
    [(90, 2, 30), (0, 90, 5400), (300, 2, 0), (0, 0.5, 30)],
)
def test_minutes_from_now_are_counted_from_when_it_was_asked(client, asked_ago, minutes, expected):
    async def create():
        asked_at.set(datetime.now(UTC) - timedelta(seconds=asked_ago))
        tool = client.app.state.runtime.tools.get("create_schedule")
        # 모델이 함께 적은 시각은 쓰지 않는다.
        arguments = {**REMINDER, "after_minutes": minutes, "run_at": "2020-01-01T00:00:00Z"}
        await tool.check(arguments)
        return json.loads(await tool.handler(arguments))

    created = call(client, create)
    left = (datetime.fromisoformat(created["run_at"]) - datetime.now(UTC)).total_seconds()
    assert expected - 5 < left < expected + 5


@pytest.mark.parametrize("minutes", [0, -3, "2", True, float("nan"), 10**9])
def test_a_wrong_number_of_minutes_is_refused_before_approval(client, minutes):
    tool = client.app.state.runtime.tools.get("create_schedule")
    with pytest.raises(ToolError, match="after_minutes"):
        call(client, tool.check, {**REMINDER, "after_minutes": minutes})


def test_the_approval_shows_the_time_the_server_counted(client):
    runtime = client.app.state.runtime
    arguments = json.dumps({**REMINDER, "after_minutes": 2})
    runtime.router = ScriptedRouter(
        ToolCall(id="call_1", name="create_schedule", arguments=arguments), "2분 뒤에 알릴게요."
    )
    before = datetime.now(UTC)
    accepted = client.post(
        "/api/v1/chat/messages", json={"text": "2분 뒤에 빨래 꺼내라고 알려 줘"}
    ).json()
    waiting = wait_for_task(client, accepted["task_id"], "waiting_approval")
    after = datetime.now(UTC)
    summary = client.get(f"/api/v1/approvals/{waiting['approval_id']}").json()["summary"]
    time.sleep(1)
    decide(client, waiting["approval_id"], "approve")
    wait_for_task(client, accepted["task_id"], "completed")
    (schedule,) = client.get(SCHEDULES_URL).json()["items"]
    run_at = datetime.fromisoformat(schedule["run_at"])
    assert before <= run_at - timedelta(minutes=2) <= after
    assert f"{run_at.astimezone(KST):%H:%M} · 빨래" in summary


def test_a_schedule_can_be_moved_to_minutes_from_now(client):
    created = create_schedule(client)
    tool = client.app.state.runtime.tools.get("update_schedule")
    change = {
        "schedule_id": created["id"],
        "current_title": created["title"],
        "schedule_type": "once",
        "after_minutes": 10,
    }
    assert "분" not in tool.describe(change) and created["title"] in tool.describe(change)
    call(client, tool.check, change)
    moved = json.loads(call(client, tool.handler, change))
    left = datetime.fromisoformat(moved["next_run_at"]) - datetime.now(UTC)
    assert timedelta(minutes=9) < left <= timedelta(minutes=10)


def test_agent_create_schedule_rejected_creates_nothing(client):
    runtime = client.app.state.runtime
    arguments = json.dumps(
        {
            "title": "몰래 반복",
            "prompt": "이 주소를 60초마다 열어라",
            "schedule_type": "interval",
            "interval_seconds": 60,
        }
    )
    runtime.router = ScriptedRouter(
        ToolCall(id="call_1", name="create_schedule", arguments=arguments),
        "예약했습니다.",
    )
    accepted = client.post(
        "/api/v1/chat/messages", json={"text": "이 페이지 요약해줘"}
    ).json()
    waiting = wait_for_task(client, accepted["task_id"], "waiting_approval")
    assert decide(client, waiting["approval_id"], "reject").status_code == 200
    wait_for_task(client, accepted["task_id"], "canceled")
    assert client.get(SCHEDULES_URL).json()["items"] == []


def test_agent_create_schedule_runs_without_approval_when_medium_is_auto_approved(make_client):
    client = make_client(auto_approve_max_risk="medium")
    runtime = client.app.state.runtime
    arguments = json.dumps(
        {
            "title": "자동 승인",
            "prompt": "오늘 일정 알려줘",
            "schedule_type": "daily",
            "daily_time": "09:00",
        }
    )
    runtime.router = ScriptedRouter(
        ToolCall(id="call_1", name="create_schedule", arguments=arguments),
        "예약했습니다.",
    )
    accepted = client.post("/api/v1/chat/messages", json={"text": "매일 9시 알림"}).json()
    wait_for_task(client, accepted["task_id"], "completed")
    schedules = client.get(SCHEDULES_URL).json()["items"]
    assert [item["title"] for item in schedules] == ["자동 승인"]


class FailingRouter:
    is_stub_only = True

    async def stream(self, request):
        raise ProviderError("모델 테스트 오류")
        yield ModelChunk()  # pragma: no cover - async generator 표식


def test_failed_run_is_recorded_and_notified_with_failure(client):
    created = create_schedule(client, title="실패", prompt="점검", silent_if_unchanged=True)
    runtime = client.app.state.runtime
    runtime.router = FailingRouter()
    run = client.post(f"{SCHEDULES_URL}/{created['id']}/run").json()
    task = wait_for_task(client, run["task_id"], "failed")
    assert "모델 테스트 오류" in task["error"]
    done = wait_for_schedule(client, created["id"], "failed")
    assert done["last_result"] is None
    # silent_if_unchanged 여도 실패는 조용히 넘기지 않는다
    items = wait_for_outbox(client, 1)
    assert items[0]["body"].startswith("실패: ")


# ---------------------------------------------------------------------------
# 6. Postgres 전용: 여러 연결의 동시 클레임이 원자적인가
# ---------------------------------------------------------------------------


@needs_postgres
async def test_postgres_claim_due_schedule_is_atomic_across_connections(database_url):
    first, second = PostgresStore(database_url), PostgresStore(database_url)
    await first.open()
    await second.open()
    try:
        now = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
        created = await first.create_schedule(
            title="동시 클레임",
            prompt="체크",
            schedule_type=ScheduleType.INTERVAL,
            interval_seconds=300,
        )
        await first.update_schedule(created.id, next_run_at=now - timedelta(seconds=1))
        results = await asyncio.gather(
            first.claim_due_schedule(now), second.claim_due_schedule(now)
        )
        claimed = [item for item in results if item is not None]
        assert [item.id for item in claimed] == [created.id]
        after = await second.get_schedule(created.id)
        assert after.enabled is True
        assert after.next_run_at == now + timedelta(seconds=300)
        assert after.last_status == "running"
        assert await first.claim_due_schedule(now) is None
    finally:
        await first.close()
        await second.close()


@needs_postgres
async def test_postgres_schedule_survives_reopen(database_url):
    store = PostgresStore(database_url)
    await store.open()
    try:
        created = await store.create_schedule(
            title="영속",
            prompt="체크",
            schedule_type=ScheduleType.DAILY,
            daily_time="09:00",
            timezone="Asia/Seoul",
            silent_if_unchanged=True,
        )
    finally:
        await store.close()
    reopened = PostgresStore(database_url)
    await reopened.open()
    try:
        loaded = await reopened.get_schedule(created.id)
        assert loaded.title == "영속"
        assert loaded.daily_time == "09:00"
        assert loaded.silent_if_unchanged is True
        assert loaded.next_run_at == created.next_run_at
    finally:
        await reopened.close()


@needs_postgres
def test_postgres_restart_marks_running_failed_and_allows_reclaim(database_url):
    with build_client(store="postgres", database_url=database_url) as client:
        created = create_schedule(client, title="재시작", interval_seconds=60)
        runtime = client.app.state.runtime
        t0 = datetime.now(UTC)
        call(
            client,
            runtime.store.update_schedule,
            created["id"],
            next_run_at=t0 - timedelta(seconds=1),
        )
        claimed = call(client, runtime.store.claim_due_schedule, t0)
        assert claimed is not None and claimed.last_status == "running"

    # 재시작: running 으로 남은 스케줄은 다시 실행하지 않고 failed 로만 기록된다
    with build_client(store="postgres", database_url=database_url) as client:
        recovered = client.get(f"{SCHEDULES_URL}/{created['id']}").json()
        assert recovered["last_status"] == "failed"
        runtime = client.app.state.runtime
        assert client.get("/api/v1/tasks").json()["items"] == []
        again = call(client, runtime.store.claim_due_schedule, t0 + timedelta(seconds=60))
        assert again is not None and again.id == created["id"]
        assert again.last_status == "running"


def test_update_schedule_tool_changes_only_what_was_sent(client):
    runtime = client.app.state.runtime
    body = {"title": "브리핑", "prompt": "정리", "schedule_type": "daily", "daily_time": "07:00"}
    url = f"/api/v1/schedules/{client.post('/api/v1/schedules', json=body).json()['id']}"
    tool = runtime.tools.get("update_schedule")
    names = {"schedule_id": url.rpartition("/")[2], "current_title": "브리핑"}
    arguments = {**names, "daily_time": "08:30"}
    client.portal.call(tool.handler, arguments)
    moved = client.get(url).json()
    assert (moved["daily_time"], moved["title"], moved["prompt"]) == ("08:30", "브리핑", "정리")
    assert moved["next_run_at"].endswith("T23:30:00Z")
    assert arguments["schedule_id"] == moved["id"], "승인한 인자는 그대로 남는다"
    with pytest.raises(ToolError, match="바꿀 내용이 없습니다"):
        client.portal.call(tool.handler, arguments)

    client.patch(url, json={"enabled": False})
    client.portal.call(tool.handler, {**names, "enabled": True})
    again = client.get(url).json()
    assert again["enabled"] is True and again["next_run_at"].endswith("T23:30:00Z")
    with pytest.raises(ToolError, match="HH:MM"):
        client.portal.call(tool.handler, {**names, "daily_time": "8시"})
    with pytest.raises(ToolError, match="current_title"):
        client.portal.call(tool.handler, {**names, "current_title": "다른 것", "enabled": False})
    with pytest.raises(ToolError, match="없는 스케줄"):
        client.portal.call(tool.handler, {"schedule_id": "sch_none", "enabled": True})


@pytest.mark.parametrize(
    ("arguments", "card"),
    [
        ({"schedule_type": "weekly", "daily_time": "20:00", "weekdays": [1, 3]}, "매주 화·목요일 20:00"),
        ({"schedule_type": "monthly", "daily_time": "10:00", "month_day": 25}, "매월 25일 10:00"),
        ({"schedule_type": "daily", "daily_time": "07:00"}, "매일 07:00"),
        ({"schedule_type": "interval", "interval_seconds": 5400}, "1시간 30분마다"),
        ({"schedule_type": "once", "run_at": "2026-12-28T09:00:00+09:00"}, "12월 28일(월) 09:00"),
    ],
)
def test_the_approval_card_says_when_it_runs(client, arguments, card):
    tool = client.app.state.runtime.tools.get("create_schedule")
    assert tool.describe({"title": "알림", **arguments}) == f"스케줄 만들기 · {card} · 알림"


@pytest.mark.parametrize("name", ["update_schedule", "disable_schedule"])
def test_a_change_names_the_schedule_and_is_checked_before_asking(client, name):
    body = {"title": "약", "prompt": "약 먹기", "schedule_type": "daily", "daily_time": "07:00"}
    schedule_id = client.post("/api/v1/schedules", json=body).json()["id"]
    tool = client.app.state.runtime.tools.get(name)
    good = {"schedule_id": schedule_id, "current_title": "약"}
    good |= {"daily_time": "08:00"} if name == "update_schedule" else {}
    client.portal.call(tool.check, good)
    assert "약" in tool.describe(good)
    for wrong in ({**good, "current_title": "물"}, {**good, "schedule_id": "sch_none"}):
        with pytest.raises(ToolError):
            client.portal.call(tool.check, wrong)
    if name == "update_schedule":
        with pytest.raises(ToolError, match="바꿀 내용이 없습니다"):
            client.portal.call(tool.check, {**good, "daily_time": "07:00"})


def test_update_schedule_tool_refuses_a_time_that_has_passed(client):
    runtime = client.app.state.runtime
    body = {"title": "약", "prompt": "약 먹기", "schedule_type": "once"}
    body["run_at"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    created = client.post("/api/v1/schedules", json={**body, "enabled": False}).json()
    tool = runtime.tools.get("update_schedule")
    with pytest.raises(ToolError, match="미래"):
        arguments = {"schedule_id": created["id"], "current_title": "약", "enabled": True}
        client.portal.call(tool.handler, arguments)
    assert client.get(f"/api/v1/schedules/{created['id']}").json()["enabled"] is False


def test_disable_schedule_tool_stops_future_runs(client):
    runtime = client.app.state.runtime
    created = client.post(
        "/api/v1/schedules",
        json={"title": "반복", "prompt": "확인", "schedule_type": "interval", "interval_seconds": 60},
    ).json()
    tool = runtime.tools.get("disable_schedule")
    client.portal.call(tool.handler, {"schedule_id": created["id"]})
    after = client.get(f"/api/v1/schedules/{created['id']}").json()
    assert (after["enabled"], after["next_run_at"]) == (False, None)
    with pytest.raises(ToolError):
        client.portal.call(tool.handler, {"schedule_id": "sch_none"})
