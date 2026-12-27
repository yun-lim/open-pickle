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

# 채팅이 오면 바로 끊었다가 다시 보내는 일
CUTTABLE = frozenset({Work.JOB, Work.TIDY})
# 한 요청을 이만큼 끊었으면 바로 끊지 않고 끝나기를 기다린다.
MAX_CUTS = 3
# 채팅이 기다리는데 이만큼(초) 조각이 하나도 오지 않은 요청은 채팅이 아니면 몇 번을 끊었든, 무슨 일이든 끊는다.
# 오고 있는 답은 끊지 않는다. 길어서 오래 걸리는 답을 끊으면 다시 보내도 같은 까닭으로 또 끊겨 끝내지 못한다.
SILENT_SECONDS = 15.0


class _Answer:
    """사용자가 기다리는 답 하나. 툴을 실행하고 곧 다시 물으므로 그사이에도 자리를 맡아 둔다."""

    def __init__(self) -> None:
        self.lines: set[ModelLine] = set()
        self.over = False

    def let_go(self) -> None:
        while self.lines:
            self.lines.pop().forget(self)


_answer: ContextVar[_Answer | None] = ContextVar("answer", default=None)


@asynccontextmanager
async def answering() -> AsyncIterator[None]:
    """답 하나를 만드는 동안. 채팅이면 첫 요청부터 끝날 때까지 뒤에서 하는 일을 새로 시작하지 않는다."""
    answer = _Answer()
    token = _answer.set(answer)
    try:
        yield
    finally:
        _answer.reset(token)
        answer.over = True
        answer.let_go()


def wait_for_user() -> None:
    """사용자의 승인이나 손을 기다리기 전에 부른다. 다음 요청을 보낼 때까지 맡아 둔 자리를 내놓는다."""
    answer = _answer.get()
    if answer is not None:
        answer.let_go()


class _Place:
    """줄에 선 요청 하나."""

    def __init__(self, line: ModelLine, work: Work, number: int, clock: asyncio.Timeout | None):
        self.line = line
        self.work = work
        self.order = (work, number)
        self.clock = clock
        answer = _answer.get()
        self.answer = answer if work is Work.CHAT and answer and not answer.over else None
        self.turn: asyncio.Future[None]
        self.reader: asyncio.Task[None]
        self.cut = False
        self.cuts = 0
        # 보낸 때나 마지막 조각이 온 때
        self.heard_at = 0.0
        # 조각이 오지 않아서 끊겼는지
        self.silent = False


_place: ContextVar[_Place | None] = ContextVar("place", default=None)


def heard() -> None:
    """모델 서버가 조각을 보낼 때마다 부른다. 툴 인자처럼 다 모은 뒤에 넘기는 조각도 센다."""
    place = _place.get()
    if place is not None:
        place.heard_at = asyncio.get_running_loop().time()


@asynccontextmanager
async def stepped_aside() -> AsyncIterator[None]:
    """모델 서버가 바빠 쉬는 동안 채팅이 아닌 일은 자리를 내주고, 끝나면 다시 줄을 선다."""
    place = _place.get()
    if place is None or place.work is Work.CHAT:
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
        self._answers: set[_Answer] = set()

    async def stream(
        self,
        send: Callable[[], AsyncIterator[T]],
        clock: asyncio.Timeout | None = None,
        received: list[T] | None = None,
    ) -> AsyncIterator[T]:
        """차례가 오면 send() 로 보내고 받은 조각을 돌려준다. clock 은 기다리는 동안 멈춘다.

        채팅이 아니면 다 받은 뒤에 넘긴다. 그 전에 그만 읽어도 received 에는 그때까지 받은 조각이 남는다.

        답은 따로 도는 태스크가 끝까지 읽는다. 그래서 받는 쪽이 늦게 읽거나, 읽다가 모델을 또 부르거나, 그만
        읽어도 자리가 묶이지 않는다.
        """
        loop = asyncio.get_running_loop()
        place = _Place(self, working_on.get(), next(self._numbers), clock)
        if place.answer is not None:
            place.answer.lines.add(self)
            self._answers.add(place.answer)
        while True:
            when = clock.when() if clock is not None else None
            began = loop.time()
            chunks: asyncio.Queue[T | None] = asyncio.Queue()
            place.cut = False
            whole: list[T] = [] if received is None else received
            place.reader = asyncio.create_task(self._read(place, send, chunks, whole))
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
            if clock is not None and when is not None and not place.silent:
                # 끊겨서 버린 시간은 넣지 않는다. 조각이 오지 않아 끊었을 때는 넣는다. 그래야 답이 멈춘 요청이
                # 끝없이 되풀이되지 않고 자기 상한에서 끝난다.
                clock.reschedule(when + loop.time() - began)

    async def _read(
        self,
        place: _Place,
        send: Callable[[], AsyncIterator[T]],
        chunks: asyncio.Queue[T | None],
        whole: list[T],
    ) -> None:
        _place.set(place)
        # 채팅이 아니면 끊고 처음부터 다시 받을 수 있으므로 다 받은 뒤에 넘긴다. 도중에 보여 줄 사람도 없다.
        whole.clear()
        try:
            await self.take_turn(place)
            async with aclosing(send()) as answer:
                async for chunk in answer:
                    if place.work is Work.CHAT:
                        chunks.put_nowait(chunk)
                    else:
                        whole.append(chunk)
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
        clock = place.clock
        when = clock.when() if clock is not None else None
        began = loop.time()
        if clock is not None:
            clock.reschedule(None)
        try:
            while place.work is Work.CHAT and not place.turn.done():
                await asyncio.wait({place.turn}, timeout=self._make_room())
            await place.turn
        finally:
            if clock is not None and when is not None:
                clock.reschedule(when + loop.time() - began)

    def leave(self, place: _Place) -> None:
        if place in self._waiting:
            self._waiting.remove(place)
        elif place in self._sending:
            self._sending.remove(place)
        self._call_next()

    def forget(self, answer: _Answer) -> None:
        self._answers.discard(answer)
        self._call_next()

    def _call_next(self) -> None:
        while self._waiting and len(self._sending) < self._limit:
            place = min(self._waiting, key=lambda place: place.order)
            if place.work in CUTTABLE:
                # 답을 만드는 채팅마다 한 자리를 남긴다.
                others = sum(place.answer is None for place in self._sending)
                if len(self._answers) + others >= self._limit:
                    return
            self._waiting.remove(place)
            self._sending.append(place)
            place.heard_at = asyncio.get_running_loop().time()
            if not place.turn.done():
                place.turn.set_result(None)

    def _make_room(self) -> float:
        """기다리는 채팅을 위해 요청 하나를 끊는다. 끊어도 되는 것이 새로 생겼는지 다시 볼 때까지의 시간(초)을 돌려준다."""
        now = asyncio.get_running_loop().time()
        others = [p for p in self._sending if p.work is not Work.CHAT and not p.cut]
        at_once = [p for p in others if p.work in CUTTABLE and p.cuts < MAX_CUTS]
        silent = [p for p in others if p.heard_at + SILENT_SECONDS <= now]
        if places := at_once or silent:
            place = max(places, key=lambda place: place.order)
            place.cut = True
            place.silent = not at_once
            place.reader.cancel()
        waits = [p.heard_at + SILENT_SECONDS - now for p in others if p not in silent]
        return min(waits, default=SILENT_SECONDS)
