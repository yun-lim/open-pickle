from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Iterator
from pathlib import Path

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
    "device_notifications, notification_outbox, devices, vault_items, connections, schedules"
)

needs_postgres = pytest.mark.skipif(
    not DATABASE_URL, reason="OPEN_PICKLE_TEST_DATABASE_URL is not set"
)


@pytest.fixture(autouse=True)
def _no_waiting_for_a_busy_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.router.model_router.RETRY_DELAYS", (0.0, 0.0, 0.0))


async def _reset_database() -> None:
    conn = await asyncpg.connect(DATABASE_URL)
    try:
        await conn.execute(SCHEMA.read_text(encoding="utf-8"))
        await conn.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
    finally:
        await conn.close()


@pytest.fixture
def database_url() -> str:
    assert DATABASE_URL
    asyncio.run(_reset_database())
    return DATABASE_URL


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
