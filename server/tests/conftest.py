from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from zlib import crc32

import asyncpg
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

TOKEN = "test-token"
DATABASE_URL = os.environ.get("OPEN_PICKLE_TEST_DATABASE_URL")
SCHEMA = Path(__file__).parents[1] / "db" / "init.sql"
TABLES = (
    "conversations, messages, chat_requests, tasks, approvals, memories, audit_log, "
    "device_notifications, notification_outbox, devices, vault_items, connections, schedules, "
    "rules, rule_undo, improvements"
)

needs_postgres = pytest.mark.skipif(
    not DATABASE_URL, reason="OPEN_PICKLE_TEST_DATABASE_URL is not set"
)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """CI 는 시험을 나눠 동시에 돌린다. OPEN_PICKLE_TEST_PART 가 "0/3" 이면 셋 가운데 첫 조각만 남긴다.

    조각은 시험의 이름으로만 정하므로, 새 시험도 저절로 꼭 한 조각에 들어간다.
    """
    if not (which := os.environ.get("OPEN_PICKLE_TEST_PART")):
        return
    part, parts = map(int, which.split("/"))
    others = [item for item in items if crc32(item.nodeid.encode()) % parts != part]
    items[:] = [item for item in items if crc32(item.nodeid.encode()) % parts == part]
    config.hook.pytest_deselected(items=others)


@pytest.fixture(autouse=True)
def _no_waiting_for_a_busy_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.router.model_router.RETRY_DELAYS", (0.0, 0.0, 0.0))


@pytest.fixture(scope="session")
def own_database_url() -> str:
    """나눠 돌리면(pytest -n) 프로세스마다 다른 DB 를 쓴다. 시험마다 표를 비우기 때문이다."""
    assert DATABASE_URL
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if worker is None:
        return DATABASE_URL
    address = urlsplit(DATABASE_URL)
    name = f"{address.path.removeprefix('/')}_{worker}"
    asyncio.run(_create_database(name))
    return urlunsplit(address._replace(path=f"/{name}"))


async def _create_database(name: str) -> None:
    conn = await asyncpg.connect(DATABASE_URL)
    try:
        with suppress(asyncpg.DuplicateDatabaseError):
            await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()


async def _reset_database(url: str) -> None:
    conn = await asyncpg.connect(url)
    try:
        await conn.execute(SCHEMA.read_text(encoding="utf-8"))
        await conn.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
    finally:
        await conn.close()


@pytest.fixture
def database_url(own_database_url: str) -> str:
    asyncio.run(_reset_database(own_database_url))
    return own_database_url


def build_client(**overrides: object) -> TestClient:
    # 스케줄러 백그라운드 루프는 기본적으로 끄고, 필요한 테스트만 scheduler_enabled=True 로 켠다.
    # 답한 뒤의 대화 정리도 모델을 한 번 더 부르므로 test_notes 에서만 켠다.
    options = {
        "force_stub_models": True,
        "scheduler_enabled": False,
        "tidy_enabled": False,
        # 답을 붙잡아 두는 시험이 끌 때마다 기다리지 않게 한다.
        "shutdown_wait_seconds": 0,
        **overrides,
    }
    settings = Settings(_env_file=None, api_token=TOKEN, **options)
    return TestClient(create_app(settings), headers={"Authorization": f"Bearer {TOKEN}"})


@pytest.fixture(params=["memory", pytest.param("postgres", marks=needs_postgres)])
def make_client(request: pytest.FixtureRequest) -> Iterator[Callable[..., TestClient]]:
    store = {"store": request.param}
    if request.param == "postgres":
        store["database_url"] = request.getfixturevalue("database_url")
    clients: list[TestClient] = []

    def factory(**overrides: object) -> TestClient:
        client = build_client(**store, **overrides)
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client()
