"""맥헙에 맡긴 일: 지시를 서명해 한 번 보내고, 봉인된 사건으로 끝을 안다.

답이 기다리는 시간 안에 오면 툴 결과로 돌려주고, 넘으면 나중에 같은 대화에 남긴다.
보낸 결과를 모르는 일은 다시 보내지 않는다. 이미 실행됐을 수 있기 때문이다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from ..store import MacHubTask, Store, utcnow
from ..tools.registry import ToolError
from . import crypto
from .client import (
    INTERNAL_ERROR,
    ControlPlaneClient,
    NotConnected,
    OutcomeLost,
    RpcError,
    now_ms,
    timestamp,
)

logger = logging.getLogger("open_pickle.machub")

ANSWER_WAIT_SECONDS = 45.0
STOP_WAIT_SECONDS = 5.0
# 맥헙은 일하는 동안 90초마다 소식을 보내지만 승인을 기다릴 때는 조용하다.
SILENCE_LIMIT_SECONDS = 30 * 60.0
INSTRUCTION_MAX_CHARS = 8000
RECENT_LIMIT = 5
RECENT_RESULT_CHARS = 500
KEPT_RUNS = 50
REMOTE_TASK_ID = re.compile(r"tsk_[A-Za-z0-9]{1,40}")

OUTCOME_LOST = (
    "맥헙에 보냈지만 받았는지 확인하지 못했습니다. 이미 시작했을 수 있어 다시 보내지 않습니다. "
    "맥에서 직접 확인해 주세요"
)
STILL_RUNNING = "맥헙이 아직 하는 중입니다. 끝나면 이 대화에 답이 올라옵니다. 같은 일을 다시 맡기지 마세요"
WAITING_APPROVAL = "맥헙이 폰의 승인을 기다리고 있습니다. 맥헙 승인 카드를 확인해 주세요. " + STILL_RUNNING
RESTARTED = "서버가 다시 시작돼 이 일의 답을 받지 못했습니다. 다시 보내지 않았으니 맥에서 확인해 주세요"
SILENT = "한동안 소식이 없어 기다리기를 멈췄습니다. 맥에서 확인해 주세요"
STOPPED = "맥헙이 하던 일을 멈췄습니다"

Deliver = Callable[[MacHubTask, str, str], Awaitable[None]]
Spawn = Callable[[Coroutine[Any, Any, None]], None]


@dataclass(frozen=True)
class Signer:
    """지시에 서명하는 서버 키와, 그 지시를 받을 실행기."""

    executor_node_id: str
    key_id: str
    private_key: str = field(repr=False)

    def submission(self, instruction_id: str, text: str) -> dict[str, Any]:
        signed_at_ms = now_ms()
        signed = {
            "executor_node_id": self.executor_node_id,
            "instruction_id": instruction_id,
            "signed_at_ms": signed_at_ms,
            "not_after_ms": signed_at_ms + crypto.INSTRUCTION_TTL_MS,
            "key_id": self.key_id,
        }
        preimage = crypto.instruction_preimage(modality="text", text=text, **signed)
        signature = crypto.sign(crypto.load_private(self.private_key), preimage)
        return {
            "instruction": {"modality": "text", "text": text},
            "target_hint": {"node_id": self.executor_node_id},
            "client_sent_at": timestamp(signed_at_ms),
            "instruction_auth": {**signed, "p1363_b64u": signature},
        }


@dataclass
class _Run:
    task: MacHubTask
    # 툴이 기다리는 동안 온 답. 툴이 떠난 뒤의 답은 대화에 남긴다.
    answer: asyncio.Future[str]
    waiting: bool = True
    finished: bool = False
    waiting_approval: bool = False
    last_seq: int = -1
    activity: asyncio.Event = field(default_factory=asyncio.Event)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class MacHubRuns:
    def __init__(self, store: Store, deliver: Deliver, spawn: Spawn) -> None:
        self._store = store
        self._deliver = deliver
        self._spawn = spawn
        self._runs: dict[str, _Run] = {}
        self._submitting = 0
        # task.submit 의 답보다 먼저 온 사건
        self._early: dict[str, list[dict[str, Any]]] = {}
        self._stopping: asyncio.Event | None = None

    # --- 맡기기 ---

    async def run(
        self,
        client: ControlPlaneClient,
        signer: Signer,
        text: str,
        *,
        conversation_id: str,
        task_id: str | None,
    ) -> str:
        if not client.connected:
            raise ToolError("맥헙에 연결되어 있지 않아 보내지 않았습니다. 맥이 켜져 있는지 확인해 주세요")
        task = MacHubTask(
            id=f"ins_{uuid4().hex}",
            conversation_id=conversation_id,
            task_id=task_id,
            instruction=text,
            status="running",
            result=None,
            created_at=utcnow(),
        )
        await self._store.add_machub_task(task)
        run = await self._submit(client, signer, task)
        if run is None:
            return OUTCOME_LOST
        try:
            await asyncio.wait({run.answer}, timeout=ANSWER_WAIT_SECONDS)
        finally:
            run.waiting = False
        if run.answer.done():
            return run.answer.result()
        return WAITING_APPROVAL if run.waiting_approval else STILL_RUNNING

    async def _submit(
        self, client: ControlPlaneClient, signer: Signer, task: MacHubTask
    ) -> _Run | None:
        """보내고 진행을 지켜본다. 보낸 결과를 모르면 None 이다."""
        self._submitting += 1
        try:
            result = await client.call(
                "task.submit", signer.submission(task.id, task.instruction), key=f"idem_{task.id}"
            )
            remote_id = result.get("task_id")
            if not isinstance(remote_id, str) or not REMOTE_TASK_ID.fullmatch(remote_id):
                raise OutcomeLost
            return self._watch(task, remote_id)
        except (NotConnected, RpcError) as exc:
            if isinstance(exc, RpcError) and exc.code == INTERNAL_ERROR:
                # 어디까지 처리하고 실패했는지 알 수 없다.
                await self._store.finish_machub_task(task.id, status="unknown", result=OUTCOME_LOST)
                return None
            reason = "연결이 끊겨 있습니다" if isinstance(exc, NotConnected) else str(exc)
            await self._store.finish_machub_task(task.id, status="ended", result=reason)
            raise ToolError(f"맥헙이 일을 받지 않았습니다: {reason}") from None
        except BaseException as exc:
            await self._store.finish_machub_task(task.id, status="unknown", result=OUTCOME_LOST)
            if isinstance(exc, OutcomeLost):
                return None
            raise
        finally:
            self._submitting -= 1
            if not self._submitting:
                self._early.clear()

    def _watch(self, task: MacHubTask, remote_id: str) -> _Run:
        run = _Run(task, asyncio.get_running_loop().create_future())
        self._runs[remote_id] = run
        for payload in self._early.pop(remote_id, []):
            self._apply(run, payload)
        self._spawn(self._watch_silence(run))
        for old in list(self._runs)[:-KEPT_RUNS]:
            if self._runs[old].finished:
                del self._runs[old]
        return run

    async def _watch_silence(self, run: _Run) -> None:
        while not run.finished:
            run.activity.clear()
            try:
                async with asyncio.timeout(SILENCE_LIMIT_SECONDS):
                    await run.activity.wait()
            except TimeoutError:
                self._finish(run, "unknown", SILENT)

    # --- 사건 (봉인을 확인한 것만 들어온다) ---

    def on_event(self, payload: dict[str, Any]) -> bool:
        """처음 보는 사건이면 참. 다시 붙으면 맥헙이 최근 사건을 되풀이해 보낸다."""
        remote_id = payload.get("task_id")
        run = self._runs.get(remote_id) if isinstance(remote_id, str) else None
        if run is not None:
            return self._apply(run, payload)
        if self._submitting and isinstance(remote_id, str):
            self._early.setdefault(remote_id, []).append(payload)
        return True

    def _apply(self, run: _Run, payload: dict[str, Any]) -> bool:
        seq, body = payload.get("seq"), payload.get("body")
        if type(seq) is not int or not isinstance(body, dict) or seq <= run.last_seq:
            return False
        run.last_seq = seq
        run.activity.set()
        kind = payload.get("kind")
        run.waiting_approval = kind == "approval_state" and body.get("state") == "requested"
        if kind == "log" and isinstance(body.get("text"), str):
            answered = body.get("produced_by") == "model"
            self._finish(run, "done" if answered else "ended", body["text"])
        elif kind == "result" and not run.finished:
            succeeded = body.get("status") == "succeeded"
            self._finish(
                run,
                "done" if succeeded else "ended",
                "일을 끝냈습니다" if succeeded else "일을 끝내지 못했습니다",
            )
        return True

    def _finish(self, run: _Run, status: str, text: str) -> None:
        # 끝난 뒤에도 비서가 답을 더 보낼 수 있다("확인해 볼게요" 다음의 진짜 답). 그것만 더 남긴다.
        if run.finished and status != "done":
            return
        run.finished = True
        run.activity.set()
        text = text.replace("\x00", "")
        in_time = run.waiting and not run.answer.done()
        if in_time:
            run.answer.set_result(text if status == "done" else f"답 없이 끝났습니다: {text}")
        self._spawn(self._record(run, status, text, deliver=not in_time))

    async def _record(self, run: _Run, status: str, text: str, *, deliver: bool) -> None:
        try:
            async with run.lock:
                await self._store.finish_machub_task(run.task.id, status=status, result=text)
                if deliver:
                    await self._deliver(run.task, status, text)
        except Exception:
            logger.exception("맥헙의 답을 남기지 못했습니다: %s", run.task.id)

    # --- 멈추기, 끝맺기 ---

    async def stop(self, client: ControlPlaneClient) -> str:
        self._stopping = stopping = asyncio.Event()
        try:
            await client.notify(
                "session.interrupt",
                {
                    "origin_node_id": client.node_id,
                    "reason": "user_stop",
                    "at": timestamp(now_ms()),
                },
            )
            async with asyncio.timeout(STOP_WAIT_SECONDS):
                await stopping.wait()
        except NotConnected:
            raise ToolError("맥헙에 연결되어 있지 않아 멈춤을 보내지 못했습니다") from None
        except TimeoutError:
            return "멈춤을 보냈지만 맥헙이 받았는지 확인하지 못했습니다. 맥에서 확인해 주세요"
        return STOPPED

    def on_interrupt(self, payload: dict[str, Any], node_id: str) -> None:
        if payload.get("origin_node_id") == node_id and self._stopping is not None:
            self._stopping.set()
        # 한 갈래(lane)만 멈춘 것이면 맡긴 일은 이어질 수 있다.
        if payload.get("scope") != "lane":
            self.end_all("ended", STOPPED)

    def end_all(self, status: str, text: str) -> None:
        for run in self._runs.values():
            if not run.finished:
                self._finish(run, status, text)

    async def recover(self) -> None:
        """재시작 전에 맡긴 일은 다시 보내지 않고, 결과를 모른다고 대화에 남긴다."""
        for task in await self._store.list_machub_tasks(status="running"):
            await self._store.finish_machub_task(task.id, status="unknown", result=RESTARTED)
            await self._deliver(task, "unknown", RESTARTED)

    async def summary(self, connected: bool) -> str:
        waiting = {r.task.id for r in self._runs.values() if r.waiting_approval}
        items = []
        for task in await self._store.list_machub_tasks(limit=RECENT_LIMIT):
            item = {
                "instruction": task.instruction[:RECENT_RESULT_CHARS],
                "status": "waiting_approval" if task.id in waiting else task.status,
                "started_at": task.created_at.isoformat(),
            }
            if task.result:
                item["result"] = task.result[:RECENT_RESULT_CHARS]
            items.append(item)
        return json.dumps({"connected": connected, "recent": items}, ensure_ascii=False)
