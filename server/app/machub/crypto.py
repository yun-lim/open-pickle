"""맥헙 서명과 봉인. 값의 모양은 맥헙 시험 벡터(tests/vectors)와 같아야 한다.

서명은 모두 ES256 이고, r‖s 64바이트를 패딩 없는 base64url 로 적는다.
"""
from __future__ import annotations

import base64
import hashlib
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import (
    decode_dss_signature,
    encode_dss_signature,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from .jcs import JcsError, canonicalize

INSTRUCTION_TAG = "machub.instruction.v1"
ENROLL_TAG = "machub.enroll.v3"
SEAL_TAG = "machub.executor-seal.v1"
INSTRUCTION_TTL_MS = 120_000
SCALAR_BYTES = 32
X963_BYTES = 65


def lp(value: str | bytes) -> bytes:
    data = value.encode() if isinstance(value, str) else value
    return len(data).to_bytes(4, "big") + data


def u64(value: int) -> bytes:
    return value.to_bytes(8, "big")


def b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64u_decode(text: str) -> bytes:
    """패딩이나 남는 비트가 있는 글은 거부한다. 같은 값이 두 가지로 적히면 안 된다."""
    try:
        data = base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except ValueError:
        raise ValueError("invalid base64url") from None
    if b64u_encode(data) != text:
        raise ValueError("invalid base64url")
    return data


def key_id(prefix: str, x963: bytes) -> str:
    return f"{prefix}_{hashlib.sha256(x963).hexdigest()[:32]}"


def load_public(public_b64u: str) -> ec.EllipticCurvePublicKey:
    x963 = b64u_decode(public_b64u)
    if len(x963) != X963_BYTES or x963[0] != 4:
        raise ValueError("invalid public key")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), x963)


def public_b64u(key: ec.EllipticCurvePrivateKey) -> str:
    return b64u_encode(
        key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    )


def dump_private(key: ec.EllipticCurvePrivateKey) -> str:
    return b64u_encode(key.private_numbers().private_value.to_bytes(SCALAR_BYTES, "big"))


def load_private(text: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(b64u_decode(text), "big"), ec.SECP256R1())


def sign(key: ec.EllipticCurvePrivateKey, preimage: bytes) -> str:
    r, s = decode_dss_signature(key.sign(preimage, ec.ECDSA(hashes.SHA256())))
    return b64u_encode(r.to_bytes(SCALAR_BYTES, "big") + s.to_bytes(SCALAR_BYTES, "big"))


def verify(public_key: str, signature: str, preimage: bytes) -> bool:
    try:
        raw = b64u_decode(signature)
        if len(raw) != 2 * SCALAR_BYTES:
            return False
        der = encode_dss_signature(
            int.from_bytes(raw[:SCALAR_BYTES], "big"), int.from_bytes(raw[SCALAR_BYTES:], "big")
        )
        load_public(public_key).verify(der, preimage, ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError):
        return False
    return True


def enroll_preimage(statement_canonical: str) -> bytes:
    return lp(ENROLL_TAG) + lp(statement_canonical)


def instruction_preimage(
    *,
    executor_node_id: str,
    instruction_id: str,
    modality: str,
    text: str,
    signed_at_ms: int,
    not_after_ms: int,
    key_id: str,
) -> bytes:
    fields = (
        INSTRUCTION_TAG,
        executor_node_id,
        instruction_id,
        modality,
        text,
        u64(signed_at_ms),
        u64(not_after_ms),
        key_id,
    )
    return b"".join(lp(field) for field in fields)


def seal_preimage(context: str, seal_key_id: str, time_ms: int, body: dict[str, Any]) -> bytes:
    digest = hashlib.sha256(canonicalize(body).encode()).digest()
    return b"".join(lp(f) for f in (SEAL_TAG, context, seal_key_id, u64(time_ms), digest))


def seal_is_valid(
    payload: dict[str, Any], *, context: str, executor_key_id: str, executor_public_key: str
) -> bool:
    """등록할 때 고정한 실행기 키로 봉인한 내용인지 본다. 봉인이 없어도 거짓이다."""
    seal = payload.get("executor_seal")
    if not isinstance(seal, dict) or seal.get("key_id") != executor_key_id:
        return False
    time_ms, signature = seal.get("executor_time_ms"), seal.get("p1363_b64u")
    if type(time_ms) is not int or time_ms < 0 or not isinstance(signature, str):
        return False
    body = {name: value for name, value in payload.items() if name != "executor_seal"}
    try:
        preimage = seal_preimage(context, executor_key_id, time_ms, body)
    except JcsError:
        return False
    return verify(executor_public_key, signature, preimage)
