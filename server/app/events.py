"""이벤트 버스.

- `EventBus` — 단일 프로세스용 인프로세스 pub/sub (기본값).
- `RedisStreamsEventBus` — Redis Streams(XADD/XREAD) 기반. 여러 버스 인스턴스(프로세스·워커)의
  구독자가 같은 스트림을 읽어 같은 이벤트를 모두 순서대로 받는다 (`OPEN_PICKLE_EVENT_BUS=redis`).

두 구현은 인터페이스가 같다: `start()`, `close()`, `subscribe()`, `unsubscribe()`,
`subscriber_count()`, `publish()`, `health()`.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis as AsyncRedis
from redis.exceptions import RedisError

logger = logging.getLogger("open_pickle.events")

DEFAULT_REDIS_STREAM_KEY = "open_pickle:events"


def utcnow() -> datetime:
    return datetime.now(UTC)


def _envelope(event_type: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": event_type,
        "ts": utcnow().isoformat(),
        "data": data,
    }


class EventBus:
    """구독자(asyncio.Queue) 집합에 이벤트 봉투를 fan-out 한다."""

    def __init__(self, max_queue_size: int = 256) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._max_queue_size = max_queue_size

    async def start(self) -> None:
        """인프로세스 버스는 시작할 것이 없다 (인터페이스 맞춤)."""

    async def close(self) -> None:
        """인프로세스 버스는 정리할 것이 없다 (인터페이스 맞춤)."""

    async def health(self) -> tuple[bool, str]:
        return True, "in-process event bus (Week 1 stub)"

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
        event = _envelope(event_type, data)
        self._deliver(event)
        return event

    def _deliver(self, event: dict[str, Any]) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                continue


class RedisStreamsEventBus:
    """Redis Streams(XADD/XREAD) 기반 이벤트 버스.

    - `publish` 는 이벤트 봉투(JSON)를 `event` 필드에 담아 스트림에 XADD 한다 (MAXLEN 으로 길이 제한).
    - 버스 인스턴스마다 리더 태스크 하나가 XREAD BLOCK 으로 스트림을 읽고, 읽은 이벤트를
      이 인스턴스의 모든 구독자 큐에 순서대로 fan-out 한다. 인스턴스마다 자기 읽기 위치
      (`_last_id`)를 따로 기억하므로 서로 다른 인스턴스의 구독자도 같은 이벤트를 모두 받는다.
    - 연결이 끊기면 `reconnect_delay` 뒤 다시 읽으며 `_last_id` 이후 놓친 이벤트를 따라잡는다.
    - 새로 `start()` 한 인스턴스는 그 시점의 스트림 끝에서 읽기 시작한다 (지난 이벤트 재생 없음).
    - `publish()` 는 알림 전달이라 기준(DB)이 아니다 — Redis 오류·지연은 기록만 하고 정상 반환하며
      `publish_timeout` 안에 끝난다. 해석할 수 없는 항목도 읽기 위치(`_last_id`)를 옮겨
      같은 항목을 다시 읽지 않는다.
    """

    def __init__(
        self,
        redis_url: str,
        *,
        stream_key: str = DEFAULT_REDIS_STREAM_KEY,
        maxlen: int = 10_000,
        block_ms: int = 1_000,
        reconnect_delay: float = 0.5,
        connect_timeout: float = 2.0,
        publish_timeout: float = 1.0,
        max_queue_size: int = 256,
        read_count: int = 100,
        health_timeout: float = 1.0,
    ) -> None:
        self._redis_url = redis_url
        self._stream_key = stream_key
        self._maxlen = maxlen
        self._block_ms = block_ms
        self._reconnect_delay = reconnect_delay
        self._connect_timeout = connect_timeout
        self._publish_timeout = publish_timeout
        self._max_queue_size = max_queue_size
        self._read_count = read_count
        self._health_timeout = health_timeout
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._last_id = "0-0"
        self._positioned = False
        self._client: AsyncRedis | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._closed = False
        self._connected = False
        self._last_error: str | None = None

    # --- 생명주기 ---

    async def start(self) -> None:
        """Redis 연결을 준비하고 리더 태스크를 시작한다.

        Redis 가 아직 없어도 예외를 올리지 않는다 — 리더가 백그라운드에서 재연결을 시도하고,
        `/health` 는 그때까지 `degraded` 로 보인다.
        """
        if self._reader_task is not None:
            return
        self._closed = False
        self._client = self._make_client()
        try:
            await asyncio.wait_for(self._position(), timeout=self._connect_timeout)
        except (RedisError, OSError, TimeoutError) as exc:
            self._connected = False
            self._last_error = type(exc).__name__
            logger.warning("redis event bus: 시작 시 연결 실패 (%s) — 백그라운드에서 재시도", exc)
            await self._reset_client()
        self._reader_task = asyncio.create_task(self._reader_loop(), name="redis-event-bus-reader")

    async def close(self) -> None:
        self._closed = True
        task, self._reader_task = self._reader_task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # pragma: no cover - 정리 중 오류는 삼킨다
                logger.exception("redis event bus: 리더 종료 중 오류")
        client, self._client = self._client, None
        if client is not None:
            try:
                await client.aclose()
            except Exception:  # pragma: no cover
                pass
        self._connected = False

    def _make_client(self) -> AsyncRedis:
        return AsyncRedis.from_url(
            self._redis_url,
            decode_responses=True,
            socket_connect_timeout=self._connect_timeout,
        )

    async def _reset_client(self) -> None:
        """끊기거나 취소된 연결을 버리고 새 클라이언트로 바꾼다."""
        old, self._client = self._client, self._make_client()
        if old is not None:
            try:
                await old.aclose()
            except Exception:  # pragma: no cover - 정리 중 오류는 무시
                pass

    # --- 구독 ---

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._max_queue_size)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def subscriber_count(self) -> int:
        return len(self._subscribers)

    # --- 발행 ---

    async def publish(self, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        """이벤트를 스트림에 XADD 한다. 리더가 읽어 각 인스턴스의 구독자에게 전달한다.

        이벤트는 기준(DB)이 아니라 놓칠 수 있는 알림이므로 Redis 오류·시간 초과는 기록만 하고
        정상 반환한다 — 여기서 예외를 올리면 DB 작업 사이(승인 결정·채팅·태스크 마무리)에서
        흐름이 끊긴다. 응답 없는 Redis 에도 `publish_timeout` 이상 머물지 않는다.
        """
        event = _envelope(event_type, data)
        client = self._client
        if client is None:
            logger.warning(
                "redis event bus: start() 전 publish (%s) — 이벤트를 건너뜁니다", event_type
            )
            return event
        payload = json.dumps(event, ensure_ascii=False)
        try:
            await asyncio.wait_for(
                client.xadd(
                    self._stream_key,
                    {"event": payload},
                    maxlen=self._maxlen,
                    approximate=False,
                ),
                timeout=self._publish_timeout,
            )
        except Exception as exc:  # RedisError·OSError·TimeoutError 등 — 알림 실패는 삼킨다
            self._connected = False
            self._last_error = type(exc).__name__
            logger.warning(
                "redis event bus: publish 실패 (%s) — 이벤트 %s 를 건너뜁니다: %s",
                type(exc).__name__,
                event_type,
                exc,
            )
        return event

    # --- 상태 ---

    async def health(self) -> tuple[bool, str]:
        client = self._client
        if client is None:
            return False, "redis event bus not started"
        try:
            await asyncio.wait_for(client.ping(), timeout=self._health_timeout)
        except Exception as exc:
            self._connected = False
            self._last_error = type(exc).__name__
            # /health 는 인증 없이 열리므로 내부 주소·DSN 은 detail 에 넣지 않고 로그에만 남긴다.
            logger.warning("redis event bus: health check failed: %s", exc)
            return False, f"redis unavailable: {type(exc).__name__}"
        self._connected = True
        self._last_error = None
        return (
            True,
            f"redis streams (key={self._stream_key}, subscribers={len(self._subscribers)})",
        )

    # --- 리더 ---

    async def _position(self) -> None:
        """스트림의 현재 끝을 읽기 시작 위치로 잡는다 (지난 이벤트 재생 방지)."""
        client = self._require_client()
        await client.ping()
        entries = await client.xrevrange(self._stream_key, max="+", min="-", count=1)
        if entries:
            entry_id = entries[0][0]
            self._last_id = entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)
        else:
            self._last_id = "0-0"
        self._positioned = True
        self._connected = True
        self._last_error = None

    async def _reader_loop(self) -> None:
        while True:
            try:
                if not self._positioned:
                    await self._position()
                entries = await self._read_entries()
                for entry_id, event in entries:
                    # 해석할 수 없는 항목이어도 읽기 위치를 옮긴다 — 같은 항목을 무한히 다시 읽지 않게.
                    self._last_id = entry_id
                    if event is not None:
                        self._deliver(event)
                self._connected = True
                self._last_error = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # RedisError·OSError 등 — 끊기면 다시 붙는다
                self._connected = False
                self._last_error = type(exc).__name__
                logger.warning(
                    "redis event bus: 읽기 실패 (%s) — %.2fs 뒤 재연결", exc, self._reconnect_delay
                )
                await asyncio.sleep(self._reconnect_delay)

    async def _read_entries(self) -> list[tuple[str, dict[str, Any] | None]]:
        """읽은 항목을 (id, 이벤트 또는 None) 으로 돌려준다.

        해석할 수 없는 항목도 id 를 함께 돌려줘 호출자가 `_last_id` 를 옮길 수 있게 한다.
        """
        client = self._require_client()
        response = await client.xread(
            {self._stream_key: self._last_id},
            count=self._read_count,
            block=self._block_ms,
        )
        if not response:
            return []
        parsed: list[tuple[str, dict[str, Any] | None]] = []
        for _stream, entries in response:
            for entry_id, fields in entries:
                entry_key = entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)
                event = self._parse_entry(entry_key, fields)
                parsed.append((entry_key, event))
        return parsed

    @staticmethod
    def _parse_entry(entry_id: str, fields: Any) -> dict[str, Any] | None:
        raw = fields.get("event") if isinstance(fields, dict) else None
        if raw is None:
            logger.warning("redis event bus: event 필드가 없는 항목을 건너뜁니다 (id=%s)", entry_id)
            return None
        try:
            event = json.loads(raw)
        except (TypeError, ValueError):
            logger.warning("redis event bus: 이벤트 JSON 을 해석할 수 없어 건너뜁니다 (id=%s)", entry_id)
            return None
        if isinstance(event, dict) and "type" in event:
            return event
        logger.warning("redis event bus: 이벤트 형식이 올바르지 않아 건너뜁니다 (id=%s)", entry_id)
        return None

    def _require_client(self) -> AsyncRedis:
        client = self._client
        if client is None:
            raise RuntimeError("RedisStreamsEventBus.start() 를 먼저 호출해야 합니다")
        return client

    def _deliver(self, event: dict[str, Any]) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                continue
