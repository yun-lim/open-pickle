"""옛 버전이 만든 DB 를 지금 코드로 연다.

db/init.sql 은 DB 를 처음 만들 때만 실행된다. 새 표나 칸을 postgres_store.py 의 MIGRATIONS 에 넣지 않으면
새로 만든 DB 를 쓰는 시험은 모두 통과하고, 쓰던 서버만 업데이트한 뒤에 멈춘다.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import asyncpg
import pytest

from app.vault import REDACTED

from .conftest import SCHEMA, build_client, needs_postgres
from .test_vault import KEY, PASSWORD, URL, add, inject

pytestmark = needs_postgres
# 볼트가 처음 들어온 2026-12-26 의 main 의 init.sql. 고치지 않는다.
OLD_SCHEMA = Path(__file__).with_name("init_2026_12_26.sql")
SHAPE = """
SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema = 'public'
UNION ALL SELECT tablename, indexname, 'index', NULL FROM pg_indexes WHERE schemaname = 'public'
"""


@pytest.fixture
def make_database(database_url):
    """DB 를 비우고 [schema] 만 실행한다. 끝나면 다른 시험이 쓰도록 다시 비운다."""

    def make(schema, rows=()):
        async def run():
            conn = await asyncpg.connect(database_url)
            try:
                await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
                await conn.execute(schema.read_text(encoding="utf-8"))
                for query, *values in rows:
                    await conn.execute(query, *values)
            finally:
                await conn.close()

        asyncio.run(run())
        return {"store": "postgres", "database_url": database_url, "vault_key": KEY}

    yield make
    make(SCHEMA)


def shape(options):
    async def run():
        conn = await asyncpg.connect(options["database_url"])
        try:
            return {tuple(row) for row in await conn.fetch(SHAPE)}
        finally:
            await conn.close()

    return asyncio.run(run())


def test_an_old_database_gets_every_table_and_column(make_database):
    new = shape(make_database(SCHEMA))
    old = make_database(OLD_SCHEMA)
    with build_client(**old):
        pass
    assert shape(old) == new


def test_a_vault_filled_before_the_update_still_opens(make_database):
    with build_client(vault_key=KEY) as client:
        item = add(client)
        record = client.portal.call(client.app.state.runtime.store.get_vault_record, item["id"])
    old = make_database(
        OLD_SCHEMA,
        [
            (
                "INSERT INTO vault_items VALUES ($1, $2, $3, $4, $5, $6, $7)",
                record.id, record.kind, record.label, record.domains, record.fields, record.ciphertext, record.created_at,
            ),
            (
                "INSERT INTO audit_log (actor, action, target, detail) VALUES ('agent', 'vault.injected', $1, $2)",
                record.id, '{"field": "password"}',
            ),
        ],
    )
    with build_client(**old) as client:
        assert [i["id"] for i in client.get(URL).json()["items"]] == [item["id"]]
        assert client.app.state.runtime.vault.redact(PASSWORD) == REDACTED
        inject(client, item["id"])
        saved = client.patch(f"{URL}/{item['id']}", json={"fields": {"password": "바꾼 비밀번호"}})
        assert saved.status_code == 200, saved.text
        assert inject(client, item["id"]) == ["바꾼 비밀번호"]
