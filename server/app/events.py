"""이벤트 버스.

Week 1: 단일 프로세스용 인프로세스 pub/sub.
Week 2: Redis Streams 기반 구현으로 교체한다 (인터페이스 동일: subscribe/publish/unsubscribe).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class EventBus:
    """구독자(asyncio.Queue) 집합에 이벤트 봉투를 fan-out 한다."""

    def __init__(self, max_queue_size: int = 256) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._max_queue_size = max_queue_size

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._max_queue_size)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def subscriber_count(self) -> int:
        return len(self._subscribers)

    async def publish(self, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        """이벤트를 모든 구독자에게 전달한다. 느린 구독자는 이벤트를 건너뛴다."""
        event: dict[str, Any] = {
            "type": event_type,
            "ts": utcnow().isoformat(),
            "data": data,
        }
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                continue
        return event
