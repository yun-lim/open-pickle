"""암호화 볼트: 비밀을 암호화해 저장하고, 모델을 거치지 않고 서버가 직접 입력한다.

- 저장한 값을 돌려주는 함수나 API 는 없다. 쓰는 길은 inject() 하나뿐이다.
- 인증 앱 설정 키(totp)는 넣는 길도 없다. inject() 는 키로 만든 그 순간의 코드를 넣는다.
- 항목의 id, 종류, 이름, 도메인을 인증 데이터(AAD)로 묶는다. DB 에서 도메인만 바꿔 다른
  사이트에 입력하게 만들면 복호화가 실패한다.
- 키는 DB 가 아니라 서버 환경 변수에 둔다. 키를 잃으면 저장한 값은 복구할 수 없다.
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlparse

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

from . import schemas as s
from .router import ToolSpec
from .store import Store, new_id, utcnow
from .tools.browser_worker import is_domain_allowed
from .tools.registry import Tool, ToolError
from .totp import BadKey, read_key

logger = logging.getLogger("open_pickle.vault")

FORMAT_VERSION = b"\x01"
NONCE_BYTES = 12
REDACTED = "[볼트 값 숨김]"
# 페이지에 다시 나타나면 가릴 필드. 도시나 유효기간은 흔한 말이라 가리면 본문을 읽을 수 없다.
REDACTED_FIELDS = {
    "username", "password", "number", "holder", "value", "name", "line1", "line2", "phone",
}
MIN_REDACTED_LENGTH = 4
# 카드의 달과 해를 한 칸에 적는 곳에 넣는 08/29. 저장하지 않고 넣을 때 만든다.
EXPIRY = "expiry"
INJECTED = "vault.injected"
USES_LIMIT = 100
# 아이디와 비밀번호처럼 이만큼 안에 이어서 넣은 칸은 한 번 쓴 것으로 본다.
SAME_USE = timedelta(minutes=1)


class VaultDisabled(Exception):
    """OPEN_PICKLE_VAULT_KEY 가 없어 볼트를 쓸 수 없다."""


@dataclass(frozen=True)
class VaultRecord:
    id: str
    kind: str
    label: str
    domains: list[str]
    fields: list[str]
    ciphertext: bytes
    created_at: datetime
    # 로그인 카드로 저장한 화면의 호스트. 승인 카드에 적는 글에만 쓰므로 aad 에 넣지 않는다.
    login_host: str | None = None

    @property
    def aad(self) -> bytes:
        return json.dumps(
            [self.id, self.kind, self.label, self.domains, self.fields], ensure_ascii=False
        ).encode()

    def public(self) -> s.VaultItem:
        return s.VaultItem(
            id=self.id,
            kind=self.kind,  # type: ignore[arg-type]
            label=self.label,
            domains=self.domains,
            fields=self.fields,
            login_host=self.login_host,
            created_at=self.created_at,
        )


# 번호의 숫자 사이에 있을 수 있는 것. 툴 결과는 JSON 으로 바꾼 뒤에도 가려 줄바꿈이 \n 이라는 두 글자일 수 있다.
_BETWEEN_DIGITS = r"(?:[\s.·•|/–—-]|\\[nrt]){0,4}"
CARD_NUMBER_DIGITS = range(13, 20)


def can_fill(item: s.VaultItem | VaultRecord, field: str) -> bool:
    """이 항목으로 칸에 넣을 수 있는 필드인지."""
    return field in item.fields or (field == EXPIRY and item.kind == "card")


def _redaction_pattern(value: str) -> str:
    if value.isdigit() and len(value) >= 8:
        whole = _BETWEEN_DIGITS.join(value)
        if len(value) not in CARD_NUMBER_DIGITS:
            return whole
        # 카드 번호는 네 자리씩 다른 줄이나 표의 칸에, 칸의 이름을 끼워 보여 주기도 한다.
        ends = {14: (4, 10, 14), 15: (4, 10, 15)}.get(len(value), (4, 8, 12, 16, 19))
        parts = filter(None, (value[start:end] for start, end in zip((0, *ends), ends, strict=False)))
        return whole + r"|(?<!\d)" + r"(?!\d)[\s\S]{0,40}?(?<!\d)".join(parts) + r"(?!\d)"
    variants = {value, quote(value, safe=""), json.dumps(value)[1:-1]}
    return "|".join(re.escape(v) for v in sorted(variants, key=len, reverse=True))


class Vault:
    def __init__(self, store: Store, key: bytes | None) -> None:
        self._store = store
        self._cipher = AESGCM(key) if key else None
        self._injected: dict[str, re.Pattern[str]] = {}
        # 항목마다 마지막으로 넣은 인증 앱 코드가 몇 번째 것인지. 사이트는 한 번 받은 코드를 다시 받지 않는다.
        self._last_turn: dict[str, int] = {}
        # 이 시각까지 저장된 툴 결과에는 가릴 수 없게 된 볼트 값이 남아 있을 수 있다.
        self.unredactable_until: datetime | None = None

    @property
    def enabled(self) -> bool:
        return self._cipher is not None

    def _require_cipher(self) -> AESGCM:
        if self._cipher is None:
            raise VaultDisabled
        return self._cipher

    async def add(self, request: s.VaultItemCreate, login_host: str | None = None) -> s.VaultItem:
        self._require_cipher()
        values = {name: value.get_secret_value() for name, value in request.fields.items()}
        record = VaultRecord(
            id=new_id("vlt"),
            kind=request.kind,
            label=request.label,
            domains=request.domains,
            fields=sorted(values),
            ciphertext=b"",
            created_at=utcnow(),
            login_host=login_host,
        )
        await self._store.add_vault_record(self._seal(record, values))
        return record.public()

    async def update(
        self, item_id: str, fields: dict[str, SecretStr], remove: Collection[str] = ()
    ) -> s.VaultItem | None:
        """적은 필드만 바꾸고 remove 의 선택 필드를 지운다. 도메인은 그대로라 다른 사이트에 쓰게 만들 수 없다.

        없는 항목이면 None 이다.
        """
        self._require_cipher()
        record = await self._store.get_vault_record(item_id)
        if record is None:
            return None
        required, optional = s.VAULT_FIELDS[record.kind]
        if not set(fields) <= required | optional or not set(remove) <= optional:
            raise ToolError("이 항목에 없는 필드이거나 지울 수 없는 필드입니다")
        try:
            values = self._decrypt(record)
        except ToolError:
            # 볼트 키가 바뀌어 열 수 없는 항목도 필수 값을 모두 다시 적으면 쓸 수 있다.
            if not required <= set(fields):
                raise
            values = {}
        values = {name: value for name, value in values.items() if name not in remove}
        values |= {name: value.get_secret_value() for name, value in fields.items()}
        changed = self._seal(replace(record, fields=sorted(values)), values)
        return changed.public() if await self._store.update_vault_record(changed) else None

    def _seal(self, record: VaultRecord, values: dict[str, str]) -> VaultRecord:
        nonce = os.urandom(NONCE_BYTES)
        sealed = self._require_cipher().encrypt(nonce, json.dumps(values).encode(), record.aad)
        return replace(record, ciphertext=FORMAT_VERSION + nonce + sealed)

    async def list(self) -> list[s.VaultItem]:
        self._require_cipher()
        return [record.public() for record in await self._store.list_vault_records()]

    async def uses(self) -> list[s.VaultUse]:
        """어느 항목을 언제 어느 사이트에 넣었는지. 넣기 직전에 남긴 기록이라 넣다가 실패한 것도 들어 있다."""
        self._require_cipher()
        labels = {record.id: record.label for record in await self._store.list_vault_records()}
        uses: list[s.VaultUse] = []
        for _, item_id, detail, at in await self._store.list_audit_since(
            datetime.fromtimestamp(0, UTC), INJECTED
        ):
            host, names = detail["host"], [detail["field"]]
            if names == [EXPIRY]:
                names = ["exp_month", "exp_year"]
            last = uses[-1] if uses else None
            if last and (last.item_id, last.host) == (item_id, host) and at - last.used_at <= SAME_USE:
                fields = list(dict.fromkeys([*last.fields, *names]))
                uses[-1] = last.model_copy(update={"fields": fields, "used_at": at})
            else:
                uses.append(
                    s.VaultUse(
                        item_id=item_id,
                        label=labels.get(item_id),
                        host=host,
                        fields=names,
                        used_at=at,
                    )
                )
        return uses[: -USES_LIMIT - 1 : -1]

    async def delete(self, item_id: str) -> bool:
        self._require_cipher()
        return await self._store.delete_vault_record(item_id)

    def _decrypt(self, record: VaultRecord) -> dict[str, str]:
        body = record.ciphertext[len(FORMAT_VERSION) :]
        if not record.ciphertext.startswith(FORMAT_VERSION):
            raise ToolError("볼트 항목의 형식을 알 수 없습니다")
        try:
            plain = self._require_cipher().decrypt(
                body[:NONCE_BYTES], body[NONCE_BYTES:], record.aad
            )
        except InvalidTag:
            raise ToolError(
                "볼트 항목을 열 수 없습니다. 서버의 볼트 키가 바뀌었거나 저장된 항목이 변경됐습니다"
            ) from None
        return json.loads(plain)

    async def inject(
        self, item_id: str, field: str, *, url: str, write: Callable[[str], Awaitable[Any]]
    ) -> None:
        """url 이 항목의 도메인일 때만 값을 풀어 write 에 넘긴다. 값은 돌려주지 않는다. totp 는 키 대신 지금의 코드다.

        write 를 부르기 전에 막히면 ToolError, write 가 실패하면 결과를 알 수 없으므로
        RuntimeError 다. write 의 오류에는 값이 들어 있을 수 있어 내용을 전달하지 않는다.
        """
        self._require_cipher()
        record = await self._store.get_vault_record(item_id)
        if record is None:
            raise ToolError("볼트에 없는 항목입니다")
        if not can_fill(record, field):
            raise ToolError("볼트 항목에 없는 필드입니다")
        target = urlparse(url)
        host = target.hostname or ""
        if target.scheme != "https" or not is_domain_allowed(host, record.domains):
            raise ToolError("이 볼트 항목은 현재 페이지에 입력할 수 없습니다. 등록한 도메인이 아닙니다")
        values = self._decrypt(record)
        if field == EXPIRY:
            value = f"{values['exp_month'].strip().zfill(2)}/{values['exp_year'].strip()[-2:]}"
        elif field == "totp":
            value = self._code(item_id, values[field])
        else:
            value = values[field]
        self._remember(field, value)
        await self._store.add_audit(
            "system", INJECTED, item_id, {"field": field, "host": host}
        )
        failed = False
        try:
            await write(value)
        except Exception:
            failed = True
        if failed:
            raise RuntimeError("vault value could not be written")

    def _code(self, item_id: str, key: str) -> str:
        """지금의 인증 앱 코드. 방금 넣은 것이면 다음 것이다. 서버 시계가 조금 늦어도 다음 것은 맞을 수 있다."""
        try:
            totp = read_key(key)
        except BadKey as exc:
            raise ToolError(str(exc)) from None
        now = totp.turn(utcnow().timestamp())
        turn = min(max(now, self._last_turn.get(item_id, now - 1) + 1), now + 1)
        self._last_turn[item_id] = turn
        return totp.code(turn)

    def _remember(self, field: str, value: str) -> None:
        if field == "number":
            value = re.sub(r"[\s-]", "", value)
        if field == "totp":
            # 짧은 숫자라 더 긴 번호의 일부는 가리지 않는다.
            self._injected[value] = re.compile(rf"(?<!\d){_BETWEEN_DIGITS.join(value)}(?!\d)")
        elif field in REDACTED_FIELDS and len(value) >= MIN_REDACTED_LENGTH:
            self._injected[value] = re.compile(_redaction_pattern(value))

    async def restore_redactions(self) -> None:
        """재시작 전에 입력했던 값을 다시 가릴 목록에 올린다. 툴을 실행하기 전에 부른다.

        입력 사실은 write 전에 감사 로그에 남으므로 입력 도중 멈췄어도 빠지지 않는다.
        지웠거나 고쳤거나 열 수 없는 항목은 그때 넣은 값을 알 수 없다. 값을 입력하기 전에 저장한 툴 결과에는 원문이
        남아 있을 수 있으므로, 마지막으로 입력한 시각을 남겨 그때까지의 결과를 모델에 보내지 않게 한다.
        """
        lost: set[str] = set()
        updated = await self._store.list_vault_updates()
        for item_id, field, last_at in await self._store.list_vault_injections():
            if field not in REDACTED_FIELDS:
                continue
            if item_id in updated:
                lost.add(item_id)
                until = min(last_at, updated[item_id])
                self.unredactable_until = max(self.unredactable_until or until, until)
            record = await self._store.get_vault_record(item_id)
            try:
                if record is None:
                    raise ToolError("지운 항목")
                self._remember(field, self._decrypt(record)[field])
            except (VaultDisabled, ToolError):
                lost.add(item_id)
                self.unredactable_until = max(self.unredactable_until or last_at, last_at)
        if lost:
            logger.warning(
                "입력했던 값을 더는 가릴 수 없는 볼트 항목 %d개: %s. %s 까지의 툴 결과는 모델에 보내지 않습니다",
                len(lost),
                ", ".join(sorted(lost)),
                self.unredactable_until,
            )

    def spans(self, text: str) -> list[tuple[int, int]]:
        """redact 가 가릴 자리."""
        return [m.span() for pattern in self._injected.values() for m in pattern.finditer(text)]

    def redact(self, text: str) -> str:
        """주입한 적이 있는 값을 가린다. 툴 결과를 저장하거나 모델에 보내기 전에 쓴다."""
        for value in sorted(self._injected, key=len, reverse=True):
            text = self._injected[value].sub(REDACTED, text)
        return text


def vault_list_tool(vault: Vault) -> Tool:
    async def list_items(arguments: dict[str, Any]) -> str:
        items = [
            item.model_dump(mode="json", exclude={"created_at"}) for item in await vault.list()
        ]
        return json.dumps(items, ensure_ascii=False) if items else "저장된 항목이 없습니다"

    return Tool(
        ToolSpec(
            "vault_list",
            "사용자가 볼트에 저장한 항목의 id, 이름, 도메인, 필드 이름을 알려준다. 값은 볼 수 없다.",
            {"type": "object", "properties": {}},
        ),
        s.RiskLevel.LOW,
        list_items,
        title="볼트 항목 목록 보기",
    )
