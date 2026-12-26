from __future__ import annotations

import asyncio
import json
import os
import uuid

import pytest
from redis.asyncio import Redis as AsyncRedis

from app.config import Settings
from app.events import DEFAULT_REDIS_STREAM_KEY, EventBus, RedisStreamsEventBus
from app.main import build_event_bus, create_app

from .conftest import TOKEN
from .test_runtime import wait_for_task

TEST_REDIS_URL = os.environ.get("OPEN_PICKLE_TEST_REDIS_URL")
requires_redis = pytest.mark.skipif(
    not TEST_REDIS_URL,
    reason="OPEN_PICKLE_TEST_REDIS_URL 이 없어 실제 Redis 테스트를 건너뜁니다",
)


async def collect_until(queue: asyncio.Queue, predicate, timeout: float = 3.0) -> list[dict]:
    """predicate 를 만족하는 이벤트가 나올 때까지 모은다."""
    items: list[dict] = []
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise AssertionError(f"timeout: {[e['data'] for e in items]}")
        item = await asyncio.wait_for(queue.get(), remaining)
        items.append(item)
        if predicate(item):
            return items


def unique_stream() -> str:
    return f"open_pickle:test:{uuid.uuid4().hex}"


async def make_redis_bus(stream_key: str, **overrides) -> RedisStreamsEventBus:
    options = {"block_ms": 100, "reconnect_delay": 0.05, "connect_timeout": 2.0}
    options.update(overrides)
    bus = RedisStreamsEventBus(TEST_REDIS_URL, stream_key=stream_key, **options)
    await bus.start()
    return bus


async def close_bus(*buses: RedisStreamsEventBus) -> None:
    for bus in buses:
        await bus.close()


@pytest.fixture
async def stream_key():
    key = unique_stream()
    yield key
    client = AsyncRedis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        await client.delete(key)
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 인프로세스 EventBus (Redis 없이 동작)
# ---------------------------------------------------------------------------


async def test_memory_bus_fans_out_to_subscribers_in_order():
    bus = EventBus()
    first = bus.subscribe()
    second = bus.subscribe()
    assert bus.subscriber_count() == 2

    await bus.publish("chat.delta", {"n": 1})
    await bus.publish("chat.delta", {"n": 2})

    got_first = [first.get_nowait(), first.get_nowait()]
    got_second = [second.get_nowait(), second.get_nowait()]
    assert got_first == got_second
    assert [e["data"]["n"] for e in got_first] == [1, 2]
    assert [e["type"] for e in got_first] == ["chat.delta", "chat.delta"]
    assert all(e["ts"] for e in got_first)

    bus.unsubscribe(second)
    await bus.publish("chat.delta", {"n": 3})
    assert first.get_nowait()["data"]["n"] == 3
    assert second.empty()
    assert bus.subscriber_count() == 1


async def test_memory_bus_lifecycle_and_health():
    bus = EventBus()
    await bus.start()
    assert await bus.health() == (True, "in-process event bus (Week 1 stub)")
    await bus.close()


def test_event_bus_setting_defaults_to_memory():
    assert Settings(_env_file=None).event_bus == "memory"
    assert isinstance(build_event_bus(Settings(_env_file=None)), EventBus)
    redis_bus = build_event_bus(Settings(_env_file=None, event_bus="redis"))
    assert isinstance(redis_bus, RedisStreamsEventBus)


# ---------------------------------------------------------------------------
# RedisStreamsEventBus — Redis 가 없어도 되는 경우
# ---------------------------------------------------------------------------


async def test_redis_bus_start_tolerates_unavailable_redis_and_reports_degraded():
    bus = RedisStreamsEventBus(
        "redis://127.0.0.1:1/0", stream_key="open_pickle:test:down", connect_timeout=0.5
    )
    await bus.start()  # 예외를 올리지 않는다
    try:
        ok, detail = await bus.health()
        assert ok is False
        assert "redis unavailable" in detail
        # /health 는 인증 없이 열린다 — 내부 주소·DSN 대신 예외 클래스 이름만 보인다.
        assert "127.0.0.1" not in detail
        assert "redis://" not in detail
        assert detail.removeprefix("redis unavailable: ").isidentifier()
    finally:
        await bus.close()


async def test_redis_publish_without_start_returns_event():
    bus = RedisStreamsEventBus("redis://127.0.0.1:1/0")
    event = await bus.publish("test.event", {"n": 1})
    assert event["type"] == "test.event"
    assert event["data"] == {"n": 1}


