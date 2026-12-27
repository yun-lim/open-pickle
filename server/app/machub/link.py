"""맥헙 연결 하나의 수명: 등록 준비와 제출, 확정, 끊기, 승인 옮기기.

확정한 연결 정보(페어링 토큰, 서버 개인키, 고정한 실행기 키)는 통째로 볼트 키로 암호화해 저장한다.
등록이 끝나기 전의 정보는 메모리에만 둔다. 그 사이 서버가 다시 시작되면 QR 부터 다시 한다.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import status

from .. import schemas as s
from ..store import Store
from ..tools.registry import ToolError
from ..vault import Vault, VaultDisabled
from . import crypto, jcs
from .client import (
    NODE_OFFLINE,
    ControlPlaneClient,
    Dial,
    NotConnected,
    OutcomeLost,
    RpcError,
    open_socket,
)
from .enrollment import MacHubError, check_config, check_origin, check_statement, fetch_config
from .runs import Deliver, MacHubRuns, Signer, Spawn

logger = logging.getLogger("open_pickle.machub")

SEAL_PURPOSE = "machub.link.v1"
CONNECT_WAIT_SECONDS = 15.0
RECONNECT_WAIT_SECONDS = 5.0
# 맥의 등록 화면은 5분 동안 열려 있다.
PENDING_LIMIT_SECONDS = 6 * 60.0
RESOLVE_APPROVAL = "safety.resolve_approval"
NOT_LINKED = (
    "맥헙이 연결되어 있지 않습니다. 맥의 맥헙 메뉴에서 [폰 추가]를 열고 오픈 피클 앱으로 QR 을 스캔해 주세요"
)

Publish = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True)
class Link:
    cp_url: str
    commander_node_id: str
    executor_node_id: str
    executor_key: dict[str, str]
    agent_key: dict[str, str]
    pairing_token: str = field(repr=False)
    agent_private_key: str = field(repr=False)
    device_key_id: str | None = None
    enroll_id: str | None = None
    enroll_result: dict[str, Any] | None = None

    @property
    def signer(self) -> Signer:
        return Signer(self.executor_node_id, self.agent_key["key_id"], self.agent_private_key)

    def sealed_by_executor(self, payload: dict[str, Any], context: str) -> bool:
        return crypto.seal_is_valid(
            payload,
            context=context,
            executor_key_id=self.executor_key["key_id"],
            executor_public_key=self.executor_key["public_key_x963_b64u"],
        )


class MacHub:
    def __init__(
        self,
        *,
        store: Store,
        vault: Vault,
        allowed_hosts: tuple[str, ...],
        app_version: str,
        publish: Publish,
        deliver: Deliver,
        spawn: Spawn,
    ) -> None:
        self._store = store
        self._vault = vault
        self._allowed_hosts = allowed_hosts
        self._app_version = app_version
        self._publish = publish
        self._spawn = spawn
        self.runs = MacHubRuns(store, deliver, spawn)
        # 테스트는 이 둘을 바꿔 루프백의 가짜 맥헙에 붙는다.
        self.dial: Dial = open_socket
        self.http_transport: httpx.AsyncBaseTransport | None = None
        self._lock = asyncio.Lock()
        self._link: Link | None = None
        self._prepared: Link | None = None
        # 제출한 뒤 맥의 확인을 기다리는 등록
        self._pending: Link | None = None
        self._rejected: dict[str, Any] | None = None
        self._client: ControlPlaneClient | None = None

    # --- 시작과 끝 ---

    async def start(self) -> None:
        await self.runs.recover()
        self._link = await self._load()
        await self._connect(self._link)

    async def close(self) -> None:
        await self._connect(None)

    async def _load(self) -> Link | None:
        ciphertext = await self._store.get_machub_link()
        if ciphertext is None:
            return None
        try:
            return Link(**json.loads(self._vault.unseal(SEAL_PURPOSE, ciphertext)))
        except (VaultDisabled, InvalidTag):
            logger.warning("맥헙 연결 정보를 열 수 없습니다. 볼트 키가 바뀌었으면 다시 연결해 주세요")
            return None

    async def _connect(self, link: Link | None) -> None:
        """연결은 늘 하나다. 앞의 연결을 닫고 새로 붙는다."""
        if self._client is not None:
            await self._client.stop()
            self._client = None
        if link is not None:
            self._client = ControlPlaneClient(
                url=link.cp_url,
                token=link.pairing_token,
                node_id=link.commander_node_id,
                app_version=self._app_version,
                on_request=self._on_request,
                on_notification=self._on_notification,
                dial=self.dial,
            )
            self._client.start()

    # --- 등록 ---

    async def prepare(self, body: s.MacHubPrepareRequest) -> s.MacHubPrepareResponse:
        if not self._vault.enabled:
            raise VaultDisabled
        host = check_origin(body.origin, self._allowed_hosts)
        cp_url, executor_key = check_config(
            await fetch_config(body.origin, self.http_transport),
            host=host,
            executor_node_id=body.executor_node_id,
            executor_key_id=body.executor_key_id,
        )
        private_key = ec.generate_private_key(ec.SECP256R1())
        public = crypto.public_b64u(private_key)
        agent_key = {
            "key_id": crypto.key_id("ck", crypto.b64u_decode(public)),
            "public_key_x963_b64u": public,
        }
        self._prepared = Link(
            cp_url=cp_url,
            commander_node_id=body.commander_node_id,
            executor_node_id=body.executor_node_id,
            executor_key=executor_key,
            agent_key=agent_key,
            pairing_token=body.pairing_token.get_secret_value(),
            agent_private_key=crypto.dump_private(private_key),
        )
        return s.MacHubPrepareResponse(
            agent_key=s.MacHubKey(**agent_key), executor_key=s.MacHubKey(**executor_key)
        )

    async def submit(self, body: s.MacHubSubmitRequest) -> str:
        async with self._lock:
            prepared = self._prepared
            if prepared is None:
                raise MacHubError(
                    "machub_not_prepared",
                    "등록 준비가 없습니다. QR 을 다시 스캔해 주세요",
                    status.HTTP_409_CONFLICT,
                )
            statement = check_statement(
                body.statement_canonical,
                body.device_sig,
                executor_node_id=prepared.executor_node_id,
                executor_key_id=prepared.executor_key["key_id"],
                agent_public_key=prepared.agent_key["public_key_x963_b64u"],
            )
            pending = Link(
                **{
                    **asdict(prepared),
                    "device_key_id": statement["device_key"]["key_id"],
                    "enroll_id": statement["enroll_id"],
                }
            )
            self._prepared = None
            try:
                return await self._submit(pending, body)
            except NotConnected:
                # 보내지 않았으므로 같은 QR 로 다시 제출할 수 있다.
                self._prepared = self._prepared or prepared
                await self._abandon(pending)
                raise MacHubError(
                    "machub_unreachable",
                    "맥헙에 접속하지 못했습니다. 맥의 QR 화면이 열려 있는지 확인해 주세요",
                    status.HTTP_502_BAD_GATEWAY,
                ) from None

    async def _submit(self, pending: Link, body: s.MacHubSubmitRequest) -> str:
        agent_sig = crypto.sign(
            crypto.load_private(pending.agent_private_key),
            crypto.enroll_preimage(body.statement_canonical),
        )
        enrollment = {
            "enroll_version": 3,
            "statement_canonical": body.statement_canonical,
            "bind_tag": body.bind_tag,
            "device_sig": {"p1363_b64u": body.device_sig},
            "agent_sig": {"p1363_b64u": agent_sig},
        }
        self._pending, self._rejected = pending, None
        await self._connect(pending)
        client = self._client
        assert client is not None
        answer = "rejected"
        try:
            if not await client.wait_connected(CONNECT_WAIT_SECONDS):
                raise NotConnected
            # 등록은 한 번만 보낸다. 다시 붙을 때 또 보내면 맥이 재전송으로 보고 의식을 취소한다.
            result = await client.call(
                "node.register", {**client.registration(), "app_enrollment": enrollment}
            )
            if result.get("enrollment_status") == "pending_local_confirmation":
                answer = "pending_local_confirmation"
        except OutcomeLost:
            # 맥이 받았을 수도 있으므로 결과를 계속 기다린다.
            self._spawn(self._expire(pending))
            raise MacHubError(
                "machub_outcome_unknown",
                "등록을 보냈지만 맥이 받았는지 확인하지 못했습니다. 맥 화면을 확인해 주세요",
                status.HTTP_502_BAD_GATEWAY,
            ) from None
        except RpcError as exc:
            logger.warning("맥헙이 등록을 거절했습니다: %s", exc)
        if answer == "rejected":
            await self._abandon(pending)
        else:
            self._spawn(self._expire(pending))
        return answer

    async def _abandon(self, pending: Link) -> None:
        """끝나지 않은 등록을 버리고, 쓰던 연결이 있으면 그것으로 돌아간다."""
        if self._pending is pending:
            self._pending = None
            await self._connect(self._link)

    async def _expire(self, pending: Link, after: float = PENDING_LIMIT_SECONDS) -> None:
        await asyncio.sleep(after)
        async with self._lock:
            await self._abandon(pending)

    async def _on_enroll_result(self, payload: dict[str, Any]) -> None:
        pending = self._pending
        if (
            pending is None
            or not pending.sealed_by_executor(payload, "node.enroll_result")
            or payload.get("enroll_id") != pending.enroll_id
            or payload.get("executor_node_id") != pending.executor_node_id
            or payload.get("commander_node_id") != pending.commander_node_id
        ):
            logger.warning("이 등록의 결과가 아니거나 봉인이 맞지 않아 버렸습니다")
            return
        if payload.get("status") != "enrolled":
            self._rejected = payload
            # 여기는 연결의 읽기 루프 안이므로 연결을 닫는 일은 밖에서 한다.
            self._spawn(self._expire(pending, after=0))
        elif (
            payload.get("device_key_id") == pending.device_key_id
            and payload.get("agent_key_id") == pending.agent_key["key_id"]
        ):
            await self._activate(Link(**{**asdict(pending), "enroll_result": payload}))
        else:
            logger.warning("맥이 등록한 키가 이 연결의 키와 달라 버렸습니다")
            return
        await self._publish("machub.enroll_result", {"payload": payload})

    async def _activate(self, link: Link) -> None:
        plain = json.dumps(asdict(link)).encode()
        await self._store.save_machub_link(self._vault.seal(SEAL_PURPOSE, plain))
        self.runs.end_all("unknown", "맥헙을 다시 연결해 앞서 맡긴 일의 답을 받을 수 없습니다")
        self._link, self._pending = link, None

    async def delete(self) -> None:
        async with self._lock:
            self._link = self._prepared = self._pending = self._rejected = None
            await self._connect(None)
            await self._store.delete_machub_link()
            self.runs.end_all("unknown", "맥헙 연결을 끊어 이 일의 답을 받을 수 없습니다")

    def status(self) -> s.MacHubStatus:
        shown = self._pending or self._link
        state = "pending" if self._pending else "linked" if self._link else "not_linked"
        result = self._rejected or (shown.enroll_result if shown else None)
        return s.MacHubStatus(
            status=state,
            connected=self._client is not None and self._client.connected,
            device_key_id=shown.device_key_id if shown else None,
            agent_key_id=shown.agent_key["key_id"] if shown else None,
            executor_node_id=shown.executor_node_id if shown else None,
            executor_key=s.MacHubKey(**shown.executor_key) if shown else None,
            enroll_result=result,
        )

    # --- 맥헙이 보낸 것 ---

    async def _on_request(self, method: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        if method != "safety.request_approval":
            return None
        # 봉인과 내용은 폰이 직접 확인한다. 서버는 판단하지 않고 옮기기만 한다.
        await self._publish("machub.approval_requested", {"payload": payload})
        return {"delivery": "delivered_live"}

    async def _on_notification(self, method: str, payload: dict[str, Any]) -> None:
        if method == "node.enroll_result":
            await self._on_enroll_result(payload)
        elif method == "session.interrupt" and self._client is not None:
            self.runs.on_interrupt(payload, self._client.node_id)
        elif method == "task.event" and self._link is not None:
            if not self._link.sealed_by_executor(payload, "task.event"):
                logger.warning("봉인이 맞지 않는 맥헙 사건을 버렸습니다")
            elif self.runs.on_event(payload):
                await self._publish("machub.task_event", {"payload": payload})

    # --- 앱과 툴이 부르는 것 ---

    async def relay(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        """폰이 서명한 승인 조회와 결정을 그대로 옮긴다."""
        if self._link is None or self._client is None:
            raise MacHubError("machub_not_linked", NOT_LINKED, status.HTTP_409_CONFLICT)
        key = None
        if method == RESOLVE_APPROVAL:
            # 같은 결정을 다시 보내면 한 번으로 치고, 서명을 새로 하면 새 요청으로 친다.
            try:
                digest = hashlib.sha256(jcs.canonicalize(payload).encode()).hexdigest()
            except jcs.JcsError:
                raise MacHubError(
                    "validation_error",
                    "payload 가 올바르지 않습니다",
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                ) from None
            key = f"idem_res_{digest[:32]}"
        try:
            return {"result": await self._client.call(method, payload, key=key)}
        except RpcError as exc:
            error = {"code": exc.code, "symbol": exc.symbol, "detail": exc.detail}
        except NotConnected:
            error = _offline("not_queueable")
        except OutcomeLost:
            error = _offline("uncertain_effect")
        return {"error": error}

    async def require_link(self) -> tuple[ControlPlaneClient, Link]:
        """일을 맡길 수 있는 연결. 없으면 까닭과 할 일을 알린다."""
        if self._pending is not None:
            raise ToolError("맥헙 연결을 확인하는 중입니다. 맥 화면에서 [등록]을 눌러 주세요")
        if self._link is None or self._client is None:
            raise ToolError(NOT_LINKED)
        client, link = self._client, self._link
        if not await client.wait_connected(RECONNECT_WAIT_SECONDS):
            raise ToolError(
                "맥헙에 접속하지 못했습니다. 맥이 켜져 있고 맥헙이 실행 중인지 확인해 주세요"
            )
        return client, link

    async def run(self, text: str, *, conversation_id: str, task_id: str | None) -> str:
        client, link = await self.require_link()
        return await self.runs.run(
            client, link.signer, text, conversation_id=conversation_id, task_id=task_id
        )

    async def stop(self) -> str:
        client, _ = await self.require_link()
        return await self.runs.stop(client)

    async def summary(self) -> str:
        if self._link is None:
            return NOT_LINKED
        return await self.runs.summary(self._client is not None and self._client.connected)


def _offline(detail: str) -> dict[str, Any]:
    return {"code": NODE_OFFLINE, "symbol": "ERR_NODE_OFFLINE", "detail": detail}
