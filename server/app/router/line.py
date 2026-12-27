"""한 모델 서버로 가는 요청을 줄 세운다.

키 하나로 요청을 한 번에 몇 개만 받는 모델 서버가 있다. 넘으면 429 를 주고, 그 429 도 몇 초 뒤에야 온다.
그래서 서버가 먼저 줄을 세우고, 사용자가 기다리는 채팅을 앞에 둔다. 줄은 이 프로세스 안에만 있다.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing, asynccontextmanager
from contextvars import ContextVar
from enum import IntEnum
from itertools import count
from typing import TypeVar

logger = logging.getLogger("open_pickle.router")

T = TypeVar("T")


class Work(IntEnum):
    """모델을 부르는 까닭. 작은 것부터 보낸다."""

    CHAT = 0
    SCHEDULE = 1
    JOB = 2
    TIDY = 3


# 부르는 쪽이 자기 태스크에서 정한다. 정하지 않으면 사용자가 기다리는 일로 본다.
working_on: ContextVar[Work] = ContextVar("working_on", default=Work.CHAT)

# 채팅이 오면 끊었다가 다시 보내는 일. 받은 글을 도중에 보여 줄 사람이 없다.
CUTTABLE = frozenset({Work.JOB, Work.TIDY})
# 한 요청을 이만큼 끊었으면 더 끊지 않고 끝까지 받는다.
MAX_CUTS = 3
# 채팅은 툴을 실행하고 곧 다시 묻는다. 그사이에 시작했다가 끊기지 않게 CUTTABLE 은 이만큼(초) 기다린다.
QUIET_SECONDS = 3.0


class _Place:
    """줄에 선 요청 하나."""

    def __init__(self, line: ModelLine, work: Work, number: int, clock: asyncio.Timeout | None):
        self.line = line
        self.work = work
        self.order = (work, number)
        self.clock = clock
        self.turn: asyncio.Future[None]
        self.reader: asyncio.Task[None]
        self.cut = False
        self.cuts = 0


_place: ContextVar[_Place | None] = ContextVar("place", default=None)


@asynccontextmanager
async def stepped_aside() -> AsyncIterator[None]:
    """모델 서버가 바빠 쉬는 동안 뒤에서 하는 일은 자리를 내주고, 끝나면 다시 줄을 선다."""
    place = _place.get()
    if place is None or place.work not in CUTTABLE:
        yield
        return
    place.line.leave(place)
    yield
    await place.line.take_turn(place)


class ModelLine:
    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._numbers = count()
        self._waiting: list[_Place] = []
        self._sending: list[_Place] = []
        self._quiet_until = 0.0

    async def stream(
        self, send: Callable[[], AsyncIterator[T]], clock: asyncio.Timeout | None = None
    ) -> AsyncIterator[T]:
        """차례가 오면 send() 로 보내고 받은 조각을 돌려준다. clock 은 기다리는 동안 멈춘다.

        답은 따로 도는 태스크가 끝까지 읽는다. 그래서 받는 쪽이 늦게 읽거나, 읽다가 모델을 또 부르거나, 그만
        읽어도 자리가 묶이지 않는다.
        """
        loop = asyncio.get_running_loop()
        when = clock.when() if clock is not None else None
        began = loop.time()
        place = _Place(self, working_on.get(), next(self._numbers), clock)
        while True:
            chunks: asyncio.Queue[T | None] = asyncio.Queue()
            place.cut = False
            place.reader = asyncio.create_task(self._read(place, send, chunks))
            place.reader.add_done_callback(lambda _, chunks=chunks: chunks.put_nowait(None))
            try:
                while (chunk := await chunks.get()) is not None:
                    yield chunk
                if not (place.cut and place.reader.cancelled()):
                    await place.reader
                    return
            finally:
                place.reader.cancel()
                await asyncio.gather(place.reader, return_exceptions=True)
            place.cuts += 1
            logger.info("%s request was cut for a chat, sending it again", place.work.name.lower())
            if clock is not None and when is not None:
                # 끊겨서 버린 시간도 넣지 않는다.
                clock.reschedule(when + loop.time() - began)

    async def _read(
        self, place: _Place, send: Callable[[], AsyncIterator[T]], chunks: asyncio.Queue[T | None]
    ) -> None:
        _place.set(place)
        # 끊기면 처음부터 다시 받으므로 다 받은 뒤에 넘긴다.
        whole: list[T] = []
        try:
            await self.take_turn(place)
            async with aclosing(send()) as answer:
                async for chunk in answer:
                    if place.work in CUTTABLE:
                        whole.append(chunk)
                    else:
                        chunks.put_nowait(chunk)
        finally:
            self.leave(place)
        for chunk in whole:
            chunks.put_nowait(chunk)

    async def take_turn(self, place: _Place) -> None:
        loop = asyncio.get_running_loop()
        place.turn = loop.create_future()
        self._waiting.append(place)
        self._call_next()
        if place.turn.done():
            return
        if place.work is Work.CHAT:
            self._cut_one()
        clock = place.clock
        when = clock.when() if clock is not None else None
        began = loop.time()
        if clock is not None:
            clock.reschedule(None)
        await place.turn
        if clock is not None and when is not None:
            clock.reschedule(when + loop.time() - began)

    def leave(self, place: _Place) -> None:
        if place in self._waiting:
            self._waiting.remove(place)
        elif place in self._sending:
            self._sending.remove(place)
            if place.work is Work.CHAT:
                self._quiet_until = asyncio.get_running_loop().time() + QUIET_SECONDS
        self._call_next()

    def _call_next(self) -> None:
        loop = asyncio.get_running_loop()
        while self._waiting and len(self._sending) < self._limit:
            place = min(self._waiting, key=lambda place: place.order)
            if place.work in CUTTABLE and loop.time() < self._quiet_until:
                loop.call_at(self._quiet_until, self._call_next)
                return
            self._waiting.remove(place)
            self._sending.append(place)
            if not place.turn.done():
                place.turn.set_result(None)

    def _cut_one(self) -> None:
        places = [
            place
            for place in self._sending
            if place.work in CUTTABLE and not place.cut and place.cuts < MAX_CUTS
        ]
        if places:
            place = max(places, key=lambda place: place.order)
            place.cut = True
            place.reader.cancel()