async def test_redis_publish_is_bounded_when_redis_hangs():
    class HangingClient:
        async def xadd(self, *args, **kwargs):
            await asyncio.sleep(60)

    bus = RedisStreamsEventBus("redis://127.0.0.1:1/0", publish_timeout=0.1)
    bus._client = HangingClient()
    started = asyncio.get_running_loop().time()
    event = await asyncio.wait_for(bus.publish("chat.delta", {"n": 1}), 1.0)
    elapsed = asyncio.get_running_loop().time() - started
    assert event["type"] == "chat.delta"
    assert elapsed < 0.8  # publish_timeout 안에 돌려준다


async def test_redis_publish_swallows_connection_error():
    bus = RedisStreamsEventBus("redis://127.0.0.1:1/0", publish_timeout=0.5)
    await bus.start()
    try:
        event = await bus.publish("chat.delta", {"n": 1})
        assert event["type"] == "chat.delta"
    finally:
        await bus.close()


def test_approval_and_chat_complete_while_redis_is_unreachable(make_client):
    client = make_client(event_bus="redis", redis_url="redis://127.0.0.1:1/0")
    response = client.post("/api/v1/chat/messages", json={"text": "!demo-approval 메일 발송"})
    assert response.status_code == 202
    task_id = response.json()["task_id"]
    approval_id = wait_for_task(client, task_id, "waiting_approval")["approval_id"]

    decided = client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}
    )
    assert decided.status_code == 200
    assert decided.json()["approval"]["status"] == "approved"
    wait_for_task(client, task_id, "completed")

    chat = client.post("/api/v1/chat/messages", json={"text": "안녕"})
    assert chat.status_code == 202
    wait_for_task(client, chat.json()["task_id"], "completed")


def test_health_is_degraded_when_redis_bus_cannot_connect(make_client):
    client = make_client(event_bus="redis", redis_url="redis://127.0.0.1:1/0")
    body = client.get("/health").json()
    assert body["status"] == "degraded"
    redis = next(d for d in body["dependencies"] if d["name"] == "redis")
    assert redis["ok"] is False
    assert "redis unavailable" in redis["detail"]
    assert "127.0.0.1" not in redis["detail"]
    assert "redis://" not in redis["detail"]


async def test_lifespan_closes_bus_and_store_when_bus_start_fails():
    app = create_app(Settings(_env_file=None, api_token=TOKEN, force_stub_models=True))
    runtime = app.state.runtime
    closed: list[str] = []

    class SpyBus(EventBus):
        async def start(self) -> None:
            raise RuntimeError("bus start failed")

        async def close(self) -> None:
            closed.append("bus")
            await super().close()

    runtime.bus = SpyBus()
    store_close = runtime.store.close

    async def spy_store_close() -> None:
        closed.append("store")
        await store_close()

    runtime.store.close = spy_store_close

    with pytest.raises(RuntimeError, match="bus start failed"):
        async with app.router.lifespan_context(app):
            pass
    assert closed == ["bus", "store"]


# ---------------------------------------------------------------------------
# RedisStreamsEventBus — 실제 Redis (OPEN_PICKLE_TEST_REDIS_URL)
# ---------------------------------------------------------------------------


@requires_redis
async def test_unparseable_entries_advance_last_id_without_spinning(stream_key):
    bus = await make_redis_bus(stream_key, block_ms=100, reconnect_delay=0.05)
    raw = AsyncRedis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        queue = bus.subscribe()
        bad_ids = [
            await raw.xadd(stream_key, {"not_event": "x"}),
            await raw.xadd(stream_key, {"event": "{not json"}),
            await raw.xadd(stream_key, {"event": json.dumps({"no_type": True})}),
        ]
        deadline = asyncio.get_running_loop().time() + 2
        while bus._last_id != bad_ids[-1]:
            assert asyncio.get_running_loop().time() < deadline, f"_last_id={bus._last_id}"
            await asyncio.sleep(0.02)

        read_calls = 0
        original = bus._read_entries

        async def counting_read():
            nonlocal read_calls
            read_calls += 1
            return await original()

        bus._read_entries = counting_read
        await asyncio.sleep(0.5)
        assert bus._last_id == bad_ids[-1]
        assert read_calls < 100  # block_ms=100 이면 0.5초에 ~5회. 고치기 전에는 수천 회 반복했다.
        assert queue.empty()

        good_id = await raw.xadd(
            stream_key,
            {"event": json.dumps({"type": "test.event", "ts": "t", "data": {"n": 1}})},
        )
        got = await asyncio.wait_for(queue.get(), 3)
        assert got["type"] == "test.event"
        assert got["data"]["n"] == 1
        assert bus._last_id == good_id
    finally:
        await raw.aclose()
        await close_bus(bus)


