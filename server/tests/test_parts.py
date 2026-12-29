"""CI 가 시험을 나눠 돌려도(.github/workflows/server.yml) 빠지거나 두 번 도는 시험이 없다."""
from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest

from .conftest import pytest_collection_modifyitems


@pytest.mark.parametrize("parts", [1, 2, 3, 5])
def test_every_test_runs_in_exactly_one_part(monkeypatch, parts):
    names = [f"tests/test_{n % 80}.py::test_it[{n}-값]" for n in range(3000)]
    skipped = []
    config = SimpleNamespace(hook=SimpleNamespace(pytest_deselected=lambda items: skipped.extend(items)))
    ran = Counter()
    for part in range(parts):
        items = [SimpleNamespace(nodeid=name) for name in names]
        monkeypatch.setenv("OPEN_PICKLE_TEST_PART", f"{part}/{parts}")
        pytest_collection_modifyitems(config, items)
        ran.update(item.nodeid for item in items)
        # 한쪽으로 몰리면 나눈 보람이 없다.
        assert len(items) > len(names) / parts * 0.8
    assert ran == Counter(names) and len(skipped) == len(names) * (parts - 1)


def test_without_a_part_every_test_runs(monkeypatch):
    monkeypatch.delenv("OPEN_PICKLE_TEST_PART", raising=False)
    items = ["하나", "둘"]
    pytest_collection_modifyitems(SimpleNamespace(), items)
    assert items == ["하나", "둘"]