@requires_redis
async def test_two_bus_instances_receive_the_same_events_in_order(stream_key):
    bus_a = await make_redis_bus(stream_key)
    bus_b = await make_redis_bus(stream_key)
    try:
        queue_a = bus_a.subscribe()
        queue_b = bus_b.subscribe()
        assert bus_a.subscriber_count() == 1

        for i in range(3):
            await bus_a.publish("chat.delta", {"n": i})

        got_a = [await asyncio.wait_for(queue_a.get(), 3) for _ in range(3)]
        got_b = [await asyncio.wait_for(queue_b.get(), 3) for _ in range(3)]
        assert [e["type"] for e in got_a] == ["chat.delta"] * 3
        assert [e["data"]["n"] for e in got_a] == [0, 1, 2]
        assert got_a == got_b
    finally:
        await close_bus(bus_a, bus_b)


@requires_redis
async def test_subscribers_on_one_instance_share_events_and_unsubscribe(stream_key):
    bus = await make_redis_bus(stream_key)
    try:
        first = bus.subscribe()
        second = bus.subscribe()
        assert bus.subscriber_count() == 2

        await bus.publish("approval.requested", {"id": "apr_1"})
        await bus.publish("approval.requested", {"id": "apr_2"})
        got_first = [await asyncio.wait_for(first.get(), 3) for _ in range(2)]
        got_second = [await asyncio.wait_for(second.get(), 3) for _ in range(2)]
        assert [e["data"]["id"] for e in got_first] == ["apr_1", "apr_2"]
        assert got_first == got_second

        bus.unsubscribe(second)
        assert bus.subscriber_count() == 1
        await bus.publish("approval.requested", {"id": "apr_3"})
        assert (await asyncio.wait_for(first.get(), 3))["data"]["id"] == "apr_3"
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(second.get(), 0.3)
    finally:
        await close_bus(bus)


@requires_redis
async def test_stream_length_is_limited(stream_key):
    bus = await make_redis_bus(stream_key, maxlen=3)
    raw = AsyncRedis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        queue = bus.subscribe()
        for i in range(10):
            await bus.publish("test.event", {"n": i})

        assert await raw.xlen(stream_key) == 3
        entries = await raw.xrange(stream_key)
        kept = [json.loads(fields["event"])["data"]["n"] for _, fields in entries]
        assert kept == [7, 8, 9]

        received = await collect_until(queue, lambda e: e["data"]["n"] == 9)
        assert received[-1]["data"]["n"] == 9
    finally:
        await raw.aclose()
        await close_bus(bus)


@requires_redis
async def test_reader_reconnects_and_catches_up_after_disconnect(stream_key):
    bus = await make_redis_bus(stream_key, block_ms=200, reconnect_delay=0.05)
    publisher = await make_redis_bus(stream_key, block_ms=200, reconnect_delay=0.05)
    try:
        queue = bus.subscribe()
        await publisher.publish("test.event", {"n": 1})
        assert (await asyncio.wait_for(queue.get(), 3))["data"]["n"] == 1

        await bus._client.aclose()  # 서버와의 연결이 끊긴 상황

        await publisher.publish("test.event", {"n": 2})
        await publisher.publish("test.event", {"n": 3})

        got = [await asyncio.wait_for(queue.get(), 3) for _ in range(2)]
        assert [e["data"]["n"] for e in got] == [2, 3]
        ok, detail = await bus.health()
        assert ok is True
        assert detail.startswith("redis streams")
    finally:
        await close_bus(bus, publisher)


@requires_redis
async def test_new_instance_starts_from_stream_tail(stream_key):
    old = await make_redis_bus(stream_key)
    try:
        await old.publish("test.event", {"n": 1})
        await collect_until(old.subscribe(), lambda e: e["data"]["n"] == 1)

        late = await make_redis_bus(stream_key)
        try:
            late_queue = late.subscribe()
            await old.publish("test.event", {"n": 2})
            got = await asyncio.wait_for(late_queue.get(), 3)
            assert got["data"]["n"] == 2
        finally:
            await late.close()
    finally:
        await old.close()


@requires_redis
async def test_app_streams_chat_over_redis_event_bus(make_client):
    client = make_client(event_bus="redis", redis_url=TEST_REDIS_URL)
    raw = AsyncRedis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        health = client.get("/health").json()
        assert health["status"] == "ok"
        redis = next(d for d in health["dependencies"] if d["name"] == "redis")
        assert redis["ok"] is True
        assert "redis streams" in redis["detail"]

        with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
            assert ws.receive_json()["type"] == "session.ready"
            accepted = client.post("/api/v1/chat/messages", json={"text": "안녕"}).json()
            events = []
            while not events or events[-1]["type"] != "chat.completed":
                events.append(ws.receive_json())
        assert "".join(e["data"]["delta"] for e in events if e["type"] == "chat.delta").strip() == (
            events[-1]["data"]["text"]
        )
        assert accepted["task_id"] == events[-1]["data"]["task_id"]
    finally:
        await raw.delete(DEFAULT_REDIS_STREAM_KEY)
        await raw.aclose()
